# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrected review page and its **Finish review** (#931), headless with ``pytest-qt``.

Locks the window's side of #931: the page shows where the review stands; **Finish review**
is enabled only when nothing the review depends on is stale and otherwise says what is
missing (#898); a click stores the review snapshot and the project is ANALYSIS_READY; an
edit of a label then returns it to CORRECTED_REVIEW.
"""

from __future__ import annotations

import importlib.util

import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]


@pytest.fixture
def shell(qapp, qtbot, tmp_path):
    from tether.gui.shell import TetherShell

    s = TetherShell(preferences_file=tmp_path / "user" / "preferences.json")
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _corrected_review(tmp_path):
    from test_review_snapshots import corrected_review_project  # noqa: PLC2701

    project = corrected_review_project(tmp_path)
    project.release_lock()
    return project.path


def _state(path) -> str:
    from tether.project.correction_states import read_correction_state

    return read_correction_state(path).state.value


def test_the_text_needs_no_qt_and_names_the_state_and_the_snapshot() -> None:
    from tether.gui.corrected_review import review_text
    from tether.project.correction_states import Actor
    from tether.project.review_snapshots import ReviewSnapshot
    from tether.services.review import ReviewStatus

    assert review_text(None) == "No project is open."
    text = review_text(ReviewStatus("CORRECTED_REVIEW", None, None, None))
    assert "CORRECTED_REVIEW" in text and "No review snapshot yet." in text
    snapshot = ReviewSnapshot(
        3,
        "project",
        "a" * 64,
        2,
        "b" * 64,
        "c" * 64,
        "d" * 64,
        12,
        Actor.policy("finish when current"),
        "2026-12-08T07:00:00+00:00",
        "1.0",
    )
    text = review_text(ReviewStatus("ANALYSIS_READY", "done", snapshot, snapshot))
    assert "Review snapshot 3: correction version 2, 12 molecules" in text
    assert "the policy “finish when current”" in text
    text = review_text(ReviewStatus("CORRECTED_REVIEW", None, None, snapshot))
    assert "Last review snapshot 3" in text


def test_finish_review_stores_the_snapshot_and_a_label_edit_returns_to_review(
    shell, tmp_path
) -> None:
    from tether.gui.corrected_review import FINISH_TEXT
    from tether.project.review_snapshots import review_snapshot_in_force

    path = _corrected_review(tmp_path)
    assert shell.load_project(path) is not None
    page = shell.review_page
    assert page is not None
    button = page.finish_button
    assert button.text() == FINISH_TEXT
    assert button.isEnabled(), button.toolTip()
    assert "CORRECTED_REVIEW" in page.status_label.text()

    shell.set_curator_name("Rev Iewer")
    assert shell.finish_review(), shell.messages.latest.text
    assert _state(path) == "ANALYSIS_READY"
    snapshot = review_snapshot_in_force(path)
    assert snapshot is not None and snapshot.finished_by.name == "Rev Iewer"
    assert "Review snapshot 1" in page.status_label.text()
    assert not button.isEnabled()
    assert "ANALYSIS_READY" in button.toolTip()

    # An edit of a label, through the project handle the window writes with, returns the
    # project to the review.
    import h5py

    with h5py.File(path, "r") as f:
        first = f["molecules"]["table"]["molecule_key"][0]
    first = first.decode() if isinstance(first, bytes) else str(first)
    shell.curation_project.reject(first, labeler="Rev Iewer")
    shell.refresh_readiness()
    assert _state(path) == "CORRECTED_REVIEW"
    assert button.isEnabled(), button.toolTip()
    assert "Last review snapshot 1" in page.status_label.text()


def test_a_disabled_finish_review_says_what_is_stale(shell, tmp_path) -> None:
    from tether.project import jobs

    path = _corrected_review(tmp_path)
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
                timestamp="2026-12-08T00:00:00+00:00",
            )
        ],
    )
    assert shell.load_project(path) is not None
    button = shell.review_page.finish_button
    assert not button.isEnabled()
    assert "stale" in button.toolTip() and "correction_version" in button.toolTip()
    assert not shell.finish_review()
    assert "Finish review unavailable" in shell.messages.latest.text
    assert _state(path) == "CORRECTED_REVIEW"


def test_finish_review_before_the_review_is_refused(shell, tmp_path) -> None:
    from test_shell_corrections import _store  # noqa: PLC2701

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    button = shell.review_page.finish_button
    assert not button.isEnabled()
    assert "GAMMA_REVIEW" in button.toolTip()
    assert "GAMMA_REVIEW" in shell.review_page.status_label.text()


def test_the_corrected_review_dock_does_not_widen_the_smallest_window(shell) -> None:
    """It sits below the Browser: a dock of its own beside the traces widened the window
    past what a small screen holds, and a restored layout was cut to the screen (#931)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    shell.window.show()
    page = shell.review_page
    assert page is not None
    dock = page.widget.parentWidget()
    while dock is not None and not isinstance(dock, QtWidgets.QDockWidget):
        dock = dock.parentWidget()
    assert dock is not None and dock.isVisible()
    left = QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
    assert shell.window.dockWidgetArea(dock) == left
    with_dock = shell.window.minimumSizeHint().width()
    dock.hide()
    without_dock = shell.window.minimumSizeHint().width()
    assert with_dock <= without_dock


def test_the_page_does_not_read_the_store_while_a_task_runs(shell, tmp_path, monkeypatch) -> None:
    """A project fit or correction pass may hold the file open: the page waits (#931)."""
    from tether.gui.task_service import TaskService
    from tether.services import review

    path = _corrected_review(tmp_path)
    assert shell.load_project(path) is not None
    page = shell.review_page
    assert page is not None
    shown = page.status_label.text()
    reads: list[object] = []
    monkeypatch.setattr(review, "review_status", lambda p: reads.append(p))
    monkeypatch.setattr(TaskService, "busy", property(lambda _self: True))
    shell._sync_review_page()
    assert reads == []
    assert page.status_label.text() == shown
