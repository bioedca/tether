# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The review snapshot of "finish review" (#931).

Locks the acceptance criteria of #931 in the Qt-free core:

* finish review is possible only when nothing the review depends on is stale, and the
  refusal says what is missing (#898);
* finish review writes a review snapshot, as additive data: the version of the label set,
  of the windows and of the bleach boundaries, the correction version, who and when;
* after the snapshot the state is ANALYSIS_READY, and an edit of an analysis window, a
  label or a category gives CORRECTED_REVIEW;
* the snapshot records a person or a recipe policy.

The service command and ``tether finish-review`` are locked in
``tests/test_services_review.py`` and ``tests/test_cli_review.py``, the page in
``tests/test_gui_corrected_review.py``. Headless; no frozen oracle or tolerance is touched.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402

from test_correction_versions import (  # noqa: E402, PLC2701
    ME,
    _conditions,
    _confirm_factors,
)
from test_project_gamma import _gamma_store  # noqa: E402, PLC2701
from tether.io.schema import SCHEMA_VERSION, TABLE  # noqa: E402
from tether.project import correction_states as cs  # noqa: E402
from tether.project import correction_versions as cv  # noqa: E402
from tether.project import jobs  # noqa: E402
from tether.project import review_snapshots as rs  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.gamma import compute_gamma  # noqa: E402
from tether.project.lock import LockedError  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "tether" / "project" / "review_snapshots.py"
_QT = ("PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6", "qtpy", "pyqtgraph", "napari")

S = cs.CorrectionState
E = cs.CorrectionEvent
A = "cond-a"


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def corrected_review_project(tmp_path: Path) -> Project:
    """Twelve molecules of one condition, approved and applied: CORRECTED_REVIEW, locked."""
    report = tmp_path / "gamma.json"
    report.write_text('{"gamma": 1.2}', encoding="utf-8")
    path = tmp_path / "r.tether"
    _gamma_store(path, n_mol=12, gamma_true=1.2, alpha=0.1)
    _conditions(path, [A] * 12)
    compute_gamma(path)
    project = Project.open(path)
    project.acquire_lock()
    _confirm_factors(project, report, A)
    cv.approve_correction_version(project, ME)
    cv.apply_correction_version(project, ME)
    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    return project


@pytest.fixture
def project(tmp_path: Path) -> Project:
    proj = corrected_review_project(tmp_path)
    yield proj
    proj.release_lock()


def _keys(path: Path) -> list[str]:
    with h5py.File(path, "r") as f:
        return [_text(k) for k in f["molecules"][TABLE]["molecule_key"]]


def _snapshot_rows(path: Path) -> int:
    with h5py.File(path, "r") as f:
        settings = f["settings"]
        return len(settings["review_snapshots"]) if "review_snapshots" in settings else 0


def test_the_module_imports_no_qt_and_no_gui_module() -> None:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    names = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not {n for n in names if n.split(".")[0] in _QT or n.startswith("tether.gui")}


def test_finish_review_stores_a_snapshot_and_gives_analysis_ready(project: Project) -> None:
    path = project.path
    assert rs.finish_review_refusal(path) is None
    snapshot = rs.finish_review(project, ME)

    assert cs.read_correction_state(path).state is S.ANALYSIS_READY
    assert snapshot.snapshot == 1
    assert snapshot.correction_version == 1
    assert snapshot.n_molecules == 12
    assert snapshot.finished_by == ME
    assert snapshot.finished_at.endswith("+00:00")
    for value in (
        snapshot.snapshot_sha256,
        snapshot.labels_sha256,
        snapshot.windows_sha256,
        snapshot.boundaries_sha256,
    ):
        assert len(value) == 64
    assert rs.read_review_snapshots(path) == [snapshot]
    assert rs.review_snapshot_in_force(path) == snapshot
    last = cs.read_correction_transitions(path)[-1]
    assert last.event is E.FINISH_REVIEW
    assert last.detail["review_snapshot"] == "1"
    assert last.detail["correction_version"] == "1"
    assert last.actor == ME


def test_the_store_stays_additive_and_needs_no_schema_change(project: Project) -> None:
    rs.finish_review(project, ME)
    with h5py.File(project.path, "r") as f:
        assert int(f.attrs["schema_version"]) == SCHEMA_VERSION
        ds = f["settings"]["review_snapshots"]
        assert ds.maxshape == (None,)
        assert ds.dtype == rs.SNAPSHOTS_DTYPE


def test_finish_review_sent_again_returns_the_snapshot_in_force(project: Project) -> None:
    first = rs.finish_review(project, ME)
    assert rs.finish_review(project, ME) == first
    assert _snapshot_rows(project.path) == 1


def test_finish_review_is_refused_outside_corrected_review(tmp_path: Path) -> None:
    report = tmp_path / "gamma.json"
    report.write_text("{}", encoding="utf-8")
    path = tmp_path / "g.tether"
    _gamma_store(path, n_mol=6, gamma_true=1.2, alpha=0.1)
    compute_gamma(path)
    proj = Project.open(path)
    proj.acquire_lock()
    try:
        refusal = rs.finish_review_refusal(path)
        assert refusal is not None
        assert "GAMMA_REVIEW" in refusal and "CORRECTED_REVIEW" in refusal
        with pytest.raises(cs.CorrectionTransitionError, match="GAMMA_REVIEW"):
            rs.finish_review(proj, ME)
        assert _snapshot_rows(path) == 0
    finally:
        proj.release_lock()


def test_a_stale_correction_version_refuses_and_says_what_is_stale(project: Project) -> None:
    path = project.path
    stamp = "2026-12-08T00:00:00+00:00"
    jobs.mark_records_stale_in(
        path,
        [
            jobs.StaleMark(
                node="correction_version",
                instance="1",
                edge=8,
                upstream_node="trace_generation",
                upstream_instance="movie-0",
                edited_node="trace_generation",
                edited_instance="movie-0",
                event="New trace generation",
                timestamp=stamp,
            )
        ],
    )
    refusal = rs.finish_review_refusal(path)
    assert refusal is not None
    assert "stale" in refusal and "correction_version" in refusal
    with pytest.raises(cs.CorrectionGuardError, match="stale"):
        rs.finish_review(project, ME)
    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    assert _snapshot_rows(path) == 0


def test_a_correction_pass_since_the_application_refuses(project: Project) -> None:
    """The log still names the applied version, but a correction pass replaced its stamp."""
    from tether.project.correct import compute_corrected_fret  # noqa: PLC0415

    path = project.path
    compute_corrected_fret(path)
    assert cv.applied_correction_version(path) is None
    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    refusal = rs.finish_review_refusal(path)
    assert refusal is not None
    assert "no longer makes the corrected E" in refusal
    with pytest.raises(cs.CorrectionGuardError, match="no longer makes"):
        rs.finish_review(project, ME)
    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    assert _snapshot_rows(path) == 0


def test_an_unlocked_project_is_refused_and_nothing_is_written(project: Project) -> None:
    project.release_lock()
    try:
        with pytest.raises(LockedError):
            rs.finish_review(project, ME)
        assert _snapshot_rows(project.path) == 0
        assert cs.read_correction_state(project.path).state is S.CORRECTED_REVIEW
    finally:
        project.acquire_lock()


def test_a_recipe_policy_is_recorded_as_who_finished(project: Project) -> None:
    policy = cs.Actor.policy("finish the review when every dependency is current")
    snapshot = rs.finish_review(project, policy)
    assert snapshot.finished_by == policy
    assert cs.read_correction_transitions(project.path)[-1].actor == policy


def test_a_window_edit_gives_corrected_review_and_keeps_the_snapshot(project: Project) -> None:
    path = project.path
    first = rs.finish_review(project, ME)
    key = _keys(path)[0]
    project.set_analysis_window(key, 2, 30, labeler="tester")

    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    assert rs.review_snapshot_in_force(path) is None
    assert rs.read_review_snapshots(path) == [first]

    second = rs.finish_review(project, ME)
    assert second.snapshot == 2
    assert second.windows_sha256 != first.windows_sha256
    assert second.labels_sha256 == first.labels_sha256
    assert second.boundaries_sha256 == first.boundaries_sha256
    assert second.snapshot_sha256 != first.snapshot_sha256


@pytest.mark.parametrize("edit", ["accept", "reject"])
def test_a_label_edit_gives_corrected_review(project: Project, edit: str) -> None:
    path = project.path
    first = rs.finish_review(project, ME)
    key = _keys(path)[0]
    getattr(project, edit)(key, labeler="tester")

    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    last = cs.read_correction_transitions(path)[-1]
    assert last.event is E.EDIT_WINDOWS_OR_CURATION
    assert last.actor == cs.Actor.person("tester")
    assert key in last.detail["note"]
    second = rs.finish_review(project, ME)
    assert second.labels_sha256 != first.labels_sha256
    assert second.windows_sha256 == first.windows_sha256


def test_a_label_that_does_not_change_leaves_the_review_finished(project: Project) -> None:
    path = project.path
    key = _keys(path)[0]
    project.accept(key, labeler="tester")
    rs.finish_review(project, ME)
    project.accept(key, labeler="tester")  # already accepted: the label set is the same
    assert cs.read_correction_state(path).state is S.ANALYSIS_READY


def test_a_category_edit_gives_corrected_review(project: Project) -> None:
    path = project.path
    with h5py.File(path, "r+") as f:  # a category given before the review
        table = f["molecules"][TABLE][:]
        table["category"][0] = "bright"
        f["molecules"][TABLE][:] = table
    first = rs.finish_review(project, ME)
    project.clear_category(_keys(path)[0], labeler="tester")

    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
    assert cs.read_correction_transitions(path)[-1].event is E.EDIT_WINDOWS_OR_CURATION
    second = rs.finish_review(project, ME)
    assert second.labels_sha256 != first.labels_sha256


def test_an_edit_before_the_review_is_finished_writes_no_transition(project: Project) -> None:
    path = project.path
    n = len(cs.read_correction_transitions(path))
    project.reject(_keys(path)[0], labeler="tester")
    assert len(cs.read_correction_transitions(path)) == n
    assert cs.read_correction_state(path).state is S.CORRECTED_REVIEW
