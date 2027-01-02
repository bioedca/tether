# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Extract… adds a movie to the project that the window has open (#352), headless.

Each test runs the real extraction of a small synthetic movie from the extraction page of a
real window, and reads the store after it:

* the molecule list and the Analyze plots show the grown project;
* the window owns the file that is at the project's path after the publish, and no other
  window of the process can claim that path during the publish or after it;
* a session lock lost during the run refuses the publish and leaves the project as it was;
* a cancel, from the page, the status bar or the Jobs panel, and a closed window leave the
  project as it was, with no temporary file, and the lock is held until the work has ended
  (#354);
* a lock lost after the movie is in the project keeps the result, and the window shows the
  grown project;
* the start gives one line in the messages, and a refused start gives its reason only (#2551);
* a background task or a read-only project refuses the publish, with the reason that the
  window shows for its other writes;
* a project whose molecules have no raw traces takes no movie, and the page says why;
* a registration over its gate asks first, and writes nothing until the user accepts it;
* a movie that the project holds gets a new trace generation, and its reconciliation opens;
* feature values that were not computed are held as a warning, and no other result is (#2650).
"""

from __future__ import annotations

import importlib.util
import threading
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
tifffile = pytest.importorskip("tifffile")

import numpy as np  # noqa: E402

from test_project_append import (  # noqa: E402, PLC2701
    _movie_b,
    _no_stage_left,
    _project_with_a,
    _read,
)
from tether.io.generations import read_generation  # noqa: E402
from tether.project import extract as project_extract  # noqa: E402
from tether.project import lock  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

_MOVIE_A = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif"


@pytest.fixture(autouse=True)
def _no_viewer(monkeypatch):
    """Build no napari viewer in Curate: the tests are of the store and the window's claim."""
    if _HAS_QT:
        from tether.gui import shell as shell_mod

        monkeypatch.setattr(shell_mod, "_movie_panel_unavailable", lambda: "no viewer in this test")


@pytest.fixture
def shell(section_shell, tmp_path):
    """A window with a project of one movie open, its extraction page ready for the next."""
    shell = section_shell("prepare", project=_project_with_a(tmp_path))
    page = shell.extraction
    page._features_box.setChecked(False)
    page.set_condition("600 nM tRNA")
    page.set_movie(_movie_b(tmp_path))
    return shell


def _wait(qtbot, shell) -> None:
    qtbot.waitUntil(lambda: not shell.extraction.busy and not shell.is_idealizing, timeout=30_000)


def _hold_after(monkeypatch, name: str) -> tuple[threading.Event, threading.Event]:
    """Stop the run right after the core's ``name`` returns, until the second event is set."""
    real = getattr(project_extract, name)
    reached, go = threading.Event(), threading.Event()

    def held(*args, **kwargs):
        value = real(*args, **kwargs)
        reached.set()
        assert go.wait(20)
        return value

    monkeypatch.setattr(project_extract, name, held)
    return reached, go


def test_extract_adds_the_movie_to_the_open_project_and_the_window_shows_it(
    shell, qtbot, tmp_path
) -> None:
    page = shell.extraction
    n_before = shell.molecule_list.count()
    assert shell.analysis_section.outcome.results[0][1].n_molecules == n_before
    assert page.add_choice.isChecked() and page.add_choice.isEnabled()
    assert page.add_choice.toolTip() == ""  # no reason is left on an enabled choice
    assert page.add_choice.accessibleDescription() == ""

    page._extract_button.click()  # no save dialog: it would stop the test here
    _wait(qtbot, shell)

    added = page.last_result.summary.n_molecules
    assert added > 0
    assert page.result_label.text().startswith(
        f"Added {_movie_b(tmp_path).name} to experiment.tether: {added} molecule(s). "
        "Condition 600 nM tRNA"
    )
    assert shell.molecule_list.count() == n_before + added
    assert shell.analysis_section.outcome.results[0][1].n_molecules == n_before + added
    assert len(_read(shell.project_path)["movies"]) == 2
    assert page.add_choice.isChecked()  # the next movie goes into the same project
    page.open_button.click()
    assert shell.section == "curate"
    assert shell.molecule_list.currentRow() == 0


def test_the_window_owns_the_published_file_and_no_other_window_can_claim_it(
    shell, section_shell, qtbot, monkeypatch
) -> None:
    from tether.gui import shell as shell_mod

    path = shell.project_path
    before = shell_mod._project_owner_key(path)
    nonce = lock.read_lock(path).nonce
    # Right after the publish: the file is new and the claim has not moved to it yet.
    published, go = _hold_after(monkeypatch, "add_movie_to_project")
    other = section_shell("prepare", project=False)
    assert shell.extraction.add_to_project() is True
    try:
        qtbot.waitUntil(published.is_set, timeout=20_000)
        assert shell_mod._project_owner_key(path) != before
        other.load_project(path)
        assert not other.holds_project_claim
        assert other.curation_project is None
    finally:
        go.set()
    _wait(qtbot, shell)

    after = shell_mod._project_owner_key(path)
    assert {after: shell._project_owner_token} == shell_mod._GUI_PROJECT_OWNERS
    assert not shell_mod._GUI_PUBLISHING_PATHS
    # The session is the one it was: the same lock epoch, and it still writes.
    assert lock.read_lock(path).nonce == nonce
    assert shell.curation_project._assert_held_lock() == nonce
    third = section_shell("prepare", project=False)
    third.load_project(path)
    assert not third.holds_project_claim and third.curation_project is None


def test_a_lock_lost_during_the_run_leaves_the_project_as_it_was(shell, qtbot, monkeypatch) -> None:
    path = shell.project_path
    before = path.read_bytes()
    extracted, go = _hold_after(monkeypatch, "_run_pipeline")
    assert shell.extraction.add_to_project() is True
    try:
        qtbot.waitUntil(extracted.is_set, timeout=20_000)
        # Another writer takes the lock and is gone again: only the nonce tells.
        taken, _ = lock.steal_lock(
            path, identity=lock.LockIdentity(user="other", host="elsewhere", pid=4242)
        )
        lock.release(path, taken)
    finally:
        go.set()
    _wait(qtbot, shell)

    assert path.read_bytes() == before
    _no_stage_left(path)
    page = shell.extraction
    assert page.result_label.text().startswith("Extraction failed: ")
    assert page.result_label.text().endswith("(experiment.tether is as it was)")
    # The window is read-only from here, with its one banner, and the page follows.
    assert shell.curation_project is None
    assert "session lock lost" in shell.read_only_reason
    assert not page.add_choice.isEnabled()
    assert page.new_choice.isChecked()


@pytest.mark.parametrize("held", [True, False], ids=["still held", "free again"])
def test_a_lock_lost_after_the_movie_is_in_still_shows_the_grown_project(
    shell, qtbot, monkeypatch, held
) -> None:
    from tether.services import feature_values

    path = shell.project_path
    n_before = shell.molecule_list.count()
    real = feature_values.compute_feature_values
    other = lock.LockIdentity(user="other", host="elsewhere", pid=4242)

    theirs = []

    def loses_the_lock(*args, **kwargs):
        # The movie is in the project now. Another writer takes the lock before the next write.
        theirs.append(lock.steal_lock(path, identity=other)[0])
        if not held:
            lock.release(path, theirs[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(feature_values, "compute_feature_values", loses_the_lock)
    page = shell.extraction
    page._features_box.setChecked(True)
    assert page.add_to_project() is True
    _wait(qtbot, shell)

    added = page.last_result.summary.n_molecules
    assert page.result_label.text().startswith("Added ")
    assert "Feature values not computed: " in page.result_label.text()
    # The list and the plots show what is on disk, also when this window can write it no more.
    assert len(_read(path)["molecules"]) == n_before + added
    assert shell.molecule_list.count() == n_before + added
    assert shell.analysis_section.outcome.results[0][1].n_molecules == n_before + added
    if held:
        assert shell.curation_project is None and shell.read_only_reason
        assert not page.add_choice.isEnabled() and page.new_choice.isChecked()
        assert lock.release(path, theirs[0]) is True  # their lock was left alone
    else:
        assert shell.curation_project._assert_held_lock() == lock.read_lock(path).nonce
        assert shell.read_only_reason is None
        assert page.add_choice.isEnabled() and page.add_choice.isChecked()


def test_a_window_closed_during_the_run_cancels_it_and_keeps_the_lock_until_it_ends(
    shell, qtbot, monkeypatch
) -> None:
    from tether.gui import shell as shell_mod
    from tether.gui.tasks import TaskCancelled

    path = shell.project_path
    before = path.read_bytes()
    extracted, go = _hold_after(monkeypatch, "_run_pipeline")
    assert shell.extraction.add_to_project() is True
    future = shell._idealize_future
    try:
        qtbot.waitUntil(extracted.is_set, timeout=20_000)
        shell.close()
        assert not future.done()
        assert lock.read_lock(path) is not None  # held until the work has ended (#354)
        assert shell_mod._GUI_PROJECT_OWNERS
    finally:
        go.set()
    with pytest.raises(TaskCancelled):
        future.result(timeout=20)
    qtbot.waitUntil(lambda: not shell_mod._GUI_PROJECT_OWNERS, timeout=10_000)
    qtbot.waitUntil(lambda: lock.read_lock(path) is None, timeout=10_000)
    assert path.read_bytes() == before
    assert not shell_mod._GUI_PUBLISHING_PATHS
    _no_stage_left(path)


@pytest.mark.parametrize("where", ["page", "status bar", "Jobs panel"])
def test_a_cancelled_add_leaves_the_project_as_it_was(shell, qtbot, monkeypatch, where) -> None:
    from tether.gui.tasks import TaskState

    path, page = shell.project_path, shell.extraction
    before = path.read_bytes()
    nonce = lock.read_lock(path).nonce
    persisted, go = _hold_after(monkeypatch, "_persist")  # the staged copy is written
    page._extract_button.click()
    try:
        qtbot.waitUntil(persisted.is_set, timeout=20_000)
        assert list(path.parent.glob(".*.append.tmp"))  # what the cancel has to remove
        (job,) = shell.jobs.running
        # The page follows the worker by a poll, so an earlier stage can still be on show.
        writing = "Writing the project… 8 of 9 stages done"
        qtbot.waitUntil(lambda: page.stage_label.text() == writing, timeout=5_000)
        assert job.progress_text() == "8 of 9"
        if where == "page":
            page.preview_busy.cancel_button.click()
        elif where == "status bar":
            shell._busy_indicator.cancel_button.click()
        else:
            shell.jobs_indicator.click()
            shell.jobs_panel.cancel_button(0).click()
        # The page says so wherever the user pressed, and stays busy until the work has ended.
        qtbot.waitUntil(lambda: "Cancelling" in page.stage_label.text(), timeout=5_000)
        assert not page.preview_busy.cancel_button.isEnabled()
        assert page.busy and shell.is_idealizing
    finally:
        go.set()
    _wait(qtbot, shell)

    line = "Extraction cancelled: experiment.tether is as it was"
    assert page.result_label.text() == line and page.last_result is None
    assert job.state is TaskState.CANCELLED and job.result_line == line
    assert shell.messages.latest.text == line
    assert path.read_bytes() == before
    _no_stage_left(path)
    assert page.stage_label.isHidden() and not page.preview_busy.is_running()
    # The session writes on, and the same movie goes in now.
    assert shell.curation_project._assert_held_lock() == nonce
    assert page.add_choice.isEnabled() and page._extract_button.isEnabled()
    page._extract_button.click()
    _wait(qtbot, shell)
    assert page.result_label.text().startswith("Added ")
    assert len(_read(path)["movies"]) == 2


def test_a_cancel_after_the_movie_is_in_stops_the_feature_values_only(
    shell, qtbot, monkeypatch
) -> None:
    page = shell.extraction
    page._features_box.setChecked(True)
    n_before = shell.molecule_list.count()
    published, go = _hold_after(monkeypatch, "add_movie_to_project")
    assert page.add_to_project() is True
    try:
        qtbot.waitUntil(published.is_set, timeout=20_000)
        assert page.cancel_extraction() is True
    finally:
        go.set()
    _wait(qtbot, shell)
    text = page.result_label.text()
    assert text.startswith("Added ")
    assert text.endswith(
        "Feature values not computed: cancelled. Compute now in Curate and correct computes them"
    )
    assert shell.molecule_list.count() == n_before + page.last_result.summary.n_molecules
    assert len(_read(shell.project_path)["movies"]) == 2


def test_a_cancel_of_the_feature_values_says_that_the_movie_is_in(
    shell, qtbot, monkeypatch
) -> None:
    from tether.services import feature_values as service

    page, real = shell.extraction, service.compute_feature_values
    page._features_box.setChecked(True)
    started, go = threading.Event(), threading.Event()

    def held(*args, **kwargs):
        started.set()
        assert go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "compute_feature_values", held)
    assert page.add_to_project() is True
    try:
        qtbot.waitUntil(started.is_set, timeout=20_000)
        assert page.cancel_extraction() is True
        assert page.stage_label.text() == (
            "Cancelling… The movie is in the project. Only its feature values stop."
        )
    finally:
        go.set()
    _wait(qtbot, shell)
    assert "Feature values not computed: cancelled." in page.result_label.text()
    assert len(_read(shell.project_path)["movies"]) == 2


def test_a_cancel_before_the_worker_starts_frees_the_path(shell, qtbot) -> None:
    """A task taken out of the queue never runs, so its own clean-up does not either."""
    from tether.gui import shell as shell_mod

    go = threading.Event()
    held = shell._tasks._runner._executor.submit(go.wait, 20)
    before = shell.project_path.read_bytes()
    try:
        assert shell.extraction.add_to_project() is True
        assert shell_mod._GUI_PUBLISHING_PATHS
        assert shell.extraction.cancel_extraction() is True
        assert not shell_mod._GUI_PUBLISHING_PATHS
        _wait(qtbot, shell)
    finally:
        go.set()
    assert held.result(timeout=10)
    assert shell.extraction.result_label.text() == (
        "Extraction cancelled: experiment.tether is as it was"
    )
    assert shell.project_path.read_bytes() == before


@pytest.mark.parametrize("into", ["open project", "new project"])
def test_the_start_of_an_extraction_gives_one_line(shell, qtbot, tmp_path, into) -> None:
    """The window names its write at the start, so the page does not say it too (#2551)."""
    page, movie = shell.extraction, _movie_b(tmp_path).name
    opened = into == "open project"
    go = threading.Event()
    # Neither worker gets to the extraction, so every line is one of its start.
    tasks = shell._tasks if opened else page._tasks
    held = tasks._runner._executor.submit(go.wait, 20)
    before = len(shell.messages.history)
    try:
        if opened:
            page._extract_button.click()
        else:
            assert page.extract(tmp_path / "new.tether") is True
        assert page.preview_busy.is_running()
        assert page.preview_busy.task_name == f"Extracting {movie}…"
        lines = [message.text for message in shell.messages.history[before:]]
        assert page.cancel_extraction() is True
        _wait(qtbot, shell)
    finally:
        go.set()
    assert held.result(timeout=10)
    if opened:
        plan, *lines = lines
        assert plan.startswith("Into experiment.tether from ")
    assert lines == [f"Extraction of {movie}…" if opened else f"Extracting {movie}…"]


def test_a_refused_start_gives_its_reason_and_no_line_of_a_start(shell, tmp_path) -> None:
    path, page = shell.project_path, shell.extraction
    # Another writer took the lock, and the page has not seen it yet.
    theirs, _ = lock.steal_lock(
        path, identity=lock.LockIdentity(user="other", host="elsewhere", pid=4242)
    )
    before = len(shell.messages.history)
    try:
        assert page.add_to_project() is False
        movie = _movie_b(tmp_path).name
        lines = [message.text for message in shell.messages.history[before:]]
        assert lines[-1].startswith(f"Extraction of {movie} unavailable: project is read-only: ")
        assert not {f"Extracting {movie}…", f"Extraction of {movie}…"} & set(lines)
        assert not page.busy and not page.preview_busy.is_running()
    finally:
        lock.release(path, theirs)


def test_nothing_is_added_while_a_fit_runs(shell, qtbot) -> None:
    from tether.gui.idealize_project import ProjectFit
    from tether.services.idealize import IdealizeResult

    page = shell.extraction
    path = shell.project_path
    before = path.read_bytes()
    started, go = threading.Event(), threading.Event()

    def held_fit(_fit, **_kwargs):
        started.set()
        assert go.wait(20)
        return IdealizeResult(project=path)

    shell._idealizer = held_fit
    try:
        assert shell.idealize_project(ProjectFit())
        qtbot.waitUntil(started.is_set, timeout=10_000)
        assert not page.add_choice.isEnabled()
        assert page.add_choice.isChecked()  # the choice waits; it does not change
        assert "a background task is running" in page.add_choice.toolTip()
        page._extract_button.click()
        assert "a background task is running" in shell.messages.latest.text
        assert not page.busy
        # The window refuses on its own too, whatever the page knows.
        assert shell.publish_extraction("Extraction", lambda _guard: None, str) is None
        assert "in progress" in shell.messages.latest.text
    finally:
        go.set()
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert page.add_choice.isEnabled()
    assert path.read_bytes() == before


def test_the_other_writes_wait_while_a_movie_is_added(shell, qtbot, monkeypatch) -> None:
    extracted, go = _hold_after(monkeypatch, "_run_pipeline")
    assert shell.extraction.add_to_project() is True
    try:
        qtbot.waitUntil(extracted.is_set, timeout=20_000)
        assert shell._idealization_blocks_write("Accept")
        assert not shell.extraction.add_choice.isEnabled()
        assert shell.extraction.preview() is False
        assert shell.load_project(shell.project_path) is None
    finally:
        go.set()
    _wait(qtbot, shell)
    assert not shell._idealization_blocks_write("Accept")
    assert shell.extraction.add_choice.isEnabled()


def test_an_accepted_map_waits_while_a_movie_is_added_and_goes_into_the_grown_project(
    shell, qtbot, monkeypatch, tmp_path
) -> None:
    """**Accept map** (#917) writes in place: a record made during the add would be lost."""
    from test_gui_mapping_page import _write_beads  # noqa: PLC0415
    from tether.project.approvals import read_approvals

    actions = shell.channel_map
    monkeypatch.setattr(actions, "_ask_map_file", lambda _source: (str(tmp_path / "m.npz"), True))
    mapping = actions.open_mapping()
    assert mapping.set_bead_file(_write_beads(tmp_path / "beads.tif"))
    qtbot.waitUntil(lambda: not mapping.busy, timeout=30_000)
    assert mapping.fit()
    qtbot.waitUntil(lambda: not mapping.busy and not actions.busy, timeout=30_000)

    extracted, go = _hold_after(monkeypatch, "_run_pipeline")
    assert shell.extraction.add_to_project() is True
    try:
        qtbot.waitUntil(extracted.is_set, timeout=20_000)
        assert mapping.accept() is False
        assert mapping.message.startswith("Not accepted.")
        assert "a background task is running" in shell.status_message
    finally:
        go.set()
    _wait(qtbot, shell)
    assert read_approvals(shell.project_path) == []

    assert mapping.accept() is True, mapping.message
    assert [row.step for row in read_approvals(shell.project_path)] == ["map.accept"]
    assert len(_read(shell.project_path)["movies"]) == 2


def test_a_project_that_another_writer_holds_takes_no_movie(section_shell, tmp_path) -> None:
    path = _project_with_a(tmp_path)
    foreign = lock.LockIdentity(user="other", host="elsewhere", pid=4242)
    held = lock.acquire(path, identity=foreign)
    try:
        shell = section_shell("prepare", project=False)
        page = shell.extraction
        shell.load_project(path)
        assert shell.curation_project is None
        reason = shell.read_only_reason
        assert reason in shell.read_only_banner.text()
        assert not page.add_choice.isEnabled()
        assert page.new_choice.isChecked()
        # A long reason takes several lines in the tooltip (#2320).
        assert reason in page.add_choice.toolTip().replace("\n", " ")
        assert reason in page.destination_note.text()
        page.set_movie(_movie_b(tmp_path))
        page.set_condition("WT")
        assert page.add_to_project() is False
        assert reason in shell.messages.latest.text
    finally:
        lock.release(path, held)


def test_a_project_without_raw_traces_takes_no_movie(shell, section_shell, tmp_path) -> None:
    from tether.idealize import read_smd
    from tether.project.analysis_import import import_analysis_only_project

    imported = tmp_path / "imported.tether"
    smd = Path(__file__).parent / "fixtures" / "smd_4mol.hdf5"
    import_analysis_only_project(imported, source=read_smd(smd), source_name=smd.name)
    page = shell.extraction
    appendable = shell.project_path
    assert page.add_choice.isChecked()

    shell.load_project(imported)
    assert shell.curation_project is not None  # this window can write it, as before
    assert not page.add_choice.isEnabled()
    assert page.new_choice.isChecked() and not page.adds_to_open_project
    reason = page.destination_note.text()
    assert reason.startswith("imported.tether does not hold the raw traces and image patches")
    # A long reason takes several lines in the tooltip (#2320).
    assert page.add_choice.toolTip().replace("\n", " ") == f"Not available: {reason}"
    assert page.add_choice.accessibleDescription() == f"Not available: {reason}"
    before = imported.read_bytes()
    assert page.add_to_project() is False
    assert imported.read_bytes() == before

    # A project of a movie takes the next one again.
    shell.load_project(appendable)
    assert page.add_choice.isEnabled() and page.add_choice.isChecked()


def test_a_movie_of_the_project_gets_a_new_generation_and_its_reconciliation_opens(
    shell, qtbot, tmp_path
) -> None:
    page = shell.extraction
    page.set_movie(tmp_path / _MOVIE_A)
    n_before = shell.molecule_list.count()
    assert page.add_to_project() is True
    _wait(qtbot, shell)

    text = page.result_label.text()
    assert text.startswith(f"Extracted {_MOVIE_A} again in experiment.tether: ")
    assert f"{n_before} molecule(s) carried with their labels, 0 new, 0 lost" in text
    assert len(_read(shell.project_path)["movies"]) == 1
    movie_id = page.last_result.summary.movie_id
    first = read_generation(shell.project_path, movie_id, 1)  # the one before stays readable
    assert len(first.molecules) == n_before
    assert shell.molecule_list.count() == n_before
    assert shell._generation_page is not None


def test_closing_the_project_leaves_a_new_project_as_the_one_choice(shell) -> None:
    page = shell.extraction
    assert shell.close_project()
    assert page.new_choice.isChecked()
    assert not page.add_choice.isEnabled()
    assert page.adds_to_open_project is False


def test_a_movie_without_a_condition_name_is_not_added(shell) -> None:
    page = shell.extraction
    before = shell.project_path.read_bytes()
    page.set_condition(" ")
    page._extract_button.click()
    assert page._error_label.text() == "Not extracted: name the condition under Project first"
    assert not page.busy and not shell.is_idealizing
    assert shell.project_path.read_bytes() == before


def test_a_damaged_map_file_is_named_without_its_command_line_option(
    shell, qtbot, tmp_path
) -> None:
    """The window has no ``--map`` option, so the reason does not name one (#2198)."""
    before = shell.project_path.read_bytes()
    damaged = tmp_path / "beads.npz"
    damaged.write_bytes(b"not a map")
    shell.extraction.set_registration("map-file", damaged)

    assert shell.extraction.add_to_project() is True
    _wait(qtbot, shell)

    assert shell.extraction.result_label.text() == (
        "Extraction failed: could not use the channel map file beads.npz: the file is damaged or "
        "not a channel map of Tether (experiment.tether is as it was)"
    )
    assert shell.project_path.read_bytes() == before


def test_new_project_still_asks_where_to_save(shell, monkeypatch) -> None:
    from pyqtgraph.Qt import QtWidgets

    page = shell.extraction
    asked = []

    def ask(_parent, title, *_args):
        asked.append(title)
        return "", ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", ask)
    page.new_choice.click()
    page._extract_button.click()
    assert len(asked) == 1 and asked[0].startswith("A new project from ")
    assert not page.busy
    # The choice holds while the same project stays open.
    shell._sync_project_write_controls()
    assert page.new_choice.isChecked()


def test_new_project_from_a_movie_chooses_a_new_project(shell, qtbot, tmp_path) -> None:
    page = shell.extraction
    assert page.add_choice.isChecked()
    assert shell.new_project_from_movie([]) is False
    assert page.add_choice.isChecked()
    assert shell.new_project_from_movie([_movie_b(tmp_path)])
    assert page.new_choice.isChecked()
    assert page._extract_plan().startswith("A new project from ")
    qtbot.waitUntil(lambda: not shell.import_page.busy, timeout=10_000)


def test_the_plan_line_names_the_project_the_movie_goes_into(shell) -> None:
    page = shell.extraction
    assert page._extract_plan().startswith("Into experiment.tether from ")
    page.new_choice.click()
    assert page._extract_plan().startswith("A new project from ")


def test_the_result_line_says_how_the_feature_values_went(shell, qtbot, monkeypatch) -> None:
    from tether.services import feature_values

    def fails(*_args, **_kwargs):
        raise ValueError("no trace is long enough")

    page = shell.extraction
    page._features_box.setChecked(True)
    with monkeypatch.context() as patch:
        patch.setattr(feature_values, "compute_feature_values", fails)
        assert page.add_to_project() is True
        _wait(qtbot, shell)
    # The movie is in the project all the same, so the line does not say that it failed.
    assert page.result_label.text().startswith("Added ")
    assert "Feature values not computed: no trace is long enough" in page.result_label.text()
    assert len(_read(shell.project_path)["movies"]) == 2

    page.set_movie(shell.project_path.with_name(_MOVIE_A))
    assert page.add_to_project() is True
    _wait(qtbot, shell)
    n = shell.molecule_list.count()
    assert page.result_label.text().endswith(f"Computed the feature values of {n} molecule(s)")


@pytest.mark.parametrize("again", [False, True], ids=["an add", "an extraction again"])
def test_feature_values_that_fail_are_held_as_a_warning(
    shell, qtbot, tmp_path, monkeypatch, again
) -> None:
    """As after an extraction into a new project (#2650), and only when they fail."""
    from tether.gui.messages import Level
    from tether.services import feature_values

    def fails(*_args, **_kwargs):
        raise ValueError("no trace is long enough")

    page = shell.extraction
    if again:
        page.set_movie(tmp_path / _MOVIE_A)
    shell.messages.acknowledge()

    def run() -> list:
        """Add the movie, and return each message that has the result line."""
        before = len(shell.messages.history)
        assert page.add_to_project() is True
        _wait(qtbot, shell)
        line = page.result_label.text()
        return [m for m in shell.messages.history[before:] if m.text == line]

    page._features_box.setChecked(True)
    with monkeypatch.context() as patch:
        patch.setattr(feature_values, "compute_feature_values", fails)
        (failed,) = run()
    assert failed.text.startswith("Extracted " if again else "Added ")
    assert "Feature values not computed: no trace is long enough" in failed.text
    assert failed.level is Level.WARNING
    assert failed in shell.messages.held
    # A later message takes its place in the status bar, and the window still holds it.
    shell.messages.post("Closed the dialog")
    assert failed in shell.messages.held
    assert not shell.messages.dismiss_button.isHidden()

    (computed,) = run()
    assert "Computed the feature values of " in computed.text
    assert computed.level is Level.INFO
    assert computed not in shell.messages.held


def test_a_result_without_a_fault_is_a_normal_message_whatever_the_file_is_called(
    shell, qtbot, tmp_path
) -> None:
    """The level is not read from a file name (#2650)."""
    from tether.gui.messages import Level

    movie = _movie_b(tmp_path)
    page = shell.extraction
    page.set_movie(movie.rename(movie.with_name("lost, not failed.tif")))
    assert page.add_to_project() is True
    _wait(qtbot, shell)
    line = page.result_label.text()
    assert line.startswith("Added lost, not failed.tif to ")
    (message,) = (m for m in shell.messages.history if m.text == line)
    assert message.level is Level.INFO


# --- a registration over its gate (#351) ----------------------------------------------------


@pytest.fixture
def over_gate(shell, tmp_path):
    """The window of ``shell`` with a movie whose native fit is over a tight gate."""
    donor = np.array([[12.0, 12.0], [24.0, 40.0], [16.0, 52.0]])
    shift = np.array([[50.0, 0.0], [50.0, 0.0], [51.0, 0.0]])  # one spot is 1 px off the others
    rows, cols = np.mgrid[0:64, 0:96]
    frame = np.full(rows.shape, 80.0)
    for x, y in np.vstack([donor, donor + shift]):
        frame += 400.0 * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    data = np.ascontiguousarray(np.broadcast_to(frame, (12, *rows.shape)), dtype=">u2")
    movie = tmp_path / "loose.tif"
    tifffile.imwrite(movie, data, photometric="minisblack", byteorder=">")
    shell.extraction.set_movie(movie)
    shell.extraction.set_field("rms_gate", "0.2")
    return shell


def _asked(qtbot, page):
    qtbot.waitUntil(lambda: page.over_gate_dialog is not None, timeout=30_000)
    return page.over_gate_dialog


def test_an_over_gate_movie_is_added_only_after_the_user_accepts_it(over_gate, qtbot) -> None:
    from tether.gui.registration_dialog import OverGateChoice

    shell, page = over_gate, over_gate.extraction
    before = shell.project_path.read_bytes()
    n_before = shell.molecule_list.count()
    page._extract_button.click()
    dialog = _asked(qtbot, page)
    assert page.busy and not shell.is_idealizing  # the project is free while the user decides
    assert shell.project_path.read_bytes() == before
    dialog.buttons[OverGateChoice.ACCEPT].click()
    _wait(qtbot, shell)
    assert page.result_label.text().startswith("Added loose.tif to experiment.tether: 3 ")
    assert "low-confidence-registration" in page.tags_label.text()
    assert shell.molecule_list.count() == n_before + 3


def test_an_aborted_over_gate_movie_leaves_the_project_as_it_was(over_gate, qtbot) -> None:
    from tether.gui.registration_dialog import OverGateChoice

    shell, page = over_gate, over_gate.extraction
    before = shell.project_path.read_bytes()
    assert page.add_to_project() is True
    _asked(qtbot, page).buttons[OverGateChoice.ABORT].click()
    assert not page.busy
    assert page.result_label.text().startswith("Not extracted: you aborted loose.tif.")
    assert shell.project_path.read_bytes() == before
    assert page.add_choice.isEnabled() and page.add_choice.isChecked()


def test_an_answer_after_the_project_closed_writes_nothing(over_gate, qtbot) -> None:
    from tether.gui.registration_dialog import OverGateChoice

    shell, page = over_gate, over_gate.extraction
    path = shell.project_path
    before = path.read_bytes()
    assert page.add_to_project() is True
    dialog = _asked(qtbot, page)
    assert shell.close_project()
    dialog.buttons[OverGateChoice.ACCEPT].click()
    assert not page.busy
    assert shell.messages.latest.text == (
        "Extraction not started: experiment.tether is not open now"
    )
    assert path.read_bytes() == before
