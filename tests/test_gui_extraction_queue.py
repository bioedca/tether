# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Queue view of Prepare extracts many movies into one project (#645), headless.

The tests press the buttons of the page and read the stores that the real batch runner makes
from small synthetic movies:

* the stores are those of ``tether batch --into`` with the same options;
* one movie that fails leaves the others done, and **Retry failed** runs only the failed one;
* a queue whose window closes in the middle is shown by the next window, which completes it;
* each row shows its state while the queue runs, and a deferred stage after it;
* the map file, the condition and the frame time of the page go to each movie (#2644);
* a movie pair is one row, and the geometry steps of the page go to each movie (#2761);
* a queue into the open project runs under the lock that the window holds, and takes no other.
"""

from __future__ import annotations

import importlib.util
import re
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
h5py = pytest.importorskip("h5py")
pytest.importorskip("tifffile")

import test_batch_into as batch_helpers  # noqa: E402
import test_batch_map_file as map_helpers  # noqa: E402
import test_batch_pairs as pairs  # noqa: E402
from test_project_append import _movie_b, _no_stage_left, _project_with_a  # noqa: E402, PLC2701
from tether.cli import main  # noqa: E402
from tether.gui import extraction_queue as queue_mod  # noqa: E402
from tether.gui.extraction_queue import DONE, FAILED, FLAGGED, RUNNING, WAITING  # noqa: E402
from tether.project import extract as project_extract  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.services.batch import BatchRequest, run  # noqa: E402
from tether.services.movie_import import GeometryChoice  # noqa: E402
from tether.services.profile import write_profile  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

#: A new id, or a time in UTC: what two runs with the same options give differently.
_OWN = re.compile(
    r"\b(?:mov|mol|gen|cal|src)-[0-9a-f]{8}[0-9a-f-]{24,28}|\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[.\d]*(?:Z|\+00:00)"
)


@pytest.fixture(autouse=True)
def _no_sidecar_and_no_viewer(monkeypatch, tmp_path):
    """No idealization sidecar and no movie viewer, whatever the computer has."""
    monkeypatch.setenv("TETHER_SIDECAR_PYTHON", str(tmp_path / "no-sidecar"))
    if _HAS_QT:
        from tether.gui import idealize_project
        from tether.gui import shell as shell_mod

        monkeypatch.setattr(idealize_project, "located_sidecar", lambda: None)
        monkeypatch.setattr(shell_mod, "_movie_panel_unavailable", lambda: "no viewer in this test")


@pytest.fixture
def make_page(qtbot):
    """Build extraction pages with no window; each is closed at the end of the test."""
    from tether.gui.extraction import ExtractionSection

    pages = []

    def make(**kwargs):
        messages: list[str] = []
        page = ExtractionSection(status=messages.append, panel_factory=lambda: None, **kwargs)
        qtbot.addWidget(page.widget)
        page.messages = messages
        pages.append(page)
        return page

    yield make
    for page in pages:
        page.close()


def _wait(qtbot, page) -> None:
    qtbot.waitUntil(lambda: not page.busy and not page.queue.running, timeout=60_000)


def _states(page) -> list[str]:
    return [row.state for row in page.queue.rows]


def _cells(page, column: int) -> list[str]:
    table = page.queue.table
    return [table.item(row, column).text() for row in range(table.rowCount())]


def _into(monkeypatch, project: Path) -> None:
    """Answer the question for the project of the queue with ``project``."""
    from pyqtgraph.Qt import QtWidgets

    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(project), "")
    )


def _request(page, tmp_path: Path) -> BatchRequest:
    """The request of the queue, whose project is fixed so that the page asks for none."""
    page.queue._into = tmp_path / "experiment.tether"
    request = page.queue.request()
    assert request is not None
    return request


def _hold(monkeypatch, name: str, call: int = 1) -> tuple[threading.Event, threading.Event]:
    """Stop the run before the ``call``-th run of the core's ``name``, until the second event."""
    real = getattr(project_extract, name)
    reached, go = threading.Event(), threading.Event()
    calls: list[None] = []

    def held(*args, **kwargs):
        calls.append(None)
        if len(calls) == call:
            reached.set()
            assert go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(project_extract, name, held)
    return reached, go


def _disk_radii(project: Path) -> list[int]:
    """Return the disk radius that each movie of ``project`` was extracted with."""
    with h5py.File(project, "r") as f:
        records = [str(value) for value in f["settings/extraction/movies"].attrs.values()]
    return [int(re.search(r'"disk_radius": (\d+)', record)[1]) for record in records]


def _store(project: Path) -> list[tuple[str, str]]:
    """Return everything in ``project`` as text, without its new ids and its times."""
    found: list[tuple[str, str]] = []

    def add(name: str, value: object) -> None:
        if isinstance(value, np.ndarray) and value.dtype.names:
            for field in value.dtype.names:
                add(f"{name}.{field}", value[field])
            return
        text = repr(value.tolist() if isinstance(value, np.ndarray | np.generic) else value)
        found.append((_OWN.sub("", name), _OWN.sub("", text)))

    def visit(name: str, item) -> None:
        for key, value in item.attrs.items():
            add(f"{name}@{key}", value)
        if isinstance(item, h5py.Dataset):
            add(name, item[()])

    with h5py.File(project, "r") as f:
        visit("/", f)
        f.visititems(visit)
    return sorted(found)


# --- the stores and the rows ------------------------------------------------------


def test_the_queue_makes_the_store_of_tether_batch_and_shows_each_row(
    make_page, qtbot, tmp_path, monkeypatch, capsys
) -> None:
    folder = batch_helpers._folder(tmp_path, 2)
    page = make_page()
    queue = page.queue
    page.set_field("disk_radius", "4")
    page.show_view(page.view_names.index("&Queue"))
    assert queue.add([folder]) is True
    assert _cells(page, 0) == ["movie_000.tif", "movie_001.tif"]
    assert _states(page) == [WAITING, WAITING]
    project = tmp_path / "queue" / "experiment.tether"
    _into(monkeypatch, project)
    reached, go = _hold(monkeypatch, "add_movie_to_project")

    queue.start_button.click()
    qtbot.waitUntil(reached.is_set, timeout=30_000)
    try:
        qtbot.waitUntil(lambda: _states(page) == [DONE, RUNNING], timeout=5_000)
        assert page.busy and queue.running
        assert not queue.add([folder])  # the movies of a run are fixed
        assert page.messages[-1] == "Movies not added: wait for the queue, or cancel it first"
    finally:
        go.set()
    _wait(qtbot, page)

    assert _cells(page, 1) == [DONE, DONE]
    assert sum(map(int, _cells(page, 2))) == batch_helpers._n_molecules(project)
    # No sidecar here: the idealization that is left shows on each row.
    assert all("Idealize deferred" in text for text in _cells(page, 3))
    assert page.messages[-1] == (
        "Extraction queue finished: 2 of 2 movie(s) in experiment.tether. Not idealized: the "
        "sidecar is not available"
    )
    # The queue can do no more on this computer, so it says what the user can do instead.
    assert "Idealize project…" in queue.note and "Locate…" in queue.note
    assert queue.start() is False
    assert page.messages[-1] == "Extraction queue not started: each movie is complete"
    assert make_page().queue.rows == ()  # and the next window does not bring it back
    assert "extract=done correct=done idealize=deferred" in queue.summary_text
    # The window has no command to run again.
    assert "Deferred: idealize in 2 of 2 movie(s); the sidecar is not" in queue.summary_text

    options = tmp_path / "profile.json"
    write_profile(page._read_inputs("movie.tif").profile, options)
    batch = tmp_path / "batch" / "experiment.tether"
    # 3: no movie failed, and the idealization is deferred.
    assert main(["batch", str(folder), "--into", str(batch), "--profile", str(options)]) == 3
    capsys.readouterr()
    assert _store(project) == _store(batch)


def test_a_running_row_names_its_stage_and_the_page_counts_the_stages(tmp_path) -> None:
    movie = tmp_path / "a.tif"
    watch = queue_mod.QueueWatch([queue_mod.QueueRow(movie)])
    counted: list[tuple[str, int, int]] = []
    watch.on_stage = lambda *stage: counted.append(stage)
    watch.movie_started(1, 1, SimpleNamespace(movie_path=movie))
    watch.extract_stage("pair", 4, 9)
    assert watch.rows[movie].detail == "Matching the spots into pairs…"
    assert counted == [("pair", 4, 9)]


def test_a_sidecar_that_is_there_later_idealizes_the_movies_of_both_runs(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.idealize import supervisor
    from tether.project import idealize

    page = make_page()
    queue = page.queue
    queue.add([batch_helpers._movie(tmp_path, "a.tif", 400.0)])
    _into(monkeypatch, tmp_path / "experiment.tether")
    queue.start_button.click()
    _wait(qtbot, page)
    assert _cells(page, 3) == ["Idealize deferred: the sidecar is not available"]

    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        supervisor, "probe_sidecar", lambda *_a, **_k: supervisor.ProbeResult(True, "")
    )
    monkeypatch.setattr(idealize, "idealize_molecules", batch_helpers._idealize_recorder(calls))
    queue.add([batch_helpers._movie(tmp_path, "b.tif", 500.0)])
    queue.start_button.click()
    _wait(qtbot, page)
    assert len(calls) == 1
    assert _states(page) == [DONE, DONE] and _cells(page, 3) == ["", ""]
    assert page.messages[-1] == ("Extraction queue finished: 2 of 2 movie(s) in experiment.tether")
    assert "Idealize project…" not in queue.note


def test_a_failed_movie_leaves_the_others_done_and_is_retried_alone(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    folder = batch_helpers._folder(tmp_path, 3)
    good = (folder / "movie_001.tif").read_bytes()
    (folder / "movie_001.tif").write_bytes(b"not a movie")
    gone = folder / "movie_002.tif"
    page = make_page()
    queue = page.queue
    queue.add([folder])
    queue.idealize_box.setChecked(False)
    assert queue.retry_button.isHidden()
    _into(monkeypatch, tmp_path / "experiment.tether")
    kept = shutil.move(gone, tmp_path / "kept.tif")

    queue.start_button.click()
    _wait(qtbot, page)
    assert _states(page) == [DONE, FAILED, FAILED]
    assert _cells(page, 3)[2] == "The movie file is not there"
    assert "movie_001.tif" in _cells(page, 3)[1]
    assert page.messages[-1] == (
        "Extraction queue finished, 2 movie(s) failed: 1 of 3 movie(s) in experiment.tether"
    )
    assert not queue.retry_button.isHidden()

    (folder / "movie_001.tif").write_bytes(good)
    shutil.move(kept, gone)
    seen: list[tuple[str, ...]] = []
    real = queue_mod.run_queue

    def run_queue(request, *args, **kwargs):
        seen.append(request.movies)
        return real(request, *args, **kwargs)

    monkeypatch.setattr(queue_mod, "run_queue", run_queue)
    queue.retry_button.click()
    _wait(qtbot, page)
    assert seen == [(str(folder / "movie_001.tif"), str(gone))]
    assert _states(page) == [DONE, DONE, DONE]
    assert queue.retry_button.isHidden()
    assert len(batch_helpers._movies(tmp_path / "experiment.tether")) == 3
    assert not queue_mod.queue_path().exists()  # nothing is left for the next window


def test_an_over_gate_movie_follows_the_choice_of_the_queue(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    cli = batch_helpers.helpers
    warped = tmp_path / "warp.tif"
    cli._write_movie(warped, cli._DONOR_CENTERS, cli._OVER_GATE_ACCEPTOR)
    page = make_page()
    queue = page.queue
    queue.add([warped])
    queue.idealize_box.setChecked(False)
    page.set_field("rms_gate", "0.2")
    _into(monkeypatch, tmp_path / "experiment.tether")
    queue.policy_combo.setCurrentIndex(queue.policy_combo.findData("fail"))
    queue.start_button.click()
    _wait(qtbot, page)
    assert _states(page) == [FAILED]
    assert not (tmp_path / "experiment.tether").exists()

    queue.policy_combo.setCurrentIndex(queue.policy_combo.findData("warn"))
    queue.retry_button.click()
    _wait(qtbot, page)
    assert _states(page) == [FLAGGED]  # and no dialog asked
    assert "low-confidence-registration" in _cells(page, 3)[0]
    assert page.messages[-1].endswith("1 of 1 movie(s) in experiment.tether, 1 flagged")
    molecules = _cells(page, 2)

    # The flag is that of the project, so a queue that skips the movie shows it too.
    other = make_page().queue
    other.add([warped])
    other.idealize_box.setChecked(False)
    other.start_button.click()
    qtbot.waitUntil(lambda: not other.running, timeout=30_000)
    assert (other.rows[0].state, str(other.rows[0].molecules)) == (FLAGGED, molecules[0])
    assert other.rows[0].detail.endswith("Already in the project")


def test_a_movie_that_the_project_no_longer_holds_is_not_done(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    page = make_page()
    queue = page.queue
    queue.add([batch_helpers._folder(tmp_path, 2)])
    queue.idealize_box.setChecked(False)
    project = tmp_path / "experiment.tether"
    _into(monkeypatch, project)
    reached, go = _hold(monkeypatch, "add_movie_to_project")
    queue.start_button.click()
    qtbot.waitUntil(reached.is_set, timeout=30_000)
    try:
        (tmp_path / "other").mkdir()
        other = _project_with_a(tmp_path / "other")
        other.replace(project)  # another writer replaces the project between two movies
    finally:
        go.set()
    _wait(qtbot, page)
    assert FAILED in _states(page) and DONE not in _states(page)
    assert _cells(page, 3)[0] == "Not corrected: no longer in experiment.tether"
    assert queue_mod.queue_path().is_file()  # and it is not dropped from the queue


# --- cancel and resume ------------------------------------------------------------


def test_a_queue_that_a_closed_window_cut_goes_on_in_the_next_window(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    folder = batch_helpers._folder(tmp_path, 3)
    project = tmp_path / "experiment.tether"
    first = make_page()
    first.set_field("disk_radius", "4")
    first.queue.add([folder])
    first.queue.idealize_box.setChecked(False)
    _into(monkeypatch, project)
    reached, go = _hold(monkeypatch, "add_movie_to_project")
    assert first.queue.start() is True
    qtbot.waitUntil(reached.is_set, timeout=30_000)
    task = first._running.task
    cancel = task.cancel

    def cancel_then_go() -> bool:
        asked = cancel()
        go.set()
        return asked

    monkeypatch.setattr(task, "cancel", cancel_then_go)
    first.close()  # cancels the run and waits for its end
    assert len(batch_helpers._movies(project)) == 1
    with h5py.File(project, "r") as f:
        assert "correction" not in f["settings"]
    _no_stage_left(project)

    later = make_page()
    assert later.queue.add([batch_helpers._movie(tmp_path, "later.tif", 500.0)]) is True
    second = make_page()  # the movie that was added to the queue is there too
    queue = second.queue
    assert _cells(second, 0)[3] == "later.tif"
    queue.table.selectRow(3)
    assert queue.remove_selected() is True
    assert _states(second) == [WAITING] * 3
    assert str(project) in queue.note and "goes on with the registration" in queue.note
    assert not queue.idealize_box.isChecked()
    queue.start_button.click()  # asks for no project, and reads no option of the new page
    _wait(qtbot, second)
    assert _states(second) == [DONE] * 3
    assert _cells(second, 3) == ["Already in the project", "", ""]
    assert "goes on with" not in queue.note
    with h5py.File(project, "r") as f:
        records = f["settings/extraction/movies"].attrs
        assert len(records) == 3 and "correction" in f["settings"]
        assert all('"disk_radius": 4' in str(record) for record in records.values())
    assert make_page().queue.rows == ()


def test_a_cancelled_queue_keeps_the_movies_that_are_in_and_goes_on(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    page = make_page()
    page.set_field("disk_radius", "4")
    queue = page.queue
    queue.add([batch_helpers._folder(tmp_path, 3)])
    queue.idealize_box.setChecked(False)
    project = tmp_path / "experiment.tether"
    _into(monkeypatch, project)
    reached, go = _hold(monkeypatch, "add_movie_to_project")
    queue.start_button.click()
    qtbot.waitUntil(reached.is_set, timeout=30_000)
    page.preview_busy.cancel_button.click()
    go.set()
    _wait(qtbot, page)
    assert _states(page) == [DONE, WAITING, WAITING]
    assert page.messages[-1].startswith("Extraction queue cancelled: 1 of 3 movie(s) in")
    assert "Cancelled: 2 movie(s) not reached" in queue.summary_text
    assert "goes on with the registration" in queue.note

    page.set_field("disk_radius", "3")  # the movies left keep the options of the first
    queue.start_button.click()
    _wait(qtbot, page)
    assert _states(page) == [DONE] * 3
    assert _disk_radii(project) == [4, 4, 4]
    assert "goes on with" not in queue.note


def test_a_queue_cancelled_before_its_first_movie_takes_the_options_of_the_page(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    page = make_page()
    page.set_field("disk_radius", "4")
    queue = page.queue
    queue.add([batch_helpers._folder(tmp_path, 1)])
    queue.idealize_box.setChecked(False)
    project = tmp_path / "experiment.tether"
    _into(monkeypatch, project)
    reached, go = _hold(monkeypatch, "extract_movie")
    queue.start_button.click()
    qtbot.waitUntil(reached.is_set, timeout=30_000)
    page.preview_busy.cancel_button.click()
    go.set()
    _wait(qtbot, page)
    assert _states(page) == [WAITING] and "goes on with" not in queue.note
    page.set_field("disk_radius", "3")
    queue.start_button.click()
    _wait(qtbot, page)
    assert _states(page) == [DONE] and _disk_radii(project) == [3]


# --- the open project ---------------------------------------------------------------


def test_a_queue_into_the_open_project_takes_no_second_claim(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    shell = section_shell("prepare", project=_project_with_a(tmp_path))
    page, queue = shell.extraction, shell.extraction.queue
    before = shell.molecule_list.count()
    nonce = lock.read_lock(shell.project_path).nonce
    held: list[str] = []
    real = project_extract.add_movie_to_project

    def add(*args, **kwargs):
        held.append(lock.read_lock(shell.project_path).nonce)
        return real(*args, **kwargs)

    monkeypatch.setattr(project_extract, "add_movie_to_project", add)
    monkeypatch.setattr(lock, "publish_lock", lambda *_: pytest.fail("a second writer claim"))
    queue.add([_movie_b(tmp_path)])
    shown = len(shell.messages.history)
    queue.start_button.click()  # Add to the open project is chosen: no question
    _wait(qtbot, page)
    lines = [message.text for message in shell.messages.history[shown:]]
    assert "Extraction queue of 1 movie(s)…" in lines  # the window's line of the start
    assert "Extracting 1 movie(s)…" not in lines  # and not one of the page too (#2551)
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)

    assert _states(page) == [DONE]
    assert held == [nonce] == [lock.read_lock(shell.project_path).nonce]
    assert shell.molecule_list.count() == before + int(_cells(page, 2)[0])
    assert shell.curation_project._assert_held_lock() == nonce


def test_a_cancelled_queue_shows_the_movie_that_went_into_the_open_project(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    shell = section_shell("prepare", project=_project_with_a(tmp_path))
    page, queue = shell.extraction, shell.extraction.queue
    before = shell.molecule_list.count()
    third = tmp_path / "third.tif"
    third.write_bytes(_movie_b(tmp_path, 16).read_bytes())
    queue.add([_movie_b(tmp_path), third])
    reached, go = _hold(monkeypatch, "add_movie_to_project", 2)
    queue.start_button.click()
    qtbot.waitUntil(reached.is_set, timeout=30_000)
    assert page.cancel_extraction() is True
    go.set()
    _wait(qtbot, page)
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)
    assert _states(page) == [DONE, WAITING]
    assert shell.molecule_list.count() == before + int(_cells(page, 2)[0])


def test_a_queue_does_not_start_into_an_open_project_that_is_read_only(make_page, tmp_path) -> None:
    page = make_page(publish=lambda *_: pytest.fail("the write started"))
    project = _project_with_a(tmp_path)
    page.set_project(project, writable=True)
    page.queue.add([_movie_b(tmp_path)])
    page.set_project(project, writable=True, refusal="a background task runs")
    assert page.queue.start() is False
    assert page.messages[-1] == "Extraction queue not started: a background task runs"
    assert _states(page) == [WAITING] and not page.busy
    assert page.queue.note == ""  # the next start asks where the movies go


# --- the movies and the files -------------------------------------------------------


def test_movies_come_from_the_import_dock_and_a_row_can_be_removed(make_page, tmp_path) -> None:
    folder = batch_helpers._folder(tmp_path, 2)
    movies = sorted(folder.iterdir())
    page = make_page(import_movies=lambda: [(movie, None) for movie in movies])
    queue = page.queue
    assert queue.table.rowCount() == 0
    assert queue.add_from_import() is True
    assert queue.add([movies[1]]) is True  # no movie is twice in the queue
    assert _cells(page, 0) == [movie.name for movie in movies]
    assert queue.remove_selected() is False
    queue.table.selectRow(0)
    assert queue.remove_selected() is True
    assert _cells(page, 0) == ["movie_001.tif"]
    assert page.messages[-1] == "The extraction queue has 1 movie(s)"
    assert queue.add([tmp_path / "no-such.tif"]) is False
    assert page.messages[-1].startswith("Movies not added: ")
    queue.clear()
    assert page.messages[-1] == "The extraction queue has 0 movie(s)"
    assert queue.start() is False
    assert page.messages[-1] == "Extraction queue not started: add movies first"


def test_the_queue_extracts_a_pair_and_a_movie_with_steps(
    make_page, qtbot, tmp_path, monkeypatch, capsys
) -> None:
    """The store is that of ``tether batch --into`` with the same pair and steps (#2761)."""
    donor, acceptor = pairs._channels()
    files = [
        pairs._write(tmp_path / "d.tif", donor[::-1]),
        pairs._write(tmp_path / "a.tif", acceptor[::-1]),
    ]
    single = pairs._write(tmp_path / "single.tif", np.hstack([donor, acceptor])[::-1])
    page = make_page(import_movies=lambda: [(files[0], files[1]), (single, None)])
    page.use_movie(single, GeometryChoice(frame_steps="flip v"))
    assert page.queue.add_from_import() is True
    assert _cells(page, 0) == ["d.tif + a.tif", "single.tif"]
    assert page.queue.add_from_import() is True and len(page.queue.rows) == 2  # not twice
    project = tmp_path / "queue" / "experiment.tether"
    _into(monkeypatch, project)
    assert page.queue.start() is True
    _wait(qtbot, page)
    assert _states(page) == [DONE, DONE] and _cells(page, 2) == ["3", "3"]

    batch = tmp_path / "batch" / "experiment.tether"
    arguments = ["batch", str(single), "--pair", str(files[0]), str(files[1])]
    assert main([*arguments, "--frame-steps", "flip v", "--into", str(batch)]) == 3
    capsys.readouterr()
    assert _store(project) == _store(batch)


def test_a_cut_queue_keeps_its_pairs_and_its_steps(make_page, tmp_path) -> None:
    donor, acceptor = pairs._channels()
    files = (pairs._write(tmp_path / "d.tif", donor), pairs._write(tmp_path / "a.tif", acceptor))
    first = make_page(import_movies=lambda: [files])
    first.use_movie(files[0], GeometryChoice(frame_steps="flip v"), None, files[1])
    first.queue.add_from_import()
    request = _request(first, tmp_path)
    assert request.pairs == tuple(map(str, files)) and request.movies == ()
    assert request.frame_steps == "flip v"
    first.queue._request = request  # as a run that has started and is cut
    first.queue._keep()
    again = make_page().queue
    assert [row.files for row in again.rows] == [files]
    assert "the geometry steps (whole frame: flip v)" in again.note


def test_a_pair_with_a_missing_file_gives_way_to_its_other_file(make_page, tmp_path) -> None:
    donor, acceptor = pairs._channels()
    files = (pairs._write(tmp_path / "d.tif", donor), pairs._write(tmp_path / "a.tif", acceptor))
    other = pairs._write(tmp_path / "b.tif", acceptor)
    page = make_page(import_movies=lambda: [files])
    page.queue.add_from_import()
    files[1].unlink()
    assert page.queue.add([]) is True  # the pair stays on its row until the user acts
    assert _cells(page, 0) == ["d.tif + a.tif"]
    assert page.queue.add([files[0]]) is True
    assert _cells(page, 0) == ["d.tif"]
    page.queue.clear()
    page.queue.add([], [(files[0], other)])
    other.unlink()
    again = pairs._write(tmp_path / "c.tif", acceptor)
    assert page.queue.add([], [(files[0], again)]) is True
    assert _cells(page, 0) == ["d.tif + c.tif"]


def test_a_queue_with_a_pair_refuses_what_is_for_one_frame(make_page, tmp_path) -> None:
    donor, acceptor = pairs._channels()
    files = (pairs._write(tmp_path / "d.tif", donor), pairs._write(tmp_path / "a.tif", acceptor))
    single = pairs._write(tmp_path / "s.tif", np.hstack([donor, acceptor]))
    page = make_page(import_movies=lambda: [files, (single, None)])
    page.queue._into = tmp_path / "experiment.tether"
    page.queue.add_from_import()
    page.set_field("donor_side", "right")
    assert page.queue.request() is None
    assert "Put the pairs in a queue of their own" in page.messages[-1]
    page.queue.table.selectRow(1)
    assert page.queue.remove_selected()  # the pair alone: the options of a frame are not read
    assert page.queue.request().donor_side == "left"


def test_the_queue_goes_on_with_the_map_file_the_condition_and_the_frame_time(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    """A queue that is cut keeps the page's map file, condition and frame time (#2644).

    The page names the map file from the working folder, and the next window opens in another.
    """
    folder = batch_helpers._folder(tmp_path, 3)
    map_helpers.make_map(tmp_path / "map")
    project = tmp_path / "experiment.tether"
    monkeypatch.chdir(tmp_path)
    first = make_page()
    first.set_registration("map-file", "map/beads.npz")
    first.set_condition("ribosome")
    first.set_frame_time("0.25")
    first.queue.add([folder])
    first.queue.idealize_box.setChecked(False)
    _into(monkeypatch, project)
    reached, go = _hold(monkeypatch, "add_movie_to_project")
    assert first.queue.start() is True
    qtbot.waitUntil(reached.is_set, timeout=30_000)
    first.preview_busy.cancel_button.click()
    go.set()
    _wait(qtbot, first)
    assert _states(first) == [DONE, WAITING, WAITING]
    assert first.condition_combo.findText("ribosome") == 0  # as after Extract…
    first.close()

    from tether.services.recipe import read_recipe

    kept = read_recipe(queue_mod.queue_path()).steps[0].request
    assert Path(kept.map_path).resolve() == (tmp_path / "map" / "beads.npz").resolve()
    assert (kept.condition, kept.frame_time) == ("ribosome", 0.25)

    monkeypatch.chdir(folder)
    second = make_page()
    queue = second.queue
    assert queue.note.endswith(
        "Its movies get the channel map file beads.npz, the condition ribosome, the frame time "
        "0.25 s where the file records none."
    )
    queue.start_button.click()  # the page of this window has none of the three
    _wait(qtbot, second)
    assert _states(second) == [DONE] * 3
    assert "Its movies get" not in queue.note

    batch = tmp_path / "batch" / "experiment.tether"
    run(
        BatchRequest(
            movies=(str(folder),),
            into=str(batch),
            idealize=False,
            map_path=str(tmp_path / "map" / "beads.npz"),
            condition="ribosome",
            frame_time=0.25,
        )
    )
    records = map_helpers.movie_records(project)
    assert records == map_helpers.movie_records(batch)
    assert {record["profile"]["map_source"] for record in records.values()} == {"beads.npz"}
    assert {record["frame_time"] for record in records.values()} == {(0.25, "user")}


def test_the_queue_takes_no_condition_and_no_frame_time_from_an_empty_page(
    make_page, tmp_path
) -> None:
    page = make_page()
    page.queue.add([_movie_b(tmp_path)])
    assert queue_mod.page_values_text(_request(page, tmp_path)) == ""
    page.set_condition("  ")
    request = _request(page, tmp_path)
    assert (request.map_path, request.condition, request.frame_time) == (None, None, None)


def test_the_queue_takes_no_frame_time_that_the_import_dock_gave_for_one_movie(
    make_page, qtbot, tmp_path
) -> None:
    page = make_page()
    movie = _movie_b(tmp_path)
    page.queue.add([movie])
    page.set_movie(movie, frame_time=0.1)
    assert _request(page, tmp_path).frame_time is None  # before the page has read the movie
    qtbot.waitUntil(lambda: page.frame_time_field.text() == "0.1", timeout=10_000)
    assert _request(page, tmp_path).frame_time is None
    page.set_frame_time("0.2")  # typed on the page, so it is for every movie of the queue
    assert _request(page, tmp_path).frame_time == 0.2
    page.set_movie(tmp_path / "other.tif", frame_time=0.1)
    assert _request(page, tmp_path).frame_time is None


def test_values_that_the_queue_cannot_use_are_refused_in_words_of_the_page(
    make_page, tmp_path
) -> None:
    page = make_page()
    page.queue.add([_movie_b(tmp_path)])
    page.set_frame_time("fast")
    assert page.queue.start() is False
    assert page.messages[-1] == (
        "Extraction queue not started: the frame time must be a number of seconds above zero, "
        "or empty, not 'fast'"
    )
    page.set_frame_time("")
    page.set_registration("map-file", tmp_path / "map.npz")
    page.set_field("channel_layout", "top-bottom")
    assert page.queue.start() is False
    assert page.messages[-1] == (
        "Extraction queue not started: the Channel map file (.npz) sets where the two channels "
        "are. Set Channel layout to (none)"
    )


def test_a_map_file_that_cannot_be_used_is_named_in_words_of_the_window(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    junk = tmp_path / "junk.npz"
    junk.write_bytes(b"not a map")
    page = make_page()
    page.queue.add([_movie_b(tmp_path)])
    page.set_registration("map-file", junk)
    _into(monkeypatch, tmp_path / "experiment.tether")
    page.queue.start_button.click()
    _wait(qtbot, page)
    assert _states(page) == [FAILED]
    for text in (_cells(page, 3)[0], page.queue.summary_text):
        assert "could not use the channel map file junk.npz" in text and "--map" not in text


def test_the_queue_is_saved_as_a_recipe_and_its_summary_as_text(
    make_page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.services.recipe import read_recipe

    page = make_page()
    queue = page.queue
    queue.add([_movie_b(tmp_path)])
    queue.idealize_box.setChecked(False)
    _into(monkeypatch, tmp_path / "experiment.tether")
    recipe = tmp_path / "queue.json"
    assert queue.save_recipe(recipe) is True
    request = read_recipe(recipe).steps[0].request
    assert [Path(movie).name for movie in request.movies] == [_movie_b(tmp_path).name]
    assert (Path(request.into).name, request.idealize) == ("experiment.tether", False)

    # A saved recipe does not fix the project of the queue: only a run does.
    _into(monkeypatch, tmp_path / "other.tether")
    queue.start_button.click()
    _wait(qtbot, page)
    assert len(batch_helpers._movies(tmp_path / "other.tether")) == 1
    assert not (tmp_path / "experiment.tether").exists()
    assert "other.tether" in queue.note
    assert queue.save_summary(tmp_path / "summary.txt") is True
    text = (tmp_path / "summary.txt").read_text(encoding="utf-8")
    assert text == queue.summary_text + "\n"
    assert text.startswith("Batch run: 1 movie(s), 1 ok")


def test_the_queue_makes_the_page_no_wider(make_page, qtbot) -> None:
    page = make_page(import_movies=list)  # with each button that the window shows
    page.widget.resize(1200, 800)
    page.widget.show()
    stages, review, queue = page._view_buttons.buttons()
    qtbot.waitUntil(lambda: queue.x() > review.x() > stages.x())
    row = stages.parentWidget()
    assert stages.y() == review.y() == queue.y()
    # The width of the two buttons that were there before, and no view needs more.
    two = stages.sizeHint().width() + review.sizeHint().width()
    least = row.minimumSizeHint().width()
    assert two <= least < two + queue.sizeHint().width()
    assert page.views.minimumSizeHint().width() <= least

    page.widget.resize(500, 800)
    qtbot.waitUntil(lambda: queue.y() > stages.y())
    assert stages.y() == review.y() and queue.x() == stages.x()
    assert row.height() >= queue.geometry().bottom()
    assert review.width() >= review.sizeHint().width()


def test_the_window_offers_the_movies_of_its_import_dock(section_shell, qtbot, tmp_path) -> None:
    folder = batch_helpers._folder(tmp_path, 2)
    shell = section_shell("prepare", project=False)
    dock, queue = shell.import_page, shell.extraction.queue
    assert queue.add_from_import() is False  # the dock is empty
    dock.add_movies(sorted(folder.iterdir()))
    qtbot.waitUntil(lambda: len(dock.entries) == 2, timeout=20_000)
    assert queue.add_from_import() is True
    assert _cells(shell.extraction, 0) == ["movie_000.tif", "movie_001.tif"]
