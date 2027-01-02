# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""**The halves are swapped…** in a real window (#1953), headless.

The entry of the Curation menu extracts the selected molecule's movie again with its donor half
and its acceptor half exchanged. Each test runs on a real extraction of a small synthetic movie:

* after the question, the window shows the new generation and its reconciliation;
* the question names the movie and what becomes stale, and **Cancel** changes nothing;
* a read-only project, a running task and a missing movie file each refuse it, with the reason;
* a failure and a cancel each leave the project as it was, and say so;
* **Confirm all carried** says that the matches are proposed, and asks first.

``tests/test_generation_exchange.py`` tests what the new generation holds.
"""

from __future__ import annotations

import importlib.util
import sys
import threading
import time

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

from _gui_harness import SectionShells  # noqa: E402
from test_extract_into_open_project import _hold_after  # noqa: E402, PLC2701
from test_project_append import _no_stage_left, _project_with_a, _read  # noqa: E402, PLC2701
from tether.io.generations import read_generation  # noqa: E402
from tether.project import labels, lock  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

_MOVIE = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif"


@pytest.fixture
def asked(monkeypatch) -> list[str]:
    """The movie name of each question; the answer is always to go on."""
    from tether.gui import extraction
    from tether.gui import shell as shell_mod

    names: list[str] = []

    def ask(_parent, movie_name: str) -> bool:
        names.append(movie_name)
        return True

    monkeypatch.setattr(extraction, "_ask_swapped_halves", ask)
    monkeypatch.setattr(shell_mod, "_movie_panel_unavailable", lambda: "no viewer in this test")
    return names


def _movie_id(project) -> str:
    return _read(project)["movies"]["movie_id"][0].decode()


def _said(shell) -> str:
    return shell.messages.latest.text


def _movie(shell):
    return shell._project_movies[0]


def _start(shell, **kwargs) -> bool:
    from tether.gui.extraction import correct_swapped_halves

    seams = {"publish": shell.publish_extraction, "status": shell._status}
    return correct_swapped_halves(shell.project_path, _movie(shell), **seams, **kwargs)


def _wait(qtbot, shell) -> None:
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=30_000)


def test_the_window_shows_the_new_generation_and_its_reconciliation(
    section_shell, qtbot, tmp_path, asked
) -> None:
    project = _project_with_a(tmp_path)
    movie_id = _movie_id(project)
    before = read_generation(project, movie_id)
    key = before.molecules["molecule_key"][0].decode()
    labels.accept(project, key, labeler="curator")
    shell = section_shell("curate", project=project)
    n = shell.molecule_list.count()

    assert _start(shell) is True
    _wait(qtbot, shell)

    assert asked == [_MOVIE]
    assert _said(shell).startswith(
        f"Halves exchanged. Extracted {_MOVIE} again in experiment.tether: {n} molecule(s) "
        "carried with their labels, 0 new, 0 lost"
    )
    assert shell.molecule_list.count() == n
    assert shell.generation_page is not None
    new = read_generation(project, movie_id)
    assert new.generation.generation == 2
    assert new.movie["donor_crop"].tolist() == before.movie["acceptor_crop"].tolist()
    label = {row["molecule_key"].decode(): int(row["curation_label"]) for row in new.molecules}
    assert label[key] == labels.CurationLabel.ACCEPT
    # The settings of the new generation are the ones that the next exchange starts from.
    assert _start(shell) is True
    _wait(qtbot, shell)
    again = read_generation(project, movie_id).movie
    assert again["donor_crop"].tolist() == before.movie["donor_crop"].tolist()


def test_the_question_names_the_movie_and_what_becomes_stale(qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.extraction import swapped_halves_question

    box, again = swapped_halves_question(None, "<b>day 3</b>.tif")
    qtbot.addWidget(box)
    if sys.platform != "darwin":  # Qt gives a message box no title on macOS
        assert box.windowTitle() == "The halves are swapped"
    assert box.text() == "Extract <b>day 3</b>.tif again with its two halves exchanged?"
    assert "become stale: each idealization" in box.informativeText()
    assert "corrections of this movie" in box.informativeText()
    cancel = box.button(QtWidgets.QMessageBox.StandardButton.Cancel)
    assert box.defaultButton() is cancel and box.escapeButton() is cancel
    assert again.text() == "Extract again"


def test_confirm_all_carried_says_that_the_matches_are_proposed(
    section_shell, qtbot, tmp_path, asked, monkeypatch
) -> None:
    """A label can be on a neighbor after an exchange, so a click never confirms all at once."""
    from tether.gui import generation_reconcile
    from tether.io.generations import carried_molecule_keys

    shell = section_shell("curate", project=_project_with_a(tmp_path))
    assert _start(shell) is True
    _wait(qtbot, shell)
    page, project = shell.generation_page, shell.project_path
    waiting = page.waiting_keys()
    assert waiting and carried_molecule_keys(project) == set(waiting)
    answers, counts = [False, True], []

    def ask(_parent, n_waiting: int) -> bool:
        counts.append(n_waiting)
        return answers.pop(0)

    monkeypatch.setattr(generation_reconcile, "_ask_confirm_all", ask)
    page._confirm_all_button.click()
    assert page.status_text == "Nothing was confirmed."
    assert carried_molecule_keys(project) == set(waiting)
    page._confirm_all_button.click()
    assert carried_molecule_keys(project) == set() and page.waiting_keys() == []
    assert counts == [len(waiting)] * 2
    assert page.ask_confirm_all() is None and len(counts) == 2  # nothing waits: no question


def test_the_question_of_confirm_all_carried(qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.generation_reconcile import confirm_all_question

    box, confirm = confirm_all_question(None, 32)
    qtbot.addWidget(box)
    assert box.text() == "Confirm all 32 carried molecule(s) without a check of each one?"
    more = box.informativeText()
    assert "proposed matches, not verified molecule identities" in more
    assert "In a dense field, confirm the molecules one by one" in more
    cancel = box.button(QtWidgets.QMessageBox.StandardButton.Cancel)
    assert box.defaultButton() is cancel and box.escapeButton() is cancel
    assert confirm.text() == "Confirm all"


def test_cancel_changes_nothing(section_shell, tmp_path, asked) -> None:
    shell = section_shell("curate", project=_project_with_a(tmp_path))
    before = shell.project_path.read_bytes()
    assert _start(shell, ask=lambda *_args: False) is False
    assert not shell.is_idealizing
    assert shell.project_path.read_bytes() == before


def test_a_moved_movie_file_is_refused_with_the_steps_that_find_it(
    section_shell, qtbot, tmp_path, asked
) -> None:
    """The steps of the refusal are taken here, one by one, up to the question."""
    refused = f"Extraction with the halves exchanged unavailable: {_MOVIE}: file missing. If it "
    shell = section_shell("curate", project=_project_with_a(tmp_path))
    moved = (tmp_path / _MOVIE).rename(tmp_path / "moved.tif")
    assert _start(shell) is False
    assert _said(shell) == refused + "moved, open the project again, then choose Locate movie…"
    assert not shell.unavailable_movies()  # so Locate movie… has nothing to offer yet

    shell.load_project(shell.project_path)
    assert _start(shell) is False
    assert _said(shell) == refused + "moved, choose Locate movie…"
    assert not asked
    assert shell.locate_movie(_movie(shell).movie_id, moved)
    qtbot.waitUntil(lambda: not shell.unavailable_movies(), timeout=30_000)
    assert _start(shell, ask=lambda _parent, name: asked.append(name)) is False
    assert asked == [_MOVIE]


def test_a_failure_leaves_the_project_as_it_was_and_says_why(
    section_shell, qtbot, tmp_path, asked
) -> None:
    shell = section_shell("curate", project=_project_with_a(tmp_path))
    before = shell.project_path.read_bytes()
    with (tmp_path / _MOVIE).open("ab") as f:
        f.write(b"other content")
    assert _start(shell) is True
    _wait(qtbot, shell)
    said = _said(shell)
    assert said.startswith(f"Extraction with the halves exchanged failed: {_MOVIE} is not the file")
    assert said.endswith("(experiment.tether is as it was)")
    assert shell.project_path.read_bytes() == before


def test_a_cancel_from_the_status_bar_leaves_the_project_as_it_was(
    section_shell, qtbot, tmp_path, asked, monkeypatch
) -> None:
    from tether.gui.tasks import TaskState

    shell = section_shell("curate", project=_project_with_a(tmp_path))
    before, movie_id = shell.project_path.read_bytes(), _movie_id(shell.project_path)
    written, go = _hold_after(monkeypatch, "write_generation")  # the staged copy is written
    assert _start(shell) is True
    try:
        qtbot.waitUntil(written.is_set, timeout=20_000)
        (job,) = shell.jobs.running
        assert job.progress_text() == "8 of 9"
        shell._busy_indicator.cancel_button.click()
        assert shell.is_idealizing
    finally:
        go.set()
    _wait(qtbot, shell)
    line = "Extraction with the halves exchanged cancelled: experiment.tether is as it was"
    assert _said(shell) == line
    assert job.state is TaskState.CANCELLED
    assert shell.project_path.read_bytes() == before
    _no_stage_left(shell.project_path)
    assert shell.generation_page is None
    # The session writes on, and the same action works now.
    assert _start(shell) is True
    _wait(qtbot, shell)
    assert read_generation(shell.project_path, movie_id).generation.generation == 2


def test_a_window_that_closes_during_the_run_cancels_it(
    section_shell, qtbot, tmp_path, asked, monkeypatch
) -> None:
    """The project is as it was, and stays locked until the work has ended (#2585)."""
    from tether.gui.tasks import TaskCancelled

    shell = section_shell("curate", project=_project_with_a(tmp_path))
    path = shell.project_path
    before = path.read_bytes()
    extracted, go = _hold_after(monkeypatch, "_run_pipeline")
    assert _start(shell) is True
    future = shell._idealize_future
    try:
        qtbot.waitUntil(extracted.is_set, timeout=20_000)
        shell.close()
        assert not future.done()
        assert lock.read_lock(path) is not None  # held until the work has ended
    finally:
        go.set()
    with pytest.raises(TaskCancelled):
        future.result(timeout=20)
    qtbot.waitUntil(lambda: lock.read_lock(path) is None, timeout=10_000)
    assert path.read_bytes() == before
    _no_stage_left(path)


def test_the_harness_waits_for_a_claim_that_goes_after_the_lock_file(
    section_shell, qtbot, tmp_path, asked, monkeypatch
) -> None:
    """The release after the work is on another thread, in two steps (#2787)."""
    from tether.project import Project

    shell = section_shell("curate", project=_project_with_a(tmp_path))
    extracted, go = _hold_after(monkeypatch, "_run_pipeline")
    release, deleted = Project.release_lock, threading.Event()

    def release_then_wait(project) -> bool:
        released = release(project)
        deleted.set()
        time.sleep(0.3)  # the lock file is gone, and the window still holds its claim
        return released

    monkeypatch.setattr(Project, "release_lock", release_then_wait)
    assert _start(shell) is True
    try:
        qtbot.waitUntil(extracted.is_set, timeout=20_000)
        shell.close()
    finally:
        go.set()
    assert deleted.wait(20)
    section_shell.close(shell)
    assert not shell.holds_project_claim


def test_the_harness_fails_when_a_window_keeps_its_claim(qtbot, tmp_path, monkeypatch) -> None:
    from tether.gui import shell as shell_mod

    shells = SectionShells(qtbot, tmp_path, lock_timeout_ms=50)
    shell = shells("analyze")
    key, release = shell._claimed_project_key, shell_mod._release_gui_project
    try:
        with pytest.raises(AssertionError, match="still holds its project claim"):
            shells._check_released(shell, [])
        # The window forgets its claim, and the entry of the registry stays.
        monkeypatch.setattr(shell_mod, "_release_gui_project", lambda _key, _token: None)
        with pytest.raises(AssertionError, match="still an owner in _GUI_PROJECT_OWNERS"):
            shells.close(shell)
    finally:
        release(key, shell._project_owner_token)
    shells.close_all()


def test_the_menu_entry_acts_on_the_movie_of_the_selected_molecule(
    section_shell, qtbot, tmp_path, asked
) -> None:
    shell = section_shell("curate", project=_project_with_a(tmp_path))
    entry = shell._act_swapped_halves
    assert entry.text() == "The halves are swapped…" and entry.isEnabled()
    entry.trigger()
    _wait(qtbot, shell)
    assert asked == [_MOVIE]
    assert _said(shell).startswith("Halves exchanged. ")
    bare = section_shell("curate", project=False)
    assert not bare._act_swapped_halves.isEnabled()
    assert bare.correct_swapped_halves() is False


def test_a_read_only_project_and_a_running_task_refuse_it(
    section_shell, qtbot, tmp_path, asked
) -> None:
    project = _project_with_a(tmp_path)
    shell = section_shell("curate", project=project)
    before = project.read_bytes()
    go = threading.Event()
    try:
        assert shell.publish_extraction("Another task", lambda _guard: go.wait(20) and 1 / 0, str)
        assert shell.correct_swapped_halves() is False
        assert "a background task is running; wait for it to finish" in _said(shell)
    finally:
        go.set()
        _wait(qtbot, shell)
    other = lock.LockIdentity(user="other", host="far", pid=4242)
    taken, _ = lock.steal_lock(project, identity=other)
    assert shell.correct_swapped_halves() is False
    assert _said(shell).startswith("The halves are swapped unavailable: project is read-only: ")
    assert not asked
    assert project.read_bytes() == before
    lock.release(project, taken)
