# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The service commands that approve and apply a correction version (#929).

The refusals say why a control is disabled, with no lock, and the stale marks of the approved
version why an allowed apply is wasted (#1796). A command maps a refusal to
``RequestRefused`` and a failed write to ``CommandFailed``. What a version holds is locked in
``tests/test_correction_versions.py``. Headless; runs in the base CI matrix.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_correction_versions import ME, A, B, _conditions, _confirm_factors  # noqa: E402
from test_project_gamma import _gamma_store  # noqa: E402, PLC2701
from tether.project import correction_states as cs  # noqa: E402
from tether.project import correction_versions as cv  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402
from tether.services.correction_versions import (  # noqa: E402
    apply_correction,
    apply_refusal,
    approval_refusal,
    approve_corrections,
    approved_version_stale_marks,
)
from tether.services.review import finish_review_refusal  # noqa: E402

S = cs.CorrectionState


@pytest.fixture
def report(tmp_path: Path) -> Path:
    path = tmp_path / "gamma.json"
    path.write_text(json.dumps({"gamma": 1.2}), encoding="utf-8")
    return path


def _project(tmp_path: Path, report: Path, conditions: list[str]) -> Project:
    path = tmp_path / "s.tether"
    _gamma_store(path, n_mol=len(conditions), gamma_true=1.2, alpha=0.1)
    _conditions(path, conditions)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    _confirm_factors(proj, report, *sorted(set(conditions)))
    return proj


@pytest.fixture
def project(tmp_path: Path, report: Path) -> Project:
    """Twelve molecules of one condition in GAMMA_REVIEW, with α confirmed."""
    proj = _project(tmp_path, report, [A] * 12)
    yield proj
    proj.release_lock()


def test_the_factors_are_approved_and_then_applied(project: Project, report: Path) -> None:
    path = project.path
    assert approval_refusal(path) is None
    assert apply_refusal(path) == (
        "the correction state is GAMMA_REVIEW, and a version is applied in CALIBRATION_APPROVED"
    )

    version = approve_corrections(project, report=report, by="tester")
    assert version.version == 1 and version.approved_by == ME
    assert approval_refusal(path) == (
        "the correction state is CALIBRATION_APPROVED, and the factors are approved in GAMMA_REVIEW"
    )
    assert apply_refusal(path) is None

    applied = apply_correction(project, version=1, by="tester")
    assert applied.version == 1 and applied.n_corrected == 12
    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    assert cv.applied_correction_version(path) == 1


def test_a_refused_approval_writes_nothing(project: Project) -> None:
    approve_corrections(project, by="tester")
    n_transitions = len(cs.read_correction_transitions(project.path))
    with pytest.raises(RequestRefused, match=r"cannot be approved: the correction state is"):
        approve_corrections(project, by="tester")
    assert len(cs.read_correction_transitions(project.path)) == n_transitions
    assert [v.version for v in cv.read_correction_versions(project.path)] == [1]


def test_a_condition_without_a_gamma_is_named(tmp_path: Path, report: Path) -> None:
    proj = _project(tmp_path, report, [A] * 12 + [B] * 3)  # cond-b is below the minimum
    try:
        refusal = approval_refusal(proj.path)
        assert refusal is not None and refusal.startswith("each condition needs a finite γ")
        assert "cond-b None" in refusal
        with pytest.raises(RequestRefused, match="each condition needs a finite γ"):
            approve_corrections(proj, by="tester")
    finally:
        proj.release_lock()
    assert cv.read_correction_versions(proj.path) == []


def test_a_missing_bleedthrough_factor_is_named_and_nothing_is_written(
    tmp_path: Path, report: Path
) -> None:
    """A project that opens in GAMMA_REVIEW can have a factor missing (#1761)."""
    path = tmp_path / "s.tether"
    _gamma_store(path, n_mol=24, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12 + [B] * 12)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        _confirm_factors(proj, report, A)
        assert approval_refusal(path) == (
            "each condition needs a confirmed bleedthrough factor "
            "(missing or not confirmed: cond-b)"
        )
        with pytest.raises(RequestRefused, match=r"cannot be approved: .*confirmed: cond-b\)"):
            approve_corrections(proj, by="tester")
        assert cv.read_correction_versions(path) == []
        assert cs.read_correction_transitions(path) == []
        _confirm_factors(proj, report, B)
        assert approve_corrections(proj, by="tester").version == 1
    finally:
        proj.release_lock()


def test_a_record_alpha_the_molecules_do_not_carry_is_named_and_nothing_is_written(
    tmp_path: Path, report: Path
) -> None:
    """A confirmed record of α 0.2 beside molecules that carry α 0.1 (#1795)."""
    proj = _project(tmp_path, report, [A] * 12)
    path = proj.path
    try:
        _confirm_factors(proj, report, A, alpha=0.2)
        refusal = approval_refusal(path)
        assert refusal is not None
        assert refusal.startswith("each molecule needs the α of its condition's confirmed")
        assert "cond-a: its record version 2 has α 0.2" in refusal
        assert refusal.endswith(
            "apply the record's α as a manual α override and run the γ pass again, "
            "or set and confirm a record with the applied α"
        )
        with pytest.raises(RequestRefused, match=r"cannot be approved: each molecule needs the α"):
            approve_corrections(proj, by="tester")
        assert cv.read_correction_versions(path) == []
        assert cs.read_correction_state(path).state is S.GAMMA_REVIEW
        _confirm_factors(proj, report, A, alpha=0.1)
        assert approval_refusal(path) is None
        assert approve_corrections(proj, by="tester").version == 1
    finally:
        proj.release_lock()


def test_an_approval_with_no_frozen_version_cannot_be_applied(project: Project) -> None:
    # An approve event sent by hand names a version that the project does not hold.
    cs.send_event(project, cs.CorrectionEvent.APPROVE, ME, gamma=1.2, factor_version="7")
    assert apply_refusal(project.path) == (
        "the approval froze no correction version that the project holds"
    )
    with pytest.raises(RequestRefused, match="cannot be applied"):
        apply_correction(project, by="tester")


def test_a_failed_write_is_a_failed_command(project: Project, report: Path) -> None:
    with pytest.raises(CommandFailed, match="existing .json file"):  # an unreadable report
        approve_corrections(project, report=report.with_suffix(".txt"), by="tester")
    assert cv.read_correction_versions(project.path) == []
    approve_corrections(project, by="tester")
    with pytest.raises(RequestRefused, match="version 2 is not the approved one, 1"):
        apply_correction(project, version=2, by="tester")
    project.release_lock()
    try:
        with pytest.raises(CommandFailed):  # the lock is not this writer's
            apply_correction(project, by="tester")
    finally:
        project.acquire_lock()
    assert cs.read_correction_state(project.path).state is S.CALIBRATION_APPROVED


def test_a_changed_approved_version_is_named_and_not_applied(project: Project) -> None:
    import h5py

    approve_corrections(project, by="tester")
    with h5py.File(project.path, "r+") as f:
        rows = f["settings"]["correction_versions"][:]
        rows["factors_sha256"][0] = "0" * 64
        f["settings"]["correction_versions"][:] = rows
    refusal = apply_refusal(project.path)
    assert refusal is not None and "correction version 1 do not match" in refusal
    with pytest.raises(RequestRefused, match="do not match their SHA-256"):
        apply_correction(project, by="tester")


def test_a_version_removed_between_the_reads_is_refused(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project file replaced just before the version is read is a refusal, not a ``KeyError``.

    The replacement holds no version, as a copy from before the approval would (#1791).
    """
    import shutil

    before = project.path.with_name("before.tether")
    shutil.copy(project.path, before)
    approve_corrections(project, by="tester")
    real = cv.read_correction_version

    def replaced_then_read(path, version):  # noqa: ANN001, ANN202
        shutil.copy(before, path)
        return real(path, version)

    monkeypatch.setattr(cv, "read_correction_version", replaced_then_read)
    assert apply_refusal(project.path) == (
        "the approval froze no correction version that the project holds"
    )


def test_the_approval_preview_builds_no_frozen_version(
    tmp_path: Path, report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The preview reads the γ as the approval does, without the frozen documents (#1791)."""

    def no_freeze(*args: object, **kwargs: object) -> None:
        raise AssertionError("the approval preview built a frozen version")

    proj = _project(tmp_path, report, [A] * 12 + [B] * 3)  # cond-b is below the minimum
    try:
        monkeypatch.setattr(cv, "_freeze", no_freeze)
        refusal = approval_refusal(proj.path)
        assert refusal is not None and refusal.startswith("each condition needs a finite γ")
        assert "cond-b None" in refusal
        monkeypatch.undo()
    finally:
        proj.release_lock()


def test_the_approval_preview_passes_without_a_frozen_version(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_freeze(*args: object, **kwargs: object) -> None:
        raise AssertionError("the approval preview built a frozen version")

    monkeypatch.setattr(cv, "_freeze", no_freeze)
    assert approval_refusal(project.path) is None


def test_a_re_extraction_after_the_approval_marks_the_approved_version_stale(
    project: Project, report: Path
) -> None:
    """The apply stays allowed, and the read names the marks *finish review* refuses (#1796)."""
    from tether.project import jobs

    path = project.path
    assert approved_version_stale_marks(path) == ()  # no approval yet
    version = approve_corrections(project, report=report, by="tester")
    assert approved_version_stale_marks(path) == ()
    (movie,) = version.trace_generations

    # What a re-extraction of the movie writes (#1284), without extracting it again.
    jobs.mark_stale_in(path, "trace_generation", movie, "gen-new", guards_hold=(7,))
    cs.mark_traces_replaced_in(path, movie_id=movie, generation_id="gen-new")
    assert cs.read_correction_state(path).state is S.CALIBRATION_APPROVED

    marks = approved_version_stale_marks(path)
    assert marks
    assert {(m.node, m.instance) for m in marks} == {("factor_version", "1")}
    assert all(m.upstream_node == "trace_generation" for m in marks)
    assert apply_refusal(path) is None  # G03 and the refusal are unchanged

    apply_correction(project, version=1, by="tester")
    assert approved_version_stale_marks(path) == marks
    refusal = finish_review_refusal(path)
    assert refusal is not None and "factor_version '1' is stale" in refusal


def test_a_new_approval_leaves_the_old_versions_marks_behind(
    project: Project, report: Path
) -> None:
    """The marks of version 1 are not the marks of version 2 (#1796)."""
    from tether.project import jobs
    from tether.project import leakage_factors as lf

    path = project.path
    (movie,) = approve_corrections(project, report=report, by="tester").trace_generations
    jobs.mark_stale_in(path, "trace_generation", movie, "gen-new", guards_hold=(7,))
    cs.mark_traces_replaced_in(path, movie_id=movie, generation_id="gen-new")
    apply_correction(project, by="tester")
    cs.send_event(project, cs.CorrectionEvent.CALIBRATION_EVIDENCE_CHANGES, ME)
    assert lf.calculate_again(project, ME).state is S.GAMMA_REVIEW
    assert approved_version_stale_marks(path)  # still the last approval's: version 1

    assert approve_corrections(project, report=report, by="tester").version == 2
    assert approved_version_stale_marks(path) == ()
