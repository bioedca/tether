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
from test_project_gamma import _gamma_store  # noqa: E402
from tether import cli  # noqa: E402
from tether.cli_correct import EXIT_TOTAL_FAILURE, EXIT_WITHHELD  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.approvals import find_approval  # noqa: E402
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


def test_a_factor_the_state_refuses_removes_the_report_it_wrote(tmp_path, capsys) -> None:
    path = _gamma_review(tmp_path)
    bt = ("correct", "bleedthrough", path, A, "--source", "donor-only-sample", "--reference", REF)
    assert _main(*bt, "--alpha", "0.1") == 0
    assert _main("correct", "approve", path) == 0
    kept = sorted((tmp_path / "p-reports").iterdir())
    capsys.readouterr()

    assert _main(*bt, "--alpha", "0.12") == 1  # frozen in CALIBRATION_APPROVED
    assert "the bleedthrough factors are frozen in CALIBRATION_APPROVED" in capsys.readouterr().err
    assert sorted((tmp_path / "p-reports").iterdir()) == kept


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
