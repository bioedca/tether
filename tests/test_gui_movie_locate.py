# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A project whose movie is missing or not downloaded, found again through the shell (#638).

Every test opens a ``.tether`` whose ``/movies`` rows record real TIFF files, then moves,
replaces or "un-downloads" a file. The napari panel is not built (``_movie_panel_unavailable``
is patched), so these run headless on every OS; what they read is the movie switcher, the
shell's movie rows and the files. A cloud placeholder is simulated by giving its path the
Windows offline attribute through ``_file_attributes``, the one place every check reads it.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import numpy as np
import pytest

from _gui_harness import needs_qt

h5py = pytest.importorskip("h5py")
tifffile = pytest.importorskip("tifffile")

pytestmark = [pytest.mark.gui, needs_qt]


def _tiff(path: Path, seed: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = np.random.default_rng(seed).integers(0, 4000, size=(4, 16, 16), dtype=np.uint16)
    tifffile.imwrite(path, data, photometric="minisblack")
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(autouse=True)
def _no_panel(monkeypatch) -> None:
    from tether.gui import shell as shell_mod

    monkeypatch.setattr(shell_mod, "_movie_panel_unavailable", lambda: "no OpenGL here")


def _project(tmp_path: Path, n: int = 1) -> tuple[Path, list[Path]]:
    from _movie_locate_store import project_with_movies

    movies = [_tiff(tmp_path / "raw" / f"movie_{i}.tif", i) for i in range(1, n + 1)]
    return project_with_movies(tmp_path, movies), movies


def _open(section_shell, path: Path, **kwargs):
    shell = section_shell(project=False, **kwargs)
    assert shell.load_project(path) is not None, shell.status_message
    return shell


def _wait(qtbot, shell) -> None:
    qtbot.waitUntil(lambda: not shell._movie_tasks.busy, timeout=10_000)


def _labels(shell) -> list[str]:
    return [shell.movie_switcher.itemText(i) for i in range(shell.movie_switcher.count())]


def _offline(monkeypatch, *paths: Path) -> set[Path]:
    """Make ``paths`` read as cloud placeholders: data not on this disk.

    Returns the set of offline paths; clearing it is the sync client fetching their data.
    """
    from tether.project import condition_model

    real = condition_model._file_attributes
    offline = {p.absolute() for p in paths}

    def attributes(path: Path) -> int:
        value = real(path)
        if Path(path).absolute() in offline:
            value |= condition_model._FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
        return value

    monkeypatch.setattr(condition_model, "_file_attributes", attributes)
    return offline


def test_a_missing_movie_is_said_and_curation_still_works(section_shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import CURATE_SECTION
    from tether.project.core import Project

    path, (movie,) = _project(tmp_path)
    movie.unlink()

    shell = _open(section_shell, path)

    assert _labels(shell) == ["movie_1.tif (file missing)"]
    assert [m.movie_id for m in shell.unavailable_movies()] == ["mov-1"]
    shell.set_section(CURATE_SECTION)
    shell.molecule_list.setCurrentRow(0)
    key = shell._traces[0].molecule_key
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)
    assert Project.open(path).curation_label(key) == 1


def test_a_moved_movie_is_found_remembered_and_the_project_is_unchanged(
    section_shell, qtbot, tmp_path
) -> None:
    from tether.gui import preferences

    prefs = tmp_path / "prefs.json"
    path, (movie,) = _project(tmp_path)
    moved = tmp_path / "another_computer" / "movie_1.tif"
    moved.parent.mkdir()
    shutil.move(movie, moved)
    shell = _open(section_shell, path, preferences_file=prefs)
    before = path.read_bytes()

    assert shell.locate_movie("mov-1", moved)
    _wait(qtbot, shell)

    assert shell.unavailable_movies() == []
    assert _labels(shell) == ["movie_1.tif"]
    assert shell._project_movies[0].path == moved.absolute()
    assert "1 movie(s) found" in shell.status_message
    assert path.read_bytes() == before  # the project file is byte-for-byte unchanged
    stored = preferences.movie_location(_digest(moved), prefs)
    assert stored is not None and stored.path == moved.absolute()

    # The next open on this computer finds it without asking.
    shell.close()
    again = _open(section_shell, path, preferences_file=prefs)
    assert again.unavailable_movies() == []
    assert path.read_bytes() == before


def test_a_wrong_file_is_refused_and_nothing_changes(section_shell, qtbot, tmp_path) -> None:
    prefs = tmp_path / "prefs.json"
    path, (movie,) = _project(tmp_path)
    movie.unlink()
    impostor = _tiff(tmp_path / "elsewhere" / "movie_1.tif", 42)
    shell = _open(section_shell, path, preferences_file=prefs)
    before = path.read_bytes()

    assert shell.locate_movie("mov-1", impostor)
    _wait(qtbot, shell)

    assert "refused" in shell.status_message
    assert "checksum is different" in shell.status_message
    assert _labels(shell) == ["movie_1.tif (file missing)"]
    assert not prefs.exists() or "movie_locations" not in prefs.read_text()
    assert path.read_bytes() == before


def test_one_folder_action_finds_several_movies(section_shell, qtbot, tmp_path) -> None:
    path, movies = _project(tmp_path, n=3)
    folder = tmp_path / "copied"
    (folder / "a").mkdir(parents=True)
    (folder / "b").mkdir()
    shutil.move(movies[0], folder / "a" / movies[0].name)
    shutil.move(movies[1], folder / "b" / movies[1].name)
    movies[2].unlink()  # not copied
    shell = _open(section_shell, path)
    before = path.read_bytes()
    assert len(shell.unavailable_movies()) == 3

    assert shell.locate_movie_folder(folder)
    _wait(qtbot, shell)

    assert [m.movie_id for m in shell.unavailable_movies()] == ["mov-3"]
    assert "2 movie(s) found" in shell.status_message
    assert "movie_3.tif: no file of that name in the folder" in shell.status_message
    assert path.read_bytes() == before


def test_a_placeholder_is_not_downloaded_by_opening_or_selecting(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.io import adapters
    from tether.services import movie_locations

    path, (movie,) = _project(tmp_path)
    _offline(monkeypatch, movie)
    reads: list[object] = []
    monkeypatch.setattr(adapters, "open_movie_source", lambda p, *a, **k: reads.append(p))
    real_download = movie_locations.download_movie
    monkeypatch.setattr(
        movie_locations,
        "download_movie",
        lambda p, **k: reads.append(p) or real_download(p, **k),
    )

    shell = _open(section_shell, path)
    for row in range(shell.molecule_list.count()):
        shell.molecule_list.setCurrentRow(row)

    assert _labels(shell) == ["movie_1.tif (file not on this disk)"]
    assert reads == []


def test_download_and_open_states_the_size_and_waits_for_a_yes(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.movie_locate import format_size
    from tether.services import movie_locations

    path, (movie,) = _project(tmp_path)
    offline = _offline(monkeypatch, movie)
    downloaded: list[Path] = []
    monkeypatch.setattr(
        movie_locations, "download_movie", lambda p, **k: downloaded.append(Path(p)) or 0
    )
    asked: list[str] = []
    answer = {"value": QtWidgets.QMessageBox.StandardButton.No}

    def question(_parent, _title, text, *_args):
        asked.append(text)
        return answer["value"]

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", question)
    shell = _open(section_shell, path)

    shell._download_movie_dialog()

    assert asked == [
        f"movie_1.tif is not on this disk. Download it ({format_size(movie.stat().st_size)}) "
        "and open it?"
    ]
    assert downloaded == []
    assert shell.status_message.endswith("nothing was downloaded")

    answer["value"] = QtWidgets.QMessageBox.StandardButton.Yes
    offline.clear()  # the sync client has the data now
    shell._download_movie_dialog()
    _wait(qtbot, shell)

    assert downloaded == [movie.absolute()]
    assert shell.unavailable_movies() == []
    assert shell.status_message.startswith("Download and open movie: downloaded")


def test_locating_a_placeholder_asks_before_reading_it(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtWidgets

    path, (movie,) = _project(tmp_path)
    cloud = tmp_path / "cloud" / "movie_1.tif"
    cloud.parent.mkdir()
    shutil.move(movie, cloud)
    _offline(monkeypatch, cloud)
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(cloud), "")
    )
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "question",
        lambda *_a: QtWidgets.QMessageBox.StandardButton.No,
    )
    started: list[object] = []
    shell = _open(section_shell, path)
    monkeypatch.setattr(shell, "locate_movie", lambda *a: started.append(a))

    shell._locate_movie_dialog()

    assert started == []
    assert shell.status_message == "Locate movie cancelled: nothing was downloaded"


def test_a_locate_finishing_after_the_project_closed_is_not_applied(
    section_shell, qtbot, tmp_path
) -> None:
    path, (movie,) = _project(tmp_path)
    moved = tmp_path / "moved" / "movie_1.tif"
    moved.parent.mkdir()
    shutil.move(movie, moved)
    shell = _open(section_shell, path)

    assert shell.locate_movie("mov-1", moved)
    shell.close_project()
    _wait(qtbot, shell)

    assert shell.movie_switcher.count() == 0
    assert shell._movie_locations == {}


@pytest.mark.parametrize("first", ["fit", "locate"])
def test_two_overlapping_tasks_each_keep_their_indicator_and_cancel(
    section_shell, qtbot, tmp_path, monkeypatch, first
) -> None:
    # #1463: the fit and a movie locate run on two task services at once. Each keeps its
    # name and its Cancel in the status bar until its own end, whichever of them ends first.
    import threading

    from tether.gui import movie_locate
    from tether.gui.indicators import BusyIndicator
    from tether.gui.tasks import TaskState

    path, (movie,) = _project(tmp_path)
    moved = tmp_path / "moved" / "movie_1.tif"
    moved.parent.mkdir()
    shutil.move(movie, moved)
    shell = _open(section_shell, path)
    gates = {"fit": threading.Event(), "locate": threading.Event()}

    def held(name: str):
        def work(*_args, cancel, progress=None):
            while not gates[name].wait(0.01):
                cancel.raise_if_cancelled()
            return movie_locate.LocateResult()

        return work

    def shown() -> dict[str, object]:
        bar = shell.window.statusBar()
        return {w.task_name: w for w in bar.findChildren(BusyIndicator) if w.is_running()}

    monkeypatch.setattr(movie_locate, "locate_one", held("locate"))
    fits: list = []
    names = {"fit": "Idealizing project", "locate": "Checking movie_1.tif"}
    services = {"fit": shell._tasks, "locate": shell._movie_tasks}
    try:
        assert shell._tasks.start(
            held("fit"), label=names["fit"], on_finished=fits.append, cancellable=True
        )
        assert shell.locate_movie("mov-1", moved)
        assert set(shown()) == set(names.values())
        for indicator in shown().values():
            assert not indicator.isHidden() and not indicator.cancel_button.isHidden()

        gates[first].set()
        qtbot.waitUntil(lambda: not services[first].busy, timeout=10_000)
        last = "locate" if first == "fit" else "fit"
        (indicator,) = shown().values()
        assert indicator.task_name == names[last]
        assert not indicator.isHidden() and not indicator.cancel_button.isHidden()
        indicator.cancel_button.click()
        qtbot.waitUntil(lambda: not services[last].busy, timeout=10_000)
    finally:
        for gate in gates.values():
            gate.set()
    assert shown() == {}
    if last == "locate":
        assert shell.status_message == "Locate movie cancelled"
    else:
        assert [outcome.state for outcome in fits] == [TaskState.CANCELLED]


def test_two_missing_movies_of_one_name_are_told_apart_in_the_picker(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    # Codex review of #1459: identical labels resolved the second choice to the first movie.
    from pyqtgraph.Qt import QtWidgets

    from _movie_locate_store import project_with_movies

    first = _tiff(tmp_path / "raw" / "day1" / "scan.tif", 1)
    second = _tiff(tmp_path / "raw" / "day2" / "scan.tif", 2)
    path = project_with_movies(tmp_path, [first, second])
    first.unlink()
    second.unlink()
    shown: list[list[str]] = []

    def get_item(_parent, _title, _label, labels, *_args):
        shown.append(list(labels))
        return labels[1], True

    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", get_item)
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(tmp_path / "x.tif"), "")
    )
    shell = _open(section_shell, path)
    started: list[tuple[str, str]] = []
    monkeypatch.setattr(shell, "locate_movie", lambda movie_id, p: started.append((movie_id, p)))

    shell._locate_movie_dialog()

    (labels,) = shown
    assert len(set(labels)) == 2
    assert started == [("mov-2", str(tmp_path / "x.tif"))]


def test_a_vsi_movie_whose_frames_are_not_on_this_disk_is_not_opened(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    # CodeRabbit review of #1459: opening must not read cloud-only .ets frame files.
    from _movie_locate_store import project_with_movies
    from tether.io import adapters

    movie = tmp_path / "raw" / "scan.vsi"
    movie.parent.mkdir()
    movie.write_bytes(b"vsi header")
    frames = tmp_path / "raw" / "_scan_" / "stack1" / "frame_t.ets"
    frames.parent.mkdir(parents=True)
    frames.write_bytes(b"frames")
    path = project_with_movies(tmp_path, [movie])
    _offline(monkeypatch, frames)
    opened: list[object] = []
    monkeypatch.setattr(adapters, "open_movie_source", lambda p, *a, **k: opened.append(p))

    shell = _open(section_shell, path)

    assert _labels(shell) == ["scan.vsi (file not on this disk)"]
    assert opened == []


def test_a_local_copy_replaces_a_vsi_whose_frames_are_not_on_this_disk(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    # Codex closing review of #1459: the placeholder guard must run before the location
    # lookup, or a verified local copy of such a movie is never used.
    from _movie_locate_store import project_with_movies
    from tether.project.sources import file_sha256

    def vsi(folder: Path) -> tuple[Path, Path]:
        header = folder / "scan.vsi"
        frames = folder / "_scan_" / "stack1" / "frame_t.ets"
        frames.parent.mkdir(parents=True)
        header.write_bytes(b"vsi header")
        frames.write_bytes(b"frames" * 100)
        return header, frames

    movie, cloud_frames = vsi(tmp_path / "raw")
    path = project_with_movies(tmp_path, [movie])
    with h5py.File(path, "r+") as handle:  # the content checksum covers the frames too
        table = handle["movies"]["table"][:]
        table["sha256"][0] = file_sha256(movie).sha256
        handle["movies"]["table"][:] = table
    copy, _frames = vsi(tmp_path / "local")
    _offline(monkeypatch, cloud_frames)
    prefs = tmp_path / "prefs.json"
    shell = _open(section_shell, path, preferences_file=prefs)
    assert _labels(shell) == ["scan.vsi (file not on this disk)"]

    assert shell.locate_movie("mov-1", copy)
    _wait(qtbot, shell)

    assert shell.unavailable_movies() == []
    assert shell._project_movies[0].path == copy.absolute()
    shell.close()
    again = _open(section_shell, path, preferences_file=prefs)
    assert again.unavailable_movies() == []


def test_a_movie_linked_again_is_shown_when_curate_shows(section_shell, tmp_path) -> None:
    # #1515: the Import dock links a moved movie again; the switcher shows it from there,
    # without the project being opened again, and the next open finds it too.
    from tether.gui.shell import CURATE_SECTION, PREPARE_SECTION
    from tether.project.core import Project
    from tether.project.sources import relink_source

    path, (movie,) = _project(tmp_path)
    moved = tmp_path / "elsewhere" / "movie_1.tif"
    moved.parent.mkdir()
    movie.rename(moved)  # a move keeps the modification time the project recorded
    shell = _open(section_shell, path)
    assert _labels(shell) == ["movie_1.tif (file missing)"]
    shell.set_section(PREPARE_SECTION)

    project = Project.open(path)
    with project.write_lock():
        relink_source(project, "movie:mov-1", moved)
    shell.set_section(CURATE_SECTION)

    assert _labels(shell) == ["movie_1.tif"]
    assert shell.unavailable_movies() == []
    assert shell._project_movies[0].path == moved
    assert not shell.refresh_movies()  # every movie is shown: nothing is read again

    shell.close()
    again = _open(section_shell, path)
    assert again.unavailable_movies() == []
    assert again._project_movies[0].path == moved


def test_reading_the_movies_again_changes_nothing_when_nothing_moved(
    section_shell, tmp_path
) -> None:
    path, (movie,) = _project(tmp_path)
    movie.unlink()
    shell = _open(section_shell, path)
    panel_rows = dict(shell._movie_rows)

    assert not shell.refresh_movies()
    assert _labels(shell) == ["movie_1.tif (file missing)"]
    assert shell._movie_rows == panel_rows


def test_a_movie_linked_again_while_curate_shows_is_shown_at_once(
    section_shell, qtbot, tmp_path
) -> None:
    # #1562: the relink finishes in the Import dock while Curate is the current section
    # (the dock floated beside it); the switcher shows the movie without a section change.
    from tether.gui.shell import CURATE_SECTION

    path, (movie,) = _project(tmp_path)
    moved = tmp_path / "elsewhere" / "movie_1.tif"
    moved.parent.mkdir()
    movie.rename(moved)  # a move keeps the modification time the project recorded
    shell = _open(section_shell, path)
    shell.set_section(CURATE_SECTION)
    assert _labels(shell) == ["movie_1.tif (file missing)"]
    page = shell.import_page
    assert page._project is not None  # the shell opened the project writable

    assert page.relink("movie:mov-1", moved)
    qtbot.waitUntil(lambda: not page.busy, timeout=10_000)

    assert shell._section == CURATE_SECTION
    assert _labels(shell) == ["movie_1.tif"]
    assert shell.unavailable_movies() == []
    assert shell._project_movies[0].path == moved


def test_a_refused_relink_reads_the_movies_not_again(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui.shell import CURATE_SECTION

    path, (movie,) = _project(tmp_path)
    wrong = _tiff(tmp_path / "elsewhere" / "other.tif", 9)
    movie.unlink()
    shell = _open(section_shell, path)
    shell.set_section(CURATE_SECTION)
    page = shell.import_page
    assert page._project is not None  # the shell opened the project writable
    reads: list[bool] = []
    monkeypatch.setattr(page, "_on_relinked", lambda: reads.append(True))

    assert page.relink("movie:mov-1", wrong)
    qtbot.waitUntil(lambda: not page.busy, timeout=10_000)

    assert "Not linked" in page.message
    assert reads == []
    assert _labels(shell) == ["movie_1.tif (file missing)"]
