# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The person events of G03: the end of the initial curation (#2760), and the way back (#1840).

*finish initial curation* is allowed in APPARENT_REVIEW only. While molecules are undecided it
needs the caller's word, and the count is that of the movies ``tether status`` counts as still
in curation.

*calibration evidence changes* is allowed in CORRECTED_REVIEW only while a version the review
depends on is stale, and *calculate again* in CALIBRATION_STALE. Each refusal says why with
no lock, a refused command writes nothing, and a failed write is ``CommandFailed``. The whole
way back ends in a new version whose review can be finished. Headless; runs in the base CI
matrix.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402

from test_correction_states import _drive  # noqa: E402, PLC2701
from test_correction_versions import ME, A, _conditions, _confirm_factors  # noqa: E402
from test_curation_finishes import _store  # noqa: E402, PLC2701
from test_project_gamma import _gamma_store  # noqa: E402, PLC2701
from test_review_snapshots import corrected_review_project  # noqa: E402, PLC2701
from tether import services  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import correction_versions as cv  # noqa: E402
from tether.project import curation_finishes as cf  # noqa: E402
from tether.project import jobs  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.project.readiness import read_project_readiness  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402
from tether.services.correction_events import (  # noqa: E402
    CalculateAgainRequest,
    CalibrationChangedRequest,
    FinishInitialCurationRequest,
    UndecidedCount,
    calculate_again_refusal,
    calibration_changed_refusal,
    finish_initial_curation,
    finish_initial_curation_refusal,
    initial_curation_undecided,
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


def decide_all(path: Path) -> None:
    """Accept every undecided molecule of the project at ``path``."""
    with h5py.File(path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["curation_label"][table["curation_label"] == 0] = 1
        f["molecules"]["table"][:] = table


@pytest.fixture
def uncurated(tmp_path: Path) -> Project:
    """Six molecules in two movies, two undecided in each, in APPARENT_REVIEW, locked."""
    project = Project.open(_store(tmp_path)[0])
    project.acquire_lock()
    yield project
    project.release_lock()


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


# --- the end of the initial curation (#2760) ------------------------------------------------------


def test_the_event_records_who_when_and_the_undecided_and_changes_no_label(
    uncurated: Project,
) -> None:
    path = uncurated.path
    before = cf.movie_curation(path)
    start = datetime.now(UTC)
    result = finish_initial_curation(uncurated, allow_undecided=True, by="A. Curator")
    assert (result.state, result.by) == ("BLEEDTHROUGH_REQUIRED", "A. Curator")
    assert result.undecided == UndecidedCount(4, 2)
    (row,) = cs.read_correction_transitions(path)
    assert (row.from_state, row.to_state) == (S.APPARENT_REVIEW, S.BLEEDTHROUGH_REQUIRED)
    assert row.event is cs.CorrectionEvent.FINISH_INITIAL_CURATION
    assert (row.actor.by, row.actor.name) == ("person", "A. Curator")
    assert start <= datetime.fromisoformat(row.timestamp) <= datetime.now(UTC)
    assert row.detail["note"] == "4 molecules in 2 movies are undecided"
    assert cf.movie_curation(path) == before
    # Finish curation keeps its own record: none is written here (ADR-0171).
    assert cf.read_curation_finishes(path) == []


def test_undecided_molecules_need_the_word_of_the_caller(uncurated: Project) -> None:
    for send in (
        lambda: finish_initial_curation(uncurated, by="A"),
        lambda: services.command("correct finish-initial-curation").run(
            FinishInitialCurationRequest(project=str(uncurated.path), by="A")
        ),
    ):
        with pytest.raises(RequestRefused) as refused:
            send()
        assert "4 molecules in 2 movies are undecided" in str(refused.value)
        assert "cannot be undone" in str(refused.value)
        assert "--allow-undecided" in str(refused.value)
    assert _rows(uncurated.path) == 0

    decide_all(uncurated.path)
    result = finish_initial_curation(uncurated, by="A")
    assert result.undecided == UndecidedCount(0, 0)
    assert "note" not in cs.read_correction_state(uncurated.path).last.detail


def test_the_count_is_that_of_the_movies_still_in_curation(uncurated: Project) -> None:
    path = uncurated.path

    def in_curation() -> int:
        """The number that ``tether status`` prints for the movies still in curation."""
        detail = read_project_readiness(path).stage("curation").detail
        return int(detail.split("; ")[-1].split(" undecided in movies")[0])

    assert initial_curation_undecided(path) == UndecidedCount(4, 2)
    cf.finish_curation(uncurated, "mov-1", cf.Undecided.LEAVE_OUT, ME)
    assert initial_curation_undecided(path) == UndecidedCount(in_curation(), 1)
    assert initial_curation_undecided(path).text == "2 molecules in 1 movie are undecided"
    cf.finish_curation(uncurated, "mov-2", cf.Undecided.KEEP, ME)
    assert initial_curation_undecided(path) == UndecidedCount(0, 0)
    cf.reopen_curation(uncurated, "mov-1", ME)
    assert initial_curation_undecided(path) == UndecidedCount(in_curation(), 1)
    assert UndecidedCount(1, 1).text == "1 molecule in 1 movie is undecided"


@pytest.mark.parametrize("state", [s for s in S if s is not S.APPARENT_REVIEW])
def test_the_event_is_refused_in_each_other_state(
    uncurated: Project, state: cs.CorrectionState
) -> None:
    _drive(uncurated, state)
    before = _rows(uncurated.path)
    assert state.value in finish_initial_curation_refusal(uncurated.path)
    with pytest.raises(RequestRefused, match=f"cannot be finished: .* is {state.value}, "):
        finish_initial_curation(uncurated, allow_undecided=True, by="A")
    assert _rows(uncurated.path) == before


def test_a_project_with_no_molecules_has_no_curation_to_finish(tmp_path: Path) -> None:
    project = Project.create(tmp_path / "empty.tether")
    with project.write_lock(), pytest.raises(RequestRefused, match="no molecules yet"):
        finish_initial_curation(project, allow_undecided=True, by="A")
    assert _rows(project.path) == 0


def test_a_failed_finish_of_the_initial_curation_writes_nothing(uncurated: Project) -> None:
    def broken() -> None:
        raise OSError("the lock moved")

    with pytest.raises(CommandFailed, match="the lock moved"):
        finish_initial_curation(uncurated, allow_undecided=True, by="A", write_guard=broken)
    with pytest.raises(RequestRefused, match="the person who sends it"):
        finish_initial_curation(uncurated, allow_undecided=True, by=" ")
    assert _rows(uncurated.path) == 0
