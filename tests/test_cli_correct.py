# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether correct``: the correction pass and the actions of the correction pages (#656).

Each form runs a registered command of ``tether.services.correction_commands`` on a real
``.tether``. The pass equals the library's pass, the report equals the page's report, and an
action that the correction state refuses gives the control's text, exits non-zero and writes
nothing. Headless; runs in the base CI matrix.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from _analysis_store import build_store_with_channels  # noqa: E402
from test_correction_versions import A, B, _conditions  # noqa: E402
from test_leakage_factors import _store  # noqa: E402, PLC2701
from test_project_gamma import _gamma_store  # noqa: E402
from tether import cli  # noqa: E402
from tether.cli_correct import EXIT_TOTAL_FAILURE, EXIT_WITHHELD  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.approvals import find_approval, read_approvals  # noqa: E402
from tether.project.correct import METHOD_MANUAL  # noqa: E402
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.project.leakage_factors import SOURCES  # noqa: E402
from tether.services import correction_commands as cc  # noqa: E402
from tether.services.correction_evidence import gamma_evidence, write_report  # noqa: E402
from tether.services.correction_versions import approval_refusal  # noqa: E402
from tether.services.corrections import (  # noqa: E402
    correction_conditions,
    correction_state_name,
    run_correction_pass,
)

NAN = float("nan")
REF = "donly-2026-10.tether, 41 donor-only molecules"


def _gamma_review(tmp_path: Path, conditions: list[str] | None = None) -> Path:
    """Twelve molecules of one condition, α and γ estimated: GAMMA_REVIEW."""
    path = tmp_path / "p.tether"
    conditions = conditions or [A] * 12
    _gamma_store(path, n_mol=len(conditions), gamma_true=1.2, alpha=0.1)
    _conditions(path, conditions)
    compute_gamma(path)
    return path


def _factors(tmp_path: Path, *, alpha: list[float], gamma: list[float], conditions=None) -> Path:
    """Molecules that carry the α and γ given, with the factor records of GAMMA_REVIEW."""
    n = len(alpha)
    rng = np.random.default_rng(3)
    donor = rng.normal(600.0, 15.0, size=(n, 40))
    acceptor = rng.normal(400.0, 15.0, size=(n, 40))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name="f.tether")
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"], table["gamma"] = alpha, gamma
        if conditions is not None:
            table["condition_id"] = conditions
        f["molecules"]["table"][:] = table
        f["settings"].create_group("leakage").attrs["alpha"] = 0.1
        f["settings"].create_group("gamma").attrs["gamma"] = 1.1
    return project.path


def _tree(path: Path) -> dict[str, str]:
    """Every dataset and attribute of the file, with the time stamps (``*_utc``) left out."""
    out: dict[str, str] = {}
    with h5py.File(path, "r") as f:

        def visit(name: str, obj: object) -> None:
            for key, value in obj.attrs.items():  # type: ignore[attr-defined]
                if not key.endswith("_utc"):
                    out[f"{name}@{key}"] = repr(np.asarray(value).tolist())
            if isinstance(obj, h5py.Dataset):
                out[name] = repr(np.asarray(obj[()]).tolist())

        visit("/", f)
        f.visititems(visit)
    return out


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _main(*argv: str) -> int:
    return cli.main([str(a) for a in argv])


# --- tether correct run ---------------------------------------------------------------------


def test_the_command_corrects_a_project_as_run_correction_pass_does(tmp_path, capsys) -> None:
    by_command = _gamma_review(tmp_path)
    by_function = tmp_path / "copy.tether"
    shutil.copyfile(by_command, by_function)

    assert _main("correct", "run", by_command) == 0
    run_correction_pass(by_function)

    assert _tree(by_command) == _tree(by_function)
    out = capsys.readouterr().out
    assert "12 molecules: 12 corrected, 0 manual, 0 at apparent E" in out
    assert "the correction state is GAMMA_REVIEW" in out
    assert "  cond-a: α 0.1, γ 1.199: 12 corrected" in out


def test_apparent_e_only_is_the_parameter_of_the_function(tmp_path) -> None:
    by_command = _gamma_review(tmp_path)
    by_function = tmp_path / "copy.tether"
    shutil.copyfile(by_command, by_function)

    assert _main("correct", "run", by_command, "--apparent-e-only") == 0
    run_correction_pass(by_function, apparent_e_only=True)
    assert _tree(by_command) == _tree(by_function)


def test_a_dry_run_prints_the_result_and_writes_nothing(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    before = _digest(path)

    assert _main("correct", "run", path, "--dry-run") == 0
    assert _digest(path) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["p.tether"]
    assert "dry run, nothing written: 12 molecules: 12 corrected" in capsys.readouterr().out


def test_a_withheld_condition_exits_3_and_names_it(tmp_path, capsys) -> None:
    path = _factors(
        tmp_path, alpha=[0.1, 0.1, NAN, NAN], gamma=[1.1, 1.1, NAN, NAN], conditions=[A, A, B, B]
    )
    assert _main("correct", "run", path) == EXIT_WITHHELD
    captured = capsys.readouterr()
    assert (
        "  cond-b: α withheld, γ withheld: 0 corrected, 0 manual, 2 at apparent E" in captured.out
    )
    assert "corrections unavailable for cond-b" in captured.err


def test_a_total_failure_exits_with_its_own_code_and_names_the_recovery(tmp_path, capsys) -> None:
    path = _factors(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4)
    assert _main("correct", "run", path) == EXIT_TOTAL_FAILURE
    err = capsys.readouterr().err
    assert "a factor was withheld, so those molecules stay at apparent E" in err
    assert "Load a donor-only sample, or enter a manual α and γ with their source" in err
    assert "tether correct override PROJECT CONDITION --gamma G --alpha A --source TEXT" in err
    assert _main("correct", "show", path) == 0
    assert "\n  corrections unavailable for: cond-" in capsys.readouterr().out
    # Apparent E by choice is no failure.
    assert _main("correct", "run", path, "--apparent-e-only") == 0


def test_the_run_is_refused_while_another_writer_holds_the_lock(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    me = lock.local_identity()
    other = lock.LockIdentity(host=f"{me.host}-OTHER", user="alice", pid=1234)
    held = lock.acquire(path, identity=other)
    try:
        before = _digest(path)
        assert _main("correct", "run", path) == 1
        assert _digest(path) == before
        assert capsys.readouterr().err.startswith("tether correct run: cannot take the lock of")
    finally:
        lock.release(path, held)


def test_the_run_is_refused_with_the_controls_text_in_a_state_that_refuses_it(
    tmp_path, capsys
) -> None:
    path = _factors(tmp_path, alpha=[0.1] * 2, gamma=[1.1] * 2)
    with h5py.File(path, "r+") as f:  # no factor record yet: APPARENT_REVIEW
        del f["settings"]["leakage"], f["settings"]["gamma"]
    before = _digest(path)
    assert _main("correct", "run", path) == 2
    assert _digest(path) == before
    assert "the correction pass is not available: the correction state is APPARENT_REVIEW" in (
        capsys.readouterr().err
    )


# --- the override of a failed condition -----------------------------------------------------


def test_the_override_recovers_the_condition_that_failed(tmp_path, capsys) -> None:
    path = _factors(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4)
    run_correction_pass(path)
    (condition,) = correction_conditions(path)
    assert (
        _main(
            "correct",
            "override",
            path,
            condition,
            "--gamma",
            "1.2",
            "--alpha",
            "0.1",
            "--source",
            "calibration of 2026-11-02",
        )
        == 0
    )
    assert correction_state_name(path) == "GAMMA_REVIEW"
    with h5py.File(path, "r") as f:
        methods = {m.decode() for m in f["molecules"]["table"]["correction_method"]}
    assert methods == {METHOD_MANUAL}
    assert "4 molecules: 0 corrected, 4 manual" in capsys.readouterr().out


def test_the_override_is_refused_where_nothing_failed_and_writes_nothing(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    run_correction_pass(path)
    before = _digest(path)
    argv = ("correct", "override", path, A, "--gamma", "1.2", "--source", "a calibration")
    assert _main(*argv) == 2
    assert _digest(path) == before
    err = capsys.readouterr().err
    assert "the manual α and γ are not available: the project records no correction failure" in err


# --- confirm, approve and apply ------------------------------------------------------------


def test_confirm_approve_and_apply_record_the_reports_as_evidence(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF, "--by", "tester") == 0
    out = capsys.readouterr().out
    assert "bleedthrough factor of cond-a, version 1: α 0.1, donor-only-sample, confirmed" in out
    confirm = find_approval(path, "alpha.confirm", A)
    assert confirm is not None and confirm.actor == "tester"
    assert any(name.startswith("bleedthrough-") for name in confirm.report)

    assert _main("correct", "approve", path, "--by", "tester") == 0
    assert "approved the correction factors as version 1" in capsys.readouterr().out
    assert correction_state_name(path) == "CALIBRATION_APPROVED"
    approved = find_approval(path, "gamma.approve", A)
    assert approved is not None and any(n.startswith("gamma-") for n in approved.report)

    assert _main("correct", "apply", path, "--expected-version", "1", "--by", "tester") == 0
    assert "correction version 1 applied: 12 corrected" in capsys.readouterr().out
    assert correction_state_name(path) == "CORRECTED_REVIEW"
    reports = sorted(p.suffix for p in (tmp_path / "p-reports").iterdir())
    assert reports == [".json", ".json", ".png", ".png"]


def test_a_refused_approval_gives_the_controls_text_and_writes_nothing(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)  # no confirmed bleedthrough factor yet
    refusal = approval_refusal(path)
    before = _digest(path)
    assert _main("correct", "approve", path, "--by", "tester") == 2
    assert capsys.readouterr().err == (
        f"tether correct approve: the factors cannot be approved: {refusal}\n"
    )
    assert _digest(path) == before
    assert not (tmp_path / "p-reports").exists()


def test_a_factor_the_confirm_rule_refuses_writes_nothing(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    before = _digest(path)
    argv = ("correct", "bleedthrough", path, A, "--alpha", "0.9", "--source", "literature")
    assert _main(*argv, "--reference", REF) == 2
    assert "the bleedthrough factor cannot be confirmed: the factor 0.9 is outside" in (
        capsys.readouterr().err
    )
    assert _digest(path) == before
    assert not (tmp_path / "p-reports").exists()


def test_a_change_of_a_frozen_factor_is_refused_before_its_report(
    tmp_path, capsys, monkeypatch
) -> None:
    path = _gamma_review(tmp_path)
    bt = ("correct", "bleedthrough", path, A, "--source", "donor-only-sample", "--reference", REF)
    assert _main(*bt, "--alpha", "0.1") == 0
    assert _main("correct", "approve", path) == 0
    kept = sorted((tmp_path / "p-reports").iterdir())
    before = _digest(path)
    capsys.readouterr()

    def no_report(*_args, **_kwargs):
        raise AssertionError("a refused change writes no report")

    monkeypatch.setattr("tether.services.correction_evidence.write_report", no_report)
    for more in ((), ("--no-confirm",)):
        assert _main(*bt, "--alpha", "0.12", *more) == 2
        err = capsys.readouterr().err
        assert "the bleedthrough factors are frozen in CALIBRATION_APPROVED" in err
    assert sorted((tmp_path / "p-reports").iterdir()) == kept
    assert _digest(path) == before
    assert _main(*bt, "--alpha", "0.1") == 0  # the confirmed values change nothing


def test_a_factor_the_store_refuses_removes_the_report_it_wrote(
    tmp_path, capsys, monkeypatch
) -> None:
    path = _gamma_review(tmp_path)
    monkeypatch.setattr("tether.project.leakage_factors.set_leakage_factor", _fail)
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF) == 1
    assert "the store refused the write" in capsys.readouterr().err
    assert list((tmp_path / "p-reports").iterdir()) == []


def test_apply_refuses_a_version_that_is_not_the_approved_one(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF) == 0
    assert _main("correct", "approve", path) == 0
    capsys.readouterr()
    assert _main("correct", "apply", path, "--expected-version", "2") == 2
    assert "version 2 is not the approved one, 1" in capsys.readouterr().err
    assert correction_state_name(path) == "CALIBRATION_APPROVED"


# --- the γ contributors ---------------------------------------------------------------------


def test_a_contributor_is_excluded_with_a_reason_and_included_again(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    key = gamma_evidence(path).contributors[0].molecule_key
    exclude = ("correct", "contributor", path, key, "--exclude")

    assert _main(*exclude, "drift after the bleach", "--by", "tester") == 0
    assert "excluded; the estimate is computed again" in capsys.readouterr().out
    row = gamma_evidence(path).contributors[0]
    assert (row.included, row.decided_by, row.reason) == (False, "person", "drift after the bleach")

    assert _main(*exclude, "again") == 2
    assert "the contributor cannot be excluded: the contributor is excluded" in (
        capsys.readouterr().err
    )
    assert _main("correct", "contributor", path, key, "--include") == 0
    assert gamma_evidence(path).contributors[0].included

    before = _digest(path)
    assert _main(*exclude, " ") == 2
    assert "an exclusion needs a reason" in capsys.readouterr().err
    assert _digest(path) == before


# --- the report and the show ----------------------------------------------------------------


@pytest.mark.parametrize("kind", ["bleedthrough", "gamma", "blocked"])
def test_the_report_equals_the_report_of_the_page(tmp_path, kind) -> None:
    path = _gamma_review(tmp_path)
    assert _main("correct", "report", path, kind, "-o", tmp_path / "cli" / "r.json") == 0
    write_report(path, kind, tmp_path / "page" / "r.json")
    for name in ("r.json", "r.png"):
        assert (tmp_path / "cli" / name).read_bytes() == (tmp_path / "page" / name).read_bytes()


def test_a_report_with_no_output_goes_beside_the_project(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    assert _main("correct", "report", path, "gamma") == 0
    (json_path,) = (tmp_path / "p-reports").glob("gamma-*.json")
    assert json.loads(json_path.read_text(encoding="utf-8"))["report"] == "gamma"
    assert f"wrote the gamma report {json_path}" in capsys.readouterr().out


def test_show_prints_the_state_and_why_each_action_is_off(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    before = _digest(path)
    assert _main("correct", "show", path) == 0
    out = capsys.readouterr().out
    assert f"{path}: the correction state is GAMMA_REVIEW" in out
    assert "  run: available" in out
    assert f"  approve: off: {approval_refusal(path)}" in out
    assert "  γ contributors: 12 rows, 0 excluded" in out

    assert _main("correct", "show", path, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["state"] == "GAMMA_REVIEW" and data["refusals"]["run"] is None
    assert [data[k]["report"] for k in ("bleedthrough", "gamma", "blocked")] == [
        "bleedthrough",
        "gamma",
        "blocked",
    ]
    assert _digest(path) == before


def test_show_refuses_a_project_it_cannot_read(tmp_path, capsys) -> None:
    assert _main("correct", "show", tmp_path / "missing.tether") == 2
    assert "tether correct show: cannot read" in capsys.readouterr().err


# --- the routes -----------------------------------------------------------------------------


def test_the_forms_are_routed_and_the_person_forms_stay_out_of_recipes() -> None:
    assert cli.unrouted_commands() == []
    names = {entry.name for entry in cli.COMMANDS if entry.name.startswith("correct ")}
    assert names == {
        cc.CORRECT_RUN,
        cc.CORRECT_REPORT,
        cc.CORRECT_BLEEDTHROUGH,
        cc.CORRECT_CONTRIBUTOR,
        cc.CORRECT_OVERRIDE,
        cc.CORRECT_APPROVE,
        cc.CORRECT_APPLY,
    }
    assert names - {cc.CORRECT_RUN, cc.CORRECT_REPORT} == cc.PERSON_ONLY


def test_the_sources_of_the_parser_are_the_stores() -> None:
    assert cc.FACTOR_SOURCES == SOURCES


def test_the_lock_is_released_after_each_form(tmp_path) -> None:
    path = _gamma_review(tmp_path)
    assert _main("correct", "run", path) == 0
    assert not os.path.exists(f"{path}.lock")
    assert lock.read_lock(path) is None


# --- the refusals and failures of each form ---------------------------------------------------


def _fail(*_args, **_kwargs):
    raise ValueError("the store refused the write")


def test_a_project_that_cannot_be_opened_is_refused(tmp_path, capsys) -> None:
    assert _main("correct", "run", tmp_path / "missing.tether") == 2
    assert "tether correct run: cannot open" in capsys.readouterr().err


def test_an_action_needs_the_name_of_a_person(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    before = _digest(path)
    assert _main("correct", "approve", path, "--by", " ") == 2
    assert "the action needs the name of the person" in capsys.readouterr().err
    assert _digest(path) == before


def test_a_failed_pass_exits_1_and_releases_the_lock(tmp_path, capsys, monkeypatch) -> None:
    path = _gamma_review(tmp_path)
    monkeypatch.setattr("tether.services.corrections.run_correction_pass", _fail)
    assert _main("correct", "run", path) == 1
    assert "tether correct run: the store refused the write" in capsys.readouterr().err
    assert lock.read_lock(path) is None
    assert _main("correct", "run", "--dry-run", path) == 1
    assert "tether correct run: the dry run failed: the store refused" in capsys.readouterr().err


def test_a_dry_run_is_refused_as_the_run_is(tmp_path, capsys) -> None:
    path = _factors(tmp_path, alpha=[0.1] * 2, gamma=[1.1] * 2)
    with h5py.File(path, "r+") as f:  # no factor record yet: APPARENT_REVIEW
        del f["settings"]["leakage"], f["settings"]["gamma"]
    assert _main("correct", "run", "--dry-run", path) == 2
    assert "the correction pass is not available" in capsys.readouterr().err


def test_the_report_form_refuses_what_is_not_a_report(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    with pytest.raises(cc.RequestRefused, match="unknown report 'nope'"):
        cc.run_report(cc.CorrectReportRequest(project=str(path), kind="nope"))
    assert _main("correct", "report", path, "gamma", "-o", tmp_path / "r.txt") == 2
    assert "a report is a .json file" in capsys.readouterr().err
    assert not (tmp_path / "r.txt").exists()


def test_a_report_that_cannot_be_written_fails(tmp_path, capsys, monkeypatch) -> None:
    path = _gamma_review(tmp_path)
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF) == 0
    capsys.readouterr()

    def no_space(*_args, **_kwargs):
        raise OSError("no space left on device")

    monkeypatch.setattr("tether.services.correction_evidence.write_report", no_space)
    assert _main("correct", "report", path, "gamma") == 1
    assert "the gamma report could not be written: no space left" in capsys.readouterr().err
    assert _main("correct", "approve", path) == 1
    assert "the gamma report could not be written" in capsys.readouterr().err
    assert correction_state_name(path) == "GAMMA_REVIEW"


def test_a_failed_approval_removes_only_the_report_it_wrote(tmp_path, capsys, monkeypatch) -> None:
    path = _gamma_review(tmp_path)
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF) == 0
    given = tmp_path / "gamma.json"
    assert _main("correct", "report", path, "gamma", "-o", given) == 0
    kept = sorted((tmp_path / "p-reports").iterdir())
    monkeypatch.setattr("tether.services.correction_versions.approve_corrections", _fail)
    capsys.readouterr()

    assert _main("correct", "approve", path) == 1
    assert "tether correct approve: the store refused the write" in capsys.readouterr().err
    assert sorted((tmp_path / "p-reports").iterdir()) == kept
    assert _main("correct", "approve", path, "--report", given) == 1
    assert given.exists() and given.with_suffix(".png").exists()


def _then_fail(original):
    """Return ``original`` made to raise after its write, as a read after the write may."""

    def call(*args, **kwargs):
        original(*args, **kwargs)
        raise OSError("the read after the write failed")

    return call


def test_a_failure_after_the_store_recorded_the_decision_keeps_its_report(
    tmp_path, capsys, monkeypatch
) -> None:
    from tether.project import correction_versions, leakage_factors  # noqa: PLC0415

    path = _gamma_review(tmp_path)
    store = leakage_factors.set_leakage_factor
    monkeypatch.setattr(leakage_factors, "set_leakage_factor", _then_fail(store))
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF) == 1
    assert "the read after the write failed" in capsys.readouterr().err
    confirm = find_approval(path, "alpha.confirm", A)
    assert confirm is not None
    assert all((tmp_path / "p-reports" / name).exists() for name in confirm.report)

    approve = correction_versions.approve_correction_version
    monkeypatch.setattr(correction_versions, "approve_correction_version", _then_fail(approve))
    assert _main("correct", "approve", path) == 1
    approved = find_approval(path, "gamma.approve", A)
    assert approved is not None
    assert all((tmp_path / "p-reports" / name).exists() for name in approved.report)


def test_a_failed_write_keeps_its_report_when_the_approvals_cannot_be_read(
    tmp_path, capsys, monkeypatch
) -> None:
    path = _gamma_review(tmp_path)
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF) == 0
    kept = sorted((tmp_path / "p-reports").iterdir())

    def unreadable(*_args, **_kwargs):
        raise OSError("the approvals cannot be read")

    monkeypatch.setattr("tether.services.correction_versions.approve_corrections", _fail)
    monkeypatch.setattr("tether.project.approvals.read_approvals", unreadable)
    capsys.readouterr()
    assert _main("correct", "approve", path) == 1  # the write may have been recorded
    added = sorted(set((tmp_path / "p-reports").iterdir()) - set(kept))
    assert [p.name.startswith("gamma-") for p in added] == [True, True]


def test_a_report_may_not_write_over_the_project(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    before = _digest(path)
    alias = tmp_path / "alias.json"
    os.link(path, alias)  # one file with two names
    assert _main("correct", "report", path, "gamma", "-o", alias) == 2
    assert "a report may not write over the project" in capsys.readouterr().err
    os.link(path, tmp_path / "other.png")  # the PNG of other.json would be the project
    assert _main("correct", "report", path, "gamma", "-o", tmp_path / "other.json") == 2
    assert not (tmp_path / "other.json").exists()
    assert _digest(path) == before
    (tmp_path / "sub").mkdir()
    assert cc._is_project(tmp_path / "sub" / ".." / "p.tether", path)  # noqa: SLF001
    (tmp_path / "taken.json").write_text("{}", encoding="utf-8")
    assert not cc._is_project(tmp_path / "taken.json", path)  # noqa: SLF001


def test_the_pass_prints_an_alpha_that_a_confirmation_takes_as_printed(tmp_path, capsys) -> None:
    path = tmp_path / "p.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.123456789)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    assert _main("correct", "run", path) == 0
    printed = capsys.readouterr().out.split("  cond-a: α ")[1].split(",")[0]
    assert printed == "0.123456789"  # every digit, not 0.1235
    bt = ("correct", "bleedthrough", path, A, "--source", "donor-only-sample", "--reference", REF)
    assert _main(*bt, "--alpha", printed) == 0
    assert _main("correct", "approve", path) == 0


def test_a_factor_stored_with_no_confirmation_writes_no_report(tmp_path, capsys) -> None:
    path = tmp_path / "p.tether"
    _store(path, [A, B])  # APPARENT_REVIEW: a factor may wait there unconfirmed
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.11", "--source", "literature")
    assert _main(*bt, "--no-confirm") == 0
    out = capsys.readouterr().out
    assert "α 0.11, literature, not confirmed" in out
    assert "evidence:" not in out
    assert "still missing: cond-a, cond-b" in out
    assert not (tmp_path / "p-reports").exists()


def test_a_confirmation_records_the_report_it_is_given(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    given = tmp_path / "bt.json"
    factor = ("--alpha", "0.1", "--source", "donor-only-sample", "--reference", REF)
    report = ("correct", "report", path, "bleedthrough", "-o", given)
    assert _main(*report, "--condition", A, *factor) == 0
    bt = ("correct", "bleedthrough", path, A, *factor)
    capsys.readouterr()
    assert _main(*bt, "--report", given, "--by", "tester") == 0
    assert f"evidence: {given}" in capsys.readouterr().out
    assert not (tmp_path / "p-reports").exists()


def test_a_contributor_already_included_or_excluded_by_the_gate_is_refused(
    tmp_path, capsys, monkeypatch
) -> None:
    path = _gamma_review(tmp_path)
    key = gamma_evidence(path).contributors[0].molecule_key
    assert _main("correct", "contributor", path, key, "--include") == 2
    assert "the contributor cannot be included: the contributor is included" in (
        capsys.readouterr().err
    )
    assert _main("correct", "contributor", path, "no-such-key", "--include") == 2
    assert "'no-such-key' is not a row of the γ evidence table" in capsys.readouterr().err

    from types import SimpleNamespace  # noqa: PLC0415

    gated = SimpleNamespace(
        molecule_key="k", included=False, decided_by="estimator", reason="ratio out of range"
    )
    monkeypatch.setattr(
        "tether.services.correction_evidence.gamma_evidence",
        lambda _path: SimpleNamespace(contributors=[gated]),
    )
    assert cc.contributor_refusal(path, "k", include=True) == (
        "the estimator's gate excludes it (ratio out of range)"
    )


# --- the writer lock, the evidence and the recipe (review of #1864) ---------------------------


def test_a_lock_that_another_handle_of_this_process_holds_is_refused(tmp_path) -> None:
    """Taking it again would replace that handle's nonce, and the release would remove it."""
    from tether.project.core import Project  # noqa: PLC0415

    path = _gamma_review(tmp_path)
    other = Project.open(path)
    other.acquire_lock()
    try:
        before = _digest(path)
        key = gamma_evidence(path).contributors[0].molecule_key
        with pytest.raises(cc.CommandFailed, match="carries this process's identity"):
            cc.run_correct(cc.CorrectRunRequest(project=str(path)))
        with pytest.raises(cc.CommandFailed, match="carries this process's identity"):
            cc.run_contributor(
                cc.CorrectContributorRequest(project=str(path), molecule=key, reason="drift")
            )
        other._assert_held_lock()  # the other handle still holds its own lock
        assert _digest(path) == before
    finally:
        other.release_lock()


def test_the_evidence_is_written_under_the_lock_that_records_it(tmp_path, monkeypatch) -> None:
    """No other writer can change the factors between the report and the write (#1864)."""
    import tether.services.correction_evidence as ce  # noqa: PLC0415

    path = _gamma_review(tmp_path)
    real, held_while_writing = ce.write_report, []

    def watched(project, kind, target, **more):  # noqa: ANN001, ANN003, ANN202
        held_while_writing.append((kind, lock.read_lock(project) is not None))
        return real(project, kind, target, **more)

    monkeypatch.setattr(ce, "write_report", watched)
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF) == 0
    assert _main("correct", "approve", path, "--by", "tester") == 0
    assert held_while_writing == [("bleedthrough", True), ("gamma", True)]
    assert lock.read_lock(path) is None


def _recipe_of(folder: Path, **fields: object) -> Path:
    recipe = folder / "recipe.json"
    step = {"command": "correct run", "version": 1, "fields": fields}
    recipe.write_text(
        json.dumps({"format": "tether-recipe", "version": 1, "steps": [step]}), encoding="utf-8"
    )
    return recipe


def test_a_recipe_step_whose_pass_corrects_nothing_fails(tmp_path, capsys) -> None:
    """The total correction failure fails the step, so the recipe does not go on (#1864)."""
    path = _factors(tmp_path, alpha=[NAN] * 4, gamma=[NAN] * 4)
    assert _main("run", _recipe_of(tmp_path, project=path.name)) == 1
    captured = capsys.readouterr()
    assert "no molecule carries a correction" in captured.out + captured.err

    # Apparent E by choice is no failure.
    assert _main("run", _recipe_of(tmp_path, project=path.name, apparent_e_only=True)) == 0


# --- the edge cases of the review of #1864 (#1878) --------------------------------------------


def _set_method(path: Path, condition: str, method: str) -> None:
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["correction_method"][table["condition_id"] == condition.encode()] = method
        f["molecules"]["table"][:] = table


def _override(path: Path, condition: str) -> tuple[object, ...]:
    values = ("--gamma", "1.2", "--alpha", "0.1", "--source", "a calibration")
    return ("correct", "override", path, condition, *values)


def test_an_override_names_a_withheld_factor_only_while_a_condition_has_failed(
    tmp_path, capsys
) -> None:
    from tether.project.correct import METHOD_APPARENT_TOGGLE  # noqa: PLC0415

    path = _factors(tmp_path, alpha=[NAN] * 6, gamma=[NAN] * 6, conditions=[A, A, B, B, "c", "c"])
    run_correction_pass(path)
    _set_method(path, "c", METHOD_APPARENT_TOGGLE)  # kept at apparent E by choice

    assert _main(*_override(path, A)) == 0
    err = capsys.readouterr().err
    assert "corrections unavailable for cond-b: a factor was withheld" in err

    assert _main(*_override(path, B)) == 0
    captured = capsys.readouterr()
    assert "4 manual, 2 at apparent E" in captured.out
    assert captured.err == ""  # no condition has failed, so no factor was withheld


def test_show_refuses_a_project_of_a_newer_schema_version(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    with h5py.File(path, "r+") as f:
        f.attrs["schema_version"] = int(f.attrs["schema_version"]) + 1
    assert _main("correct", "report", path, "gamma") == 2  # as the other forms refuse it
    capsys.readouterr()
    for more in ((), ("--json",)):
        assert _main("correct", "show", path, *more) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "tether correct show: cannot read" in captured.err and "schema" in captured.err


def _send(path: Path, event: str) -> None:
    from tether.project import correction_states as cs  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415

    project = Project.open(path)
    project.acquire_lock()
    try:
        cs.send_event(project, cs.CorrectionEvent(event), cs.Actor.person("Ana"))
    finally:
        project.release_lock()


def _blocked_by_exclusions(path: Path) -> list[str]:
    """Exclude contributors until γ is withheld; return the keys, the excluded ones first."""
    keys = [c.molecule_key for c in gamma_evidence(path).contributors]
    for i, key in enumerate(keys):
        assert _main("correct", "contributor", path, key, "--exclude", "drift") == 0
        if correction_state_name(path) == "CALIBRATION_BLOCKED":
            return keys[i:] + keys[:i]
    raise AssertionError("no exclusion blocked the project")


def test_a_repeated_inclusion_sends_the_event_that_failed(tmp_path, capsys, monkeypatch) -> None:
    from tether.project import correction_states as cs  # noqa: PLC0415

    path = _gamma_review(tmp_path)
    key, never_excluded, *_ = _blocked_by_exclusions(path)
    send = cs.send_event

    def no_space(project, event, *args, **kwargs):  # noqa: ANN001, ANN202
        if event is cs.CorrectionEvent.NEW_EVIDENCE:
            raise OSError("no space left on device")
        return send(project, event, *args, **kwargs)

    include = ("correct", "contributor", path, key, "--include")
    with monkeypatch.context() as failing:
        failing.setattr(cs, "send_event", no_space)
        assert _main(*include) == 1
    assert correction_state_name(path) == "CALIBRATION_BLOCKED"
    assert gamma_evidence(path).contributors  # the inclusion and its γ pass are stored
    capsys.readouterr()

    # Another included contributor has no stored inclusion that waits: refused as before.
    before = _digest(path)
    assert _main("correct", "contributor", path, never_excluded, "--include") == 2
    assert "the contributor is included" in capsys.readouterr().err
    assert _digest(path) == before

    assert _main(*include) == 0
    out = capsys.readouterr().out
    assert "its pending event is sent now; the correction state is GAMMA_REVIEW" in out
    assert correction_state_name(path) == "GAMMA_REVIEW"
    assert _main(*include) == 2  # nothing waits any more
    assert "the contributor is included" in capsys.readouterr().err


def test_a_repeated_inclusion_is_refused_when_a_later_event_blocked_the_project(
    tmp_path, capsys
) -> None:
    path = _gamma_review(tmp_path)
    key, *_ = _blocked_by_exclusions(path)
    include = ("correct", "contributor", path, key, "--include")
    assert _main(*include) == 0
    assert correction_state_name(path) == "GAMMA_REVIEW"
    _send(path, "insufficient evidence")
    capsys.readouterr()
    assert _main(*include) == 2  # the stored inclusion sent its event before
    assert "the contributor is included" in capsys.readouterr().err
    assert correction_state_name(path) == "CALIBRATION_BLOCKED"


@pytest.fixture
def after_release(monkeypatch):
    """Return a function that makes another writer act as soon as a form releases the lock."""
    from tether.project.core import Project  # noqa: PLC0415

    release = Project.release_lock

    def arrange(act) -> None:  # noqa: ANN001
        def released(self) -> None:  # noqa: ANN001
            release(self)
            monkeypatch.setattr(Project, "release_lock", release)
            act()

        monkeypatch.setattr(Project, "release_lock", released)

    return arrange


def test_a_result_holds_the_state_its_own_write_left(tmp_path, after_release) -> None:
    """A writer that takes the lock next does not change the result of the form before it."""
    path = _factors(tmp_path, alpha=[NAN] * 2, gamma=[NAN] * 2)
    (condition,) = correction_conditions(path)
    after_release(lambda: _main(*_override(path, condition)))
    result = cc.run_correct(cc.CorrectRunRequest(project=str(path)))
    assert result.failure is not None and result.failure.conditions == (condition,)
    assert correction_state_name(path) == "GAMMA_REVIEW"

    other = tmp_path / "other"
    other.mkdir()
    path = _factors(other, alpha=[NAN] * 2, gamma=[NAN] * 2)
    run_correction_pass(path)
    after_release(lambda: _send(path, "insufficient evidence"))
    result = cc.run_override(
        cc.CorrectOverrideRequest(
            project=str(path), condition=condition, gamma=1.2, alpha=0.1, source="a calibration"
        )
    )
    assert (result.failure, result.state) == (None, "GAMMA_REVIEW")
    assert correction_state_name(path) == "CALIBRATION_BLOCKED"


def test_a_decision_and_an_apply_hold_the_state_their_own_write_left(
    tmp_path, after_release
) -> None:
    path = _gamma_review(tmp_path)
    key = gamma_evidence(path).contributors[0].molecule_key
    after_release(lambda: _send(path, "insufficient evidence"))
    decided = cc.run_contributor(
        cc.CorrectContributorRequest(project=str(path), molecule=key, reason="drift")
    )
    assert (decided.changed, decided.state) == (True, "GAMMA_REVIEW")
    assert correction_state_name(path) == "CALIBRATION_BLOCKED"
    _send(path, "new evidence")

    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    assert _main(*bt, "--reference", REF) == 0
    assert _main("correct", "approve", path) == 0
    after_release(lambda: _send(path, "calibration evidence changes"))
    applied = cc.run_apply(cc.CorrectApplyRequest(project=str(path)))
    assert applied.state == "CORRECTED_REVIEW"
    assert correction_state_name(path) == "CALIBRATION_STALE"


def test_a_confirmation_that_stores_nothing_writes_no_report_and_names_the_stored_one(
    tmp_path, capsys
) -> None:
    path = _gamma_review(tmp_path)
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "donor-only-sample")
    bt = (*bt, "--reference", REF)
    assert _main(*bt, "--by", "tester") == 0
    (stored,) = (tmp_path / "p-reports").glob("*.json")
    assert f"  evidence: {stored}" in capsys.readouterr().out
    before, kept = _digest(path), sorted((tmp_path / "p-reports").iterdir())
    given = tmp_path / "given.json"
    assert _main("correct", "report", path, "bleedthrough", "-o", given) == 0
    capsys.readouterr()

    for more in ((), ("--report", given), ("--no-confirm",)):
        assert _main(*bt, "--by", "someone else", *more) == 0
        out = capsys.readouterr().out
        assert "version 1: α 0.1, donor-only-sample, confirmed by tester" in out
        assert "  nothing stored: this version has these values already" in out
        names = f"{stored.name}, {stored.with_suffix('.png').name}"
        assert f"  evidence of its confirmation: {names}" in out
        assert "given.json" not in out
    assert _digest(path) == before
    assert sorted((tmp_path / "p-reports").iterdir()) == kept


def test_a_repeated_confirmation_sends_the_event_that_failed(tmp_path, monkeypatch) -> None:
    from tether.project import correction_states as cs  # noqa: PLC0415

    path = tmp_path / "p.tether"
    _store(path, [A, A])
    _send(path, "finish initial curation")
    bt = ("correct", "bleedthrough", path, A, "--alpha", "0.1", "--source", "literature")

    def no_space(*_args, **_kwargs):
        raise OSError("no space left on device")

    with monkeypatch.context() as failing:
        failing.setattr(cs, "send_event", no_space)
        assert _main(*bt, "--reference", REF) == 1
    assert correction_state_name(path) == "BLEEDTHROUGH_REQUIRED"
    kept = sorted((tmp_path / "p-reports").iterdir())
    assert _main(*bt, "--reference", REF) == 0
    assert correction_state_name(path) == "GAMMA_REVIEW"
    assert sorted((tmp_path / "p-reports").iterdir()) == kept


# --- the evidence of a decision stays, and names its decision (#1879, ADR-0179) ---------------

BT = ("--alpha", "0.1", "--source", "donor-only-sample", "--reference", REF)


def _files(folder: Path) -> dict[str, str]:
    return {p.name: _digest(p) for p in sorted(folder.iterdir())}


def _confirmed(tmp_path: Path) -> tuple[Path, Path]:
    """Return a project whose factor is confirmed, and the JSON of the stored evidence."""
    path = _gamma_review(tmp_path)
    assert _main("correct", "bleedthrough", path, A, *BT) == 0
    (evidence,) = (tmp_path / "p-reports").glob("bleedthrough-*.json")
    return path, evidence


def test_a_report_never_replaces_the_evidence_of_an_approval(tmp_path, capsys) -> None:
    path, evidence = _confirmed(tmp_path)
    folder = evidence.parent
    kept = _files(folder)
    (folder / "sub").mkdir()
    os.link(evidence, tmp_path / "hard.json")
    # Only the PNG beside this name is the evidence, by a link.
    os.link(evidence.with_suffix(".png"), tmp_path / "image.png")
    targets = [
        evidence,
        folder / "sub" / ".." / evidence.name,
        tmp_path / "hard.json",
        tmp_path / "image.json",
    ]
    for target in targets:
        assert _main("correct", "report", path, "gamma", "-o", target) == 2
        assert "a report may not replace the evidence of an approval" in capsys.readouterr().err
    (folder / "sub").rmdir()
    assert _files(folder) == kept
    assert not (tmp_path / "image.json").exists()


def test_a_link_to_evidence_in_another_folder_is_refused(tmp_path, capsys) -> None:
    """The approval names no folder, so evidence given with --report can be anywhere."""
    path = _gamma_review(tmp_path)
    given = tmp_path / "external" / "approved.json"
    report = ("correct", "report", path, "bleedthrough", "-o")
    assert _main(*report, given, "--condition", A, *BT) == 0
    assert _main("correct", "bleedthrough", path, A, *BT, "--report", given) == 0
    kept = _files(given.parent)
    aliases = tmp_path / "aliases"
    aliases.mkdir()
    targets = [aliases / "hard.json"]
    os.link(given, targets[0])
    try:
        (aliases / "soft.json").symlink_to(given)
        targets.append(aliases / "soft.json")
    except OSError:  # Windows needs a privilege for a symbolic link
        pass
    for target in targets:
        capsys.readouterr()
        assert _main(*report, target) == 2
        assert "a report may not replace the evidence of an approval" in capsys.readouterr().err
    assert _files(given.parent) == kept


def test_evidence_given_through_a_symbolic_link_is_the_file_it_leads_to(tmp_path, capsys) -> None:
    """The approval names the real file, so no write to that file or to the link changes it."""
    path = _gamma_review(tmp_path)
    actual = tmp_path / "actual" / "original.json"
    report = ("correct", "report", path, "bleedthrough", "-o")
    assert _main(*report, actual, "--condition", A, *BT) == 0
    alias = tmp_path / "external" / "approved.json"
    alias.parent.mkdir()
    try:
        alias.symlink_to(actual)
    except OSError:
        pytest.skip("this account may not make a symbolic link")
    kept = _files(actual.parent)
    assert _main("correct", "bleedthrough", path, A, *BT, "--report", alias) == 0
    (approval,) = read_approvals(path)
    assert dict(approval.report) == kept
    for target in (actual, alias):
        capsys.readouterr()
        assert _main(*report, target) == 2
        assert "a report may not replace the evidence of an approval" in capsys.readouterr().err
    assert _files(actual.parent) == kept


def test_a_given_report_with_a_linked_image_is_refused(tmp_path, capsys) -> None:
    """The approval would name the link, and a write to the real image would change it."""
    path = _gamma_review(tmp_path)
    actual = tmp_path / "actual" / "original.json"
    report = ("correct", "report", path, "bleedthrough", "-o")
    assert _main(*report, actual, "--condition", A, *BT) == 0
    given = tmp_path / "external" / "approved.json"
    given.parent.mkdir()
    shutil.copyfile(actual, given)
    try:
        given.with_suffix(".png").symlink_to(actual.with_suffix(".png"))
    except OSError:
        pytest.skip("this account may not make a symbolic link")
    capsys.readouterr()
    assert _main("correct", "bleedthrough", path, A, *BT, "--report", given) == 2
    assert "its image approved.png is a symbolic link" in capsys.readouterr().err
    actual.with_suffix(".png").unlink()  # the link now leads to no file
    assert _main("correct", "bleedthrough", path, A, *BT, "--report", given) == 2
    assert "cannot read approval evidence" in capsys.readouterr().err
    assert not read_approvals(path)


def test_a_report_refuses_evidence_whose_json_is_gone_but_whose_image_is_there(
    tmp_path, capsys
) -> None:
    path, evidence = _confirmed(tmp_path)
    evidence.unlink()
    assert _main("correct", "report", path, "gamma", "-o", evidence) == 2
    assert f"{evidence.with_suffix('.png')}" in capsys.readouterr().err
    assert not evidence.exists()


def test_a_report_replaces_each_other_file_as_before(tmp_path) -> None:
    path, evidence = _confirmed(tmp_path)
    other = tmp_path / "mine.json"
    for kind in ("bleedthrough", "gamma"):
        assert _main("correct", "report", path, kind, "-o", other) == 0
        assert json.loads(other.read_text(encoding="utf-8"))["report"] == kind
    # A file with the name of the evidence and other content is not the evidence.
    namesake = tmp_path / evidence.name
    namesake.write_text("{}", encoding="utf-8")
    assert _main("correct", "report", path, "gamma", "-o", namesake) == 0


def test_a_report_is_refused_when_the_approvals_cannot_be_read(
    tmp_path, capsys, monkeypatch
) -> None:
    path, evidence = _confirmed(tmp_path)
    kept = _files(evidence.parent)
    monkeypatch.setattr("tether.project.approvals.read_approvals", _fail)
    assert _main("correct", "report", path, "gamma", "-o", evidence) == 2
    assert "against the approvals: the store refused" in capsys.readouterr().err
    assert _files(evidence.parent) == kept


# --- a report beside a confirmation or an approval (#2220) ------------------------------------


@pytest.fixture
def short_wait(monkeypatch) -> None:
    """Give up on a guard that is held after 0.2 s, since its holder here waits for the caller."""
    monkeypatch.setattr(lock, "_GUARD_ACQUIRE_TIMEOUT_S", 0.2)


def _with_report(tmp_path: Path) -> tuple[Path, Path, tuple[object, ...]]:
    """Return a project, a report of its factor, and the command that confirms with it."""
    path = _gamma_review(tmp_path)
    given = tmp_path / "given" / "a.json"
    assert _main("correct", "report", path, "bleedthrough", "-o", given, "--condition", A, *BT) == 0
    return path, given, ("correct", "bleedthrough", path, A, *BT, "--report", given)


def test_a_confirmation_between_the_check_and_the_write_keeps_its_evidence(
    tmp_path, capsys, monkeypatch
) -> None:
    import tether.services.correction_evidence as ce  # noqa: PLC0415

    path, given, confirm = _with_report(tmp_path)
    kept, real = _files(given.parent), ce.write_report

    def confirm_first(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        assert _main(*confirm) == 0
        return real(*args, **kwargs)

    monkeypatch.setattr(ce, "write_report", confirm_first)
    assert _main("correct", "report", path, "gamma", "-o", given) == 2
    assert "a report may not replace the evidence of an approval" in capsys.readouterr().err
    (approval,) = read_approvals(path)
    assert dict(approval.report) == kept == _files(given.parent)


def test_a_confirmation_waits_while_a_report_is_placed(
    tmp_path, capsys, monkeypatch, short_wait
) -> None:
    path, given, confirm = _with_report(tmp_path)
    image, seen, results = given.with_suffix(".png"), [], []
    real = cc.is_recorded_evidence

    def then_confirm(file, project):  # noqa: ANN001, ANN202
        recorded = real(file, project)
        seen.append(file)
        if seen.count(image) == 2:  # the last check before the files are written
            results.append(_main(*confirm))
        return recorded

    monkeypatch.setattr(cc, "is_recorded_evidence", then_confirm)
    assert _main("correct", "report", path, "gamma", "-o", given) == 0
    assert results == [1]
    assert not read_approvals(path)
    assert _main(*confirm) == 2  # the file is now the report of another page
    assert "cannot be the evidence" in capsys.readouterr().err


def test_tether_approve_waits_while_a_report_is_placed(
    tmp_path, capsys, monkeypatch, short_wait
) -> None:
    """#2734: the approval reads the files after the report wrote both, and never one of each."""
    path, given, _confirm = _with_report(tmp_path)
    approve = ("approve", path, "alpha.confirm", "--subject", A, "--report", given)
    real, results = cc._refuse_report_files, []

    def then_approve(files, project):  # noqa: ANN001, ANN202
        real(files, project)
        results.append(_main(*approve))

    def check_first(files, project):  # noqa: ANN001, ANN202
        real(files, project)
        monkeypatch.setattr(cc, "_refuse_report_files", then_approve)

    monkeypatch.setattr(cc, "_refuse_report_files", check_first)
    assert _main("correct", "report", path, "gamma", "-o", given) == 0
    assert results == [1]
    assert "timed out" in capsys.readouterr().err
    assert not read_approvals(path)
    assert _main(*approve) == 0
    (approval,) = read_approvals(path)
    assert dict(approval.report) == _files(given.parent)


@pytest.mark.parametrize("step", ["alpha.confirm", "gamma.approve", "tether approve"])
def test_a_report_replaces_no_file_while_a_decision_records_it(
    tmp_path, capsys, monkeypatch, short_wait, step
) -> None:
    """The decision has read the checksums of its evidence and not stored them yet."""
    from tether.project import approvals  # noqa: PLC0415

    path, given, decide = _with_report(tmp_path)
    if step == "gamma.approve":
        assert _main(*decide) == 0
        given = tmp_path / "gamma" / "g.json"
        assert _main("correct", "report", path, "gamma", "-o", given) == 0
        decide = ("correct", "approve", path, "--report", given)
    elif step == "tether approve":  # #2734
        step = "alpha.confirm"
        decide = ("approve", path, step, "--subject", A, "--report", given)
    kept, real, results = _files(given.parent), approvals._new_approval, []

    def then_report(**kwargs):  # noqa: ANN003, ANN202
        approval = real(**kwargs)
        for target in (given, tmp_path / "new.json"):
            results.append(_main("correct", "report", path, "blocked", "-o", target))
        return approval

    monkeypatch.setattr(approvals, "_new_approval", then_report)
    assert _main(*decide) == 0
    assert results == [1, 0]  # a new file is no evidence, so it waits for nobody
    assert f"{given} was not replaced" in capsys.readouterr().err
    assert json.loads((tmp_path / "new.json").read_text(encoding="utf-8"))["report"] == "blocked"
    approval = read_approvals(path)[-1]
    assert approval.step == step
    assert dict(approval.report) == kept == _files(given.parent)


def test_a_report_needs_neither_the_writer_lock_nor_the_folder_of_the_project(
    tmp_path, capsys, monkeypatch
) -> None:
    from tether.project.core import Project  # noqa: PLC0415

    path, given, _confirm = _with_report(tmp_path)
    window = Project.open(path)
    window.acquire_lock()
    try:
        assert _main("correct", "report", path, "gamma", "-o", given) == 0
    finally:
        window.release_lock()
    assert json.loads(given.read_text(encoding="utf-8"))["report"] == "gamma"

    def no_access(_path):  # noqa: ANN001, ANN202
        raise PermissionError("the folder is read-only")

    monkeypatch.setattr(cc, "evidence_guard", no_access)
    assert _main("correct", "report", path, "gamma", "-o", given.with_name("b.json")) == 0
    assert _main("correct", "report", path, "blocked", "-o", given) == 1
    assert "the folder is read-only; try again, or give another" in capsys.readouterr().err
    assert json.loads(given.read_text(encoding="utf-8"))["report"] == "gamma"


def test_an_approval_takes_only_the_gamma_report_of_this_project_and_these_factors(
    tmp_path, capsys
) -> None:
    path, _evidence = _confirmed(tmp_path)
    (tmp_path / "q").mkdir()
    other, _evidence = _confirmed(tmp_path / "q")
    with h5py.File(other, "r+") as f:  # the same factors, of another project
        table = f["molecules"]["table"][:]
        table["molecule_id"] = [f"q-{i}".encode() for i in range(len(table))]
        f["molecules"]["table"][:] = table
        if f["movies"]["table"].shape[0]:
            movies = f["movies"]["table"][:]
            movies["sha256"] = b"0" * 64
            f["movies"]["table"][:] = movies
    given = {name: tmp_path / f"{name}.json" for name in ("own", "other", "page", "old", "text")}
    assert _main("correct", "report", path, "gamma", "-o", given["own"]) == 0
    assert _main("correct", "report", other, "gamma", "-o", given["other"]) == 0
    assert _main("correct", "report", path, "bleedthrough", "-o", given["page"]) == 0
    old = json.loads(given["own"].read_text(encoding="utf-8"))
    del old["project_identity"], old["decision"]
    given["old"].write_text(json.dumps(old | {"report_version": 1}), encoding="utf-8")
    given["text"].write_text("[1]", encoding="utf-8")
    before = _digest(path)
    refusals = {
        "other": "it is of another project ('p.tether')",
        "page": "it is the report of the page 'bleedthrough', not 'gamma'",
        "old": "it has report version 1, and a decision needs version 2",
        "text": "it is not a report of a correction page",
    }
    for name, refusal in refusals.items():
        capsys.readouterr()
        assert _main("correct", "approve", path, "--report", given[name]) == 2
        assert refusal in capsys.readouterr().err
    assert _main("correct", "approve", path, "--report", tmp_path / "missing.json") == 2
    assert "it cannot be read as JSON" in capsys.readouterr().err

    # The factors change after the report: another γ of one molecule, then of its condition.
    copy = tmp_path / "copy.tether"
    shutil.copyfile(path, copy)
    with h5py.File(copy, "r+") as f:
        table = f["molecules"]["table"][:]
        table["gamma"][0] *= 1.5
        f["molecules"]["table"][:] = table
    assert _main("correct", "approve", copy, "--report", given["own"]) == 2
    assert "a molecule has another factor or method now" in capsys.readouterr().err
    key = max(gamma_evidence(path).contributors, key=lambda c: c.gamma or 0.0).molecule_key
    shutil.copyfile(path, copy)
    assert _main("correct", "contributor", copy, key, "--exclude", "drift") == 0
    assert _main("correct", "approve", copy, "--report", given["own"]) == 2
    err = capsys.readouterr().err
    assert "its factors are not those of the decision: the report has {" in err
    assert _digest(path) == before

    assert _main("correct", "approve", path, "--report", given["own"]) == 0
    approved = find_approval(path, "gamma.approve", A)
    assert approved is not None and approved.report["own.json"] == _digest(given["own"])


def test_a_confirmation_takes_only_a_report_that_names_its_factor(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path, [A] * 12 + [B] * 12)
    given = tmp_path / "bt.json"
    report = ("correct", "report", path, "bleedthrough", "-o", given)
    confirm = ("correct", "bleedthrough", path, A, *BT, "--report", given)
    before = _digest(path)
    assert _main(*report) == 0  # the page alone, with no factor
    assert _main(*confirm) == 2
    assert "it names no factors of a decision" in capsys.readouterr().err
    for changed in (
        ("--condition", B, *BT),
        ("--condition", A, *BT, "--alpha", "0.11"),
        ("--condition", A, *BT, "--source", "literature"),
        ("--condition", A, *BT, "--reference", "another sample"),
    ):
        assert _main(*report, *changed) == 0
        capsys.readouterr()
        assert _main(*confirm) == 2
        assert "its factors are not those of the decision: the report has {" in (
            capsys.readouterr().err
        )
    assert _digest(path) == before
    assert not (tmp_path / "p-reports").exists()
    assert _main(*report, "--condition", A, *BT) == 0
    assert _main(*confirm) == 0


def test_the_factor_of_a_report_is_whole_valid_and_of_the_bleedthrough_page(
    tmp_path, capsys
) -> None:
    path = _gamma_review(tmp_path)
    given = tmp_path / "r.json"
    refusals = {
        ("gamma", "--condition", A, *BT): "only a bleedthrough report names a factor",
        ("bleedthrough", *BT): "a factor needs its condition, α, source and reference together",
        ("bleedthrough", "--condition", A): "a factor needs its condition, α, source",
        ("bleedthrough", "--condition", A, "--alpha", "0.1"): "it has no source",
        ("bleedthrough", "--condition", A, *BT, "--alpha", "0.9"): "outside the valid range",
        ("bleedthrough", "--condition", "x", *BT): "no molecule of the project has the condition",
    }
    for (kind, *factor), refusal in refusals.items():
        assert _main("correct", "report", path, kind, "-o", given, *factor) == 2
        assert refusal in capsys.readouterr().err
    assert not given.exists()


def test_the_evidence_a_form_writes_names_the_decision_it_records(tmp_path) -> None:
    from tether.project.correction_versions import read_correction_version  # noqa: PLC0415

    path, evidence = _confirmed(tmp_path)
    named = json.loads(evidence.read_text(encoding="utf-8"))["decision"]
    factor = {"condition_id": A, "alpha": 0.1, "source": "donor-only-sample", "reference": REF}
    assert named == {"step": "alpha.confirm", "factors": [factor]}
    assert _main("correct", "approve", path) == 0
    (evidence,) = (tmp_path / "p-reports").glob("gamma-*.json")
    named = json.loads(evidence.read_text(encoding="utf-8"))["decision"]
    assert named["factors_sha256"] == read_correction_version(path, 1).factors_sha256


def test_a_stored_approval_with_a_report_of_version_1_stays_valid(tmp_path) -> None:
    from tether.services.correction_factors import set_bleedthrough_factor  # noqa: PLC0415

    path = _gamma_review(tmp_path)
    old = tmp_path / "old.json"
    old.write_text('{"report": "bleedthrough", "report_version": 1}\n', encoding="utf-8")
    set_bleedthrough_factor(
        path, A, alpha=0.1, source="donor-only-sample", reference=REF, report=old, by="tester"
    )
    stored = find_approval(path, "alpha.confirm", A)
    assert stored is not None and stored.report == {"old.json": _digest(old)}
    assert _main("correct", "report", path, "gamma", "-o", old) == 2  # it is evidence still
    assert _main("correct", "approve", path) == 0
    assert find_approval(path, "alpha.confirm", A) == stored
