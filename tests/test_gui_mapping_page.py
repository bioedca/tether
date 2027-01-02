# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The mapping page (#917): the spots, the pairs, the residuals, and accept or revise.

Headless, on the pytest-qt ``QApplication``. The page is opened as the Calibration menu opens
it, by :class:`~tether.gui.calibration.ChannelMapActions`, so each fit is the real ``map``
command on the real background worker. The shell's part is a fake: ``run_write`` gives the work
a real project that holds its lock, and ``use_map`` records what the extraction page would get.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import threading
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("matplotlib")
tifffile = pytest.importorskip("tifffile")

import numpy as np  # noqa: E402

from tether.gui import mapping_page as mp  # noqa: E402
from tether.gui.registration_dialog import OverGateChoice  # noqa: E402
from tether.project.approvals import read_approvals  # noqa: E402
from tether.services import maps  # noqa: E402

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

_HALF = (80, 64)  # rows, columns of one channel
#: No regular grid: under a wrong layout a grid would find pairs by chance.
_BEADS = np.array(
    [[8, 9], [23, 13], [41, 7], [55, 16], [13, 26], [31, 29], [48, 33], [9, 41]]
    + [[25, 45], [42, 48], [56, 44], [15, 60], [33, 63], [50, 66], [7, 72], [24, 73]],
    dtype=float,
)
#: Two beads whose acceptor spot is 2 px off the others' map: they put it over the gate.
_OFF = {5: 2.0, 10: -2.0}


def _write_beads(
    path: Path, *, off: bool = False, stacked: bool = False, beads: np.ndarray = _BEADS
) -> Path:
    """Write one bead image: the acceptor spots +1 px in x, and with ``off`` two 2 px off."""
    acceptor = beads + [1.0, 0.0]
    if off:
        for index, distance in _OFF.items():
            acceptor[index, 1] += distance
    rows, cols = _HALF
    shape = (2 * rows, cols) if stacked else (rows, 2 * cols)
    frame = np.full(shape, 80.0)
    yy, xx = np.mgrid[: shape[0], : shape[1]]
    spots = np.vstack([beads, acceptor + ([0.0, rows] if stacked else [cols, 0.0])])
    for index, (x, y) in enumerate(spots):
        height = 400.0 + 20.0 * (index % len(beads))  # a high threshold finds a few of them
        frame += height * np.exp(-((yy - y) ** 2 + (xx - x) ** 2) / (2.0 * 1.5**2))
    tifffile.imwrite(path, np.ascontiguousarray(frame, dtype=">u2"), byteorder=">")
    return path


class _Bench:
    """The actions of the menu, the page, and what the page asked of the shell."""

    def __init__(self, qtbot, tmp_path: Path) -> None:
        from tether.gui.calibration import ChannelMapActions

        self._qtbot = qtbot
        self.folder = tmp_path
        self.messages: list[str] = []
        self.used: list[tuple[str, Path]] = []
        self.asked: list[str] = []
        self.answer: tuple[str, bool] | None = (str(tmp_path / "map.npz"), True)
        self.project: Path | None = None
        self.refuse_writes = False
        self.actions = ChannelMapActions(
            status=self.messages.append,
            open_project=lambda path: path,
            project_path=lambda: self.project,
            run_write=self._run_write,
            curator=lambda: "Ana",
            use_map=lambda source, path: self.used.append((source, path)),
        )
        self.actions._ask_map_file = self._ask
        self.page = self.actions.open_mapping()

    def _ask(self, source: str) -> tuple[str, bool] | None:
        self.asked.append(source)
        return self.answer

    def _run_write(self, _label, work, done, *, background: bool = True) -> bool:
        """The shell's ``run_correction_write``: the work holds the lock of the open project."""
        from tether.project.core import Project
        from tether.services.base import CommandFailed

        assert background is False  # one small row in place needs no worker
        if self.refuse_writes:
            return False
        project = Project(self.project)
        project.acquire_lock()
        try:
            result = work(project, project._assert_held_lock)
        except CommandFailed as error:  # the shell shows it in the status bar
            self.messages.append(str(error))
            return False
        finally:
            project.release_lock()
        done(result)
        return True

    def open_project(self, name: str = "exp.tether") -> Path:
        from tether.project.core import Project

        self.project = self.folder / name
        Project.create(self.project)
        return self.project

    def settle(self) -> None:
        self._qtbot.waitUntil(lambda: not self.page.busy and not self.actions.busy, timeout=120_000)

    def fit(self) -> None:
        assert self.page.fit() is True, self.page.message
        self.settle()

    def load(self, **kwargs) -> Path:
        beads = _write_beads(self.folder / "beads.tif", **kwargs)
        assert self.page.set_bead_file(beads) is True
        self.settle()
        return beads

    def cells(self, column: int) -> list[str]:
        table = self.page.table
        return [table.item(row, column).text() for row in range(table.rowCount())]


@pytest.fixture
def bench(qapp, qtbot, tmp_path):
    from tether.gui import theme

    theme.install(qapp)  # the style of the application, also when no test before this one set it
    made = _Bench(qtbot, tmp_path)
    yield made
    made.actions.close()


# --- before a fit ---------------------------------------------------------------------------


def test_the_page_says_what_to_choose_and_refuses_to_fit_without_a_file(bench) -> None:
    page = bench.page
    assert page.dialog.isVisible() and not page.dialog.isModal()
    assert page.message == mp.NO_FILE_TEXT
    assert page.fit() is False and page.message == mp.NO_FILE_TEXT
    assert page.accept() is False and page.use_in_extraction() is False
    assert bench.asked == [] and bench.used == []


def test_the_image_shows_the_layout_before_any_spot_is_searched(bench) -> None:
    page = bench.page
    bench.load()
    assert "Check that Channels fits the image" in page.message
    assert page.marks == {"donor": 0, "acceptor": 0, "pairs": 0, "residuals": 0, "chosen": 0}
    rows, cols = _HALF

    def box(channel: str) -> tuple[float, ...]:
        x, y = page._outlines[channel][0].getData()
        return tuple(float(v) for v in (x.min(), y.min(), x.max(), y.max()))

    assert box("donor") == (-0.5, -0.5, cols - 0.5, rows - 0.5)
    assert box("acceptor") == (cols - 0.5, -0.5, 2 * cols - 0.5, rows - 0.5)
    page.channels.setCurrentIndex(page.channels.findData("bottom"))
    assert box("donor") == (-0.5, rows / 2 - 0.5, 2 * cols - 0.5, rows - 0.5)
    assert not (bench.folder / "map.npz").exists()


def test_a_file_that_is_no_image_is_refused_with_its_reason(bench) -> None:
    bad = bench.folder / "notes.tif"
    bad.write_text("no image")
    assert bench.page.set_bead_file(bad) is True
    bench.settle()
    assert bench.page.message.startswith("This file gives no map: ")


def test_a_cancelled_file_name_fits_nothing(bench) -> None:
    beads = bench.load()
    bench.answer = None
    assert bench.page.fit() is False
    assert bench.asked == [str(beads)]
    assert bench.page.message == "Nothing was fitted: the map needs a file name."


# --- a fit ----------------------------------------------------------------------------------


def test_a_fit_shows_the_spots_the_pairs_the_residuals_and_the_quality(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    n = len(_BEADS)
    assert page.marks == {"donor": n, "acceptor": n, "pairs": n, "residuals": n, "chosen": 0}
    assert page.table.rowCount() == n and set(bench.cells(4)) == {"Used"}
    result = bench.actions.last_result
    lines = page.quality.splitlines()
    assert lines[0] == f"RMS residual: {result.rms_residual:.3f} px, within the gate of 0.5 px"
    assert "Confidence: low" not in lines
    assert f"Pairs used: {n}. Pairs removed: 0" in lines
    assert f"Spots: {n} donor, {n} acceptor" in lines
    assert "Report: map.json and map.png" in lines
    assert page.fit_button.text() == "&Fit again"


def test_the_residual_lines_and_the_table_follow_the_evidence(bench) -> None:
    page = bench.page
    bench.load(off=True)
    bench.fit()
    evidence = bench.actions.last_result.evidence
    # The largest residual comes first, and it is one of the two beads that are off.
    shown = [float(text) for text in bench.cells(3)]
    assert shown == sorted(shown, reverse=True)
    top = [page._index(row) for row in range(2)]
    off = {tuple(_BEADS[i]) for i in _OFF}
    assert {tuple(np.round(evidence.donor_pairs[i])) for i in top} == off
    # Each line is the residual of its pair, RESIDUAL_SCALE times as long.
    from tether.services.maps import RESIDUAL_SCALE

    x, y = page._lines.getData()
    lengths = np.hypot(np.diff(x.reshape(-1, 2)), np.diff(y.reshape(-1, 2))).ravel()
    np.testing.assert_allclose(lengths, RESIDUAL_SCALE * evidence.residuals, rtol=1e-6)


def test_a_pair_is_selected_on_the_image_and_marked_in_both_channels(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    rings = page._pairs["acceptor"]
    rings.sigClicked.emit(rings, [rings.points()[7]], None)
    assert page.selected_pairs() == [7]
    assert page.marks["chosen"] == 2


def test_the_wrong_layout_shows_what_was_found_and_says_what_to_change(bench) -> None:
    page = bench.page
    bench.load()
    page.channels.setCurrentIndex(page.channels.findData("top"))
    bench.fit()
    assert page.message.startswith("No map. Donor spots: ")
    assert f"at least {mp.MIN_SPOTS} spots in each channel and 2 pairs" in page.message
    assert "Check Channels first" in page.message
    assert page.marks["donor"] > 0 and page.quality == ""
    assert page.accept() is False and page.use_in_extraction() is False
    page.channels.setCurrentIndex(page.channels.findData("left"))
    bench.fit()
    assert page.marks["pairs"] == len(_BEADS)
    assert len(bench.asked) == 1  # the beads were the reason, not the name of the map file


def test_a_name_that_is_taken_is_refused_and_asked_for_again(bench) -> None:
    page = bench.page
    bench.load()
    taken = bench.folder / "map.npz"
    taken.write_bytes(b"keep")
    bench.answer = (str(taken), False)  # the save dialog did not ask about this file
    bench.fit()
    assert page.message.startswith("No map: ") and "map.npz" in page.message
    assert taken.read_bytes() == b"keep" and page.table.rowCount() == 0
    bench.answer = (str(bench.folder / "free.npz"), False)
    bench.fit()
    assert len(bench.asked) == 2 and page.marks["pairs"] == len(_BEADS)
    bench.fit()  # the file is the page's own now
    assert len(bench.asked) == 2 and bench.actions.last_result.path.name == "free.npz"


def test_a_file_that_cannot_be_written_is_asked_for_again(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    page.use_in_extraction()  # the next fit needs a file of its own
    page.select_pairs([page._index(0)])
    page.remove_selected()
    folder = bench.folder / "folder.npz"
    folder.mkdir()
    bench.answer = (str(folder), True)
    bench.fit()
    assert page.message.startswith("No map: ") and page.message.endswith(
        ". map.npz still holds the last map. The next fit asks for the map file again."
    )
    bench.answer = (str(bench.folder / "second.npz"), True)
    bench.fit()
    assert len(bench.asked) == 3 and bench.actions.last_result.path.name == "second.npz"
    assert len(page._removed) == 1  # the change to the pairs is still there


def test_a_stacked_camera_frame_gives_a_map(bench) -> None:
    page = bench.page
    bench.load(stacked=True)
    page.channels.setCurrentIndex(page.channels.findData("top"))
    bench.fit()
    result = bench.actions.last_result
    assert result.n_pairs == len(_BEADS) and result.low_confidence is False
    # The acceptor spots are drawn in the lower half, on the spots of the image.
    _x, y = page._spots["acceptor"].getData()
    assert min(y) > _HALF[0]


def test_a_threshold_that_finds_too_few_spots_keeps_the_last_map_on_disk(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    before = (bench.folder / "map.npz").read_bytes()
    page.method.setCurrentText("intensity")
    page.threshold.setText("0.999")
    assert page.message == mp.STALE_TEXT
    bench.fit()
    assert "a lower threshold to find more spots" in page.message
    assert page.message.endswith("map.npz still holds the last map.")
    assert (bench.folder / "map.npz").read_bytes() == before
    assert len(bench.asked) == 1


@pytest.mark.parametrize("text", ["half", "1", "-0.1", "nan"])
def test_a_threshold_that_is_no_share_is_refused(bench, text) -> None:
    bench.load()
    bench.page.method.setCurrentText("intensity")
    bench.page.threshold.setText(text)
    assert bench.page.fit() is False
    assert "a number from 0 to below 1" in bench.page.message
    assert bench.asked == []


def test_a_threshold_for_the_wavelet_method_is_refused(bench) -> None:
    bench.load()
    bench.page.threshold.setText("0.4")
    assert bench.page.fit() is False
    assert "does not use a threshold" in bench.page.message


def test_the_changed_detection_is_in_the_map(bench) -> None:
    from tether.imaging.map_asset import load_map_asset

    page = bench.page
    bench.load()
    page.method.setCurrentText("intensity")
    page.threshold.setText("0.4")
    bench.fit()
    asset = load_map_asset(bench.folder / "map.npz")
    settings = asset.registration_map.provenance["bead_settings"]
    assert (settings["detection_mode"], settings["detection_threshold"]) == ("intensity", 0.4)


# --- the frames of a video (#2762) ------------------------------------------------------------


def _write_video(path: Path) -> Path:
    """Write 6 frames: the beads are in frames 3 to 5, and the others have spots elsewhere."""
    beads = tifffile.imread(_write_beads(path.with_name("one.tif")))
    other = tifffile.imread(_write_beads(path.with_name("other.tif"), beads=_BEADS[:, ::-1] * 0.8))
    frames = [other, other, beads, beads + beads // 4, beads, other]
    tifffile.imwrite(path, np.stack(frames), photometric="minisblack")
    return path


def _frame_fields(page) -> tuple:
    return page.first_frame, page.last_frame, page.projection


def _load_video(bench) -> Path:
    video = _write_video(bench.folder / "video.tif")
    assert bench.page.set_bead_file(video) is True
    bench.settle()
    return video


def _choose(page, first: str = "", last: str = "", projection: str = "max") -> None:
    page.first_frame.setText(first)
    page.last_frame.setText(last)
    page.projection.setCurrentIndex(page.projection.findData(projection))


@pytest.mark.parametrize("projection", ["max", "mean"])
def test_the_frames_of_a_video_give_the_map_of_the_command_line(bench, projection) -> None:
    from tether.cli import main
    from tether.imaging.map_asset import load_map_asset

    page = bench.page
    video = _load_video(bench)
    _choose(page, "3", "5", projection)
    bench.fit()
    command = bench.folder / "command.npz"
    frames = ["--frames", "2", "5", "--projection", projection]
    assert main(["map", "create", str(video), "-o", str(command), *frames]) == 0

    ours, theirs = (load_map_asset(path) for path in (bench.folder / "map.npz", command))
    provenance = ours.registration_map.provenance
    source = provenance["bead_source"]
    assert (source["frame_start"], source["frame_stop"], source["projection"]) == (2, 5, projection)
    assert provenance == theirs.registration_map.provenance
    reports = [
        json.loads((bench.folder / name).read_text(encoding="utf-8"))
        for name in ("map.json", "command.json")
    ]
    each_file = {"map_id", "map_file", "map_sha256", "png_file", "png_sha256", "created_utc"}
    ours, theirs = ({k: v for k, v in r.items() if k not in each_file} for r in reports)
    assert ours == theirs and ours["n_control_points"] == len(_BEADS)


def test_the_page_shows_the_chosen_frames_before_the_fit(bench) -> None:
    page = bench.page
    movie = tifffile.imread(_load_video(bench)).astype(float)
    assert all(field.isEnabled() for field in _frame_fields(page))
    assert (page.first_frame.placeholderText(), page.last_frame.placeholderText()) == ("1", "6")
    np.testing.assert_array_equal(page._image, movie.max(axis=0))
    _choose(page, "3", "5")
    bench.settle()
    np.testing.assert_array_equal(page._image, movie[2:5].max(axis=0))
    _choose(page, last="2", projection="mean")
    bench.settle()
    np.testing.assert_allclose(page._image, movie[:2].mean(axis=0))

    # The image of a fit stays, with the spots found on it, until a fit again or a new layout.
    _choose(page, "3", "5")
    bench.fit()
    assert page.marks["pairs"] == len(_BEADS)
    _choose(page, "4", "4")
    bench.settle()
    np.testing.assert_array_equal(page._image, movie[2:5].max(axis=0))
    assert page.message == mp.STALE_TEXT and page.use_in_extraction() is False
    _choose(page, "3", "5")
    assert page.message == "These are the settings of the map on show."
    _choose(page, "4", "4")
    page.channels.setCurrentIndex(page.channels.findData("right"))
    bench.settle()
    np.testing.assert_array_equal(page._image, movie[3])


def test_the_smallest_window_shows_a_long_frame_number_whole(bench) -> None:
    from pyqtgraph.Qt import QtWidgets

    page = bench.page
    _load_video(bench)
    page.dialog.resize(1, 1)
    _settle()
    for field in (page.first_frame, page.last_frame):
        option = QtWidgets.QStyleOptionFrame()
        field.initStyleOption(option)
        part = QtWidgets.QStyle.SubElement.SE_LineEditContents
        inside = field.style().subElementRect(part, option, field).width()
        assert inside >= field.fontMetrics().horizontalAdvance("88888")


@pytest.mark.parametrize(
    ("first", "last"), [("7", ""), ("", "7"), ("0", "3"), ("5", "3"), ("two", "")]
)
def test_frames_that_the_video_does_not_hold_are_refused(bench, first, last) -> None:
    page = bench.page
    _load_video(bench)
    before = sorted(bench.folder.iterdir())
    _choose(page, first, last)
    assert page.fit() is False
    assert page.message.startswith("This video has 6 frames. Give a first and a last frame from 1")
    assert bench.asked == [] and sorted(bench.folder.iterdir()) == before
    _choose(page)  # empty fields are the whole video
    bench.settle()
    assert "click Fit" in page.message and page.request().frame_start is None


def test_a_bad_frame_can_be_left_out(bench) -> None:
    page = bench.page
    frames = tifffile.imread(_write_video(bench.folder / "video.tif")).astype(np.float32)
    frames[0, 4, 4] = np.nan
    bad = bench.folder / "bad.tif"
    tifffile.imwrite(bad, frames, photometric="minisblack")
    page.set_bead_file(bad)
    bench.settle()
    assert page.message.startswith("These frames give no map: ") and page._image is None
    _choose(page, "3", "5")
    bench.settle()
    np.testing.assert_array_equal(page._image, frames[2:5].max(axis=0))
    bench.fit()
    assert page.marks["pairs"] == len(_BEADS)


def test_an_old_read_does_not_hide_a_refused_range(bench, qtbot, monkeypatch) -> None:
    page = bench.page
    _load_video(bench)
    whole = page._image
    started, go_on, read = threading.Event(), threading.Event(), maps.bead_image

    def slow(*args, **kwargs):
        started.set()
        assert go_on.wait(60)
        return read(*args, **kwargs)

    monkeypatch.setattr(maps, "bead_image", slow)
    _choose(page, "3", "5")
    qtbot.waitUntil(started.is_set, timeout=60_000)
    page.last_frame.setText("9")
    try:
        qtbot.waitUntil(lambda: page.message.startswith("This video has"), timeout=60_000)
    finally:
        go_on.set()
    bench.settle()
    assert page.message.startswith("This video has") and page._image is whole


def test_one_image_has_no_frames_to_choose_and_says_why(bench) -> None:
    page = bench.page

    def reasons() -> set[str]:
        fields = _frame_fields(page)
        assert not any(field.isEnabled() for field in fields)
        assert all(
            field.toolTip().replace("\n", " ") == field.accessibleDescription() for field in fields
        )
        return {field.accessibleDescription() for field in fields}

    assert reasons() == {mp.NO_IMAGE_REASON}
    _load_video(bench)
    _choose(page, "3", "5", "mean")
    bench.load()  # one image: the frames of the video before it mean nothing
    assert reasons() == {mp.ONE_IMAGE_REASON}
    request = page.request()
    assert (request.frame_start, request.frame_stop, request.projection) == (None, None, "max")
    bench.fit()
    assert page.marks["pairs"] == len(_BEADS)
    photo = bench.folder / "photo.tif"  # a color image has 3 axes, and no frames
    tifffile.imwrite(photo, np.zeros((40, 50, 3), dtype=np.uint8), photometric="rgb")
    page.set_bead_file(photo)
    bench.settle()
    assert reasons() == {mp.NO_IMAGE_REASON}
    assert page.message.startswith("This file gives no map: ")


def test_the_bead_image_service_reads_the_frames_and_counts_them(tmp_path) -> None:
    from tether.services.base import CommandFailed

    video = _write_video(tmp_path / "video.tif")
    image = maps.bead_image(video, frames=(3, 4))
    np.testing.assert_array_equal(image, tifffile.imread(video)[3])
    assert maps.bead_frame_count(video) == 6
    assert maps.bead_frame_count(_write_beads(tmp_path / "beads.tif")) == 1
    with pytest.raises(CommandFailed, match="6 frames"):
        maps.bead_image(video, frames=(3, 7))
    (tmp_path / "notes.tif").write_text("no image")
    with pytest.raises(CommandFailed, match=r"notes\.tif"):
        maps.bead_frame_count(tmp_path / "notes.tif")


# --- revise ---------------------------------------------------------------------------------


def test_removed_pairs_stay_in_the_list_and_can_be_put_back(bench) -> None:
    page = bench.page
    bench.load(off=True)
    bench.fit()
    first = bench.actions.last_result
    assert first.low_confidence is True and "Confidence: low" in page.quality
    page.remove_selected()
    assert page.message == "Select one or more pairs in the table or on the image first."

    page.select_pairs([page._index(0), page._index(1)])
    page.remove_selected()
    assert bench.cells(4).count("To be removed") == 2
    assert page.message == ("2 pairs are marked as removed. Click Fit again to see the result.")
    assert page.marks["residuals"] == len(_BEADS) - 2
    # The map on show is not the one the page describes now: neither step takes it.
    assert page.accept() is False and page.message == mp.STALE_TEXT
    assert page.use_in_extraction() is False and bench.used == []

    bench.fit()
    second = bench.actions.last_result
    assert second.low_confidence is False and second.rms_residual < first.rms_residual
    assert second.n_pairs == len(_BEADS) - 2 and page.table.rowCount() == len(_BEADS)
    assert bench.cells(4).count("Removed") == 2
    assert f"Pairs used: {len(_BEADS) - 2}. Pairs removed: 2" in page.quality
    assert len(bench.asked) == 1  # a fit again replaces the page's own file

    page.select_pairs([page._index(0)])
    page.put_back_selected()
    assert bench.cells(4).count("To be used") == 1
    assert page.message.startswith("1 pair is marked as removed.")
    page.remove_selected()
    assert page.message == "These are the pairs of the map on show."
    page.put_back_selected()
    bench.fit()
    assert bench.actions.last_result.n_pairs == len(_BEADS) - 1


def test_a_removed_pair_stays_removed_under_another_detection_method(bench) -> None:
    """The spot of a bead near the edge is elsewhere for each method, or is not found at all."""
    page = bench.page
    edge = [4.0, 54.3]
    bench.load(beads=np.vstack([_BEADS, edge]))
    bench.fit()

    def at_the_edge() -> list[int]:
        away = np.hypot(*(page._evidence.donor_pairs - edge).T)
        return np.flatnonzero(away < 1.5).tolist()

    (index,) = at_the_edge()
    name = page._names[index]
    page.select_pairs([index])
    page.remove_selected()

    page.method.setCurrentText("zmw")
    bench.fit()
    (index,) = at_the_edge()
    assert page._names[index] != name and not page._evidence.used[index]
    assert bench.cells(4).count("Removed") == 1 and "not found" not in page.message
    # The map on show is the one the page describes: it can be accepted or used.
    assert page.use_in_extraction() is True

    bench.answer = (str(bench.folder / "second.npz"), True)  # extraction uses the first
    page.method.setCurrentText("intensity")  # this method finds no spot there
    bench.fit()
    assert at_the_edge() == [] and page._evidence.used.all()
    assert "1 removed pair is not found in this fit" in page.message
    page.method.setCurrentText("bandpass")
    assert page.message == mp.STALE_TEXT
    page.method.setCurrentText("intensity")  # the same map again, and the pair is still lost
    assert page.message == (
        "These are the settings of the map on show. 1 removed pair is not found in this fit. "
        "Check the pairs again before you accept the map."
    )
    page.select_pairs([0])
    page.remove_selected()
    page.put_back_selected()
    assert page.message.startswith("These are the pairs of the map on show. 1 removed pair is")

    page.method.setCurrentText("wavelet")  # and here it is again, still removed
    bench.fit()
    (index,) = at_the_edge()
    assert not page._evidence.used[index] and "not found" not in page.message
    page.select_pairs([index])
    page.put_back_selected()
    bench.fit()
    assert page._evidence.used.all()


def test_each_fit_shows_the_worst_pairs_at_the_top_of_the_table(bench) -> None:
    page = bench.page
    page.dialog.resize(700, 430)
    bench.load(off=True)
    bench.fit()
    page.select_pairs([page._index(0), page._index(1)])
    page.remove_selected()
    page.table.scrollToBottom()
    bar = page.table.verticalScrollBar()
    assert bar.value() > 0  # not every row fits, so the first rows are out of sight
    bench.fit()
    assert bar.value() == 0 and bench.cells(4)[:2] == ["Removed", "Removed"]


def test_too_many_removed_pairs_say_to_put_some_back(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    page.select_pairs(list(range(1, len(_BEADS))))
    page.remove_selected()
    bench.fit()
    n = len(_BEADS)
    assert page.message.startswith(f"No map: {n - 1} of the {n} pairs are removed")
    page.select_pairs(list(range(n)))
    page.put_back_selected()
    bench.fit()
    assert bench.actions.last_result.n_pairs == n


def test_a_new_layout_or_bead_file_forgets_the_pairs(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    page.channels.setCurrentIndex(page.channels.findData("right"))
    assert page.table.rowCount() == 0 and page.quality == "" and page.message == mp.STALE_TEXT
    page.channels.setCurrentIndex(page.channels.findData("left"))
    bench.fit()
    page.set_bead_file(_write_beads(bench.folder / "other.tif"))
    assert page.table.rowCount() == 0
    bench.settle()
    # The button has the name that the message gives it.
    assert page.message.endswith("Then click Fit.") and page.fit_button.text() == "&Fit"
    bench.fit()
    assert len(bench.asked) == 2  # another bead file gets a map file of its own


def test_nothing_changes_while_a_fit_runs(bench) -> None:
    page = bench.page
    beads = bench.load()
    assert page.fit() is True
    for refused in (page.fit, lambda: page.set_bead_file(beads), page.accept):
        assert refused() is False
        assert page.message == "Wait for the running fit to finish."
    bench.settle()
    assert page.marks["pairs"] == len(_BEADS)


def test_a_setting_changed_while_the_fit_runs_makes_its_map_an_old_one(bench) -> None:
    page = bench.page
    bench.load()
    assert page.fit() is True
    page.method.setCurrentText("intensity")
    bench.settle()
    assert page.message == mp.STALE_TEXT and page.marks["pairs"] == len(_BEADS)
    assert page.use_in_extraction() is False and bench.used == []
    page.method.setCurrentText("wavelet")
    assert page.use_in_extraction() is True


def test_a_layout_changed_while_the_fit_runs_shows_no_pairs_of_the_old_one(bench) -> None:
    """A pair is named by its place in the donor channel, which is another part of the image."""
    page = bench.page
    bench.load()
    assert page.fit() is True
    page.channels.setCurrentIndex(page.channels.findData("right"))
    bench.settle()
    assert page.message == mp.STALE_TEXT
    assert page.table.rowCount() == 0 and page.quality == "" and page.marks["pairs"] == 0
    assert page.accept() is False and page.use_in_extraction() is False


# --- accept ---------------------------------------------------------------------------------


def test_accept_records_who_and_when_in_the_open_project(bench) -> None:
    from tether.imaging.map_asset import load_map_asset

    page = bench.page
    bench.load()
    bench.fit()
    assert page.accept() is False and page.message == mp.NO_PROJECT_TEXT
    project = bench.open_project()
    assert page.accept() is True
    (approval,) = read_approvals(project)
    output = bench.folder / "map.npz"
    assert (approval.step, approval.by, approval.actor) == ("map.accept", "person", "Ana")
    assert approval.subject == load_map_asset(output).map_id
    assert set(approval.report) == {"map.json", "map.png"}
    when = approval.timestamp[:16].replace("T", " ")
    assert page.message == (
        f"Accepted by Ana on {when} UTC, recorded in exp.tether. The extraction page uses this map."
    )
    assert bench.used == [("map-file", output)]
    assert page.accept() is False and page.message == "This map is accepted already in exp.tether."
    assert len(read_approvals(project)) == 1
    # Another project has its own record of the same map.
    other = bench.open_project("other.tether")
    assert page.accept() is True
    assert len(read_approvals(project)) == len(read_approvals(other)) == 1


def test_a_fit_after_an_acceptance_asks_for_another_file(bench) -> None:
    page = bench.page
    bench.load(off=True)
    bench.fit()
    page.select_pairs([page._index(0), page._index(1)])
    page.remove_selected()
    bench.fit()
    bench.open_project()
    assert page.accept() is True
    accepted = (bench.folder / "map.npz").read_bytes()
    bench.answer = (str(bench.folder / "second.npz"), True)
    page.select_pairs([page._index(0)])
    page.put_back_selected()
    bench.fit()
    assert len(bench.asked) == 2 and (bench.folder / "second.npz").is_file()
    assert (bench.folder / "map.npz").read_bytes() == accepted


@pytest.mark.parametrize("name", ["map.npz", "map.NPZ"])  # both would write map.json
def test_an_accepted_map_is_not_replaced_by_a_later_fit(bench, name) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    bench.open_project()
    assert page.accept() is True
    files = [bench.folder / f"map{suffix}" for suffix in (".npz", ".json", ".png")]
    accepted = [file.read_bytes() for file in files]
    page.select_pairs([page._index(0)])
    page.remove_selected()
    bench.answer = (str(bench.folder / name), True)  # the person said "replace" in the dialog
    assert page.fit() is False
    assert page.message == (
        f"Nothing was fitted: {name} belongs to a map that exp.tether records as accepted. "
        "Click Fit again and choose another file name."
    )
    assert bench.messages[-1] == page.message  # the status bar says it too
    assert [file.read_bytes() for file in files] == accepted
    bench.answer = (str(bench.folder / "second.npz"), True)
    bench.fit()  # it asks again
    assert len(bench.asked) == 3 and bench.actions.last_result.path.name == "second.npz"


def test_a_fit_does_not_replace_the_map_that_extraction_uses(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    assert page.use_in_extraction() is True
    used = (bench.folder / "map.npz").read_bytes()
    page.select_pairs([page._index(0)])
    page.remove_selected()
    assert page.fit() is False
    assert page.message == (
        "Nothing was fitted: map.npz belongs to a map that you gave to the extraction page. "
        "Click Fit again and choose another file name."
    )
    bench.answer = (str(bench.folder / "second.npz"), True)
    bench.fit()
    assert (bench.folder / "map.npz").read_bytes() == used
    assert bench.used == [("map-file", bench.folder / "map.npz")]  # until the person says so
    # The new file is the page's own: a fit again replaces it without a question.
    bench.fit()
    assert len(bench.asked) == 3


def test_a_map_accepted_before_a_restart_is_not_replaced(bench, qtbot) -> None:
    bench.load()
    bench.fit()
    project = bench.open_project()
    assert bench.page.accept() is True
    bench.actions.close()
    files = [bench.folder / f"map{suffix}" for suffix in (".npz", ".json", ".png")]
    accepted = [file.read_bytes() for file in files]

    later = _Bench(qtbot, bench.folder)
    try:
        later.project = project
        later.load()
        assert later.page.fit() is False
        assert later.page.message == (
            "Nothing was fitted: map.npz belongs to a map that exp.tether records as accepted. "
            "Click Fit and choose another file name."
        )
        assert [file.read_bytes() for file in files] == accepted
        # Another project, one that is not there, or none does not know the map: the question
        # of the save dialog decides.
        later.project = None
        assert later.page._why_kept(bench.folder / "other.npz") is None
        for name in ("none.tether", "other.tether"):
            if name == "other.tether":
                later.open_project(name)
            else:
                later.project = bench.folder / name
            assert not maps.is_accepted(later.project, files[0])
        assert maps.is_accepted(project, files[0])
        assert not maps.is_accepted(project, files[1])  # no map file
    finally:
        later.actions.close()


def test_the_save_dialog_is_the_page_s_own_and_leaves_the_page_in_front(
    qapp, qtbot, tmp_path, monkeypatch
) -> None:
    """On macOS the main window came to the front and covered the message (live check)."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.calibration import ChannelMapActions

    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    window.show()
    used: list[Path] = []
    actions = ChannelMapActions(
        status=lambda _text: None,
        open_project=lambda path: path,
        window=window,
        use_map=lambda _source, path: used.append(path),
    )
    asked: list[tuple[object, str]] = []
    answers = ["", str(tmp_path / "beads.npz"), str(tmp_path / "beads.npz"), ""]

    def save(parent, _title, suggested, _filters):
        asked.append((parent, Path(suggested).name))
        window.activateWindow()  # what macOS does when the dialog closes
        return answers[len(asked) - 1], ""

    def choose(parent, *_args):
        assert parent is page.dialog
        window.activateWindow()
        return "", ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", staticmethod(save))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(choose))
    page = actions.open_mapping()

    def in_front() -> bool:
        qapp.processEvents()
        return qapp.activeWindow() is page.dialog

    try:
        page.choose_bead_file()
        assert in_front()
        page.set_bead_file(_write_beads(tmp_path / "beads.tif"))
        qtbot.waitUntil(lambda: not page.busy, timeout=60_000)
        assert page.fit() is False and in_front()  # cancelled
        assert page.fit() is True and in_front()
        qtbot.waitUntil(lambda: not page.busy and not actions.busy, timeout=60_000)
        assert page.use_in_extraction() is True
        assert page.fit() is False and "gave to the extraction page" in page.message
        assert in_front()
        assert page.fit() is False and in_front()
        assert [parent for parent, _name in asked] == [page.dialog] * 4
        # A name that would be refused is not offered.
        assert [name for _parent, name in asked] == ["beads.npz"] * 2 + ["beads-2.npz"] * 2
    finally:
        actions.close()


def test_a_map_over_its_gate_asks_before_it_is_accepted(bench, monkeypatch) -> None:
    from pyqtgraph.Qt import QtWidgets

    page = bench.page
    bench.load(off=True)
    bench.fit()
    project = bench.open_project()

    assert page.accept() is False
    dialog = page.gate_dialog
    assert dialog is not None and dialog.dialog.isModal() and dialog.mapping_button is None
    assert page.accept() is False and page.gate_dialog is dialog  # it is asked once
    shown: list[bool] = []
    monkeypatch.setattr(page, "show", lambda: shown.append(True))
    dialog.buttons[OverGateChoice.ABORT].click()
    assert shown == [True]  # the page is in front, with what was done
    assert page.gate_dialog is None and page.message.startswith("Not accepted.")
    assert read_approvals(project) == [] and bench.used == []

    tmap = bench.folder / "beads.tmap"
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *_a: (str(tmap), ""))
    )
    page.accept()
    page.gate_dialog.buttons[OverGateChoice.IMPORT_TMAP].click()
    assert bench.used == [("tmap", tmap)] and read_approvals(project) == []

    page.accept()
    page.gate_dialog.buttons[OverGateChoice.ACCEPT].click()
    assert page.message.startswith("Accepted by Ana")
    assert len(read_approvals(project)) == 1


def test_an_answer_is_not_recorded_in_a_project_opened_after_the_question(bench) -> None:
    page = bench.page
    bench.load(off=True)
    bench.fit()
    asked = bench.open_project()
    page.accept()
    opened = bench.open_project("other.tether")  # a finished extraction opens its project
    page.gate_dialog.buttons[OverGateChoice.ACCEPT].click()
    assert read_approvals(asked) == read_approvals(opened) == [] and bench.used == []
    assert page.message == (
        "Not accepted: the question was about exp.tether, and other.tether is open now. Click "
        "Accept map again to accept the map in other.tether."
    )
    page.accept()
    bench.project = None
    page.gate_dialog.buttons[OverGateChoice.ACCEPT].click()
    assert page.message == mp.NO_PROJECT_TEXT and read_approvals(opened) == []


def test_accept_waits_for_a_write_that_replaces_the_project(
    qapp, qtbot, tmp_path, monkeypatch
) -> None:
    """A correction pass publishes a copy of the file: a record made meanwhile would be lost."""
    from test_shell_corrections import _store
    from tether.gui.shell import TetherShell
    from tether.project import correct

    real = correct.compute_corrected_fret
    started, go = threading.Event(), threading.Event()

    def held_open(*args, **kwargs):
        started.set()
        assert go.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(correct, "compute_corrected_fret", held_open)
    shell = TetherShell(preferences_file=tmp_path / "user" / "preferences.json")
    qtbot.addWidget(shell.window)
    try:
        project = _store(tmp_path)
        assert shell.load_project(project.path) is not None
        actions = shell._channel_map
        actions._ask_map_file = lambda _source: (str(tmp_path / "map.npz"), True)
        page = actions.open_mapping()
        assert page.set_bead_file(_write_beads(tmp_path / "beads.tif"))
        qtbot.waitUntil(lambda: not page.busy, timeout=60_000)
        assert page.fit()
        qtbot.waitUntil(lambda: not page.busy and not actions.busy, timeout=60_000)
        assert shell.run_correction_pass()
        try:
            assert started.wait(10)
            assert page.accept() is False and page.message.startswith("Not accepted.")
            assert "a background task is running" in shell.messages.latest.text
        finally:
            go.set()
        qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=30_000)
        assert read_approvals(project.path) == []
        assert page.accept() is True
        assert [row.step for row in read_approvals(project.path)] == ["map.accept"]
        # The page reads the record while the window has the project open for writing.
        assert maps.is_accepted(project.path, tmp_path / "map.npz")
    finally:
        shell.close()


def test_a_refused_write_and_a_replaced_map_are_not_accepted(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    project = bench.open_project()
    bench.refuse_writes = True
    assert page.accept() is False and page.message.startswith("Not accepted.")
    bench.refuse_writes = False
    # Another program wrote another map there: the person did not look at that one.
    from tether.services.maps import MapCreateRequest, run

    beads = _write_beads(bench.folder / "beads.tif", off=True)
    run(MapCreateRequest(source=str(beads), output=str(bench.folder / "map.npz"), overwrite=True))
    assert page.accept() is False and "it was replaced" in bench.messages[-1]
    assert read_approvals(project) == [] and bench.used == []


def test_a_map_goes_to_extraction_without_an_acceptance(bench) -> None:
    bench.load()
    bench.fit()
    assert bench.page.use_in_extraction() is True
    assert bench.used == [("map-file", bench.folder / "map.npz")]
    assert bench.page.message == "The extraction page uses map.npz."


# --- the report is the one of the command line ----------------------------------------------


def test_the_report_equals_the_one_of_the_command_line(bench, capsys) -> None:
    from tether.cli import main

    page = bench.page
    beads = bench.load(off=True)
    bench.fit()
    capsys.readouterr()
    assert main(["map", "show", str(bench.folder / "map.npz"), "--json"]) == 0
    record = json.loads(capsys.readouterr().out)
    report = json.loads((bench.folder / "map.json").read_text(encoding="utf-8"))
    assert {key: report[key] for key in record} == record
    assert f"RMS residual: {record['rms_residual']:.3f} px" in page.quality

    folder = bench.folder / "cli"
    folder.mkdir()
    assert main(["map", "create", str(beads), "-o", str(folder / "map.npz")]) == 0
    other = json.loads((folder / "map.json").read_text(encoding="utf-8"))
    each_run = {"map_id", "map_sha256", "png_sha256", "created_utc"}  # each map has its own
    assert set(other) == set(report)
    different = {key for key in report if report[key] != other[key]}
    assert different <= each_run, different
    # The picture is the same too, below the title that names the map id.
    from matplotlib.image import imread

    ours, theirs = (imread(path / "map.png") for path in (bench.folder, folder))
    np.testing.assert_array_equal(ours[80:], theirs[80:])


# --- the looks and the handling of the page (#2244) -----------------------------------------


def _settle() -> None:
    """Let Qt lay the page out: a new size of a part asks for another pass, a few times over."""
    from pyqtgraph.Qt import QtWidgets

    for _ in range(10):
        QtWidgets.QApplication.processEvents()


def _wheel(widget) -> None:
    """Turn the mouse wheel one step over the middle of ``widget``."""
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    middle = QtCore.QPointF(widget.rect().center())
    event = QtGui.QWheelEvent(
        middle,
        QtCore.QPointF(widget.mapToGlobal(middle.toPoint())),
        QtCore.QPoint(),
        QtCore.QPoint(0, 480),
        QtCore.Qt.MouseButton.NoButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
        QtCore.Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QtWidgets.QApplication.sendEvent(widget, event)


def _shows_whole(page) -> bool:
    """Whether the view shows each pixel of the bead image."""
    (left, right), (top, bottom) = page._view.viewRange()
    rows, cols = page._image.shape
    return left <= -0.5 and top <= -0.5 and right >= cols - 0.5 and bottom >= rows - 0.5


def _in_view(page, x: float, y: float):
    """The place of the image position ``x, y`` on the image widget, in pixels of the screen."""
    from pyqtgraph.Qt import QtCore

    scene = page._view.mapViewToScene(QtCore.QPointF(x, y))
    return QtCore.QPointF(page._graphics.mapFromScene(scene))


def _name_box(page, channel: str):
    """The rectangle of a channel's name on the image widget."""
    text = page._outlines[channel][1].textItem
    corners = text.mapToScene(text.boundingRect()).boundingRect()
    return page._graphics.mapFromScene(corners).boundingRect()


def test_a_button_shows_the_whole_image_after_a_zoom(bench) -> None:
    page = bench.page
    assert page.whole_button.isVisible() and not page.whole_button.isEnabled()
    bench.load()
    assert _shows_whole(page)
    _wheel(page._graphics.viewport())
    assert not _shows_whole(page)
    page.dialog.resize(900, 600)  # a part that a person chose is left alone
    _settle()
    assert not _shows_whole(page)
    page.whole_button.click()
    assert _shows_whole(page)
    # From here on the whole image stays in view, with the names, when the window changes.
    page.dialog.resize(1200, 700)
    _settle()
    assert _shows_whole(page)
    view = page._graphics.viewport().rect()
    assert all(view.contains(_name_box(page, channel)) for channel in ("donor", "acceptor"))


def _focus(page, widget) -> None:
    widget.setFocus()
    assert page.dialog.focusWidget() is widget


def _button(page, text: str):
    from pyqtgraph.Qt import QtWidgets

    (found,) = (b for b in page.dialog.findChildren(QtWidgets.QPushButton) if b.text() == text)
    return found


@pytest.mark.parametrize("key_name", ["Key_Return", "Key_Enter"])
def test_return_presses_the_button_that_has_the_focus(bench, qtbot, key_name) -> None:
    from pyqtgraph.Qt import QtCore

    page = bench.page
    key = getattr(QtCore.Qt.Key, key_name)
    bench.load()
    bench.fit()
    project = bench.open_project()
    fits: list[maps.MapCreateRequest] = []
    page._fit = lambda request: bool(fits.append(request))
    page.select_pairs([3])

    def press(text: str) -> None:
        button = _button(page, text)
        _focus(page, button)
        qtbot.keyClick(button, key)

    press("&Remove pairs")
    assert bench.cells(4).count("To be removed") == 1
    press("&Put back")
    assert bench.cells(4).count("To be removed") == 0
    press("&Use in extraction")
    assert [source for source, _path in bench.used] == ["map-file"]
    press("&Accept map")
    assert len(read_approvals(project)) == 1
    for view in (page.table, page._graphics):  # Return means nothing there
        _focus(page, view)
        qtbot.keyClick(view, key)
    assert fits == [] and page.dialog.isVisible()


def test_return_in_the_settings_and_on_fit_starts_a_fit(bench, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    page = bench.page
    bench.load()
    bench.fit()
    page.method.setCurrentText("intensity")
    page.threshold.setText("0.4")
    fits: list[maps.MapCreateRequest] = []
    page._fit = lambda request: bool(fits.append(request))
    widgets = (page.threshold, page.channels, page.method, page.fit_button)
    for count, widget in enumerate(widgets, start=1):
        _focus(page, widget)
        qtbot.keyClick(widget, QtCore.Qt.Key.Key_Return)
        assert len(fits) == count
    assert fits[0].detection_threshold == 0.4


def _filled(page) -> bool:
    """Whether the columns end where the table does, with no sideways scroll bar."""
    table = page.table
    fits = table.horizontalHeader().length() == table.viewport().width()
    return fits and not table.horizontalScrollBar().isVisible()


def test_the_columns_fill_the_table_after_each_fit(bench) -> None:
    from pyqtgraph.Qt import QtWidgets

    page = bench.page
    page.dialog.resize(1300, 700)
    page.dialog.findChild(QtWidgets.QSplitter).setSizes([600, 600])
    _settle()
    assert _filled(page)  # the empty table
    bench.load(off=True)
    for _ in range(3):  # the text of State gets longer and shorter
        bench.fit()
        _settle()
        assert _filled(page)
        page.select_pairs([page._index(0)])
        page.remove_selected()
        assert _filled(page)
    page.dialog.resize(1700, 700)
    _settle()
    assert _filled(page)
    page.dialog.resize(1300, 700)  # the last column gives the width back
    _settle()
    assert _filled(page)


def _rows_in_full(table) -> int:
    height = table.viewport().height()
    tops = [table.rowViewportPosition(row) for row in range(table.rowCount())]
    return sum(top >= 0 and top + table.rowHeight(row) <= height for row, top in enumerate(tops))


def test_the_smallest_window_shows_four_pairs_and_every_text(bench) -> None:
    page = bench.page
    page.dialog.resize(1, 1)
    _settle()
    assert not page.table.horizontalScrollBar().isVisible()  # nothing to scroll to yet
    bench.load(off=True)
    bench.fit()  # over the gate: the longest message of a map, and the longest record
    page._lost = 2
    page._say_of_map("The map is over its gate. " * 3)
    _settle()
    page.dialog.resize(1, 1)
    _settle()
    assert _rows_in_full(page.table) >= 4
    # Nothing lies over another part: the texts, the table and the buttons under it.
    column = [page._message, page._quality, page.table, _button(page, "&Remove pairs")]
    for upper, lower in zip(column, column[1:], strict=False):
        assert upper.geometry().bottom() < lower.geometry().top()
    for label in (page._message, page._quality):
        assert label.height() >= label.heightForWidth(label.width())


def test_folding_the_settings_away_does_not_make_the_window_higher(bench) -> None:
    from pyqtgraph.Qt import QtWidgets

    page = bench.page
    bench.load(off=True)
    bench.fit()
    splitter = page.dialog.findChild(QtWidgets.QSplitter)
    for size in ((1190, 680), (1190, 1), (1, 1)):  # as low as each width allows, too
        page.dialog.resize(*size)
        _settle()
        height = page.dialog.height()
        shown = splitter.sizes()
        splitter.moveSplitter(0, 1)  # as a drag of the bar to the left edge does
        _settle()
        assert splitter.sizes()[0] == 0
        assert page.dialog.height() == height
        splitter.setSizes(shown)
        _settle()
        assert page.dialog.height() == height


@pytest.mark.parametrize("side", list(mp.CHANNEL_TEXTS))
def test_no_channel_name_covers_a_spot_in_the_smallest_window(bench, side) -> None:
    page = bench.page
    page.dialog.resize(1, 1)
    # A bead in each corner of the channel, where the name of the channel can be.
    corners = np.array([[4, 4], [58, 4], [4, 75], [57, 75]], dtype=float)
    bench.load(stacked=side in ("top", "bottom"), beads=np.vstack([corners, _BEADS]))
    page.channels.setCurrentIndex(page.channels.findData(side))
    bench.fit()
    _settle()
    assert page.marks["pairs"] >= 4
    view = page._graphics.viewport().rect()
    names = [_name_box(page, channel) for channel in ("donor", "acceptor")]
    assert all(view.contains(name) for name in names) and not names[0].intersects(names[1])
    for channel in ("donor", "acceptor"):
        for x, y in zip(*page._pairs[channel].getData(), strict=True):
            at = _in_view(page, x, y).toPoint()
            assert not any(name.adjusted(-2, -2, 2, 2).contains(at) for name in names)


def test_the_dot_of_an_acceptor_spot_is_over_its_residual_line(bench) -> None:
    page = bench.page
    bench.load(off=True)
    bench.fit()
    _settle()
    picture = page._graphics.grab()
    image, scale = picture.toImage(), picture.devicePixelRatio()
    worst = page._index(0)  # its line is the longest
    x, y = (values[worst] for values in page._pairs["acceptor"].getData())
    at = _in_view(page, x, y)
    seen = image.pixelColor(int(at.x() * scale), int(at.y() * scale)).getRgb()[:3]

    def away(name: str) -> int:
        color = maps.EVIDENCE_COLORS[name]
        rgb = (int(color[i : i + 2], 16) for i in (1, 3, 5))
        return max(abs(a - b) for a, b in zip(rgb, seen, strict=True))

    assert away("acceptor") < 30 < away("residual")


# --- the page's own constants, and its end --------------------------------------------------


def test_the_choices_are_those_of_the_core() -> None:
    from tether.imaging.beadmap import (
        BEAD_DONOR_SIDES,
        BEAD_PROJECTIONS,
        DEFAULT_MIN_BEAD_SPOTS,
    )
    from tether.imaging.detect import ParticleDetectionMode
    from tether.services.maps import MapCreateRequest

    assert tuple(mp.CHANNEL_TEXTS) == BEAD_DONOR_SIDES
    assert mp.MIN_SPOTS == DEFAULT_MIN_BEAD_SPOTS
    defaults = {f.name: f.default for f in dataclasses.fields(MapCreateRequest)}
    assert mp.METHODS[0] == defaults["detection_mode"]
    assert tuple(mp.PROJECTION_TEXTS) == BEAD_PROJECTIONS
    assert next(iter(mp.PROJECTION_TEXTS)) == defaults["projection"]
    assert set(mp.METHODS) == {mode.value for mode in ParticleDetectionMode}


def test_the_page_opens_as_it_was_left_and_closes_with_the_menu(bench) -> None:
    page = bench.page
    bench.load()
    bench.fit()
    bench.open_project()
    page.dialog.reject()
    assert not page.dialog.isVisible()
    assert bench.actions.open_mapping() is page
    assert page.dialog.isVisible() and page.marks["pairs"] == len(_BEADS)
    page.fit()
    bench.actions.close()
    assert bench.actions.mapping_page is None and not page.dialog.isVisible()


def test_closing_the_window_dismisses_the_question(bench) -> None:
    page = bench.page
    bench.load(off=True)
    bench.fit()
    project = bench.open_project()
    page.accept()
    dialog = page.gate_dialog
    bench.actions.close()
    assert not dialog.dialog.isVisible() and read_approvals(project) == []
