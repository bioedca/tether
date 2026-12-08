# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The bleedthrough factor of each condition as a record with a source and a version (#926).

Locks the acceptance criteria of #926:

* the record has the value, the source, a reference text, the condition, a version, and who
  confirmed it and when, stored as additive data under ``/settings`` (no schema change);
* a factor with no source, or outside ``[0, LEAKAGE_CEILING]``, cannot be confirmed;
* a change of a confirmed factor makes a new version, and the old version stays readable;
* through the correction states (#925), a missing factor holds BLEEDTHROUGH_REQUIRED and leads
  CALIBRATION_STALE back to it; a factor confirmed in a project that starts in GAMMA_REVIEW
  leaves it there;
* the symbol is α and no formula changes: the record leaves the stored factors as they were.

Headless; runs in the base CI matrix. No frozen oracle or tolerance is touched.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from test_project_gamma import _build_store  # noqa: E402, PLC2701
from tether.fret.leakage import LEAKAGE_CEILING  # noqa: E402
from tether.io.filename import parse_filename  # noqa: E402
from tether.io.schema import SCHEMA_VERSION, TABLE  # noqa: E402
from tether.project import approvals  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import leakage_factors as lf  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.lock import LockedError, LockIdentity  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "tether" / "project" / "leakage_factors.py"
FORMAT_PAGE = ROOT / "docs" / "reference" / "tether-format.md"
EXPORTS_PAGE = ROOT / "docs" / "reference" / "exports.md"
_QT = ("PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6", "qtpy", "pyqtgraph", "napari")

S = cs.CorrectionState
E = cs.CorrectionEvent
ME = cs.Actor.person("tester")
A, B = "cond-a", "cond-b"
REF = "donly-2026-10.tether, 41 donor-only molecules"


def _store(path: Path, conditions: list[str]) -> None:
    """Write a project whose molecules carry ``conditions``, one molecule each, α set."""
    n = len(conditions)
    _build_store(path, np.full((n, 60), 200.0), np.full((n, 60), 30.0))
    with h5py.File(path, "r+") as f:
        table = f["molecules"][TABLE][:]
        for i, cond in enumerate(conditions):
            table["condition_id"][i] = cond
            table["alpha"][i] = 0.09
        f["molecules"][TABLE][:] = table


@pytest.fixture
def report(tmp_path: Path) -> Path:
    path = tmp_path / "alpha.json"
    path.write_text(json.dumps({"alpha": 0.08}), encoding="utf-8")
    (tmp_path / "alpha-tails.png").write_bytes(b"\x89PNG fake")
    return path


@pytest.fixture
def project(tmp_path: Path) -> Project:
    path = tmp_path / "p.tether"
    _store(path, [A, A, B])
    proj = Project.open(path)
    proj.acquire_lock()
    yield proj
    proj.release_lock()


def _set(project: Project, cond: str = A, **kw: object) -> lf.LeakageFactor:
    values = {"alpha": 0.08, "source": lf.SOURCE_DONOR_ONLY, "reference": REF, "actor": ME}
    return lf.set_leakage_factor(project, cond, **{**values, **kw})


def _confirmed(project: Project, report: Path, cond: str = A, **kw: object) -> lf.LeakageFactor:
    return _set(project, cond, confirm=True, report=report, **kw)


def _n_rows(path: Path) -> int:
    with h5py.File(path, "r") as f:
        settings = f["settings"]
        return settings["leakage_factors"].shape[0] if "leakage_factors" in settings else 0


def _state(project: Project) -> cs.CorrectionState:
    return cs.read_correction_state(project.path).state


def _drive(project: Project, *events: cs.CorrectionEvent, **values: object) -> None:
    for event in events:
        cs.send_event(project, event, ME, **values)


# --- Qt-free ------------------------------------------------------------------------------------


def test_the_module_imports_no_qt_and_no_gui_module() -> None:
    names: set[str] = set()
    for n in ast.walk(ast.parse(SOURCE.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            names.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            names.add(n.module)
    assert {m for m in names if m.split(".")[0] in _QT or m.startswith("tether.gui")} == set()
    code = (
        "import sys, tether.project.leakage_factors, tether.services.correction_factors\n"
        f"qt = {_QT!r}\n"
        "print([m for m in sys.modules if m.split('.')[0] in qt or m.startswith('tether.gui')])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


# --- the record ---------------------------------------------------------------------------------


def test_a_project_without_the_dataset_has_no_record(project: Project) -> None:
    assert lf.read_leakage_factors(project.path) == []
    assert lf.current_leakage_factors(project.path) == {}
    assert lf.leakage_factor(project.path, A) is None
    assert lf.missing_leakage_factors(project.path) == [A, B]
    with h5py.File(project.path, "r") as f:
        assert "leakage_factors" not in f["settings"]


def test_the_record_holds_every_field_of_the_issue(project: Project, report: Path) -> None:
    factor = _confirmed(project, report, reference=f"  {REF}  ")
    assert factor.condition_id == A
    assert factor.version == 1
    assert factor.alpha == 0.08
    assert factor.source == "donor-only-sample"
    assert factor.reference == REF  # stripped
    assert factor.set_by == ME and factor.set_at
    assert factor.confirmed and factor.confirmed_by == ME
    assert factor.confirmed_at >= factor.set_at
    assert factor.app_version
    assert lf.read_leakage_factors(project.path) == [factor]


def test_the_record_is_an_append_only_dataset_under_settings(
    project: Project, report: Path
) -> None:
    _confirmed(project, report)
    with h5py.File(project.path, "r") as f:
        ds = f["settings"]["leakage_factors"]
        assert ds.maxshape == (None,)
        assert ds.dtype == lf.FACTORS_DTYPE
        assert [r.decode() if isinstance(r, bytes) else r for r in ds["action"]] == [
            "set",
            "confirm",
        ]
        assert int(f.attrs["schema_version"]) == SCHEMA_VERSION


def test_the_store_layout_is_on_the_format_and_export_pages(project: Project, report: Path) -> None:
    _confirmed(project, report)
    page = FORMAT_PAGE.read_text(encoding="utf-8")
    assert "/settings/leakage_factors" in page
    for name in lf.FACTORS_DTYPE.names or ():
        assert f"`{name}`" in page
    for source in lf.SOURCES:
        assert f"`{source}`" in page
    assert "/settings/leakage_factors" in EXPORTS_PAGE.read_text(encoding="utf-8")


def test_the_four_sources_and_no_other() -> None:
    assert lf.SOURCES == ("donor-only-sample", "estimated", "literature", "manual")


def test_an_unknown_source_or_a_value_that_is_not_finite_is_never_stored(
    project: Project,
) -> None:
    with pytest.raises(ValueError, match="unknown source"):
        _set(project, source="guess")
    for bad in (float("nan"), float("inf"), "a lot"):
        with pytest.raises(ValueError, match="bleedthrough factor"):
            _set(project, alpha=bad)
    assert _n_rows(project.path) == 0


def test_a_condition_no_molecule_has_is_refused(project: Project) -> None:
    with pytest.raises(KeyError, match="cond-zzz"):
        _set(project, "cond-zzz")
    assert _n_rows(project.path) == 0


# --- the confirm rule ---------------------------------------------------------------------------


def test_a_factor_with_no_source_cannot_be_confirmed(project: Project, report: Path) -> None:
    draft = _set(project, source="", reference="")
    assert not draft.confirmed
    assert "no source" in (draft.problem or "")
    with pytest.raises(ValueError, match="no source"):
        lf.confirm_leakage_factor(project, A, version=1, actor=ME, report=report)
    with pytest.raises(ValueError, match="no source"):
        _confirmed(project, report, source="")
    assert _n_rows(project.path) == 1
    assert approvals.read_approvals(project.path) == []
    assert lf.missing_leakage_factors(project.path) == [A, B]


def test_a_source_with_no_reference_text_cannot_be_confirmed(
    project: Project, report: Path
) -> None:
    with pytest.raises(ValueError, match="no reference text"):
        _confirmed(project, report, source=lf.SOURCE_LITERATURE, reference="   ")
    assert _n_rows(project.path) == 0


@pytest.mark.parametrize("alpha", [-0.001, LEAKAGE_CEILING + 1e-9, 0.5])
def test_a_factor_outside_the_valid_range_cannot_be_confirmed(
    project: Project, report: Path, alpha: float
) -> None:
    draft = _set(project, alpha=alpha)  # stored as a version, but not confirmable
    assert "outside the valid range" in (draft.problem or "")
    with pytest.raises(ValueError, match="outside the valid range"):
        lf.confirm_leakage_factor(project, A, version=draft.version, actor=ME, report=report)
    assert not lf.leakage_factor(project.path, A).confirmed  # type: ignore[union-attr]


@pytest.mark.parametrize("alpha", [0.0, LEAKAGE_CEILING])
def test_the_range_is_closed_at_both_ends(project: Project, report: Path, alpha: float) -> None:
    assert _confirmed(project, report, alpha=alpha).confirmed


def test_the_range_is_the_registered_leakage_ceiling() -> None:
    assert lf.confirm_problem(LEAKAGE_CEILING, "manual", "typed") is None
    assert lf.confirm_problem(np.nextafter(LEAKAGE_CEILING, 1.0), "manual", "typed")


def test_a_confirmation_needs_its_report(project: Project, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="needs its report"):
        _set(project, confirm=True, report=None)
    with pytest.raises(ValueError, match=r"\.json"):
        _set(project, confirm=True, report=tmp_path / "missing.json")
    assert _n_rows(project.path) == 0


def test_a_confirmation_is_one_approval_row_with_its_report(project: Project, report: Path) -> None:
    _confirmed(project, report)
    (row,) = approvals.read_approvals(project.path)
    assert (row.step, row.subject, row.by, row.actor) == ("alpha.confirm", A, "person", "tester")
    assert set(row.report) == {"alpha.json", "alpha-tails.png"}
    assert approvals.find_approval(project.path, "alpha.confirm", A) == row


def test_the_unassigned_condition_has_a_subject(tmp_path: Path, report: Path) -> None:
    path = tmp_path / "u.tether"
    _store(path, ["", ""])
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        factor = _confirmed(proj, report, cond="")
    finally:
        proj.release_lock()
    assert factor.condition_id == ""
    (row,) = approvals.read_approvals(path)
    assert row.subject == lf.UNASSIGNED_SUBJECT == lf.approval_subject("")


def test_a_policy_can_confirm_and_the_record_says_so(project: Project, report: Path) -> None:
    policy = cs.Actor.policy('{"rule":"value","step":"alpha.confirm"}')
    factor = _confirmed(project, report, actor=policy, source=lf.SOURCE_LITERATURE)
    assert factor.confirmed_by == policy
    assert approvals.read_approvals(project.path)[0].by == "policy"


# --- versions -----------------------------------------------------------------------------------


def test_a_change_of_a_confirmed_factor_is_a_new_version_and_the_old_stays_readable(
    project: Project, report: Path
) -> None:
    first = _confirmed(project, report)
    second = _set(project, alpha=0.11, source=lf.SOURCE_LITERATURE, reference="Hellenkamp 2018")
    assert (second.version, second.confirmed) == (2, False)
    versions = lf.read_leakage_factors(project.path, A)
    assert versions == [first, second]
    assert versions[0].confirmed and versions[0].alpha == 0.08
    assert lf.leakage_factor(project.path, A) == second
    assert lf.missing_leakage_factors(project.path) == [A, B]


def test_the_same_value_again_writes_no_version(project: Project, report: Path) -> None:
    first = _confirmed(project, report)
    n = _n_rows(project.path)
    assert _set(project) == first
    assert _confirmed(project, report) == first
    assert _n_rows(project.path) == n
    assert len(approvals.read_approvals(project.path)) == 1


def test_confirming_a_stored_version_later(project: Project, report: Path) -> None:
    draft = _set(project, source=lf.SOURCE_ESTIMATED, reference="post-acceptor-bleach-tail")
    other = cs.Actor.person("reviewer")
    confirmed = lf.confirm_leakage_factor(project, A, version=1, actor=other, report=report)
    assert (confirmed.version, confirmed.set_by, confirmed.confirmed_by) == (1, ME, other)
    assert confirmed.alpha == draft.alpha
    # Setting the same value with a confirmation confirms the stored version, too.
    _set(project, B, confirm=False)
    assert _confirmed(project, report, cond=B).version == 1


def test_only_the_latest_version_can_be_confirmed(project: Project, report: Path) -> None:
    _set(project)
    _set(project, alpha=0.1)
    with pytest.raises(ValueError, match="latest version is 2"):
        lf.confirm_leakage_factor(project, A, version=1, actor=ME, report=report)
    with pytest.raises(ValueError, match="no version"):
        lf.confirm_leakage_factor(project, B, version=1, actor=ME, report=report)


def test_versions_count_for_each_condition(project: Project, report: Path) -> None:
    _set(project, A)
    _set(project, A, alpha=0.1)
    assert _set(project, B).version == 1
    assert sorted((f.condition_id, f.version) for f in lf.read_leakage_factors(project.path)) == [
        (A, 1),
        (A, 2),
        (B, 1),
    ]


def test_a_confirm_row_that_does_not_repeat_its_version_confirms_nothing(
    project: Project,
) -> None:
    _set(project)
    stray = np.zeros(1, dtype=lf.FACTORS_DTYPE)
    for name, value in {
        "condition_id": A,
        "version": 1,
        "action": "confirm",
        "alpha": 0.2,  # not the value of version 1
        "source": lf.SOURCE_DONOR_ONLY,
        "reference": REF,
        "by": "person",
        "actor": "tester",
        "timestamp": "2026-12-07T00:00:00+00:00",
        "app_version": "0",
    }.items():
        stray[name][0] = value
    with h5py.File(project.path, "r+") as f:
        ds = f["settings"]["leakage_factors"]
        ds.resize((2,))
        ds[1:] = stray
    assert not lf.leakage_factor(project.path, A).confirmed  # type: ignore[union-attr]


# --- the correction state (#925) ----------------------------------------------------------------


def test_a_missing_factor_keeps_the_project_in_bleedthrough_required(
    project: Project, report: Path
) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    assert _state(project) is S.BLEEDTHROUGH_REQUIRED
    assert lf.missing_leakage_factors(project.path) == [B]
    _confirmed(project, report, B, alpha=0.07, source=lf.SOURCE_MANUAL, reference="typed in")
    status = cs.read_correction_state(project.path)
    assert status.state is S.GAMMA_REVIEW
    last = status.last
    assert last is not None and last.event is E.CONFIRM_BLEEDTHROUGH
    assert last.detail["alpha"] == 0.07
    assert last.detail["source"] == "manual: typed in"
    assert last.detail["note"] == f"confirmed bleedthrough factors: {A} version 1, {B} version 1"


def test_an_unconfirmed_factor_is_missing(project: Project, report: Path) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    _set(project, B)  # set, not confirmed
    assert _state(project) is S.BLEEDTHROUGH_REQUIRED
    assert lf.missing_leakage_factors(project.path) == [B]


def test_a_confirmation_before_the_state_needs_it_is_sent_on_a_later_confirm(
    project: Project, report: Path
) -> None:
    _confirmed(project, report, A)
    _confirmed(project, report, B)
    assert _state(project) is S.APPARENT_REVIEW  # finish initial curation is a person's act
    _drive(project, E.FINISH_INITIAL_CURATION)
    rows = _n_rows(project.path)
    _confirmed(project, report, B)  # writes nothing, sends the event
    assert _n_rows(project.path) == rows
    assert _state(project) is S.GAMMA_REVIEW


def test_a_retry_sends_a_confirmation_event_that_failed(
    project: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    real = cs.send_event

    def fail(*args: object, **kwargs: object) -> object:
        raise LockedError(None)

    monkeypatch.setattr(cs, "send_event", fail)
    with pytest.raises(LockedError):
        _confirmed(project, report, B)
    assert lf.leakage_factor(project.path, B).confirmed  # type: ignore[union-attr]
    assert _state(project) is S.BLEEDTHROUGH_REQUIRED
    monkeypatch.setattr(cs, "send_event", real)
    _confirmed(project, report, B)
    assert _state(project) is S.GAMMA_REVIEW
    assert len(approvals.read_approvals(project.path)) == 2


def _to_stale(project: Project) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    cs.send_event(project, E.CONFIRM_BLEEDTHROUGH, ME, alpha=0.08, source="donor-only")
    cs.send_event(project, E.APPROVE, ME, gamma=1.1, factor_version="fv1")
    cs.send_event(project, E.APPLY_CORRECTION, ME, correction_version="cv1")
    cs.send_event(project, E.CALIBRATION_EVIDENCE_CHANGES, ME)
    assert _state(project) is S.CALIBRATION_STALE


def test_calculate_again_with_a_missing_factor_goes_to_bleedthrough_required(
    project: Project, report: Path
) -> None:
    _to_stale(project)
    _confirmed(project, report, A)
    _set(project, B)  # not confirmed
    status = lf.calculate_again(project, ME)
    assert status.state is S.BLEEDTHROUGH_REQUIRED
    assert status.last is not None and "alpha" not in status.last.detail
    assert status.last.detail["note"] == f"bleedthrough factor missing or not confirmed: {B}"
    # Confirming the last one leaves BLEEDTHROUGH_REQUIRED.
    _confirmed(project, report, B)
    assert _state(project) is S.GAMMA_REVIEW


def test_calculate_again_with_every_factor_confirmed_goes_to_gamma_review(
    project: Project, report: Path
) -> None:
    _to_stale(project)
    _confirmed(project, report, A)
    _confirmed(project, report, B, alpha=0.06)
    status = lf.calculate_again(project, ME)
    assert status.state is S.GAMMA_REVIEW
    assert status.last is not None
    assert status.last.detail["alpha"] == 0.08  # the first condition's
    assert status.last.detail["guard"] == "bleedthrough factor valid"


def test_calculate_again_with_no_record_goes_to_bleedthrough_required(project: Project) -> None:
    _to_stale(project)
    assert lf.calculate_again(project, ME).state is S.BLEEDTHROUGH_REQUIRED


def test_a_change_is_refused_while_the_factors_are_frozen(project: Project, report: Path) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    _confirmed(project, report, B)
    cs.send_event(project, E.APPROVE, ME, gamma=1.1, factor_version="fv1")
    rows = _n_rows(project.path)
    with pytest.raises(cs.CorrectionTransitionError, match="frozen"):
        _set(project, alpha=0.1)
    with pytest.raises(cs.CorrectionTransitionError, match="frozen"):
        _confirmed(project, report, alpha=0.1)
    assert _n_rows(project.path) == rows
    assert _state(project) is S.CALIBRATION_APPROVED
    assert _set(project).version == 1  # the same value changes nothing, so it is not refused


@pytest.mark.parametrize(
    ("events", "edge"),
    [
        ((E.APPLY_CORRECTION,), E.CALIBRATION_EVIDENCE_CHANGES),
        ((E.APPLY_CORRECTION, E.FINISH_REVIEW), E.FACTOR_EVIDENCE_CHANGES),
    ],
)
def test_a_change_after_approval_makes_the_calibration_stale(
    project: Project, report: Path, events: tuple[cs.CorrectionEvent, ...], edge: object
) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    _confirmed(project, report, B)
    cs.send_event(project, E.APPROVE, ME, gamma=1.1, factor_version="fv1")
    for event in events:
        cs.send_event(project, event, ME, correction_version="cv1")
    changed = _set(project, alpha=0.1)
    assert changed.version == 2
    status = cs.read_correction_state(project.path)
    assert status.state is S.CALIBRATION_STALE
    assert status.last is not None and status.last.event is edge
    # The event goes before the write, so its note names the change asked for, not a version.
    assert (
        status.last.detail["note"] == f"requested: set a new bleedthrough factor of {A}, alpha 0.1"
    )
    # A missing factor now leads back to BLEEDTHROUGH_REQUIRED.
    assert lf.calculate_again(project, ME).state is S.BLEEDTHROUGH_REQUIRED


@pytest.mark.parametrize("blocked", [False, True])
def test_in_gamma_review_a_new_factor_is_confirmed_in_the_same_step(
    project: Project, report: Path, blocked: bool
) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    _confirmed(project, report, B)
    if blocked:
        cs.send_event(project, E.INSUFFICIENT_EVIDENCE, ME)
    state = _state(project)
    with pytest.raises(cs.CorrectionTransitionError, match="confirm it in one step"):
        _set(project, alpha=0.1)
    assert lf.leakage_factor(project.path, A).version == 1  # type: ignore[union-attr]
    changed = _confirmed(project, report, alpha=0.1)
    assert (changed.version, changed.confirmed) == (2, True)
    assert _state(project) is state
    assert lf.missing_leakage_factors(project.path) == []


def test_a_project_that_opens_in_gamma_review_takes_a_confirmed_factor(
    tmp_path: Path, report: Path
) -> None:
    path = tmp_path / "old.tether"
    _store(path, [A])
    with h5py.File(path, "r+") as f:
        f["settings"].create_group("leakage").attrs["alpha"] = 0.09  # a pass, no transition yet
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        assert _state(proj) is S.GAMMA_REVIEW
        assert lf.missing_leakage_factors(proj.path) == [A]  # missing, and still GAMMA_REVIEW
        with pytest.raises(cs.CorrectionTransitionError, match="confirm it in one step"):
            _set(proj, source=lf.SOURCE_ESTIMATED, reference="tail")
        factor = _confirmed(proj, report, source=lf.SOURCE_ESTIMATED, reference="tail")
        assert factor.confirmed and _state(proj) is S.GAMMA_REVIEW
    finally:
        proj.release_lock()


# --- the formula and the stored factors do not change -------------------------------------------


def test_the_record_leaves_the_stored_factors_as_they_were(project: Project, report: Path) -> None:
    with h5py.File(project.path, "r") as f:
        before = f["molecules"][TABLE][:]
    _confirmed(project, report, alpha=0.2)
    _set(project, B, alpha=0.25)
    with h5py.File(project.path, "r") as f:
        after = f["molecules"][TABLE][:]
        assert "leakage" not in f["settings"] and "correction" not in f["settings"]
    np.testing.assert_array_equal(after["alpha"], before["alpha"])
    np.testing.assert_array_equal(after["gamma"], before["gamma"])


# --- the lock -----------------------------------------------------------------------------------


def test_a_write_needs_the_retained_writer_lock(tmp_path: Path, report: Path) -> None:
    path = tmp_path / "p.tether"
    _store(path, [A])
    unlocked = Project.open(path)
    with pytest.raises(LockedError):
        _set(unlocked)
    with pytest.raises(LockedError):
        _confirmed(unlocked, report)
    assert lf.read_leakage_factors(path) == []  # a read takes no lock


def test_a_lock_taken_over_before_the_write_refuses_it(project: Project, report: Path) -> None:
    thief = Project(project.path, identity=LockIdentity("other-host", "someone", 4242))
    thief.steal_lock()
    with pytest.raises(LockedError):
        _confirmed(project, report)
    assert _n_rows(project.path) == 0
    assert approvals.read_approvals(project.path) == []


def test_a_failed_approval_append_leaves_no_factor_row(
    project: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(settings: object, approval: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(approvals, "_append_approval", fail)
    with pytest.raises(OSError, match="disk full"):
        _confirmed(project, report)
    assert _n_rows(project.path) == 0


# --- a failed write after the evidence-change event (#1770) -------------------------------------


def _to_analysis_ready(project: Project, report: Path) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    _confirmed(project, report, B)
    cs.send_event(project, E.APPROVE, ME, gamma=1.1, factor_version="fv1")
    cs.send_event(project, E.APPLY_CORRECTION, ME, correction_version="cv1")
    cs.send_event(project, E.FINISH_REVIEW, ME, correction_version="cv1")
    assert _state(project) is S.ANALYSIS_READY


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"reference": "donly \ud800 sample"}, "reference"),
        ({"reference": "donly\x00sample"}, "reference"),
        ({"actor": cs.Actor.person("Ana \udcff")}, "actor"),
        ({"actor": cs.Actor.person("Ana\x00")}, "actor"),
    ],
)
def test_a_text_the_store_cannot_hold_is_refused_before_the_calibration_goes_stale(
    project: Project, report: Path, change: dict[str, object], field: str
) -> None:
    _to_analysis_ready(project, report)
    rows, approved = _n_rows(project.path), len(approvals.read_approvals(project.path))
    with pytest.raises(ValueError, match=f"the {field} of a bleedthrough factor cannot be stored"):
        _confirmed(project, report, alpha=0.1, **change)
    assert _state(project) is S.ANALYSIS_READY  # no evidence-change event was sent
    assert _n_rows(project.path) == rows
    assert len(approvals.read_approvals(project.path)) == approved


def _to_corrected_review_with_an_unconfirmed_factor(project: Project) -> None:
    # Another caller confirms the bleedthrough step, and approval does not read the record
    # (#1761), so CORRECTED_REVIEW can hold a version that is not confirmed.
    _set(project, A)
    _drive(project, E.FINISH_INITIAL_CURATION)
    cs.send_event(project, E.CONFIRM_BLEEDTHROUGH, ME, alpha=0.08, source="donor-only")
    cs.send_event(project, E.APPROVE, ME, gamma=1.1, factor_version="fv1")
    cs.send_event(project, E.APPLY_CORRECTION, ME, correction_version="cv1")
    assert _state(project) is S.CORRECTED_REVIEW


def test_a_confirmation_of_a_stored_version_checks_its_actor_before_the_event(
    project: Project, report: Path
) -> None:
    _to_corrected_review_with_an_unconfirmed_factor(project)
    with pytest.raises(ValueError, match="the actor of a bleedthrough factor cannot be stored"):
        lf.confirm_leakage_factor(
            project, A, version=1, actor=cs.Actor.person("\ud800"), report=report
        )
    assert _state(project) is S.CORRECTED_REVIEW
    assert not lf.leakage_factor(project.path, A).confirmed  # type: ignore[union-attr]


def test_the_note_of_a_confirmation_of_a_stored_version_names_that_version(
    project: Project, report: Path
) -> None:
    _to_corrected_review_with_an_unconfirmed_factor(project)
    lf.confirm_leakage_factor(project, A, version=1, actor=ME, report=report)
    status = cs.read_correction_state(project.path)
    assert status.state is S.CALIBRATION_STALE
    assert status.last is not None
    assert status.last.detail["note"] == (
        f"requested: confirm version 1 of the bleedthrough factor of {A}"
    )
    assert lf.leakage_factor(project.path, A).confirmed  # type: ignore[union-attr]


def test_a_write_that_fails_after_the_event_leaves_a_note_of_the_change_requested(
    project: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _to_analysis_ready(project, report)

    def fail(settings: object, approval: object) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(approvals, "_append_approval", fail)
    with pytest.raises(OSError, match="disk full"):
        _confirmed(project, report, alpha=0.1)
    status = cs.read_correction_state(project.path)
    assert status.state is S.CALIBRATION_STALE
    assert status.last is not None and status.last.event is E.FACTOR_EVIDENCE_CHANGES
    note = status.last.detail["note"]
    assert note == f"requested: set and confirm a new bleedthrough factor of {A}, alpha 0.1"
    assert "version" not in note  # names no version, since none was stored
    assert lf.leakage_factor(project.path, A).version == 1  # type: ignore[union-attr]


# --- the order of a confirmation's two rows (#1770) ---------------------------------------------


def test_the_approval_is_appended_before_the_confirm_row(
    project: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[int] = []
    real = approvals._append_approval

    def spy(settings: object, approval: object) -> int:
        seen.append(_n_rows_open(settings))
        return real(settings, approval)  # type: ignore[arg-type]

    monkeypatch.setattr(approvals, "_append_approval", spy)
    _confirmed(project, report)  # a set row and a confirm row
    assert seen == [0]  # neither factor row was written when the approval was appended
    assert _n_rows(project.path) == 2


def _n_rows_open(settings: object) -> int:
    return settings["leakage_factors"].shape[0] if "leakage_factors" in settings else 0  # type: ignore[index,operator]


def test_a_failed_factor_write_removes_the_approval_again(
    project: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _confirmed(project, report, B)
    real = h5py.Dataset.__setitem__

    def fail(ds: h5py.Dataset, key: object, value: object) -> None:
        if ds.name == "/settings/leakage_factors":
            raise OSError("disk full")
        real(ds, key, value)

    monkeypatch.setattr(h5py.Dataset, "__setitem__", fail)
    with pytest.raises(OSError, match="disk full"):
        _confirmed(project, report, A)
    monkeypatch.undo()
    assert [a.subject for a in approvals.read_approvals(project.path)] == [B]
    assert _n_rows(project.path) == 2  # B's two rows, and none of A's
    assert lf.leakage_factor(project.path, A) is None


def test_factor_rows_that_cannot_be_removed_keep_their_approval(
    project: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _confirmed(project, report, B)
    real_set, real_resize = h5py.Dataset.__setitem__, h5py.Dataset.resize
    rows = {"before": _n_rows(project.path)}

    def fail_write(ds: h5py.Dataset, key: object, value: object) -> None:
        if ds.name == "/settings/leakage_factors":
            raise OSError("disk full")
        real_set(ds, key, value)

    def fail_shrink(ds: h5py.Dataset, size: object, axis: int | None = None) -> None:
        if ds.name == "/settings/leakage_factors" and size == (rows["before"],):
            raise OSError("disk full")
        real_resize(ds, size, axis)

    monkeypatch.setattr(h5py.Dataset, "__setitem__", fail_write)
    monkeypatch.setattr(h5py.Dataset, "resize", fail_shrink)
    with pytest.raises(OSError, match="disk full"):
        _confirmed(project, report, A)
    monkeypatch.undo()
    # The factor dataset kept its two new rows, so A's approval stays with them.
    assert _n_rows(project.path) == rows["before"] + 2
    assert [a.subject for a in approvals.read_approvals(project.path)] == [B, A]


_CRASH_CHILD = """
import os
import h5py
from tether.project import approvals, leakage_factors as lf
from tether.project.core import Project
from tether.project.correction_states import Actor

POINT, PATH, REPORT, CONDITION = {point!r}, {path!r}, {report!r}, {condition!r}

if POINT == "before the approval":
    # Flush whatever the write holds by then, and die before the approval is appended.
    def crash(settings, approval):
        settings.file.flush()
        os._exit(17)

    approvals._append_approval = crash
elif POINT == "at the first append":
    # The factor dataset is already there: die as its first append begins, with no flush of
    # our own, so what is on disk is what the writer itself flushed after the approval (#1787).
    real_resize = h5py.Dataset.resize

    def crash(dataset, size, axis=None):
        if dataset.name == "/settings/leakage_factors":
            os._exit(17)
        return real_resize(dataset, size, axis)

    h5py.Dataset.resize = crash
else:
    # Die as the factor rows begin, with no flush of our own: what is on disk is what the
    # writer itself flushed after the approval.
    real = h5py.Group.create_dataset

    def crash(group, name, *args, **kwargs):
        if name == "leakage_factors":
            os._exit(17)
        return real(group, name, *args, **kwargs)

    h5py.Group.create_dataset = crash

project = Project.open(PATH)
project.acquire_lock()
lf.set_leakage_factor(
    project, CONDITION, alpha=0.08, source="manual", reference="by hand",
    actor=Actor.person("Ana"), confirm=True, report=REPORT,
)
"""


@pytest.mark.parametrize(
    "point", ["before the approval", "at the factor rows", "at the first append"]
)
def test_a_process_that_dies_between_the_two_rows_never_leaves_a_confirmation_without_approval(
    tmp_path: Path, report: Path, point: str
) -> None:
    # The process dies at either side of the approval append. A confirmed version must
    # always have its approval, and once the approval is appended it is on disk.
    path = tmp_path / "crash.tether"
    _store(path, [A])
    rows = 0
    if point == "at the first append":
        # A version that is not confirmed creates the factor dataset before the child runs.
        draft = Project.open(path)
        draft.acquire_lock()
        _set(draft, A, alpha=0.05, source="manual", reference="a draft")
        draft.release_lock()
        rows = _n_rows(path)
        assert rows > 0
    code = _CRASH_CHILD.format(point=point, path=str(path), report=str(report), condition=A)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert out.returncode == 17, out.stderr
    approved = {a.subject for a in approvals.read_approvals(path) if a.step == "alpha.confirm"}
    for version in lf.read_leakage_factors(path):
        assert not version.confirmed or lf.approval_subject(version.condition_id) in approved
    assert lf.missing_leakage_factors(path) == [A]  # nothing confirms A
    assert approved == (set() if point == "before the approval" else {A})
    assert _n_rows(path) == rows  # the child died before any factor row of its own


# --- an approval that a crash left without its confirm row (#1788) -------------------------------

_APPEND_CRASH_CHILD = """
import os
import h5py
from tether.project import leakage_factors as lf
from tether.project.core import Project
from tether.project.correction_states import Actor

PATH, REPORT, CONDITION = {path!r}, {report!r}, {condition!r}
real = h5py.Dataset.resize

def crash(ds, size, axis=None):
    # Die as the factor rows begin, in a record that already exists: what is on disk is what
    # the writer itself flushed after the approval.
    if ds.name == "/settings/leakage_factors":
        os._exit(17)
    return real(ds, size, axis)

h5py.Dataset.resize = crash
project = Project.open(PATH)
project.acquire_lock()
lf.set_leakage_factor(
    project, CONDITION, alpha=0.08, source="manual", reference="by hand",
    actor=Actor.person("Ana"), confirm=True, report=REPORT,
)
"""

ANA = cs.Actor.person("Ana")


def _alpha_approvals(path: Path, cond: str = A) -> list[approvals.Approval]:
    return [
        a for a in approvals.read_approvals(path) if a.step == "alpha.confirm" and a.subject == cond
    ]


def _retry(path: Path, report: Path, cond: str = A) -> lf.LeakageFactor:
    proj = Project.open(path)
    proj.acquire_lock(steal=True)  # the dead child's lock is stale
    try:
        return lf.set_leakage_factor(
            proj,
            cond,
            alpha=0.08,
            source="manual",
            reference="by hand",
            actor=ANA,
            confirm=True,
            report=report,
        )
    finally:
        proj.release_lock()


@pytest.mark.parametrize("confirmed_before", [False, True])
def test_an_approval_that_a_crash_left_without_its_confirm_row_is_not_the_factors_approval(
    tmp_path: Path, report: Path, confirmed_before: bool
) -> None:
    # The child dies after the approval is flushed and before the factor rows. Its approval
    # confirms nothing, so it is not the approval of the condition's confirmed factor.
    path = tmp_path / "crash.tether"
    _store(path, [A])
    before = None
    if confirmed_before:
        proj = Project.open(path)
        proj.acquire_lock()
        try:
            _confirmed(proj, report, alpha=0.05)
        finally:
            proj.release_lock()
        (before,) = _alpha_approvals(path)
    child = _APPEND_CRASH_CHILD if confirmed_before else _CRASH_CHILD
    values = {"path": str(path), "report": str(report), "condition": A}
    code = child.format(**values, **({} if confirmed_before else {"point": "at the factor rows"}))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert out.returncode == 17, out.stderr
    (*_, orphan) = _alpha_approvals(path)
    assert orphan.actor == "Ana"  # the crash left its approval on disk
    assert approvals.find_approval(path, "alpha.confirm", A) == before
    factor = lf.leakage_factor(path, A)
    assert factor is None if before is None else (factor.version, factor.confirmed) == (1, True)

    # A retry of the same confirmation leaves one approval that pairs with its confirm row.
    retried = _retry(path, report)
    assert retried.confirmed and retried.confirmed_by == ANA
    assert _alpha_approvals(path) == ([] if before is None else [before]) + [orphan]
    assert approvals.find_approval(path, "alpha.confirm", A) == orphan
    assert retried.confirmed_at == orphan.timestamp


def test_a_retry_on_other_evidence_appends_its_own_approval(tmp_path: Path, report: Path) -> None:
    path = tmp_path / "crash.tether"
    _store(path, [A])
    code = _CRASH_CHILD.format(
        point="at the factor rows", path=str(path), report=str(report), condition=A
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert out.returncode == 17, out.stderr
    (orphan,) = _alpha_approvals(path)
    report.write_text(json.dumps({"alpha": 0.081}), encoding="utf-8")  # the evidence changed
    retried = _retry(path, report)
    first, paired = _alpha_approvals(path)
    assert first == orphan and paired.report != orphan.report
    assert approvals.find_approval(path, "alpha.confirm", A) == paired
    assert retried.confirmed_at == paired.timestamp


def test_an_alpha_confirm_approval_with_no_factor_record_confirms_no_factor(
    project: Project, report: Path
) -> None:
    # An approval recorded on its own (``tether approve``) names no α, so it is not the
    # approval of a confirmed factor; the factor's own confirmation is.
    approvals.record_approval(
        project, step="alpha.confirm", subject=A, by="person", actor="Bea", report=report
    )
    assert approvals.find_approval(project.path, "alpha.confirm", A) is None
    factor = _confirmed(project, report)
    (_, paired) = _alpha_approvals(project.path)
    assert approvals.find_approval(project.path, "alpha.confirm", A) == paired
    assert factor.confirmed_at == paired.timestamp


# --- a re-key in another thread (#1770) ---------------------------------------------------------

_KEY_C = parse_filename("Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif").key
C = _KEY_C.condition_id()


def _condition_ids(path: Path) -> list[str]:
    with h5py.File(path, "r") as f:
        return [v.decode() for v in f["molecules"][TABLE]["condition_id"]]


class _ReachedLock:
    """The project's transition lock, which sets ``reached`` when ``thread`` asks for it.

    A thread test that signals before its worker reaches the lock passes even when the
    worker never takes it (#1787), so the signal comes from the lock's own acquisition:
    once ``reached`` is set, the worker is at the lock, held or blocked.
    """

    def __init__(self, inner: object, reached: threading.Event) -> None:
        self._inner = inner
        self._reached = reached
        self.thread: threading.Thread | None = None

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if threading.current_thread() is self.thread:
            self._reached.set()
        return self._inner.acquire(blocking, timeout)  # type: ignore[attr-defined]

    def release(self) -> None:
        self._inner.release()  # type: ignore[attr-defined]

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc: object) -> None:
        self.release()


def _signal_at_the_transition_lock(
    project: Project, reached: threading.Event, monkeypatch: pytest.MonkeyPatch
) -> _ReachedLock:
    lock = _ReachedLock(cs._transition_lock(project.path), reached)
    monkeypatch.setitem(cs._TRANSITION_LOCKS, os.path.realpath(project.path), lock)
    return lock


def test_a_rekey_in_another_thread_waits_for_a_confirmation(
    project: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    reached, done = threading.Event(), threading.Event()
    errors: list[BaseException] = []
    during: list[list[str]] = []

    def rekey() -> None:
        try:
            project.rekey_condition(B, _KEY_C, reason="mis-parse")
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=rekey)
    _signal_at_the_transition_lock(project, reached, monkeypatch).thread = worker
    real = lf._conditions

    def conditions(path: str | Path) -> list[str]:
        read = real(path)
        if worker.ident is None:
            # The confirmation of B has read the conditions under its transition lock.
            worker.start()
            assert reached.wait(5)  # the re-key is at the transition lock
            assert not done.wait(0.5)  # the re-key waits for the confirmation to finish
            during.append(_condition_ids(Path(path)))
        return read

    monkeypatch.setattr(lf, "_conditions", conditions)
    _confirmed(project, report, B)
    worker.join(10)
    assert not worker.is_alive() and errors == []
    assert during == [[A, A, B]]  # B was not re-keyed while the confirmation ran
    # The serial order confirm-then-re-key: GAMMA_REVIEW, and the new id has no factor.
    status = cs.read_correction_state(project.path)
    assert status.state is S.GAMMA_REVIEW
    assert status.last is not None and status.last.event is E.CONFIRM_BLEEDTHROUGH
    assert _condition_ids(project.path) == [A, A, C]
    assert lf.missing_leakage_factors(project.path) == [C]
    assert lf.leakage_factor(project.path, B).confirmed  # type: ignore[union-attr]


def test_a_confirmation_in_another_thread_waits_for_a_rekey(
    project: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.project import conditions

    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    reached, done = threading.Event(), threading.Event()
    errors: list[BaseException] = []

    def confirm() -> None:
        try:
            _confirmed(project, report, B)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=confirm)
    _signal_at_the_transition_lock(project, reached, monkeypatch).thread = worker
    real = conditions._append_condition_audit

    def audit(*args: object, **kwargs: object) -> object:
        # The re-key has rewritten /molecules; the confirmation must not read it half-way.
        worker.start()
        assert reached.wait(5)  # the confirmation is at the transition lock
        assert not done.wait(0.5)  # the confirmation waits for the re-key to finish
        return real(*args, **kwargs)

    monkeypatch.setattr(conditions, "_append_condition_audit", audit)
    project.rekey_condition(B, _KEY_C)
    worker.join(10)
    assert not worker.is_alive()
    # The confirmation ran after the re-key, so B no longer names a molecule.
    assert len(errors) == 1 and isinstance(errors[0], KeyError)
    assert _state(project) is S.BLEEDTHROUGH_REQUIRED
    assert lf.missing_leakage_factors(project.path) == [C]


# --- a re-key is an evidence change for its destination (#1770) ---------------------------------

_KEY_D = parse_filename("Bla_UCKOPSB_T-box_35pM_tRNA_900nM_010.tif").key
D = _KEY_D.condition_id()


@pytest.fixture
def merging(tmp_path: Path) -> Project:
    """A project whose molecules are on A and on C, a condition that a key names."""
    path = tmp_path / "m.tether"
    _store(path, [A, A, C])
    proj = Project.open(path)
    proj.acquire_lock()
    yield proj
    proj.release_lock()


def test_a_merge_into_a_confirmed_condition_asks_to_confirm_its_factor_again(
    merging: Project, report: Path
) -> None:
    _confirmed(merging, report, A)
    first = _confirmed(merging, report, C, alpha=0.06)
    assert lf.missing_leakage_factors(merging.path) == []
    merging.rekey_condition(A, _KEY_C, confirm=True, labeler="merger")
    assert lf.missing_leakage_factors(merging.path) == [C]
    again = lf.leakage_factor(merging.path, C)
    assert again is not None and not again.confirmed
    assert again.version == first.version + 1
    assert (again.alpha, again.source, again.reference) == (first.alpha, first.source, REF)
    assert again.set_by == cs.Actor.person("merger")
    # The old id keeps its record, and nothing is carried over from it.
    assert lf.leakage_factor(merging.path, A).confirmed  # type: ignore[union-attr]
    assert [v.version for v in lf.read_leakage_factors(merging.path, C)] == [1, 2]
    lf.confirm_leakage_factor(merging, C, version=again.version, actor=ME, report=report)
    assert lf.missing_leakage_factors(merging.path) == []


def test_a_rekey_back_into_an_id_with_a_confirmed_factor_asks_to_confirm_it_again(
    merging: Project, report: Path
) -> None:
    _confirmed(merging, report, A)
    _confirmed(merging, report, C)
    merging.rekey_condition(C, _KEY_D)  # C now holds no molecule, and D has no record
    assert lf.missing_leakage_factors(merging.path) == [D]
    assert lf.read_leakage_factors(merging.path, D) == []
    merging.rekey_condition(D, _KEY_C)  # back into C: not a merge, and C's factor is old
    assert lf.missing_leakage_factors(merging.path) == [C]
    assert [v.confirmed for v in lf.read_leakage_factors(merging.path, C)] == [True, False]
    assert lf.read_leakage_factors(merging.path, D) == []


def test_a_rekey_into_a_condition_whose_factor_is_not_confirmed_adds_no_version(
    merging: Project,
) -> None:
    _set(merging, C)
    merging.rekey_condition(A, _KEY_C, confirm=True)
    assert [v.version for v in lf.read_leakage_factors(merging.path, C)] == [1]
    assert lf.missing_leakage_factors(merging.path) == [C]


def test_the_new_version_is_written_before_the_molecules_move(
    merging: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.project import conditions

    _confirmed(merging, report, C)

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(conditions, "_ensure_condition_row", fail)
    with pytest.raises(OSError, match="disk full"):
        merging.rekey_condition(A, _KEY_C, confirm=True)
    monkeypatch.undo()
    # The molecules did not move, and C's factor is to be confirmed again: never the reverse.
    assert _condition_ids(merging.path) == [A, A, C]
    assert lf.missing_leakage_factors(merging.path) == [A, C]


def test_a_rekey_that_needs_a_new_version_refuses_a_blank_labeler(
    merging: Project, report: Path
) -> None:
    _confirmed(merging, report, C)
    with pytest.raises(ValueError, match="needs a name"):
        merging.rekey_condition(A, _KEY_C, confirm=True, labeler="  ")
    assert _condition_ids(merging.path) == [A, A, C]
    assert [v.version for v in lf.read_leakage_factors(merging.path, C)] == [1]
    assert merging.read_condition_audit().shape[0] == 0


# --- a re-key follows the correction state as a factor write does (#1786) -----------------------


def _transitions(path: Path) -> int:
    return len(cs.read_correction_transitions(path))


def _approved(project: Project, report: Path) -> None:
    """Drive ``project`` (molecules on A and C) to CALIBRATION_APPROVED, every factor confirmed."""
    _drive(project, E.FINISH_INITIAL_CURATION)
    _confirmed(project, report, A)
    _confirmed(project, report, C)
    cs.send_event(project, E.APPROVE, ME, gamma=1.1, factor_version="fv1")


@pytest.mark.parametrize(
    ("events", "edge"),
    [
        ((E.APPLY_CORRECTION,), E.CALIBRATION_EVIDENCE_CHANGES),
        ((E.APPLY_CORRECTION, E.FINISH_REVIEW), E.FACTOR_EVIDENCE_CHANGES),
    ],
    ids=["corrected-review", "analysis-ready"],
)
@pytest.mark.parametrize("merge", [False, True], ids=["rekey", "merge"])
def test_a_rekey_after_the_correction_is_applied_makes_the_calibration_stale_first(
    merging: Project,
    report: Path,
    events: tuple[cs.CorrectionEvent, ...],
    edge: cs.CorrectionEvent,
    merge: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tether.project import conditions

    _approved(merging, report)
    for event in events:
        cs.send_event(merging, event, ME, correction_version="cv1")
    seen: list[cs.CorrectionState] = []
    real = conditions._ensure_condition_row

    def ensure(*args: object, **kwargs: object) -> object:
        seen.append(_state(merging))  # the state when the re-key writes the conditions
        return real(*args, **kwargs)

    monkeypatch.setattr(conditions, "_ensure_condition_row", ensure)
    target, dest = (_KEY_C, C) if merge else (_KEY_D, D)
    merging.rekey_condition(A, target, confirm=merge, labeler="rekeyer")
    assert seen == [S.CALIBRATION_STALE]  # the event went before the re-key wrote
    status = cs.read_correction_state(merging.path)
    assert status.state is S.CALIBRATION_STALE
    assert status.last is not None and status.last.event is edge
    assert status.last.actor == cs.Actor.person("rekeyer")
    word = "merge" if merge else "re-key"
    assert status.last.detail["note"] == (
        f"requested: {word} of {A} into {dest}, whose bleedthrough factor is then missing"
    )
    assert lf.missing_leakage_factors(merging.path) == [dest]
    # Corrected analysis is refused, and a missing factor leads back to BLEEDTHROUGH_REQUIRED.
    with pytest.raises(cs.CorrectedAnalysisRefused):
        cs.require_analysis_mode(merging.path, cs.AnalysisMode.CORRECTED)
    assert lf.calculate_again(merging, ME).state is S.BLEEDTHROUGH_REQUIRED


def test_a_rekey_is_refused_while_the_factors_are_frozen(merging: Project, report: Path) -> None:
    _approved(merging, report)
    rows, moves = _n_rows(merging.path), _transitions(merging.path)
    for target, merge in ((_KEY_C, True), (_KEY_D, False)):
        with pytest.raises(cs.CorrectionTransitionError, match="frozen in CALIBRATION_APPROVED"):
            merging.rekey_condition(A, target, confirm=merge)
    assert _state(merging) is S.CALIBRATION_APPROVED
    assert _condition_ids(merging.path) == [A, A, C]
    assert (_n_rows(merging.path), _transitions(merging.path)) == (rows, moves)
    assert merging.read_condition_audit().shape[0] == 0
    assert lf.missing_leakage_factors(merging.path) == []


@pytest.mark.parametrize("blocked", [False, True], ids=["gamma-review", "calibration-blocked"])
def test_in_gamma_review_a_rekey_leaves_its_version_to_confirm_and_approval_waits(
    merging: Project, report: Path, blocked: bool
) -> None:
    from tether.project import correction_versions as cv

    _drive(merging, E.FINISH_INITIAL_CURATION)
    _confirmed(merging, report, A)
    _confirmed(merging, report, C)
    if blocked:
        cs.send_event(merging, E.INSUFFICIENT_EVIDENCE, ME)
    state, moves = _state(merging), _transitions(merging.path)
    merging.rekey_condition(A, _KEY_C, confirm=True)
    assert (_state(merging), _transitions(merging.path)) == (state, moves)  # no event
    assert lf.missing_leakage_factors(merging.path) == [C]
    if not blocked:
        with pytest.raises(cs.CorrectionGuardError, match=C):
            cv.approve_correction_version(merging, ME)
    lf.confirm_leakage_factor(merging, C, version=2, actor=ME, report=report)
    assert lf.missing_leakage_factors(merging.path) == []
    assert _state(merging) is state


def test_a_refused_rekey_after_the_correction_is_applied_sends_no_event(
    merging: Project, report: Path
) -> None:
    from tether.project.conditions import ConfirmationRequired

    _approved(merging, report)
    cs.send_event(merging, E.APPLY_CORRECTION, ME, correction_version="cv1")
    moves = _transitions(merging.path)
    with pytest.raises(ConfirmationRequired):
        merging.rekey_condition(A, _KEY_C)  # a merge, not confirmed
    with pytest.raises(KeyError):
        merging.rekey_condition(B, _KEY_D)  # no molecule on B
    with pytest.raises(ValueError, match="the actor of a bleedthrough factor cannot be stored"):
        merging.rekey_condition(A, _KEY_D, labeler="Ana \udcff")
    assert (_state(merging), _transitions(merging.path)) == (S.CORRECTED_REVIEW, moves)
    assert _condition_ids(merging.path) == [A, A, C]


def test_a_rekey_that_fails_after_the_event_leaves_the_calibration_stale(
    merging: Project, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.project import conditions

    _approved(merging, report)
    cs.send_event(merging, E.APPLY_CORRECTION, ME, correction_version="cv1")

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(conditions, "_ensure_condition_row", fail)
    with pytest.raises(OSError, match="disk full"):
        merging.rekey_condition(A, _KEY_D)
    monkeypatch.undo()
    # Never re-keyed molecules under a corrected state: stale, and nothing moved.
    assert _state(merging) is S.CALIBRATION_STALE
    assert _condition_ids(merging.path) == [A, A, C]


def test_a_rekey_that_sends_an_event_needs_the_writer_lock(tmp_path: Path, report: Path) -> None:
    path = tmp_path / "u.tether"
    _store(path, [A, A, C])
    proj = Project.open(path)
    proj.acquire_lock()
    _approved(proj, report)
    cs.send_event(proj, E.APPLY_CORRECTION, ME, correction_version="cv1")
    proj.release_lock()
    moves = _transitions(path)
    with pytest.raises(LockedError):
        Project.open(path).rekey_condition(A, _KEY_D)
    assert (_state(proj), _transitions(path)) == (S.CORRECTED_REVIEW, moves)
    assert _condition_ids(path) == [A, A, C]


# --- a copy for sharing -------------------------------------------------------------------------


def test_a_copy_for_sharing_aliases_a_person_and_keeps_a_policy(
    project: Project, report: Path, tmp_path: Path
) -> None:
    from tether.project.export import export_subset_tether

    _confirmed(project, report, A)
    policy = cs.Actor.policy('{"rule":"value"}')
    _confirmed(project, report, B, actor=policy, source=lf.SOURCE_LITERATURE)
    project.release_lock()
    try:
        out = tmp_path / "share.tether"
        export_subset_tether(project.path, out, curator_alias="curator")
    finally:
        project.acquire_lock()
    copied = lf.read_leakage_factors(out)
    assert {f.condition_id: f.confirmed_by for f in copied} == {
        A: cs.Actor.person("curator-1"),
        B: policy,
    }
