# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The way back from a stale correction version: two person events of G03 (#1840).

*calibration evidence changes* is allowed in CORRECTED_REVIEW only while a version the review
depends on is stale, and *calculate again* in CALIBRATION_STALE. Each refusal says why with
no lock, a refused command writes nothing, and a failed write is ``CommandFailed``. The whole
way back ends in a new version whose review can be finished. Headless; runs in the base CI
matrix.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

from test_correction_versions import ME, A, _conditions, _confirm_factors  # noqa: E402
from test_project_gamma import _gamma_store  # noqa: E402, PLC2701
from test_review_snapshots import corrected_review_project  # noqa: E402, PLC2701
from tether import services  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import correction_versions as cv  # noqa: E402
from tether.project import jobs  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402
from tether.services.correction_events import (  # noqa: E402
    CalculateAgainRequest,
    CalibrationChangedRequest,
    calculate_again_refusal,
    calibration_changed_refusal,
    recalculate,
    review_stale_dependency,
    send_calibration_changed,
)
from tether.services.correction_versions import apply_correction, approve_corrections  # noqa: E402
from tether.services.review import finish_review_refusal  # noqa: E402

S = cs.CorrectionState


def approved_project(tmp_path: Path, *, stale: bool) -> Project:
    """Twelve molecules approved, not applied (CALIBRATION_APPROVED), locked.

    With ``stale``, a re-extraction of the movie marked the approved version stale (#1284).
    """
    report = tmp_path / "gamma.json"
    report.write_text(json.dumps({"gamma": 1.2}), encoding="utf-8")
    path = tmp_path / "w.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    project = Project.open(path)
    project.acquire_lock()
    _confirm_factors(project, report, A)
    (movie,) = cv.approve_correction_version(project, ME).trace_generations
    if stale:
        jobs.mark_stale_in(path, "trace_generation", movie, "gen-new", guards_hold=(7,))
        cs.mark_traces_replaced_in(path, movie_id=movie, generation_id="gen-new")
    return project


def stale_applied_project(tmp_path: Path) -> Project:
    """The stale approved version applied: CORRECTED_REVIEW with a stale review, locked."""
    project = approved_project(tmp_path, stale=True)
    apply_correction(project, by="tester")
    assert cs.read_correction_state(project.path).state is S.CORRECTED_REVIEW
    return project


def _rows(path: Path) -> int:
    return len(cs.read_correction_transitions(path))


@pytest.fixture
def stale(tmp_path: Path) -> Project:
    project = stale_applied_project(tmp_path)
    yield project
    project.release_lock()


def test_the_way_back_ends_in_a_new_version_whose_review_can_finish(
    stale: Project, tmp_path: Path
) -> None:
    path = stale.path
    assert "factor_version '1' is stale" in finish_review_refusal(path)
    assert "factor_version '1' is stale" in review_stale_dependency(path)
    assert calibration_changed_refusal(path) is None
    assert "CORRECTED_REVIEW" in calculate_again_refusal(path)

    changed = send_calibration_changed(stale, by="tester")
    assert changed.state == "CALIBRATION_STALE"
    assert "factor_version '1' is stale" in changed.reason
    last = cs.read_correction_state(path).last
    assert last.event is cs.CorrectionEvent.CALIBRATION_EVIDENCE_CHANGES
    assert (last.actor.by, last.actor.name) == ("person", "tester")
    assert "factor_version '1' is stale" in last.detail["note"]
    assert review_stale_dependency(path) is None  # no longer CORRECTED_REVIEW
    assert "CALIBRATION_STALE" in calibration_changed_refusal(path)
    assert calculate_again_refusal(path) is None

    again = recalculate(stale, by="tester")
    assert again.state == "GAMMA_REVIEW"
    assert "confirmed bleedthrough factors" in again.note
    last = cs.read_correction_state(path).last
    assert last.event is cs.CorrectionEvent.RECALCULATE
    assert (last.actor.by, last.actor.name) == ("person", "tester")
    assert "GAMMA_REVIEW" in calculate_again_refusal(path)

    assert approve_corrections(stale, report=tmp_path / "gamma.json", by="tester").version == 2
    apply_correction(stale, by="tester")
    assert finish_review_refusal(path) is None
    assert "no version that the review depends on is stale" in calibration_changed_refusal(path)


def test_evidence_changed_is_refused_while_the_review_is_current(tmp_path: Path) -> None:
    project = corrected_review_project(tmp_path)
    try:
        path = project.path
        assert finish_review_refusal(path) is None
        assert review_stale_dependency(path) is None
        why = calibration_changed_refusal(path)
        assert "no version that the review depends on is stale" in why
        before = _rows(path)
        with pytest.raises(RequestRefused, match="calibration evidence changes cannot be sent"):
            send_calibration_changed(project, by="tester")
        assert _rows(path) == before
        assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    finally:
        project.release_lock()


def test_each_event_is_refused_outside_its_state(tmp_path: Path) -> None:
    project = approved_project(tmp_path, stale=True)
    try:
        path = project.path
        before = _rows(path)
        assert "CALIBRATION_APPROVED" in calibration_changed_refusal(path)
        assert "CALIBRATION_APPROVED" in calculate_again_refusal(path)
        with pytest.raises(RequestRefused, match="CALIBRATION_APPROVED"):
            send_calibration_changed(project, by="tester")
        with pytest.raises(RequestRefused, match="calculated again"):
            recalculate(project, by="tester")
        assert _rows(path) == before
    finally:
        project.release_lock()


def test_a_failed_write_is_a_failed_command_and_writes_nothing(stale: Project) -> None:
    path = stale.path
    before = _rows(path)

    def broken() -> None:
        raise OSError("the lock moved")

    with pytest.raises(CommandFailed, match="the lock moved"):
        send_calibration_changed(stale, by="tester", write_guard=broken)
    assert _rows(path) == before
    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW

    send_calibration_changed(stale, by="tester")
    with pytest.raises(CommandFailed, match="the lock moved"):
        recalculate(stale, by="tester", write_guard=broken)
    assert cs.read_correction_state(path).state is S.CALIBRATION_STALE


def test_a_blank_name_is_refused_before_any_write(stale: Project) -> None:
    before = _rows(stale.path)
    with pytest.raises(RequestRefused, match="the person who sends it"):
        send_calibration_changed(stale, by="  ")
    assert _rows(stale.path) == before


def test_the_registered_commands_take_and_release_the_lock(tmp_path: Path) -> None:
    project = stale_applied_project(tmp_path)
    project.release_lock()
    path = str(project.path)

    changed = services.run(CalibrationChangedRequest(project=path, by="A. Curator"))
    assert changed.state == "CALIBRATION_STALE"
    with pytest.raises(RequestRefused, match="CALIBRATION_STALE"):
        services.run(CalibrationChangedRequest(project=path, by="A. Curator"))
    again = services.run(CalculateAgainRequest(project=path, by="A. Curator"))
    assert again.state == "GAMMA_REVIEW"
    assert cs.read_correction_state(path).last.actor.name == "A. Curator"
    # Each command released the lock: the project opens and locks again.
    reopened = Project.open(path)
    reopened.acquire_lock()
    reopened.release_lock()


def test_a_missing_project_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RequestRefused, match="cannot open"):
        services.run(CalculateAgainRequest(project=str(tmp_path / "absent.tether")))
