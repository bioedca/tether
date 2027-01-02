# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The import page of the Prepare section (#913), headless.

The first tests use the Qt-free steps the page calls, ``tether.services.movie_import``: a movie
description with each origin, a pair check, the frame view of a layout after frame steps, the
``extract`` requests of a recipe, and the source repair and the frame time of a project. The
``pytest-qt`` tests then drive the page: add (by the method and by a drop), pair, layout and
swap with the frame view before apply, the frame steps, a recipe, the use in the extraction
page, the link again of a moved source and a frame time from you that stays not verified until
confirmed, and the page as the Import dock of the shell's Prepare section. The last tests are the
dock's usability (#1944): the outputs in view, a frame time typed before a project exists and
carried into the extraction, the file names of the frame times, and the frame view's controls,
in a narrow dock too (#2228). A movie pair and a movie with geometry steps go to the extraction
page, whose store is the one of ``tether extract`` (#2761). The file names come with no read of a
molecule (#2055). Tab passes through the page's tables, and the arrow keys move inside them
(#2229). The control with the focus has a mark and is in view (#2322).
"""

from __future__ import annotations

import errno
import hashlib
import json
import sys
import threading

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

import h5py  # noqa: E402
import numpy as np  # noqa: E402
import tifffile  # noqa: E402

import test_batch_pairs as pairs  # noqa: E402
from _gui_harness import build_project, needs_qt  # noqa: E402
from tether.services import RequestRefused  # noqa: E402
from tether.services import movie_import as mi  # noqa: E402
from tether.services.base import CommandFailed  # noqa: E402

_FRAMES, _H, _W = 6, 32, 64


def _write_movie(path, frames: int = _FRAMES, dtype: str = "uint16", seed: int = 913):
    rng = np.random.default_rng(seed)
    data = rng.integers(0, 1000, size=(frames, _H, _W)).astype(dtype)
    tifffile.imwrite(path, data, photometric="minisblack")
    return path


def _project_with_moved_movie(tmp_path):
    """A project whose one movie was recorded at ``moved.tif`` and now is elsewhere."""
    project = build_project(tmp_path, name="repair.tether")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    movie = _write_movie(elsewhere / "moved.tif")
    digest = hashlib.sha256(movie.read_bytes()).hexdigest()
    with h5py.File(project.path, "r+") as f:
        table = f["movies/table"]
        row = table[0]
        row["uri"] = b"moved.tif"
        row["sha256"] = digest.encode()
        table[0] = row
    return project, movie


def _write_paged_movie(path, frames: int = _FRAMES):
    """A movie whose frames are separate pages with a directory between each, uncompressed.

    That is how the MetaMorph files of the public Papylio example data set keep their frames
    (#1940): every value is there, but not as one block the reader can map in place.
    """
    data = np.random.default_rng(1940).integers(0, 1000, size=(frames, _H, _W), dtype="uint16")
    with tifffile.TiffWriter(path) as writer:
        for frame in data:
            writer.write(frame, photometric="minisblack", metadata=None, description="frame")
    return path


# --- the Qt-free steps ------------------------------------------------------------------


def test_a_movie_is_described_with_its_reader_shape_pixel_type_and_origins(tmp_path) -> None:
    movie = mi.describe_movie(_write_movie(tmp_path / "a.tif"))
    assert movie.reader.startswith("TIFF")
    assert movie.shape == (_FRAMES, _H, _W)
    assert movie.pixel_type == "uint16"
    assert movie.frame_time is None
    by_name = {m.name: m for m in movie.metadata}
    assert by_name["Frame time (s)"].origin == "unknown"
    assert by_name["Frame time (s)"].value == ""
    assert mi.read_first_frame(movie.path).shape == (_H, _W)


def test_a_file_no_reader_opens_is_refused_with_its_name(tmp_path) -> None:
    junk = tmp_path / "junk.tif"
    junk.write_bytes(b"not a movie at all")
    with pytest.raises(RequestRefused, match="junk.tif"):
        mi.describe_movie(junk)


def test_a_pair_must_have_the_same_frames_and_pixel_type(tmp_path) -> None:
    donor = mi.describe_movie(_write_movie(tmp_path / "d.tif"))
    acceptor = mi.describe_movie(_write_movie(tmp_path / "a.tif", seed=1))
    mi.check_movie_pair(donor, acceptor)
    short = mi.describe_movie(_write_movie(tmp_path / "s.tif", frames=_FRAMES + 2))
    with pytest.raises(RequestRefused, match="frame count"):
        mi.check_movie_pair(donor, short)
    other = mi.describe_movie(_write_movie(tmp_path / "f.tif", dtype="float32"))
    with pytest.raises(RequestRefused, match="pixel type"):
        mi.check_movie_pair(donor, other)
    with pytest.raises(RequestRefused, match="itself"):
        mi.check_movie_pair(donor, donor)


def test_the_frame_view_reads_the_layout_in_the_frame_after_the_steps() -> None:
    frame = np.zeros((_H, _W))
    side = mi.frame_view(frame, mi.LayoutChoice())
    assert side.donor_rect == (1, 1, _H, _W // 2)
    assert side.acceptor_rect == (1, _W // 2 + 1, _H, _W)
    turned = mi.frame_view(frame, mi.LayoutChoice(kind="top-bottom", donor="top"), "rotate 90")
    assert turned.frame.shape == (_W, _H)
    assert turned.donor_rect == (1, 1, _W // 2, _H)
    swapped = mi.frame_view(frame, mi.LayoutChoice().swapped())
    assert swapped.donor_rect == side.acceptor_rect
    pair = mi.frame_view(frame, mi.LayoutChoice(), pair=True)
    assert pair.donor_rect == pair.acceptor_rect == (1, 1, _H, _W)


def test_a_layout_or_steps_that_do_not_fit_are_refused_with_the_reason() -> None:
    frame = np.zeros((_H, _W))
    with pytest.raises(RequestRefused, match="frame_steps"):
        mi.frame_view(frame, mi.LayoutChoice(), "spin 3")
    outside = mi.LayoutChoice(
        kind="rectangles", donor=None, donor_rect=(1, 1, 8, 8), acceptor_rect=(1, 60, 8, 67)
    )
    with pytest.raises(RequestRefused, match="outside"):
        mi.frame_view(frame, outside)
    overlap = mi.LayoutChoice(
        kind="rectangles", donor=None, donor_rect=(1, 1, 8, 8), acceptor_rect=(4, 4, 11, 11)
    )
    assert "overlap" in mi.frame_view(frame, overlap).warning


def test_an_extract_request_holds_the_layout_the_steps_and_a_pair(tmp_path) -> None:
    layout = mi.LayoutChoice(kind="top-bottom", donor="bottom")
    request = mi.extract_request("m.tif", "m.tether", layout, "rotate 90")
    assert (request.channel_layout, request.channel_layout_donor) == ("top-bottom", "bottom")
    assert request.frame_steps == "rotate 90"
    # Each file of a pair is one whole channel, so the layout is not for it (#2761).
    pair = mi.extract_request("d.tif", "d.tether", layout, "flip h", acceptor_movie="a.tif")
    assert (pair.movie, pair.acceptor_movie, pair.frame_steps) == ("d.tif", "a.tif", "flip h")
    assert pair.channel_layout is pair.channel_layout_donor is None
    with pytest.raises(RequestRefused, match="no applied movie"):
        mi.save_recipe(tmp_path / "r.json", [])


def test_a_moved_source_is_found_missing_and_linked_again_by_its_checksum(tmp_path) -> None:
    project, movie = _project_with_moved_movie(tmp_path)
    (source,) = [s for s in mi.read_project_sources(project.path) if s.role == "movie"]
    assert source.missing == "file missing"
    project.acquire_lock()
    try:
        wrong = _write_movie(tmp_path / "wrong.tif", seed=2)
        with pytest.raises(CommandFailed, match="checksum"):
            mi.relink_source(project, source.source_id, wrong)
        linked = mi.relink_source(project, source.source_id, movie)
    finally:
        project.release_lock()
    assert linked.missing is None
    assert linked.path.resolve() == movie.resolve()


def test_a_frame_time_from_you_is_not_verified_until_you_confirm_it(tmp_path) -> None:
    project = build_project(tmp_path, name="times.tether")
    (unknown,) = mi.read_frame_times(project.path)
    assert (unknown.seconds, unknown.state) == (0.0, "unknown")
    with pytest.raises(CommandFailed):  # no writer lock is held
        mi.give_frame_time(project, unknown.movie_id, 0.05)
    project.acquire_lock()
    try:
        given = mi.give_frame_time(project, unknown.movie_id, 0.05)
        assert (given.origin, given.verified, given.state) == (
            "user",
            False,
            "from you, not verified",
        )
        with pytest.raises(CommandFailed):
            mi.give_frame_time(project, unknown.movie_id, -1.0)
        confirmed = mi.confirm_frame_time(project, unknown.movie_id)
    finally:
        project.release_lock()
    assert confirmed.state == "from you, confirmed"


def test_values_shapes_and_pixel_names_read_as_the_page_shows_them(tmp_path) -> None:
    assert mi._value_text(None) == ""
    assert mi._value_text(("Cy3", "Cy5")) == "Cy3, Cy5"
    assert mi._value_text(0.05) == "0.05"
    assert mi._value_text(7) == "7"
    assert mi._pixel_name("<u2") == "uint16"
    assert mi._pixel_name(object()).startswith("<object")
    assert mi.describe_movie(_write_movie(tmp_path / "a.tif")).frame_shape == (_H, _W)


def test_a_reader_that_refuses_a_file_or_its_frames_is_a_refusal(tmp_path, monkeypatch) -> None:
    from tether.io import adapters

    movie = _write_movie(tmp_path / "a.tif")

    def refuse(_path):
        raise ValueError("the reader refuses it")

    monkeypatch.setattr(adapters, "open_movie_source", refuse)
    with pytest.raises(RequestRefused, match="refuses it"):
        mi.describe_movie(movie)
    monkeypatch.undo()

    class Broken:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read_frames(self, _start, _stop):
            raise OSError("a short read")

    monkeypatch.setattr(mi, "_open", lambda _path: (None, Broken()))
    with pytest.raises(RequestRefused, match="short read"):
        mi.read_first_frame(movie)


def test_rectangles_swap_and_steps_that_leave_the_frame_are_refused() -> None:
    rects = mi.LayoutChoice(
        kind="rectangles", donor=None, donor_rect=(1, 1, 8, 8), acceptor_rect=(1, 9, 8, 16)
    )
    swapped = rects.swapped()
    assert (swapped.donor_rect, swapped.acceptor_rect) == (rects.acceptor_rect, rects.donor_rect)
    assert rects.profile_texts()["channel_layout_donor_rect"] == "1, 1, 8, 8"
    with pytest.raises(RequestRefused, match="frame steps"):
        mi.frame_view(np.zeros((_H, _W)), mi.LayoutChoice(), "crop 1 1 999 999")


def test_unwritable_and_unreadable_files_are_failed_commands(tmp_path, monkeypatch) -> None:
    request = mi.extract_request("m.tif", "m.tether", mi.LayoutChoice())
    with pytest.raises(CommandFailed, match="r.json"):
        mi.save_recipe(tmp_path / "no-such-folder" / "r.json", [request])
    with pytest.raises(CommandFailed, match="gone.tether"):
        mi.read_project_sources(tmp_path / "gone.tether")
    with pytest.raises(CommandFailed, match="gone.tether"):
        mi.read_frame_times(tmp_path / "gone.tether")

    class Unreadable(type(tmp_path)):
        def stat(self, *, follow_symlinks=True):
            raise PermissionError("no access")

    assert mi._missing(Unreadable(tmp_path / "x.tif")) == "file unreadable"


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (FileNotFoundError(errno.ENOENT, "gone"), "file missing"),
        (PermissionError(errno.EACCES, "no access"), "file unreadable"),
        (OSError(errno.ELOOP, "too many links"), "file unreadable"),
    ],
)
def test_only_a_path_that_is_not_there_reads_as_missing(tmp_path, monkeypatch, error, said) -> None:
    def refuse(self, *, follow_symlinks=True):
        raise error

    monkeypatch.setattr(type(tmp_path), "stat", refuse)
    assert mi._missing(tmp_path / "x.tif") == said


def test_a_path_no_file_can_have_reads_as_missing_and_raises_nothing(tmp_path) -> None:
    assert mi._missing(tmp_path / "bad\x00name.tif") == "file missing"


# --- the page ---------------------------------------------------------------------------


@pytest.fixture
def page(qapp, qtbot):
    """The page alone, in the style that the application installs (#2408)."""
    pytest.importorskip("pytestqt")
    from tether.gui import theme
    from tether.gui.import_page import ImportPage

    theme.install(qapp)
    used: list = []
    lines: list[str] = []
    built = ImportPage(status=lines.append, use_movie=lambda *given: used.append(given))
    qtbot.addWidget(built.widget)
    built.used = used  # type: ignore[attr-defined]
    built.lines = lines  # type: ignore[attr-defined]
    yield built
    built.close()


def _add(page, qtbot, *paths) -> None:
    assert page.add_movies(paths)
    qtbot.waitUntil(lambda: not page.busy, timeout=10_000)


def _show(page, qtbot, index: int) -> None:
    """Move the frame slider to ``index`` and wait until its read ends."""
    page.set_frame(index)
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)


@needs_qt
def test_added_movies_show_their_details_and_a_bad_file_is_named(page, qtbot, tmp_path) -> None:
    junk = tmp_path / "junk.tif"
    junk.write_bytes(b"not a movie")
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"), junk, _write_movie(tmp_path / "b.tif"))
    assert [e.name for e in page.entries] == ["a.tif", "b.tif"]
    assert "Added 2 movie(s)" in page.message and "junk.tif" in page.message
    details = {setting: (value, origin) for setting, value, origin in page.details}
    assert details["Shape"] == (f"{_FRAMES} frames of {_H} x {_W} px", "from the file")
    assert details["Pixel type"] == ("uint16", "from the file")
    assert details["Frame time (s)"] == ("", "unknown")


@needs_qt
def test_a_drop_of_files_adds_the_movies(page, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore, QtGui

    movie = _write_movie(tmp_path / "dropped.tif")
    mime = QtCore.QMimeData()
    mime.setUrls([QtCore.QUrl.fromLocalFile(str(movie))])
    pos = QtCore.QPointF(5, 5)
    action = QtCore.Qt.DropAction.CopyAction
    buttons, mods = QtCore.Qt.MouseButton.NoButton, QtCore.Qt.KeyboardModifier.NoModifier
    page.widget.dropEvent(QtGui.QDropEvent(pos, action, mime, buttons, mods))
    qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
    assert [e.name for e in page.entries] == ["dropped.tif"]


@needs_qt
def test_each_layout_change_shows_on_the_frame_view_before_it_is_applied(
    page, qtbot, tmp_path
) -> None:
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    assert page.view.donor_rect == (1, 1, _H, _W // 2)
    page.set_layout(mi.LayoutChoice(kind="top-bottom", donor="bottom"))
    assert page.view.donor_rect == (_H // 2 + 1, 1, _H, _W)
    assert page.entries[0].applied is False  # shown, not applied
    assert page.swap_roles()
    assert page.view.donor_rect == (1, 1, _H // 2, _W)
    assert page.apply()
    entry = page.entries[0]
    assert entry.applied and entry.layout == mi.LayoutChoice(kind="top-bottom", donor="top")


@needs_qt
def test_frame_steps_show_on_the_view_and_bad_steps_are_not_applied(page, qtbot, tmp_path) -> None:
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    page.set_layout(mi.LayoutChoice(), "rotate 90")
    assert page.view.frame.shape == (_W, _H)
    assert page.apply() and page.entries[0].frame_steps == "rotate 90"
    page.set_layout(mi.LayoutChoice(), "spin 3")
    assert page.view is None
    assert not page.apply()
    assert "Not applied" in page.message and page.entries[0].frame_steps == "rotate 90"


@needs_qt
def test_two_movies_pair_as_donor_and_acceptor_and_a_bad_pair_is_refused(
    page, qtbot, tmp_path
) -> None:
    _add(
        page,
        qtbot,
        _write_movie(tmp_path / "d.tif"),
        _write_movie(tmp_path / "a.tif", seed=1),
        _write_movie(tmp_path / "s.tif", frames=_FRAMES + 2),
    )
    rows = page.movie_list
    rows.item(0).setSelected(True)
    rows.item(2).setSelected(True)
    assert not page.pair_selected()
    assert "frame count" in page.message
    rows.clearSelection()
    rows.item(0).setSelected(True)
    rows.item(1).setSelected(True)
    assert page.pair_selected()
    pair = page.entries[0]
    assert (pair.donor.name, pair.acceptor.name) == ("d.tif", "a.tif")
    assert page.view.donor_rect == page.view.acceptor_rect == (1, 1, _H, _W)
    assert page.swap_roles() and page.entries[0].donor.name == "a.tif"
    detail_names = [setting for setting, _v, _o in page.details]
    assert "Donor file: Reader" in detail_names and "Acceptor file: Reader" in detail_names
    rows.setCurrentRow(0)
    assert page.unpair_selected()
    assert [e.name for e in page.entries] == ["a.tif", "d.tif", "s.tif"]


@needs_qt
def test_a_recipe_holds_one_extract_step_per_applied_movie(page, qtbot, tmp_path) -> None:
    from tether.services.recipe import read_recipe

    _add(page, qtbot, _write_movie(tmp_path / "a.tif"), _write_movie(tmp_path / "b.tif"))
    page.movie_list.setCurrentRow(1)
    page.set_layout(mi.LayoutChoice(kind="side-by-side", donor="right"), "flip h")
    assert page.apply()
    written = page.save_recipe(tmp_path / "import.json")
    assert written is not None
    assert len(json.loads(written.read_text(encoding="utf-8"))["steps"]) == 1
    (step,) = read_recipe(written).steps
    assert step.request.movie == str(tmp_path / "b.tif")
    assert (step.request.channel_layout_donor, step.request.frame_steps) == ("right", "flip h")


@needs_qt
def test_use_in_extraction_gives_the_movie_and_its_layout(page, qtbot, tmp_path) -> None:
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    assert not page.use_in_extraction()  # not applied yet
    page.set_layout(mi.LayoutChoice(kind="top-bottom", donor="bottom"))
    assert page.apply() and page.use_in_extraction()
    ((path, geometry, frame_time, acceptor),) = page.used
    assert path == tmp_path / "a.tif" and frame_time is None and acceptor is None
    assert (geometry.layout.kind, geometry.layout.donor) == ("top-bottom", "bottom")
    page.set_layout(mi.LayoutChoice(kind="top-bottom", donor="bottom"), "rotate 90")
    assert page.apply() and page.use_in_extraction()
    assert page.used[-1][1].frame_steps == "rotate 90"


@needs_qt
def test_a_missing_source_is_linked_again_from_the_page(page, qtbot, tmp_path) -> None:
    project, movie = _project_with_moved_movie(tmp_path)
    page.set_project(project.path, None)
    (source,) = [s for s in page.sources if s.role == "movie"]
    assert source.missing == "file missing"
    assert not page.relink(source.source_id, movie)  # read-only: refused
    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        assert page.relink(source.source_id, movie)
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
    finally:
        project.release_lock()
    assert "Linked" in page.message
    assert [s.missing for s in page.sources if s.role == "movie"] == [None]


@needs_qt
def test_the_page_is_the_import_dock_of_prepare_and_asks_for_the_frame_time(section_shell) -> None:
    shell = section_shell("prepare")
    names = [dock.windowTitle() for dock in shell.section_docks("prepare")]
    assert names == ["Import"]
    page = shell.import_page
    assert shell.section_docks("prepare")[0].widget() is page.widget
    (time,) = page.frame_times
    assert time.state == "unknown"
    assert page.give_frame_time(time.movie_id, 0.1)
    assert page.frame_times[0].state == "from you, not verified"
    assert page.time_table.item(0, 2).text() == "from you, not verified"
    assert page.confirm_frame_time(time.movie_id)
    assert page.frame_times[0].state == "from you, confirmed"


@needs_qt
def test_a_runner_that_fails_on_one_movie_refuses_only_that_movie(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.io import adapters
    from tether.io.bioformats import BioformatsRunnerError

    real = adapters.open_movie_source
    broken = _write_movie(tmp_path / "broken.tif")

    def open_source(path):
        if str(path) == str(broken):
            raise BioformatsRunnerError("the runner stopped")
        return real(path)

    monkeypatch.setattr(adapters, "open_movie_source", open_source)
    _add(page, qtbot, broken, _write_movie(tmp_path / "good.tif"))
    assert [e.name for e in page.entries] == ["good.tif"]
    assert "broken.tif: the runner stopped" in page.message


@needs_qt
def test_no_write_while_another_writer_owns_the_project(qtbot, tmp_path) -> None:
    pytest.importorskip("pytestqt")
    from tether.gui.import_page import ImportPage

    asked: list[str] = []
    page = ImportPage(status=lambda _t: None, write_blocked=lambda f: asked.append(f) or True)
    qtbot.addWidget(page.widget)
    project, movie = _project_with_moved_movie(tmp_path)
    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        (time,) = page.frame_times
        assert not page.give_frame_time(time.movie_id, 0.1)
        assert page.frame_times[0].state == "unknown"
        (source,) = [s for s in page.sources if s.role == "movie"]
        assert not page.relink(source.source_id, movie)
        assert not page.busy and "background task" in page.message
    finally:
        page.close()
        project.release_lock()
    assert asked == ["Frame time", "Link again"]


@needs_qt
def test_no_fit_or_correction_pass_starts_while_a_source_is_linked_again(
    section_shell, monkeypatch
) -> None:
    from tether.gui.import_page import ImportPage

    shell = section_shell("prepare")
    assert shell._idealize_unavailable() is None
    monkeypatch.setattr(ImportPage, "writing", property(lambda _self: True))
    assert "linked again" in shell._idealize_unavailable()
    assert "linked again" in shell._correction_pass_unavailable()


# --- the CodeRabbit review of PR #1511 ------------------------------------------------


def test_a_hard_link_to_one_file_cannot_pair_with_it(tmp_path) -> None:
    import os

    movie = _write_movie(tmp_path / "d.tif")
    alias = tmp_path / "alias.tif"
    try:
        os.link(movie, alias)
    except OSError:
        pytest.skip("this filesystem makes no hard link")
    donor, acceptor = mi.describe_movie(movie), mi.describe_movie(alias)
    with pytest.raises(RequestRefused, match="itself"):
        mi.check_movie_pair(donor, acceptor)
    gone = mi.MovieDescription(tmp_path / "gone.tif", "TIFF", (1, 1, 1), "uint16", None, ())
    with pytest.raises(RequestRefused, match="gone.tif"):
        mi.check_movie_pair(donor, gone)


def test_the_description_and_the_frame_come_from_one_open(tmp_path, monkeypatch) -> None:
    from tether.io import adapters

    real, opened = adapters.open_movie_source, []

    def counting(path):
        opened.append(path)
        return real(path)

    monkeypatch.setattr(adapters, "open_movie_source", counting)
    movie, frame = mi.inspect_movie(_write_movie(tmp_path / "a.tif"))
    assert len(opened) == 1
    assert movie.frame_shape == frame.shape == (_H, _W)
    # A copy, not a view of the reader's memory map: the file is free once the read ends
    # (Windows refuses to write a file that is still mapped).
    assert frame.flags.owndata
    assert mi.read_first_frame(movie.path).flags.owndata


@needs_qt
def test_a_movie_added_again_replaces_its_entry_and_must_be_applied_again(
    page, qtbot, tmp_path
) -> None:
    movie = _write_movie(tmp_path / "a.tif")
    _add(page, qtbot, movie)
    assert page.apply() and page.entries[0].applied
    _write_movie(movie, frames=_FRAMES + 2, seed=5)  # the file changes on disk
    _add(page, qtbot, movie)
    (entry,) = page.entries
    assert entry.donor.shape[0] == _FRAMES + 2
    assert not entry.applied
    assert page.recipe_requests() == []
    assert not page.use_in_extraction()


@needs_qt
def test_a_pair_whose_file_changed_is_split_when_added_again(page, qtbot, tmp_path) -> None:
    donor = _write_movie(tmp_path / "d.tif")
    _add(page, qtbot, donor, _write_movie(tmp_path / "a.tif", seed=1))
    page.movie_list.item(0).setSelected(True)
    page.movie_list.item(1).setSelected(True)
    assert page.pair_selected()
    _write_movie(donor, frames=_FRAMES + 2)
    _add(page, qtbot, donor)
    assert [e.name for e in page.entries] == ["d.tif", "a.tif"]


@needs_qt
def test_two_movies_that_would_write_one_project_are_refused_by_name(page, qtbot, tmp_path) -> None:
    _add(page, qtbot, _write_movie(tmp_path / "sample.tif"), _write_movie(tmp_path / "sample.tiff"))
    for row in (0, 1):
        page.movie_list.setCurrentRow(row)
        assert page.apply()
    assert page.save_recipe(tmp_path / "r.json") is None
    assert "sample.tif and sample.tiff would both write sample.tether" in page.message


@needs_qt
def test_the_recipe_of_a_pair_runs(page, qtbot, tmp_path) -> None:
    from tether.cli import main

    donor, _acceptor = _add_pair(page, qtbot, tmp_path)
    assert page.apply()
    written = page.save_recipe(tmp_path / "r.json")
    assert written is not None and page.message == "Recipe saved: r.json."
    assert main(["run", str(written)]) == 0
    with h5py.File(donor.with_suffix(".tether"), "r") as f:
        assert len(f["movies/table"]) == 1 and len(f["molecules/table"]) == 3
        assert {s["original_name"] for s in f["sources/table"]} == {b"d.tif", b"a.tif"}


@needs_qt
def test_one_frame_time_goes_with_a_pair_and_two_are_refused(page, qtbot, tmp_path) -> None:
    donor, acceptor = _add_pair(page, qtbot, tmp_path)
    assert page.apply()
    page._typed[acceptor] = 0.05
    assert page.use_in_extraction()
    path, _geometry, frame_time, other = page.used[-1]
    assert (path, frame_time, other) == (donor, 0.05, acceptor)
    page._typed[donor] = 0.1
    assert not page.use_in_extraction() and "type the same frame time" in page.message


@needs_qt
def test_no_curation_write_while_a_source_is_linked_again(section_shell, monkeypatch) -> None:
    from tether.gui.import_page import ImportPage

    shell = section_shell("prepare")
    assert shell._writable_project("Accept") is not None
    monkeypatch.setattr(ImportPage, "writing", property(lambda _self: True))
    assert shell._writable_project("Accept") is None
    assert "linked again" in shell.status_message


@needs_qt
def test_text_from_files_and_readers_shows_as_plain_text(page) -> None:
    from pyqtgraph.Qt import QtCore

    plain = QtCore.Qt.TextFormat.PlainText
    for label in (page._message, page._project_note, page._view_note):
        assert label.textFormat() == plain
    flags = page._message.textInteractionFlags()
    assert flags & QtCore.Qt.TextInteractionFlag.TextSelectableByMouse


@needs_qt
def test_an_add_that_adds_nothing_keeps_the_draft(page, qtbot, tmp_path) -> None:
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    page.set_layout(mi.LayoutChoice(kind="top-bottom", donor="bottom"), "rotate 90")
    junk = tmp_path / "junk.tif"
    junk.write_bytes(b"not a movie")
    _add(page, qtbot, junk)
    assert "Added 0" not in page.message and "junk.tif" in page.message
    assert page.view.frame.shape == (_W, _H)  # the draft, not the saved layout
    assert page.entries[0].applied is False


@needs_qt
def test_a_movie_the_reader_cannot_map_is_refused_in_plain_words_with_what_to_do(
    page, qtbot, tmp_path
) -> None:
    from tether.gui.import_page import IMPORT_GUIDE

    paged = [_write_paged_movie(tmp_path / f"ssHJ1_{i}.tif") for i in (1, 2)]
    _add(page, qtbot, *paged, _write_movie(tmp_path / "good.tif"))
    assert [e.name for e in page.entries] == ["good.tif"]
    lines = page.message.splitlines()
    # What: one line for each file, whole, in plain words.
    assert lines[:4] == [
        "Added 1 movie(s).",
        "2 file(s) not added:",
        "• ssHJ1_1.tif: Tether cannot read how this file stores its frames.",
        "• ssHJ1_2.tif: Tether cannot read how this file stores its frames.",
    ]
    # Why, then what to do: the remedy that exists, and the guide that shows it.
    assert lines[4].startswith("Why: ") and "uncompressed TIFF" in lines[4]
    assert lines[5].startswith("What to do: ") and "File > Save As > Tiff" in lines[5]
    assert not page.guide_link.isHidden()
    assert IMPORT_GUIDE.removeprefix("docs/").removesuffix(".md") in page.guide_link.text()
    assert "memory-mappable" not in page.message
    # The technical cause is under Details, and the status bar gets one short line.
    assert page.message_details.count("is not memory-mappable") == 2
    assert page.lines[-1] == "Added 1 movie(s). Not added: 2 file(s), listed on the Import panel."
    # A saved copy whose frames are one block is added.
    with tifffile.TiffFile(paged[0]) as tif:
        tifffile.imwrite(tmp_path / "copy.tif", tif.asarray(), photometric="minisblack")
    _add(page, qtbot, tmp_path / "copy.tif")
    assert page.message == "Added 1 movie(s)."
    assert page.guide_link.isHidden() and page.message_details == ""


@needs_qt
def test_a_file_no_reader_opens_gives_its_reason_and_no_storage_remedy(page, qtbot, tmp_path):
    junk = tmp_path / "junk.tif"
    junk.write_bytes(b"not a movie")
    _add(page, qtbot, junk)
    first, second = page.message.splitlines()
    assert first == "1 file(s) not added:" and second.startswith("• junk.tif: ")
    assert "What to do" not in page.message and page.guide_link.isHidden()
    assert page.lines[-1] == "Not added: 1 file(s), listed on the Import panel."


@needs_qt
def test_the_storage_remedy_names_only_the_files_it_fixes(page, qtbot, tmp_path) -> None:
    junk = tmp_path / "junk.tif"
    junk.write_bytes(b"not a movie")
    _add(page, qtbot, junk, _write_paged_movie(tmp_path / "paged.tif"))
    lines = page.message.splitlines()
    assert lines[0] == "2 file(s) not added:" and lines[1].startswith("• junk.tif: ")
    why, todo = lines[3:]
    assert why.endswith("The frames of paged.tif are compressed, or kept in separate pieces.")
    assert todo.startswith("What to do: open paged.tif in Fiji and save a copy with ")
    assert "junk.tif" not in why + todo
    assert not page.guide_link.isHidden()


@needs_qt
@pytest.mark.parametrize("count", [1, 60])
def test_the_page_scrolls_to_a_refused_movie_and_frames_its_message(
    page, qtbot, tmp_path, count
) -> None:
    from pyqtgraph.Qt import QtWidgets

    page.widget.resize(480, 400)  # shorter than its contents
    with qtbot.waitExposed(page.widget):
        page.widget.show()
    [area] = page.widget.findChildren(QtWidgets.QScrollArea)
    bar, message = area.verticalScrollBar(), page._message
    assert bar.maximum() > 0 and bar.value() == 0
    refused = [tmp_path / f"junk_{i}.tif" for i in range(count)]
    for path in refused:
        path.write_bytes(b"not a movie")
    # A movie is added beside them: its details and its frame show above the message.
    _add(page, qtbot, _write_movie(tmp_path / "good.tif"), *refused)
    qtbot.wait(50)  # a late layout must not move the message away
    assert message.text().splitlines()[2].startswith("• junk_0.tif: ")
    seen = message.visibleRegion().boundingRect()
    assert seen.top() == 0  # its first line, also when it is taller than the panel
    assert seen.height() >= min(message.height(), area.viewport().height() - 1)
    # A frame marks it, so not colour alone, and the next message has none.
    assert message.frameWidth() > 0
    _add(page, qtbot, tmp_path / "good.tif")
    assert message.text() == "Added 1 movie(s)." and message.frameWidth() == 0


# --- Apply on several movies, and the last layout as the start of a new one (#1942) ---------


def _rectangles() -> mi.LayoutChoice:
    return mi.LayoutChoice(
        kind="rectangles", donor=None, donor_rect=(1, 1, _H, _W // 2), acceptor_rect=(1, 33, _H, _W)
    )


@needs_qt
def test_apply_sets_the_layout_of_each_selected_movie_and_names_the_count(
    page, qtbot, tmp_path
) -> None:
    _add(page, qtbot, *(_write_movie(tmp_path / f"{n}.tif", seed=i) for i, n in enumerate("abc")))
    page.movie_list.selectAll()
    page.set_layout(mi.LayoutChoice(kind="top-bottom", donor="bottom"), "flip h")
    assert page.apply()
    for entry in page.entries:
        assert entry.applied
        assert (entry.layout, entry.frame_steps) == (
            mi.LayoutChoice(kind="top-bottom", donor="bottom"),
            "flip h",
        )
    assert page.message == "Applied to 3 of 3 selected movies."
    assert page.lines[-1] == "Applied to 3 of 3 selected movies."
    assert page.movie_list.item(0).text() == "a.tif"  # no longer marked not applied


@needs_qt
def test_a_movie_that_refuses_the_layout_is_named_and_the_others_are_applied(
    page, qtbot, tmp_path
) -> None:
    small = tmp_path / "small.tif"
    tifffile.imwrite(small, np.zeros((_FRAMES, _H // 2, _W // 2), dtype="uint16"))
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"), small, _write_movie(tmp_path / "b.tif"))
    page.movie_list.selectAll()
    page.set_layout(_rectangles())
    assert page.apply()
    assert [e.applied for e in page.entries] == [True, False, True]
    assert page.entries[1].layout == mi.LayoutChoice()  # kept what it had
    first, refused = page.message.splitlines()
    assert first == "Applied to 2 of 3 selected movies."
    assert refused.startswith("Not applied to small.tif: channel layout")
    assert page.lines[-1].endswith("Not applied: 1, listed on the Import panel.")
    page.movie_list.clearSelection()
    page.movie_list.item(1).setSelected(True)
    assert not page.apply()  # the one that does not fit, alone, keeps the draft to correct
    assert page.message.startswith("Not applied: channel layout")
    assert page.draft() == (_rectangles(), "")


@needs_qt
def test_a_movie_with_no_layout_starts_from_the_last_applied_and_one_with_its_own(
    page, qtbot, tmp_path
) -> None:
    _add(page, qtbot, *(_write_movie(tmp_path / f"{n}.tif", seed=i) for i, n in enumerate("abc")))
    top_bottom = mi.LayoutChoice(kind="top-bottom", donor="bottom")
    page.movie_list.setCurrentRow(0)
    page.set_layout(top_bottom)
    assert page.apply()
    page.movie_list.setCurrentRow(1)
    assert page.draft() == (top_bottom, "")  # not reset to side-by-side and left
    assert not page.entries[1].applied
    assert page._view_note.text().startswith("Preview, not applied yet.")
    right = mi.LayoutChoice(kind="side-by-side", donor="right")
    page.set_layout(right, "flip h")
    assert page.apply()
    page.movie_list.setCurrentRow(0)
    assert page.draft() == (top_bottom, "")  # its own layout
    assert page._view_note.text().startswith("Applied.")
    page.movie_list.setCurrentRow(2)
    assert page.draft() == (right, "flip h")  # the last one applied
    assert page.entries[2].applied is False


@needs_qt
def test_a_pair_shown_does_not_give_its_hidden_layout_to_a_selected_single_movie(
    page, qtbot, tmp_path
) -> None:
    _add(
        page,
        qtbot,
        _write_movie(tmp_path / "d.tif"),
        _write_movie(tmp_path / "a.tif", seed=1),
        _write_movie(tmp_path / "single.tif", seed=2),
    )
    page.movie_list.clearSelection()
    page.movie_list.item(0).setSelected(True)
    page.movie_list.item(1).setSelected(True)
    assert page.pair_selected()
    page.movie_list.setCurrentRow(1)
    right = mi.LayoutChoice(kind="side-by-side", donor="right")
    page.set_layout(right)
    assert page.apply() and page.entries[1].layout == right
    page.movie_list.setCurrentRow(0)  # the pair: the layout boxes are hidden
    page.movie_list.item(1).setSelected(True)
    page.set_layout(mi.LayoutChoice(), "flip h")
    assert page.apply()
    assert page.entries[0].frame_steps == "flip h"
    assert (page.entries[1].layout, page.entries[1].frame_steps) == (right, "")
    assert "Not applied to single.tif: the movie pair shown hides the layout boxes" in page.message


# --- the dock's usability (#1944) ---------------------------------------------------------


def _spots_movie(path):
    """Twelve frames of three donor and three acceptor spots: a movie extraction finds."""
    rows, cols = np.mgrid[0:64, 0:96]
    frame = np.full((64, 96), 80.0)
    for x, y in [(12, 12), (24, 40), (16, 52), (61, 12), (73, 40), (65, 52)]:
        frame += 400.0 * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    data = np.ascontiguousarray(np.broadcast_to(frame, (12, 64, 96)), dtype="uint16")
    tifffile.imwrite(path, data, photometric="minisblack")
    return path


def _add_pair(page, qtbot, folder) -> tuple:
    """Add the two files of one acquisition to the dock as a movie pair; return their paths."""
    donor, acceptor = pairs._channels()
    files = pairs._write(folder / "d.tif", donor), pairs._write(folder / "a.tif", acceptor)
    _add(page, qtbot, *files)
    page.movie_list.selectAll()
    assert page.pair_selected()
    return files


def _type_frame_time(page, text: str) -> None:
    table = page.details_table
    (row,) = [r for r in range(table.rowCount()) if table.item(r, 0).text() == "Frame time (s)"]
    table.item(row, 1).setText(text)


@needs_qt
def test_both_outputs_stay_in_view_at_a_dock_height_of_700_px(qapp, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import theme
    from tether.gui.import_page import ImportPage

    theme.install(qapp)
    page = ImportPage(status=lambda _t: None, use_movie=lambda *_a: None)
    qtbot.addWidget(page.widget)
    page.widget.resize(480, 700)
    page.widget.show()
    qtbot.waitExposed(page.widget)
    buttons = {b.text(): b for b in page.widget.findChildren(QtWidgets.QPushButton)}
    for name in ("Save &recipe…", "Use in &extraction"):
        button = buttons[name]
        top_left = button.mapTo(page.widget, button.rect().topLeft())
        assert button.isVisible() and not button.visibleRegion().isEmpty(), name
        assert top_left.y() >= 0 and top_left.y() + button.height() <= 700, name
    page.close()


@needs_qt
def test_a_typed_frame_time_reads_from_you_and_goes_with_the_movie(page, qtbot, tmp_path) -> None:
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    headers = [page.details_table.horizontalHeaderItem(c).text() for c in range(3)]
    assert headers == ["Setting", "Value", "Origin"]
    details = {setting: (value, origin) for setting, value, origin in page.details}
    assert details["Frame time (s)"] == ("", "unknown")
    _type_frame_time(page, "fast")  # not a number: refused, still unknown
    assert "not a number of seconds" in page.message
    assert {s: (v, o) for s, v, o in page.details}["Frame time (s)"] == ("", "unknown")
    _type_frame_time(page, "0.05")
    details = {setting: (value, origin) for setting, value, origin in page.details}
    assert details["Frame time (s)"] == ("0.05", "from you")
    assert details["Shape"][1] == "from the file"  # a value from the file cannot be typed
    page.set_layout(mi.LayoutChoice())
    assert page.apply() and page.use_in_extraction()
    ((path, _geometry, frame_time, _acceptor),) = page.used
    assert (path, frame_time) == (tmp_path / "a.tif", 0.05)
    assert "with the frame time 0.05 s" in page.message


@needs_qt
def test_a_frame_time_typed_before_a_project_reaches_the_new_project(
    section_shell, qtbot, tmp_path
) -> None:
    shell = section_shell("prepare", project=False)
    page, extraction = shell.import_page, shell.extraction
    movie = _spots_movie(tmp_path / "spots.tif")
    _add(page, qtbot, movie)
    _type_frame_time(page, "0.05")
    page.set_layout(mi.LayoutChoice())
    assert page.apply() and page.use_in_extraction()
    assert extraction.given_frame_time() == 0.05
    qtbot.waitUntil(lambda: "spots.tif:" in extraction.summary_label.text(), timeout=10_000)
    assert "frame time 0.05 s, from you" in extraction.summary_label.text()
    # The New project group shows the frame time with its origin (#1951).
    assert extraction.frame_time_field.text() == "0.05"
    assert extraction.frame_time_origin.text().startswith("From you, typed in the Import dock")
    output = tmp_path / "spots.tether"
    extraction.set_condition("WT")
    assert extraction.extract(output)
    qtbot.waitUntil(lambda: not extraction.busy, timeout=60_000)
    assert extraction.last_result.summary.n_molecules == 3
    assert "Condition WT; frame time 0.05 s, from you, not verified" in (
        extraction.result_label.text()
    )
    (time,) = mi.read_frame_times(output)
    assert (time.seconds, time.origin, time.verified) == (0.05, "user", False)
    with h5py.File(output, "r") as f:
        assert len(f["movies/table"]) == 1  # the movie went in once


def _extract_as_the_command(shell, qtbot, tmp_path, movie, *options: str) -> None:
    """Extract the movie of the page, and check that the store is that of ``tether extract``."""
    from test_gui_extraction_queue import _store
    from tether.cli import main

    extraction, typed = shell.extraction, tmp_path / "typed" / "m.tether"
    for folder in ("page", "typed"):
        (tmp_path / folder).mkdir()
    extraction.set_condition("WT")
    assert extraction.extract(tmp_path / "page" / "m.tether"), extraction.error_label.text()
    qtbot.waitUntil(lambda: not extraction.busy, timeout=60_000)
    arguments = ["extract", str(movie), "-o", str(typed), "--condition", "WT", *options]
    assert main(arguments) == 0
    assert extraction.last_result is not None, extraction.result_label.text()
    assert extraction.last_result.summary.n_molecules == 3
    # After a new project, the page also calculates the feature values.
    stored = [
        entry for entry in _store(tmp_path / "page" / "m.tether") if "features" not in entry[0]
    ]
    assert stored == _store(typed)


@needs_qt
def test_a_pair_goes_from_the_dock_to_the_store_of_the_command(
    section_shell, qtbot, tmp_path
) -> None:
    shell = section_shell("prepare", project=False)
    donor, acceptor = _add_pair(shell.import_page, qtbot, tmp_path)
    assert shell.import_page.apply() and shell.import_page.use_in_extraction()
    label = shell.extraction.geometry_label
    assert not label.isHidden() and "a.tif is the acceptor file" in label.text()
    assert "channel_layout" not in shell.extraction.shown_options()
    assert "d.tif + a.tif: a movie pair; a native fit" in shell.extraction._extract_plan()
    _extract_as_the_command(shell, qtbot, tmp_path, donor, "--acceptor-movie", str(acceptor))


@needs_qt
def test_a_movie_with_steps_goes_from_the_dock_to_the_store_of_the_command(
    section_shell, qtbot, tmp_path
) -> None:
    shell = section_shell("prepare", project=False)
    page = shell.import_page
    donor, acceptor = pairs._channels()
    frame = np.hstack([donor, acceptor[:, ::-1]])  # the acceptor half is stored mirrored
    movie = pairs._write(tmp_path / "turned.tif", np.rot90(frame, 1))
    _add(page, qtbot, movie)
    steps = {"frame_steps": "rotate 90", "acceptor_recipe": "flip h"}
    page.set_geometry(mi.GeometryChoice(**steps))
    assert page.apply() and page.use_in_extraction(), page.message
    assert "whole frame: rotate 90; acceptor channel: flip h" in (
        shell.extraction.geometry_label.text()
    )
    options = ("--frame-steps", "rotate 90", "--acceptor-recipe", "flip h")
    options += ("--channel-layout", "side-by-side", "--layout-donor", "left")
    _extract_as_the_command(shell, qtbot, tmp_path, movie, *options)


@needs_qt
def test_the_frame_times_name_each_movie_by_its_file_and_the_id_is_for_experts(
    page, tmp_path
) -> None:
    project, _movie = _project_with_moved_movie(tmp_path)
    page.set_project(project.path, None)
    (time,) = page.frame_times
    item = page.time_table.item(0, 0)
    assert item.text() == "moved.tif" != time.movie_id
    assert item.toolTip() == "moved.tif"
    page.set_detail_level("expert")
    assert page.time_table.item(0, 0).toolTip() == f"moved.tif\nMovie id: {time.movie_id}"
    page.set_project(project.path, None)  # a refresh keeps the level
    assert page.time_table.item(0, 0).toolTip() == f"moved.tif\nMovie id: {time.movie_id}"
    page.set_detail_level("simple")
    assert page.time_table.item(0, 0).toolTip() == "moved.tif"


@needs_qt
def test_the_tooltip_of_a_long_name_is_the_whole_name_in_both_project_tables(
    page, tmp_path
) -> None:
    # #2300: the column cuts a long name, and two movies can start with the same words.
    stems = ("made_up_construct_with_a_long_name_010", "made_up_construct_with_a_long_name_011")
    project, files = _project_with_two_moved_movies(tmp_path, stems=stems)
    names = [file.name for file in files]
    page.set_project(project.path, None)
    assert _tooltips(page.source_table) == _tooltips(page.time_table) == names
    page.set_detail_level("expert")
    assert _tooltips(page.source_table) == names
    assert _tooltips(page.time_table) == [f"{file.name}\nMovie id: {file.stem}" for file in files]


@needs_qt
def test_the_frame_time_table_names_the_movies_without_a_read_of_the_molecules(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.services import movies

    project, movie = _project_with_moved_movie(tmp_path)
    movie_reads, tables = [], []
    read_movies, read_table = movies.read_project_movies, h5py.Dataset.__getitem__

    def counted(path):
        movie_reads.append(path)
        return read_movies(path)

    def recorded(dataset, *args, **kwargs):
        tables.append(dataset.name)
        return read_table(dataset, *args, **kwargs)

    monkeypatch.setattr(movies, "read_project_movies", counted)
    monkeypatch.setattr(h5py.Dataset, "__getitem__", recorded)

    def names_after(done: bool) -> str:
        """Return the name on show; the step read the movie rows, and no molecule."""
        assert done
        assert movie_reads == []
        assert "/movies/table" in tables
        assert not [name for name in tables if name.startswith("/molecules")]
        tables.clear()
        assert page.time_table.rowCount() == 1
        return page.time_table.item(0, 0).text()

    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        assert names_after(True) == "moved.tif"
        (time,) = page.frame_times
        assert names_after(page.give_frame_time(time.movie_id, 0.1)) == "moved.tif"
        assert names_after(page.confirm_frame_time(time.movie_id)) == "moved.tif"
        assert page.frame_times[0].state == "from you, confirmed"
        (source,) = [s for s in page.sources if s.role == "movie"]
        assert page.relink(source.source_id, movie)
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
        assert names_after("Linked" in page.message) == "moved.tif"
    finally:
        project.release_lock()


@needs_qt
def test_the_frame_view_fits_sets_its_contrast_and_shows_any_frame(page, qtbot, tmp_path) -> None:
    movie = _write_movie(tmp_path / "a.tif")
    data = tifffile.imread(movie)
    _add(page, qtbot, movie)
    (x0, x1), (y0, y1) = page.plot.getViewBox().viewRange()
    assert x0 <= 0 and x1 >= _W and y0 <= 0 and y1 >= _H  # fitted on load
    low, high = np.percentile(data[0].astype(float), (0.5, 99.5))
    assert page.levels == pytest.approx((low, high))
    page.plot.getViewBox().scaleBy((0.2, 0.2))  # zoom in, then fit again
    page.fit_view()
    (x0, x1), _y = page.plot.getViewBox().viewRange()
    assert x0 <= 0 and x1 >= _W
    black, white = page._level_fields  # the contrast control sets the levels
    black.setValue(0.0)
    white.setValue(50.0)
    assert page.levels == (0.0, 50.0)
    assert (black.value(), white.value()) == (0.0, 50.0)
    white.setValue(-5.0)  # white below black: refused, the levels stay
    assert page.levels == (0.0, 50.0) and white.value() == 50.0
    assert "must be above black" in page.message
    assert tuple(page._image.levels) == (0.0, 50.0)
    _show(page, qtbot, 3)
    assert page.frame_slider.value() == 3
    assert np.array_equal(page.view.frame, data[3])
    assert page.levels == (0.0, 50.0)  # a new frame keeps the contrast the user set
    page.auto_contrast()
    low, high = np.percentile(data[3].astype(float), (0.5, 99.5))
    assert page.levels == pytest.approx((low, high))


@needs_qt
def test_the_contrast_fields_keep_the_levels_of_a_floating_point_movie(
    page, qtbot, tmp_path
) -> None:
    movie = tmp_path / "float.tif"
    data = np.random.default_rng(3).uniform(0.0, 0.01, size=(_FRAMES, _H, _W)).astype("float32")
    tifffile.imwrite(movie, data, photometric="minisblack")
    _add(page, qtbot, movie)
    black, white = page._level_fields
    low, high = page.levels
    assert 0.0 < low < high < 0.01
    # Each field holds its level to a thousandth of the range of values, not to 0.0.
    assert (black.value(), white.value()) == pytest.approx((low, high), abs=(high - low) * 1e-3)
    black.setValue(0.002)
    white.setValue(0.008)
    assert page.levels == pytest.approx((0.002, 0.008))


@needs_qt
def test_a_movie_added_again_loses_the_frame_time_typed_for_the_old_file(
    page, qtbot, tmp_path
) -> None:
    movie = _write_movie(tmp_path / "a.tif")
    _add(page, qtbot, movie)
    _type_frame_time(page, "0.05")
    _write_movie(movie, seed=2)  # another movie under the same name
    _add(page, qtbot, movie)
    assert {s: (v, o) for s, v, o in page.details}["Frame time (s)"] == ("", "unknown")
    page.set_layout(mi.LayoutChoice())
    assert page.apply() and page.use_in_extraction()
    assert page.used[-1][2] is None


@needs_qt
def test_a_frame_that_cannot_be_read_leaves_the_frame_on_show(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui import import_page as ip

    movie = _write_movie(tmp_path / "a.tif")
    data = tifffile.imread(movie)
    _add(page, qtbot, movie)
    _show(page, qtbot, 2)
    assert np.array_equal(page.view.frame, data[2])

    def refuse(_path, _index):
        raise OSError("the disk went away")

    monkeypatch.setattr(ip, "_read_frame", refuse)
    _show(page, qtbot, 4)
    assert "Frame 5 not shown: the disk went away" in page.message
    assert page.frame_slider.value() == 2
    page.set_layout(mi.LayoutChoice(kind="top-bottom", donor="top"))  # a redraw
    assert np.array_equal(page.view.frame, data[2])


@needs_qt
def test_auto_contrast_gives_the_fields_the_decimals_of_the_frame_on_show(
    page, qtbot, tmp_path
) -> None:
    movie = tmp_path / "float.tif"
    data = np.zeros((_FRAMES, _H, _W), dtype="float32")
    rng = np.random.default_rng(4)
    data[0] = rng.uniform(0.0, 1000.0, size=(_H, _W))
    data[3] = rng.uniform(0.0, 0.01, size=(_H, _W))
    tifffile.imwrite(movie, data, photometric="minisblack")
    _add(page, qtbot, movie)
    _show(page, qtbot, 3)
    page.auto_contrast()
    black, white = page._level_fields
    low, high = page.levels
    assert 0.0 < low < high < 0.01
    assert (black.value(), white.value()) == pytest.approx((low, high), abs=(high - low) * 1e-3)


# --- the frame slider reads on a worker of its own (#2041) --------------------------------


class _SlowReader:
    """``_read_frame`` that waits for ``gate`` before each read, as a slow disk does."""

    def __init__(self, read) -> None:
        self._read = read
        self.gate = threading.Event()
        self.started: list[int] = []
        self.threads: set[int] = set()

    def __call__(self, path, index):
        self.started.append(index)
        self.threads.add(threading.get_ident())
        # The bound only ends a test that fails; each test opens the gate itself.
        if not self.gate.wait(20):
            raise OSError("the gate stayed closed")
        return self._read(path, index)


@pytest.fixture
def slow(monkeypatch):
    from tether.gui import import_page as ip

    reader = _SlowReader(ip._read_frame)
    monkeypatch.setattr(ip, "_read_frame", reader)
    yield reader
    reader.gate.set()  # leave no worker waiting


@needs_qt
def test_the_window_stays_live_while_the_slider_reads_its_frame(
    page, qtbot, tmp_path, slow
) -> None:
    from pyqtgraph.Qt import QtCore

    movie = _write_movie(tmp_path / "a.tif")
    data = tifffile.imread(movie)
    _add(page, qtbot, movie)
    ticks: list[int] = []
    timer = QtCore.QTimer()
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start(0)
    page.set_frame(3)
    qtbot.waitUntil(lambda: slow.started == [3] and len(ticks) >= 5, timeout=10_000)
    timer.stop()
    assert page.reading_frame  # the event loop ran while the read did not return
    assert slow.threads.isdisjoint({threading.get_ident()})
    assert np.array_equal(page.view.frame, data[0])  # the frame on show stays meanwhile
    slow.gate.set()
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)
    assert np.array_equal(page.view.frame, data[3])
    assert page._frame_label.text() == f"Frame 4 of {_FRAMES}"


@needs_qt
def test_only_the_frame_the_slider_ends_on_is_shown(
    page, qtbot, tmp_path, slow, monkeypatch
) -> None:
    movie = _write_movie(tmp_path / "a.tif")
    data = tifffile.imread(movie)
    _add(page, qtbot, movie)
    shown: list[int] = []
    show = page._show_frame
    monkeypatch.setattr(page, "_show_frame", lambda f, i: (shown.append(i), show(f, i)))
    for index in (1, 4, 2):
        page.set_frame(index)
    slow.gate.set()
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)
    assert shown == [2]
    assert np.array_equal(page.view.frame, data[2])
    assert slow.started == [1, 2]  # a move passed over while a read runs is never read

    slow.gate.clear()
    page.set_frame(4)
    page.set_frame(2)  # back to the frame on show: nothing to wait for
    assert not page.reading_frame
    page.set_frame(5)
    page.set_frame(0)  # the first frame is in memory: at once, with the read still running
    assert not page.reading_frame
    assert np.array_equal(page.view.frame, data[0])
    slow.gate.set()
    qtbot.waitUntil(lambda: not page._frame_tasks.busy, timeout=10_000)
    assert shown == [2, 0]
    assert np.array_equal(page.view.frame, data[0]) and page.frame_slider.value() == 0


@needs_qt
def test_a_read_of_a_movie_no_longer_shown_is_dropped(page, qtbot, tmp_path, slow) -> None:
    a, b = _write_movie(tmp_path / "a.tif"), _write_movie(tmp_path / "b.tif", seed=2)
    _add(page, qtbot, a, b)
    page.movie_list.setCurrentRow(0)
    page.set_frame(3)
    page.movie_list.setCurrentRow(1)
    assert not page.reading_frame
    slow.gate.set()
    qtbot.waitUntil(lambda: not page._frame_tasks.busy, timeout=10_000)
    assert np.array_equal(page.view.frame, tifffile.imread(b)[0])
    assert page.frame_slider.value() == 0


@needs_qt
def test_a_read_of_a_file_since_added_again_is_dropped(page, qtbot, tmp_path, monkeypatch) -> None:
    from tether.gui import import_page as ip

    movie = _write_movie(tmp_path / "a.tif")
    _add(page, qtbot, movie)
    gate, reads = threading.Event(), []

    def read(_path, index):
        reads.append(index)
        if len(reads) == 1:  # the read of the old file ends last
            gate.wait(20)
        return np.full((_H, _W), len(reads), dtype="uint16")

    monkeypatch.setattr(ip, "_read_frame", read)
    page.set_frame(3)
    qtbot.waitUntil(lambda: reads == [3], timeout=10_000)
    _add(page, qtbot, movie)
    page.set_frame(3)  # the same path and frame, of the file added again
    gate.set()
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)
    assert reads == [3, 3]
    assert np.all(page.view.frame == 2)


@needs_qt
def test_a_failed_read_that_is_no_longer_wanted_says_nothing(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui import import_page as ip

    movie = _write_movie(tmp_path / "a.tif")
    data = tifffile.imread(movie)
    _add(page, qtbot, movie)
    read, gate = ip._read_frame, threading.Event()

    def refuse_five(path, index):
        gate.wait(20)
        if index == 5:
            raise OSError("the disk went away")
        return read(path, index)

    monkeypatch.setattr(ip, "_read_frame", refuse_five)
    before = page.message
    page.set_frame(5)
    page.set_frame(1)
    gate.set()
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)
    assert page.message == before
    assert page.frame_slider.value() == 1
    assert np.array_equal(page.view.frame, data[1])


@needs_qt
def test_a_slider_read_does_not_hold_add_movies_back(page, qtbot, tmp_path, slow) -> None:
    a, b = _write_movie(tmp_path / "a.tif"), _write_movie(tmp_path / "b.tif", seed=2)
    _add(page, qtbot, a)
    page.set_frame(3)
    qtbot.waitUntil(lambda: slow.started == [3], timeout=10_000)
    _add(page, qtbot, b)  # starts and ends while the frame read runs
    assert not slow.gate.is_set() and page._frame_tasks.busy
    assert [e.name for e in page.entries] == ["a.tif", "b.tif"]
    assert np.array_equal(page.view.frame, tifffile.imread(b)[0])


@needs_qt
def test_a_slider_move_does_not_drop_a_running_link_again(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    project, moved = _project_with_moved_movie(tmp_path)
    movie = _write_movie(tmp_path / "a.tif")
    _add(page, qtbot, movie)
    gate, relink = threading.Event(), mi.relink_source

    def slow_relink(*args, **kwargs):
        gate.wait(20)
        return relink(*args, **kwargs)

    monkeypatch.setattr(mi, "relink_source", slow_relink)
    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        (source,) = [s for s in page.sources if s.role == "movie"]
        assert page.relink(source.source_id, moved)
        _show(page, qtbot, 3)  # read and shown while the link again runs
        assert page.writing
        assert np.array_equal(page.view.frame, tifffile.imread(movie)[3])
        gate.set()
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
    finally:
        gate.set()
        project.release_lock()
    assert "Linked" in page.message
    assert [s.missing for s in page.sources if s.role == "movie"] == [None]


@needs_qt
def test_closing_the_page_drops_a_running_frame_read(page, qtbot, tmp_path, slow) -> None:
    from pyqtgraph.Qt import QtWidgets

    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    page.set_frame(3)
    page.close()
    assert not page.reading_frame and not page._frame_tasks.busy
    assert QtWidgets.QApplication.overrideCursor() is None


# --- the label beside the slider names the frame being read (#2205) -----------------------


@needs_qt
def test_the_label_names_the_frame_being_read_and_then_the_frame_on_show(
    page, qtbot, tmp_path, slow
) -> None:
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    label = page._frame_label
    assert label.text() == f"Frame 1 of {_FRAMES}"
    page.set_frame(3)
    assert label.text() == "Reading frame 4…"
    page.set_frame(4)  # waits for the read of frame 4 to end: the label names the frame wanted
    assert label.text() == "Reading frame 5…"
    slow.gate.set()
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)
    assert label.text() == f"Frame 5 of {_FRAMES}"


@needs_qt
def test_the_label_names_the_frame_on_show_after_a_read_that_failed(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui import import_page as ip

    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    _show(page, qtbot, 2)

    def refuse(_path, _index):
        raise OSError("the disk went away")

    monkeypatch.setattr(ip, "_read_frame", refuse)
    page.set_frame(4)
    assert page._frame_label.text() == "Reading frame 5…"
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)
    assert "Frame 5 not shown" in page.message
    assert page._frame_label.text() == f"Frame 3 of {_FRAMES}"


@needs_qt
def test_the_label_drops_a_read_that_is_no_longer_wanted(page, qtbot, tmp_path, slow) -> None:
    a = _write_movie(tmp_path / "a.tif")
    b = _write_movie(tmp_path / "b.tif", frames=_FRAMES + 2, seed=2)
    _add(page, qtbot, a, b)
    page.movie_list.setCurrentRow(0)
    label = page._frame_label
    page.set_frame(3)
    page.set_frame(0)  # back to the frame on show, with the read still running
    assert label.text() == f"Frame 1 of {_FRAMES}"
    page.set_frame(3)
    assert label.text() == "Reading frame 4…"
    page.movie_list.setCurrentRow(1)
    assert label.text() == f"Frame 1 of {_FRAMES + 2}"
    slow.gate.set()
    qtbot.waitUntil(lambda: not page._frame_tasks.busy, timeout=10_000)
    assert label.text() == f"Frame 1 of {_FRAMES + 2}"  # the end of the old read says nothing


@needs_qt
def test_the_end_of_a_read_does_not_move_a_drag_of_the_slider(page, qtbot, tmp_path, slow) -> None:
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    frames = 120
    _add(page, qtbot, _write_movie(tmp_path / "a.tif", frames=frames))
    page.widget.resize(480, 700)
    with qtbot.waitExposed(page.widget):
        page.widget.show()
    slider = page.frame_slider

    def mouse(kind: str, x: int, button: str, buttons: str) -> None:
        at, of = QtCore.QPointF(x, slider.height() / 2), QtCore.Qt.MouseButton
        event = QtGui.QMouseEvent(
            getattr(QtCore.QEvent.Type, kind),
            at,
            QtCore.QPointF(slider.mapToGlobal(at)),
            getattr(of, button),
            getattr(of, buttons),
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        QtWidgets.QApplication.sendEvent(slider, event)

    QtWidgets.QApplication.processEvents()
    width = slider.width()
    page.set_frame(30)
    QtWidgets.QApplication.processEvents()  # lay the row out with the new text
    assert slider.width() == width
    option = QtWidgets.QStyleOptionSlider()
    slider.initStyleOption(option)
    style = QtWidgets.QStyle
    handle = slider.style().subControlRect(
        style.ComplexControl.CC_Slider, option, style.SubControl.SC_SliderHandle, slider
    )
    x = handle.center().x()
    mouse("MouseButtonPress", x, "LeftButton", "LeftButton")
    mouse("MouseMove", x + 20, "NoButton", "LeftButton")
    held = slider.sliderPosition()
    assert slider.isSliderDown() and held > 30

    slow.gate.set()  # the read ends, and the label changes, during the drag
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)
    QtWidgets.QApplication.processEvents()
    assert page._frame_label.text() == f"Frame 31 of {frames}"
    assert slider.width() == width
    mouse("MouseMove", x + 20, "NoButton", "LeftButton")
    assert slider.sliderPosition() == held  # the same mouse position: the same frame
    assert slow.started == [30]  # a drag reads nothing until the handle is released
    mouse("MouseButtonRelease", x + 20, "LeftButton", "NoButton")
    qtbot.waitUntil(lambda: not page.reading_frame, timeout=10_000)
    assert slow.started == [30, held]
    assert page._frame_label.text() == f"Frame {held + 1} of {frames}"


# --- a narrow dock (#2228) ----------------------------------------------------------------


@needs_qt
def test_a_narrow_dock_shows_every_control_without_a_sideways_scroll(page, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    _add(page, qtbot, _write_movie(tmp_path / "a.tif", frames=1200))
    page.widget.resize(345, 700)
    with qtbot.waitExposed(page.widget):
        page.widget.show()
    QtWidgets.QApplication.processEvents()
    assert page.widget.width() == 345
    label, slider = page._frame_label, page.frame_slider
    assert label.text() == "Frame 1 of 1200"
    assert label.width() >= label.sizeHint().width()  # the text is whole

    # Each control, with the part of it past the right edge: a failure names the wide row.
    viewport = page._scroll.viewport()
    kinds = (QtWidgets.QAbstractButton, QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox)
    inside = page._scroll.widget()
    controls = [label, slider, *(w for kind in kinds for w in inside.findChildren(kind))]
    assert {page._confirm_button, *page._level_fields} <= set(controls)
    past = {
        w.accessibleName() or w.text(): over
        for w in controls
        if w.isVisible()
        and (over := w.mapTo(viewport, QtCore.QPoint(w.width(), 0)).x() - viewport.width()) > 0
    }
    assert not past
    assert page._scroll.horizontalScrollBar().maximum() == 0

    # Wide enough to use: the width the style prefers, and on Linux, whose fonts gave the
    # number, the 95 px of the slider before #2205.
    assert slider.width() >= slider.sizeHint().width()
    if sys.platform == "linux":
        assert slider.width() >= 95


@needs_qt
def test_a_narrow_dock_shows_the_whole_origin_of_a_frame_time(page, qtbot, tmp_path) -> None:
    """At 345 px a person can tell a frame time "not verified" from one "confirmed"."""
    from pyqtgraph.Qt import QtWidgets

    project = build_project(tmp_path, name="p.tether")
    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        movie_id = page.frame_times[0].movie_id
        table = page.time_table
        page.widget.resize(345, 700)
        with qtbot.waitExposed(page.widget):
            page.widget.show()

        def assert_whole(text: str) -> None:
            QtWidgets.QApplication.processEvents()
            item = table.item(0, 2)
            assert item.text() == text
            cell = table.visualItemRect(item)
            assert cell.right() < table.viewport().width()  # no part past the edge of the table
            assert table.rowHeight(0) >= table.sizeHintForRow(0)  # each wrapped line has room
            words = (table.fontMetrics().horizontalAdvance(word) for word in text.split())
            assert max(words) < cell.width()

        for seconds, scale in ((0.1, 1.0), (0.2, 1.15)):  # a larger font needs a taller row
            font = QtWidgets.QApplication.font()
            font.setPointSizeF(font.pointSizeF() * scale)
            table.setFont(font)
            assert page.give_frame_time(movie_id, seconds)
            assert_whole("from you, not verified")
            assert page.confirm_frame_time(movie_id)
            assert_whole("from you, confirmed")
    finally:
        project.release_lock()


@needs_qt
def test_another_frame_does_not_move_the_slider_in_a_narrow_dock(page, qtbot, tmp_path) -> None:
    """Means of one to five characters keep the **Halves** row, and all below it, in place."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    data = np.zeros((_FRAMES, _H, _W), dtype="uint16")
    data[1], data[2], data[3] = 5, 1234, 489
    data[3, 0] += 13  # a mean with a decimal
    tifffile.imwrite(tmp_path / "a.tif", data, photometric="minisblack")
    _add(page, qtbot, tmp_path / "a.tif")
    page.widget.resize(345, 700)
    with qtbot.waitExposed(page.widget):
        page.widget.show()
    places = {}
    for index in (0, 1, 2, 3):
        _show(page, qtbot, index)
        QtWidgets.QApplication.processEvents()
        top = page.frame_slider.mapTo(page._scroll.widget(), QtCore.QPoint(0, 0)).y()
        places[page.halves_label.text()] = top
    assert len(places) == 4  # four texts
    assert len(set(places.values())) == 1, places


# --- the two halves of the frame on show (#1952) ----------------------------------------


def _halves_movie(path, left: int = 300, right: int = 100):
    """Known halves: ``left`` on the left half and ``right`` on the right, 60 more on frame 4."""
    data = np.empty((_FRAMES, _H, _W), dtype="uint16")
    data[:, :, : _W // 2] = left
    data[:, :, _W // 2 :] = right
    data[3, :, : _W // 2] += 60
    tifffile.imwrite(path, data, photometric="minisblack")
    return path


@needs_qt
def test_the_layout_shows_the_mean_of_each_half_as_set_and_no_verdict(page, qtbot, tmp_path):
    from tether.gui.import_page import HALVES_NOTE, halves_text

    _add(page, qtbot, _halves_movie(tmp_path / "a.tif"))
    assert page.halves == (300.0, 100.0)  # the donor is the left half by default
    assert page.halves_label.text() == halves_text((300.0, 100.0))
    assert page.halves_label.text().endswith(HALVES_NOTE)
    assert "300" in page.halves_label.text() and "100" in page.halves_label.text()
    assert page._layout_form.isRowVisible(page.halves_label)
    _show(page, qtbot, 3)  # another frame on show
    assert page.halves == (360.0, 100.0)
    assert page.swap_roles()  # the halves as set, not by position
    assert page.halves == (100.0, 360.0)
    page.set_layout(mi.LayoutChoice(kind="top-bottom", donor="top"))
    assert page.halves == (230.0, 230.0)
    assert page.entries[0].applied is False  # a description changes no layout


@needs_qt
def test_a_movie_pair_has_no_halves_row(page, qtbot, tmp_path) -> None:
    _add(page, qtbot, _halves_movie(tmp_path / "d.tif"), _halves_movie(tmp_path / "a.tif"))
    page.movie_list.selectAll()
    assert page.pair_selected()
    assert page.entries[0].is_pair
    assert page.halves is None and page.halves_label.text() == ""
    assert not page._layout_form.isRowVisible(page.halves_label)


# --- the selection of the project's tables (#2200) -----------------------------------------


def _project_with_two_moved_movies(tmp_path, name: str = "two.tether", stems=("a", "b")):
    """A project whose movies, ``a.tif`` and ``b.tif``, have no stored record and are elsewhere."""
    project = build_project(tmp_path, name=name)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(exist_ok=True)
    files = [
        _write_movie(elsewhere / f"{stem}.tif", seed=seed) for seed, stem in enumerate(stems, 97)
    ]
    with h5py.File(project.path, "r+") as f:
        table = f["movies/table"]
        table.resize((2,))
        rows = [table[0], table[0]]
        for file, row in zip(files, rows, strict=True):
            row["movie_id"] = file.stem.encode()
            row["uri"] = file.name.encode()
            row["sha256"] = hashlib.sha256(file.read_bytes()).hexdigest().encode()
        for index, row in enumerate(rows):
            table[index] = row
    return project, files


def _names(table) -> list[str]:
    return [table.item(row, 0).text() for row in range(table.rowCount())]


def _tooltips(table) -> list[str]:
    return [table.item(row, 0).toolTip() for row in range(table.rowCount())]


def _highlighted(table) -> list[str]:
    """The first cell of each highlighted row, which is also the row the buttons act on."""
    rows = sorted({index.row() for index in table.selectedIndexes()})
    assert rows == ([table.currentRow()] if table.currentRow() >= 0 else [])
    return [table.item(row, 0).text() for row in rows]


@needs_qt
def test_a_source_linked_again_stays_selected_when_its_row_changes(page, qtbot, tmp_path) -> None:
    project, (_a, b) = _project_with_two_moved_movies(tmp_path)
    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        assert _names(page.source_table) == ["a.tif", "b.tif"]
        page.source_table.selectRow(1)
        assert page.relink(page.sources[1].source_id, b)
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
    finally:
        project.release_lock()
    assert "Linked b.tif again" in page.message
    # The source linked again has a stored record now, and those come first.
    assert _names(page.source_table) == ["b.tif", "a.tif"]
    assert _highlighted(page.source_table) == ["b.tif"]
    assert page._selected_source() == page.sources[0].source_id  # what the page acts on (#2229)


@needs_qt
def test_the_selected_source_and_movie_stay_selected_after_a_refresh(page, qtbot, tmp_path) -> None:
    project, (_a, b) = _project_with_two_moved_movies(tmp_path)
    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        assert _highlighted(page.source_table) == _highlighted(page.time_table) == []
        page.source_table.selectRow(0)
        page.time_table.selectRow(1)

        def kept() -> bool:
            return (_highlighted(page.source_table), _highlighted(page.time_table)) == (
                ["a.tif"],
                ["b.tif"],
            )

        movie_id = page.frame_times[1].movie_id
        assert page.give_frame_time(movie_id, 0.1) and kept()
        assert page.confirm_frame_time(movie_id) and kept()
        # The link of the other source moves the selected one down a row.
        assert page.relink(page.sources[1].source_id, b)
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
        assert _names(page.source_table) == ["b.tif", "a.tif"] and kept()
        page.set_project(project.path, None)  # the same project, read-only
        assert kept()
    finally:
        project.release_lock()


@needs_qt
def test_another_project_opens_with_no_source_and_no_movie_selected(page, tmp_path) -> None:
    first, _files = _project_with_two_moved_movies(tmp_path, "first.tether")
    # The second project holds the same ids, as a copy of a project does.
    second, _files = _project_with_two_moved_movies(tmp_path, "second.tether")
    page.set_project(first.path, None)
    page.source_table.selectRow(1)
    page.time_table.selectRow(1)
    page.set_project(second.path, None)
    assert _names(page.source_table) == ["a.tif", "b.tif"]
    assert _highlighted(page.source_table) == _highlighted(page.time_table) == []


# --- the name of the source that Link again asks for (#2232) --------------------------------


@needs_qt
def test_link_again_names_the_source_on_the_page_while_its_dialog_is_open(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    """The macOS file dialog has no title, so the page and the status bar name the file."""
    from pyqtgraph.Qt import QtGui, QtWidgets

    from tether.gui.messages import Level, classify

    project, (_a, b) = _project_with_two_moved_movies(tmp_path)
    page.widget.resize(480, 400)  # shorter than its contents
    with qtbot.waitExposed(page.widget):
        page.widget.show()
    page.set_project(project.path, None)
    page.source_table.selectRow(1)
    [area] = page.widget.findChildren(QtWidgets.QScrollArea)

    def on_screen() -> list[str]:
        """The text of each label that is wholly in view."""
        labels = page.widget.findChildren(QtWidgets.QLabel)
        return [w.text() for w in labels if w.visibleRegion().boundingRect() == w.rect()]

    def button_at_the_lower_edge() -> None:
        button = page._relink_button
        area.verticalScrollBar().setValue(
            button.mapTo(area.widget(), button.rect().bottomLeft()).y()
            + 1
            - area.viewport().height()
        )
        assert button.visibleRegion().boundingRect() == button.rect()

    accessible = QtGui.QAccessible.queryAccessibleInterface
    titles, seen, spoken, answer = [], [], [], ""

    def stand_in(_parent, title, *_args):
        titles.append(title)
        seen.append([text for text in on_screen() if "b.tif" in text] + page.lines[-1:])
        spoken.append(accessible(page._relink_note).text(QtGui.QAccessible.Text.Name))
        return answer, ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", stand_in)
    asked = "Link again: choose b.tif at its new place"

    button_at_the_lower_edge()
    page._relink_button.click()  # cancelled
    assert seen == [[asked, asked]]  # under the button, and in the status bar
    assert spoken == [asked]  # by a screen reader
    assert page.message == page.lines[-1] == "Nothing was linked: no file chosen for b.tif"
    named_so = [line.replace("b.tif", "not lost, failed: b.tif") for line in page.lines]
    assert {classify(line) for line in [*page.lines, *named_so]} == {Level.INFO}
    texts = [w.text() for w in page.widget.findChildren(QtWidgets.QLabel)]
    assert not any("choose" in text for text in texts)

    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        answer = str(b)
        button_at_the_lower_edge()
        page._relink_button.click()
        assert seen[1] == [asked, asked] and page._relink_note.isHidden()
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
    finally:
        project.release_lock()
    assert "Linked b.tif again" in page.message
    assert titles == ["Find b.tif"] * 2  # for the systems whose dialog shows it


# --- the keyboard on the page's tables (#2229) ---------------------------------------------


def _activate_page(page, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    page.widget.show()
    page.widget.activateWindow()
    qtbot.waitUntil(lambda: QtWidgets.QApplication.activeWindow() is page.widget, timeout=5_000)


def _page_with_a_current_cell_in_each_table(page, qtbot, tmp_path) -> tuple:
    """Show the page with rows and a current cell in its three tables; return the tables.

    A table with no current cell lets Tab go in any case.
    """
    project, _files = _project_with_two_moved_movies(tmp_path)
    page.set_project(project.path, None)
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    _activate_page(page, qtbot)
    tables = (page.details_table, page.source_table, page.time_table)
    for table in tables:
        table.setCurrentCell(0, 0)
        assert table.rowCount() > 1 and table.currentRow() == 0
    return tables


@needs_qt
def test_tab_and_shift_tab_pass_through_each_table_of_the_page(page, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    tables = _page_with_a_current_cell_in_each_table(page, qtbot, tmp_path)
    buttons = {b.text(): b for b in page.widget.findChildren(QtWidgets.QPushButton)}

    def stops(start, end, key) -> list:
        """The controls that ``key`` goes to from ``start`` until it reaches ``end``."""
        start.setFocus()
        seen = [QtWidgets.QApplication.focusWidget()]
        while seen[-1] is not end:
            qtbot.keyClick(seen[-1], key)
            focus = QtWidgets.QApplication.focusWidget()
            assert focus not in seen, f"the focus went back to {focus.accessibleName()!r}"
            seen.append(focus)
        return seen

    first, last = page.movie_list, buttons["Use in &extraction"]
    forward = stops(first, last, QtCore.Qt.Key.Key_Tab)
    assert forward[0] is first
    for control in (*tables, page.frame_slider):
        assert control in forward, control.accessibleName()
    assert stops(last, first, QtCore.Qt.Key.Key_Backtab) == forward[::-1]


@needs_qt
def test_the_arrow_keys_move_in_each_table_and_a_frame_time_is_typed_with_the_keyboard(
    page, qtbot, tmp_path
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    key = QtCore.Qt.Key
    tables = _page_with_a_current_cell_in_each_table(page, qtbot, tmp_path)
    for table in tables:
        table.setFocus()
        for arrow, cell in (
            (key.Key_Down, (1, 0)),
            (key.Key_Right, (1, 1)),
            (key.Key_Up, (0, 1)),
            (key.Key_Left, (0, 0)),
        ):
            qtbot.keyClick(table, arrow)
            assert (table.currentRow(), table.currentColumn()) == cell, table.accessibleName()

    table = page.details_table
    table.setFocus()
    qtbot.keyClick(table, key.Key_Right)
    while table.item(table.currentRow(), 0).text() != "Frame time (s)":
        row = table.currentRow()
        qtbot.keyClick(table, key.Key_Down)
        assert table.currentRow() == row + 1
    # The key that Qt starts an edit with.
    qtbot.keyClick(table, key.Key_Return if sys.platform == "darwin" else key.Key_F2)
    editor = QtWidgets.QApplication.focusWidget()
    assert isinstance(editor, QtWidgets.QLineEdit)
    qtbot.keyClicks(editor, "0.05")
    qtbot.keyClick(editor, key.Key_Return)
    # Qt stores the text of the editor once the key event has ended.
    qtbot.waitUntil(
        lambda: ("Frame time (s)", "0.05", "from you") in page.details,
        timeout=5_000,
    )
    # The edit gives the focus back to the table, and Tab leaves it from there too.
    assert QtWidgets.QApplication.focusWidget() is table
    qtbot.keyClick(table, key.Key_Tab)
    assert QtWidgets.QApplication.focusWidget() is not table


@needs_qt
def test_tab_past_the_frame_times_chooses_no_movie_for_the_buttons(page, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    key = QtCore.Qt.Key
    project, _files = _project_with_two_moved_movies(tmp_path)
    buttons = {b.text(): b for b in page.widget.findChildren(QtWidgets.QPushButton)}
    project.acquire_lock()
    try:
        page.set_project(project.path, project)
        before = page.frame_times
        _activate_page(page, qtbot)
        for table in (page.source_table, page.time_table):
            table.setFocus(QtCore.Qt.FocusReason.TabFocusReason)
            qtbot.keyClick(table, key.Key_Tab)
            assert QtWidgets.QApplication.focusWidget() is not table
        for name in ("&Give frame time", "&Confirm frame time"):
            qtbot.keyClick(buttons[name], key.Key_Space)
            assert page.message == "Frame time not changed: select a movie of the project"
        assert page.frame_times == before
        page.set_project(project.path, project)
        assert page.source_table.selectedIndexes() == page.time_table.selectedIndexes() == []

        # Space highlights the current movie and an arrow key the next one: the button takes it.
        page.time_table.setFocus(QtCore.Qt.FocusReason.TabFocusReason)
        for press, name in ((key.Key_Space, "a.tif"), (key.Key_Down, "b.tif")):
            qtbot.keyClick(page.time_table, press)
            assert _highlighted(page.time_table) == [name]
        page._time_field.setValue(0.1)
        qtbot.keyClick(buttons["&Give frame time"], key.Key_Space)
        assert [time.seconds for time in page.frame_times] == [before[0].seconds, 0.1]
        # The refresh highlighted that movie again, and the next button takes it from there.
        assert _highlighted(page.time_table) == ["b.tif"]
        qtbot.keyClick(buttons["&Confirm frame time"], key.Key_Space)
        assert [time.verified for time in page.frame_times] == [before[0].verified, True]
    finally:
        project.release_lock()


@needs_qt
def test_link_again_asks_only_for_the_file_of_a_highlighted_source(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    asked: list[str] = []

    def cancelled(_parent, title, *_args) -> tuple[str, str]:
        asked.append(title)
        return "", ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", cancelled)
    key = QtCore.Qt.Key
    project, _files = _project_with_two_moved_movies(tmp_path)
    page.set_project(project.path, None)
    _activate_page(page, qtbot)
    table = page.source_table
    table.setFocus(QtCore.Qt.FocusReason.TabFocusReason)
    qtbot.keyClick(table, key.Key_Tab)
    link = QtWidgets.QApplication.focusWidget()
    assert link.text() == "&Link again…"
    qtbot.keyClick(link, key.Key_Space)
    assert asked == [] and page.message == "Not linked: select a source of the project"

    table.setFocus(QtCore.Qt.FocusReason.TabFocusReason)
    qtbot.keyClick(table, key.Key_Down)
    qtbot.keyClick(link, key.Key_Space)
    assert asked == ["Find b.tif"]


# --- the mark of the keyboard focus (#2322) ------------------------------------------------


def _page_with_every_image(page, qtbot, tmp_path) -> dict:
    """Fill the page and show its two image views; return the controls that get a mark."""
    from pyqtgraph.Qt import QtWidgets

    project, _files = _project_with_two_moved_movies(tmp_path)
    page.set_project(project.path, None)
    _add(page, qtbot, _write_movie(tmp_path / "a.tif"))
    page.steps.show_target("donor_recipe")  # shows the images of the two channels (#1437)
    _activate_page(page, qtbot)
    return {
        "movies": page.movie_list,
        "details": page.details_table,
        "frame view": page.plot,
        "channel images": page.channel_box.findChild(QtWidgets.QGraphicsView),
        "sources": page.source_table,
        "frame times": page.time_table,
    }


@pytest.fixture
def themed(qapp, monkeypatch):
    """Give the application the theme that the system reports; restore the session's after."""
    from pyqtgraph.Qt import QtCore

    from tether.gui import theme

    def show(name: str):
        # A theme change also styles each closed window that still waits for its deletion.
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        monkeypatch.setattr(theme, "system_theme_name", lambda: name)
        theme.install(qapp)
        theme.set_mode("system")
        return theme.current()

    yield show
    monkeypatch.undo()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    theme.set_mode("system")


@needs_qt
@pytest.mark.parametrize("name", ["light", "dark"])
def test_the_control_with_the_focus_has_a_mark_around_it(
    themed, page, qtbot, tmp_path, name
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.theme import contrast_ratio

    colors = themed(name)
    window, surface = colors.color("window"), colors.color("surface")

    def around(control):
        """The control as drawn, with the 4 px on each side of it."""
        QtWidgets.QApplication.processEvents()
        area = control.geometry().adjusted(-4, -4, 4, 4)
        return control.parentWidget().grab(area).toImage()

    for what, control in _page_with_every_image(page, qtbot, tmp_path).items():
        page.frame_slider.setFocus()
        without = around(control)
        control.setFocus(QtCore.Qt.FocusReason.TabFocusReason)
        marked = around(control)
        right, bottom = marked.width() - 1, marked.height() - 1
        for x, y in ((0, bottom // 2), (right, bottom // 2), (right // 2, 0), (right // 2, bottom)):
            mark = marked.pixelColor(x, y).name()
            assert min(contrast_ratio(mark, c) for c in (window, surface)) >= 3, what
            assert without.pixelColor(x, y).name() == window, what
        # The gap: it keeps the mark apart from a dark image and from a highlighted row.
        assert marked.pixelColor(3, bottom // 2).name() == window, what
        if isinstance(control, QtWidgets.QTableWidget):
            assert control.selectedIndexes() == [], what
        if isinstance(control, QtWidgets.QGraphicsView):
            inside = marked.rect().adjusted(4, 4, -4, -4)
            assert marked.copy(inside) == without.copy(inside), what  # the whole image


@needs_qt
def test_the_mark_stays_while_a_cell_of_the_table_is_edited(page, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtWidgets

    table = _page_with_every_image(page, qtbot, tmp_path)["details"]

    def side() -> str:
        """The color of the page 4 px to the left of the table."""
        QtWidgets.QApplication.processEvents()
        area = table.geometry().adjusted(-4, 0, 0, 0)
        return table.parentWidget().grab(area).toImage().pixelColor(0, area.height() // 2).name()

    page.frame_slider.setFocus()
    without = side()
    table.setFocus()
    marked = side()
    assert marked != without
    (value,) = [
        table.item(row, 1)
        for row in range(table.rowCount())
        if table.item(row, 0).text() == "Frame time (s)"
    ]
    table.editItem(value)
    assert isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QLineEdit)
    assert side() == marked
    page.frame_slider.setFocus()  # from the field straight to another control
    assert side() == without


@needs_qt
@pytest.mark.parametrize("height", [700, 400])  # 400: less than the height of the frame view
def test_tab_brings_the_whole_control_into_view_and_a_click_does_not_move_the_page(
    page, qtbot, tmp_path, height
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    page.widget.resize(480, height)
    marked = _page_with_every_image(page, qtbot, tmp_path)
    view, bar = page._scroll.viewport(), page._scroll.verticalScrollBar()
    buttons = {b.text(): b for b in page.widget.findChildren(QtWidgets.QPushButton)}
    recipe, key = buttons["Save &recipe…"], QtCore.Qt.Key

    def press(key) -> object:
        """Press ``key``; return the control it goes to, which must be in view."""
        qtbot.keyClick(QtWidgets.QApplication.focusWidget(), key)
        focus = QtWidgets.QApplication.focusWidget()
        if page._scroll.widget().isAncestorOf(focus):
            room = 4 if focus in marked.values() else 0  # the mark is in view too
            top = focus.mapTo(view, QtCore.QPoint(0, 0)).y() - room
            height = focus.height() + 2 * room
            seen = min(top + height, view.height()) - max(top, 0)
            assert seen == min(height, view.height()), focus.accessibleName() or focus
        return focus

    for start, press_key, end in (
        (page.movie_list, key.Key_Tab, recipe),
        (recipe, key.Key_Backtab, page.movie_list),
    ):
        start.setFocus()
        bar.setValue(0)  # Shift+Tab then comes from below the scrolled content
        stops = []
        while not stops or stops[-1] is not end:
            stops.append(press(press_key))
        assert {id(c) for c in marked.values()} <= {id(c) for c in (start, *stops)}

    for what, control in marked.items():
        page.frame_slider.setFocus()
        top = control.mapTo(page._scroll.widget(), QtCore.QPoint(0, 0)).y()
        bar.setValue(top + control.height() - 40)  # the last 40 px, at the top of the page
        before = bar.value()
        # Inside the viewport, which a header row and a scroll bar make lower than the table.
        at = QtCore.QPoint(20, control.viewport().height() - 5)
        assert view.rect().contains(control.viewport().mapTo(view, at)), what
        qtbot.mouseClick(control.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=at)
        QtWidgets.QApplication.processEvents()
        assert control.hasFocus() and bar.value() == before, what
