# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Every geometry step in the window (#1437): before and after the split, with or without a map.

The first tests use the Qt-free steps of ``tether.services.movie_import``: the split, the default
steps and the refusals of a channel map on the frame view. Then the ``pytest-qt`` tests drive the
control alone, the Import page with it (one movie and several, a saved map file and a ``.tmap``,
the default of a map and the movie's own steps, the steps of a channel, the refusals), and the
mapping page, which gives a map its default steps. The list of the steps has the mark of the
keyboard focus on both pages, also when it is empty (#2396). One test
runs the recipe that the page saves and compares its project with the one of ``tether extract``
with the same steps.
"""

from __future__ import annotations

import dataclasses
import os
import re

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("matplotlib")
pytest.importorskip("tifffile")

import h5py  # noqa: E402
import numpy as np  # noqa: E402
import tifffile  # noqa: E402

from _gui_harness import needs_qt  # noqa: E402
from tether.gui.messages import Level, classify  # noqa: E402
from tether.services import RequestRefused, maps  # noqa: E402
from tether.services import movie_import as mi  # noqa: E402

#: One channel is 80 rows and 64 columns, so a frame turned by 90 degrees does not fit the map.
_ROWS, _COLS = 80, 64
#: Bead and molecule places in a channel, (x, y), on no regular grid.
_PLACES = [(8, 9), (23, 13), (41, 7), (55, 16), (13, 26), (31, 29), (48, 33), (9, 41)]
_PLACES += [(25, 45), (42, 48), (56, 44), (15, 60), (33, 63), (50, 66), (7, 72), (24, 73)]


def _frame() -> np.ndarray:
    """One camera frame: the acceptor spots, in the right half, lie 1 px further right."""
    frame = np.full((_ROWS, 2 * _COLS), 80.0)
    rows, cols = np.mgrid[:_ROWS, : 2 * _COLS]
    for index, (x, y) in enumerate(_PLACES):
        for col in (x, x + _COLS + 1):
            spot = np.exp(-((rows - y) ** 2 + (cols - col) ** 2) / (2.0 * 1.5**2))
            frame += (400.0 + 20.0 * index) * spot
    return frame.astype("uint16")


def _write(path, frame: np.ndarray, frames: int = 12):
    stack = np.ascontiguousarray(np.broadcast_to(frame, (frames, *frame.shape)))
    tifffile.imwrite(path, stack, photometric="minisblack")
    return path


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """Two maps of the same beads, ``plain.npz`` and ``turn.npz`` with a default, and movies.

    ``straight.tif`` is stored as the beads are. ``turned.tif`` is stored turned to the left, so
    ``rotate 90``, the default of ``turn.npz``, turns it back.
    """
    path = tmp_path_factory.mktemp("geometry")
    frame = _frame()
    beads = _write(path / "beads.tif", frame, frames=1)
    for name, steps in (("plain", None), ("turn", "rotate 90")):
        maps.run(
            maps.MapCreateRequest(
                source=str(beads), output=str(path / f"{name}.npz"), frame_steps=steps
            )
        )
    _write(path / "straight.tif", frame)
    _write(path / "turned.tif", np.rot90(frame, 1))
    _write(path / "turned2.tif", np.rot90(frame, 1))
    return path


# --- the Qt-free steps ----------------------------------------------------------------------


def test_the_text_of_the_steps_reads_as_a_list_and_back() -> None:
    text = "rotate 90, flip h, translate 2 -1, crop 3 1 80 60"
    steps = mi.read_steps(text)
    assert steps[0] == ("rotate", 90) and steps[1] == ("flip", (0, 1))
    assert mi.steps_text(steps) == text
    assert mi.read_steps("") == mi.read_steps("none") == () and mi.steps_text(()) == ""
    with pytest.raises(RequestRefused, match="spin"):
        mi.read_steps("spin 3")
    with pytest.raises(RequestRefused, match="1-based"):
        mi.steps_text([("crop", (0, 1, 4, 4))])


def test_a_map_splits_the_frame_after_its_default_steps_or_the_movie_s_own(folder) -> None:
    frame, turned = _frame(), np.rot90(_frame(), 1)
    found = mi.read_channel_map(folder / "turn.npz")
    assert (found.frame_steps, found.for_pair) == ("rotate 90", False)
    view = mi.frame_view(turned, mi.LayoutChoice(), channel_map=found)
    np.testing.assert_array_equal(view.frame, frame)
    assert view.donor_rect == (1, 1, _ROWS, _COLS)
    assert view.acceptor_rect == (1, _COLS + 1, _ROWS, 2 * _COLS)
    np.testing.assert_array_equal(view.acceptor_image, frame[:, _COLS:])
    # The movie's own "no steps" replaces the default, and the frame then does not fit the map.
    with pytest.raises(
        RequestRefused, match=r"128 x 80 px.*turn\.npz \(donor: crop 1 1 80 64"
    ) as said:
        mi.frame_view(turned, mi.LayoutChoice(), "none", channel_map=found)
    assert "after the frame steps" not in str(said.value)
    own = mi.frame_view(frame, mi.LayoutChoice(), "none", channel_map=found)
    np.testing.assert_array_equal(own.frame, frame)
    with pytest.raises(RequestRefused, match=r"after the frame steps rotate 90; .* 80 x 128 px$"):
        mi.frame_view(frame, mi.LayoutChoice(), channel_map=found)


def test_the_channels_of_a_turned_map_are_outlined_where_they_are(folder) -> None:
    """A ``.tmap`` can hold a turn and a flip of a channel: its crop is read after them."""
    from tether.imaging.split import ChannelGeometry

    frame = _frame()
    cut = ChannelGeometry(crop=(1, 1, _COLS, _ROWS), rotation_deg=90, flip=(1, 0))
    found = dataclasses.replace(mi.read_channel_map(folder / "plain.npz"), acceptor=cut)
    view = mi.frame_view(frame, mi.LayoutChoice(), channel_map=found)
    y1, x1, y2, x2 = view.acceptor_rect
    pixels = frame[y1 - 1 : y2, x1 - 1 : x2]
    np.testing.assert_array_equal(view.acceptor_image, np.rot90(pixels, -1)[::-1])


def test_a_step_of_a_channel_that_does_not_fit_is_refused_with_both_geometries(folder) -> None:
    frame, layout = _frame(), mi.LayoutChoice()
    view = mi.frame_view(frame, layout, acceptor_recipe="flip h")
    np.testing.assert_array_equal(view.acceptor_image, frame[:, _COLS:][:, ::-1])
    np.testing.assert_array_equal(view.donor_image, frame[:, :_COLS])
    with pytest.raises(RequestRefused, match="donor 80 x 64 px.*acceptor 64 x 80 px"):
        mi.frame_view(frame, layout, acceptor_recipe="rotate 90")
    found = mi.read_channel_map(folder / "plain.npz")
    with pytest.raises(RequestRefused, match=r"donor recipe crop.*map plain\.npz"):
        mi.frame_view(frame, layout, channel_map=found, donor_recipe="crop 1 1 9 9")
    with pytest.raises(RequestRefused, match="acceptor steps"):
        mi.extract_request("a.tif", "a.tether", layout, acceptor_recipe="spin 3")


def test_a_map_that_cannot_be_used_is_refused_with_its_reason(folder, tmp_path) -> None:
    found = mi.read_channel_map(folder / "plain.npz")
    with pytest.raises(RequestRefused, match=r"plain\.npz was made for one movie"):
        mi.frame_view(_frame(), mi.LayoutChoice(), pair=True, channel_map=found)
    with pytest.raises(RequestRefused, match=r"gone\.npz"):
        mi.read_channel_map(tmp_path / "gone.npz")
    junk = tmp_path / "junk.tmap"
    junk.write_bytes(b"no map")
    with pytest.raises(RequestRefused, match=r"junk\.tmap") as refused:
        mi.read_channel_map(junk)
    assert "--tmap" not in str(refused.value)  # the window has no such option


def test_a_map_file_replaced_after_it_was_read_is_refused(folder, tmp_path) -> None:
    path = tmp_path / "again.npz"
    path.write_bytes((folder / "plain.npz").read_bytes())
    found = mi.read_channel_map(path)
    path.write_bytes((folder / "turn.npz").read_bytes())  # fitted again, with other steps
    os.utime(path, ns=(1, 1))
    for use in (
        lambda: mi.frame_view(_frame(), mi.LayoutChoice(), channel_map=found),
        lambda: mi.extract_request("a.tif", "a.tether", mi.LayoutChoice(), channel_map=found),
    ):
        with pytest.raises(RequestRefused, match=r"again\.npz changed"):
            use()


# --- the control ------------------------------------------------------------------------------


@pytest.fixture
def editor(qtbot):
    from tether.gui.geometry_steps import StepsEditor

    calls: list[str] = []
    said: list[str] = []
    made = StepsEditor(
        changed=lambda: calls.append(made.text()), say=said.append, targets={"a": "A", "b": "B"}
    )
    made.calls, made.said = calls, said  # type: ignore[attr-defined]
    qtbot.addWidget(made.widget)
    made.widget.show()
    return made


def _shown(editor) -> list[str]:
    return [editor.step_list.item(row).text() for row in range(editor.step_list.count())]


@needs_qt
def test_steps_are_added_moved_removed_cleared_and_undone(editor) -> None:
    editor.choose("Rotate 90° clockwise")
    assert editor.add()
    editor.choose("Move", "2, -1")
    assert editor.add()
    editor.choose("Crop", "3 1 80 60")
    assert editor.add()
    assert editor.text() == "rotate 90, translate 2 -1, crop 3 1 80 60" == editor.calls[-1]
    assert _shown(editor) == [
        "1. Rotate 90° clockwise",
        "2. Move 2 px down, 1 px left",
        "3. Crop to rows 3 to 80, columns 1 to 60",
    ]
    editor.step_list.setCurrentRow(0)
    assert editor.move_down() and editor.step_list.currentRow() == 1  # the step keeps the mark
    assert editor.text() == "translate 2 -1, rotate 90, crop 3 1 80 60"
    assert editor.move_up() and not editor.move_up()
    assert editor.remove() and editor.text() == "translate 2 -1, crop 3 1 80 60"
    editor.clear()
    assert editor.text() == "" and _shown(editor) == []
    editor.undo()
    assert editor.text() == "translate 2 -1, crop 3 1 80 60" and len(_shown(editor)) == 2


@needs_qt
def test_a_button_that_can_do_nothing_says_why(editor) -> None:
    assert not editor.remove() and "select a step" in editor.said[-1]
    editor.choose("Crop", "1 1 5")
    assert not editor.add() and "4 whole numbers" in editor.said[-1]
    editor.choose("Crop", "0 1 5 5")
    assert not editor.add() and "1-based" in editor.said[-1]
    assert editor.calls == []
    editor.field.setText("spin 3")
    editor.choose("Flip left-right")
    for button in (editor.add, editor.remove, editor.move_up, editor.move_down):
        editor.said.clear()
        assert not button() and len(editor.said) == 1 and "spin" in editor.said[0]
    assert editor.text() == "spin 3" and _shown(editor) == []
    assert {classify(text) for text in editor.said} == {Level.WARNING}


@needs_qt
def test_each_place_keeps_its_own_steps_and_fixed_steps_do_not_change(editor) -> None:
    editor.field.setText("flip h")
    editor.show_target("b")
    assert editor.text() == "" and editor.calls[-1] == ""
    editor.field.setText("flip v")
    editor.show_target("a")
    assert (editor.text("a"), editor.text("b")) == ("flip h", "flip v")
    editor.set_fixed("a", "rotate 90")
    assert _shown(editor) == ["1. Rotate 90° clockwise"] and editor.text() == "flip h"
    assert editor.field.isReadOnly() and not editor.buttons["Clear"].isEnabled()
    editor.set_fixed("a", None)
    assert _shown(editor) == ["1. Flip left-right"] and editor.buttons["Clear"].isEnabled()


@needs_qt
def test_the_buttons_work_from_the_keyboard(editor, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    keys = QtCore.Qt.Key
    editor.choose("Flip left-right")
    qtbot.keyClick(editor.buttons["Add step"], keys.Key_Space)
    qtbot.keyClick(editor.buttons["Add step"], keys.Key_Space)
    qtbot.keyClick(editor.step_list, keys.Key_Up)
    qtbot.keyClick(editor.buttons["Remove"], keys.Key_Space)
    assert editor.text() == "flip h"
    policy = QtCore.Qt.FocusPolicy.TabFocus
    for control in (*editor.buttons.values(), editor.step_list, editor.field):
        assert control.focusPolicy() & policy


# --- the Import page ----------------------------------------------------------------------------


@pytest.fixture
def page(qtbot):
    from tether.gui.import_page import ImportPage

    built = ImportPage(status=lambda _line: None, use_movie=lambda *_a: None)
    qtbot.addWidget(built.widget)
    yield built
    built.close()


def _settle(page, qtbot) -> None:
    qtbot.waitUntil(lambda: not page.busy, timeout=30_000)


def _add(page, qtbot, *paths) -> None:
    assert page.add_movies(paths)
    _settle(page, qtbot)


def _use_map(page, qtbot, path) -> None:
    assert page.use_map(path)
    _settle(page, qtbot)


@needs_qt
def test_a_movie_uses_the_default_steps_of_its_map_until_it_has_its_own(
    page, qtbot, folder
) -> None:
    _add(page, qtbot, folder / "turned.tif")
    assert page.view.frame.shape == (128, 80) and page.default_box.isHidden()
    _use_map(page, qtbot, folder / "turn.npz")
    assert page.view.frame.shape == (_ROWS, 2 * _COLS)  # seen before it is applied
    assert page.view.donor_rect == (1, 1, _ROWS, _COLS) and not page.entries[0].applied
    assert page.applies == "The default frame steps of turn.npz apply: rotate 90."
    assert not page.default_box.isHidden() and not page.steps.buttons["Clear"].isEnabled()
    assert page.apply() and page.entries[0].frame_steps == ""

    page.default_box.setChecked(False)  # its own steps start from the default
    assert page.steps.text() == "rotate 90" and "own frame steps apply" in page.applies
    page.steps.clear()
    assert page.applies.startswith("No frame steps apply") and page.view is None
    assert not page.apply()
    assert "128 x 80 px" in page.message and "turn.npz" in page.message
    assert page.entries[0].frame_steps == ""  # what was applied before stays
    page.default_box.setChecked(True)
    assert page.view is not None and page.apply()

    page.remove_map()
    assert page.applies == "" and page.view.frame.shape == (128, 80)


@needs_qt
def test_no_steps_replaces_the_default_of_the_map(page, qtbot, folder) -> None:
    _add(page, qtbot, folder / "straight.tif")
    _use_map(page, qtbot, folder / "turn.npz")
    assert page.view is None  # the default turns this movie against the map
    page.default_box.setChecked(False)
    page.steps.clear()
    assert page.view is not None and page.apply()
    assert page.entries[0].frame_steps == "none"
    (request,) = page.recipe_requests()
    assert request.frame_steps == "none" and request.map_path == str(folder / "turn.npz")
    _add(page, qtbot, folder / "turned.tif")  # shows the geometry applied last
    page.movie_list.setCurrentRow(0)
    assert not page.default_box.isChecked() and page.steps.text() == ""


@needs_qt
def test_a_selection_of_movies_takes_the_steps_that_fit_each(
    page, qtbot, folder, monkeypatch
) -> None:
    """With no map, with a saved map file and with a ``.tmap``, whose format no test writes."""
    from tether.imaging.calibrate import load_map
    from tether.project import extract

    names = ("straight.tif", "turned.tif", "turned2.tif")
    _add(page, qtbot, *(folder / name for name in names))
    page.movie_list.selectAll()
    page.set_layout(mi.LayoutChoice(), "rotate 90")
    assert page.apply()  # a layout fits each frame
    assert [e.frame_steps for e in page.entries] == ["rotate 90"] * 3

    monkeypatch.setattr(extract, "read_tmap", lambda _path: None)
    monkeypatch.setattr(
        extract, "registration_map_from_tmap", lambda *_a, **_k: load_map(folder / "plain.npz")
    )
    (folder / "stub.tmap").write_bytes(b"stub")
    for name, field in (("plain.npz", "map_path"), ("stub.tmap", "tmap")):
        page.movie_list.setCurrentRow(1)
        page.movie_list.selectAll()
        _use_map(page, qtbot, folder / name)
        assert page.applies == f"{name} has no default frame steps."
        page.steps.field.setText("rotate 90")
        assert page.apply()
        assert "Applied to 2 of 3" in page.message
        assert "Not applied to straight.tif" in page.message and "80 x 128 px" in page.message
        first, *others = page.recipe_requests()
        assert first.channel_layout == "side-by-side" and first.map_path is None
        for request in others:
            assert getattr(request, field) == str(folder / name)
            assert (request.frame_steps, request.channel_layout) == ("rotate 90", None)


@needs_qt
def test_a_channel_gets_its_own_steps_and_shows_its_image(page, qtbot, folder) -> None:
    _add(page, qtbot, folder / "straight.tif")
    assert page.channel_box.isHidden()
    page.steps.show_target("acceptor_recipe")
    assert not page.channel_box.isHidden()
    page.steps.choose("Flip left-right")
    assert page.steps.add()
    np.testing.assert_array_equal(page.view.acceptor_image, _frame()[:, _COLS:][:, ::-1])
    assert page.apply()
    page.steps.choose("Rotate 90° clockwise")
    assert page.steps.add() and page.view is None
    assert not page.apply() and "acceptor 64 x 80 px" in page.message
    assert page.entries[0].geometry.acceptor_recipe == "flip h"
    page.steps.undo()
    assert page.swap_roles()  # the steps stay with their half of the camera
    assert page.geometry().donor_recipe == "flip h" and page.geometry().acceptor_recipe == ""

    _use_map(page, qtbot, folder / "plain.npz")
    assert page.view is not None and not page.swap_roles() and "plain.npz" in page.message
    assert page.apply() and page.use_in_extraction()  # the map goes with the steps (#2761)
    (request,) = page.recipe_requests()
    assert (request.donor_recipe, request.acceptor_recipe) == ("flip h", None)


@needs_qt
def test_a_pair_shows_both_files_after_their_steps_and_swaps_them(
    page, qtbot, folder, tmp_path
) -> None:
    donor = _write(tmp_path / "d.tif", _frame()[:, :_COLS])
    acceptor = _write(tmp_path / "a.tif", _frame()[:, _COLS:][:, ::-1])
    _add(page, qtbot, donor, acceptor)
    page.movie_list.selectAll()
    assert page.pair_selected()
    page.set_geometry(mi.GeometryChoice(acceptor_recipe="flip h"))
    np.testing.assert_array_equal(page.view.acceptor_image, _frame()[:, _COLS:])
    assert page.apply() and page.swap_roles()
    assert page.entries[0].geometry.donor_recipe == "flip h"
    # Steps that are not applied yet go with their file too, and so does a list just cleared.
    for own in ("rotate 180", ""):
        page.set_geometry(mi.GeometryChoice(frame_steps="flip v", donor_recipe=own))
        assert page.swap_roles() and not page.entries[0].applied
        found = page.geometry()
        assert (found.frame_steps, found.donor_recipe) == ("flip v", "")
        assert found.acceptor_recipe == own == page.entries[0].geometry.acceptor_recipe
        page.swap_roles()
    page.set_geometry(mi.GeometryChoice(mi.LayoutChoice(kind="rectangles")))
    assert page.swap_roles() and page.view is not None  # the hidden layout boxes do not count
    _use_map(page, qtbot, folder / "plain.npz")
    assert page.view is None and not page.apply() and "made for one movie" in page.message
    # The map of a pair says which file is the donor, so the files do not change under it.
    found = mi.read_channel_map(folder / "plain.npz")
    found = dataclasses.replace(found, acceptor=found.donor, for_pair=True)
    page.set_geometry(mi.GeometryChoice(channel_map=found))
    files = page.entries[0].donor.name
    assert page.apply() and not page.swap_roles() and "No map" in page.message
    assert page.entries[0].donor.name == files
    # One movie cannot use that map, so it does not start from it.
    _add(page, qtbot, folder / "straight.tif")
    page.movie_list.setCurrentRow(1)
    assert page.geometry() == mi.GeometryChoice() and page.view is not None


@needs_qt
def test_a_map_that_is_refused_or_comes_too_late_changes_nothing(
    page, qtbot, folder, tmp_path
) -> None:
    assert not page.use_map(folder / "plain.npz") and "select a movie" in page.message
    _add(page, qtbot, folder / "straight.tif", folder / "turned.tif")
    junk = tmp_path / "junk.npz"
    junk.write_bytes(b"no map")
    _use_map(page, qtbot, junk)
    assert "junk.npz" in page.message and page.geometry().channel_map is None
    assert classify(page.message) is Level.WARNING
    page.movie_list.setCurrentRow(0)
    assert page.use_map(folder / "plain.npz")
    page.movie_list.setCurrentRow(1)
    _settle(page, qtbot)
    assert "another movie" in page.message and page.geometry().channel_map is None


# --- the store equals the one of the command line -------------------------------------------------


#: What is new in each run: the ids of the movie and its molecules, and the time.
_EACH_RUN = re.compile(
    r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}"
    r"|\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[.\d]*(\+00:00|Z)?"
)


def _contents(path) -> dict[str, str]:
    """Every dataset and attribute of a project as text, without what is new in each run."""
    found: dict[str, str] = {}

    def keep(name: str, value: object) -> None:
        text = repr(np.asarray(value).tolist())
        found[_EACH_RUN.sub("*", name)] = _EACH_RUN.sub("*", text)

    def visit(name: str, item: object) -> None:
        for key, value in item.attrs.items():
            keep(f"{name}@{key}", value)
        if isinstance(item, h5py.Dataset):
            keep(name, item[()])

    with h5py.File(path, "r") as f:
        visit("", f)
        f.visititems(visit)
    return found


@needs_qt
def test_the_recipe_of_the_page_gives_the_store_of_the_command_line(
    page, qtbot, folder, tmp_path
) -> None:
    from tether.cli import main

    frame = _frame()
    frame[:, _COLS:] = frame[:, _COLS:][:, ::-1]  # the acceptor half is stored mirrored
    movie = _write(tmp_path / "m.tif", np.rot90(frame, 1))
    _add(page, qtbot, movie)
    _use_map(page, qtbot, folder / "plain.npz")
    page.set_geometry(
        dataclasses.replace(page.geometry(), frame_steps="rotate 90", acceptor_recipe="flip h")
    )
    assert page.apply(), page.message
    recipe = page.save_recipe(tmp_path / "steps.json")
    assert recipe is not None and main(["run", str(recipe)]) == 0
    typed = tmp_path / "typed.tether"
    options = ["--map", str(folder / "plain.npz"), "--frame-steps", "rotate 90"]
    options += ["--acceptor-recipe", "flip h"]
    assert main(["extract", str(movie), "-o", str(typed), *options]) == 0
    ours, theirs = _contents(movie.with_suffix(".tether")), _contents(typed)
    ours.pop("settings/jobs", None)  # the log of the recipe run, which wrote the project
    assert ours.keys() == theirs.keys() and any("donor_raw" in name for name in ours)
    assert {name for name in ours if ours[name] != theirs[name]} == set()


# --- the default steps of a map, on the mapping page -------------------------------------


@needs_qt
def test_the_mapping_page_gives_the_map_its_default_steps(qapp, qtbot, folder, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.calibration import ChannelMapActions

    actions = ChannelMapActions(status=lambda _line: None, open_project=lambda path: path)
    asked: list[str] = []
    actions._ask_map_file = lambda source: (
        asked.append(source) or (str(tmp_path / "made.npz"), True)
    )
    mapping = actions.open_mapping()
    try:
        assert mapping.set_bead_file(folder / "beads.tif")
        assert not mapping.steps.widget.isVisible() and mapping.table.isVisible()
        mapping.steps_button.click()  # Change: the steps take the place of the pairs
        assert mapping.steps.widget.isVisible() and not mapping.table.isVisible()
        mapping.steps.field.setText("spin 3")
        assert not mapping.fit() and "spin" in mapping.message
        mapping.steps.clear()
        # Return in the values adds the step, and does not click Fit, the default button.
        mapping.steps.choose("Crop", "1 1 80 128")
        qtbot.keyClick(mapping.steps.values_field, QtCore.Qt.Key.Key_Return)
        assert asked == []
        assert mapping.steps.text() == "crop 1 1 80 128"
        assert mapping.fit(), mapping.message
        qtbot.waitUntil(lambda: not mapping.busy and not actions.busy, timeout=30_000)
        assert mi.read_channel_map(tmp_path / "made.npz").frame_steps == "crop 1 1 80 128"
        assert mapping.table.isVisible() and not mapping.steps.widget.isVisible()
        mapping.steps.clear()
        assert "Fit again" in mapping.message  # the map on show still holds the old steps
    finally:
        actions.close()


@needs_qt
def test_no_part_of_the_steps_is_covered_or_squeezed_in_a_small_window(qapp, qtbot) -> None:
    """The control scrolls in the mapping page: at 680 px a button covered the list before."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.calibration import ChannelMapActions

    actions = ChannelMapActions(status=lambda _line: None, open_project=lambda path: path)
    mapping = actions.open_mapping()
    try:
        mapping.steps_button.click()
        mapping.steps.choose("Crop", "1 1 80 128")
        mapping.steps.add()
        mapping.dialog.resize(100, 100)
        editor = mapping.steps.widget
        qtbot.waitUntil(lambda: editor.visibleRegion().boundingRect().height() < editor.height())
        parts = [
            part
            for kind in (QtWidgets.QPushButton, QtWidgets.QLineEdit, QtWidgets.QComboBox)
            for part in editor.findChildren(kind)
            if part.isVisible()
        ]
        assert len(parts) == 9  # the six buttons, the choice of the step, its values, the text
        for part in parts:
            assert part.height() >= part.minimumSizeHint().height()
        controls = mapping.steps.buttons["Add step"].parentWidget()
        assert controls.y() >= mapping.steps.step_list.geometry().bottom()
    finally:
        actions.close()


# --- the mark of the keyboard focus on both pages (#2396) ---------------------------------


@pytest.fixture
def themed(qapp):
    """Give the application the named theme; go back to the one of the system after the test."""
    from pyqtgraph.Qt import QtCore

    from tether.gui import theme

    def show(name: str):
        # A theme change also styles each closed window that still waits for its deletion.
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        theme.install(qapp)
        return theme.set_mode(name)

    yield show
    show("system")


@pytest.fixture(params=["import page", "mapping page"])
def shown_steps(request, themed, qtbot):
    """Return a function that shows the page in a theme, and returns its window and its steps."""
    from tether.gui.calibration import ChannelMapActions

    actions = ChannelMapActions(status=lambda _line: None, open_project=lambda path: path)

    def show(name: str) -> tuple:
        colors = themed(name)
        if request.param == "import page":
            built = request.getfixturevalue("page")
            window, steps = built.widget, built.steps
        else:
            built = actions.open_mapping()
            built.steps_button.click()
            window, steps = built.dialog, built.steps
        window.show()
        window.activateWindow()
        qtbot.waitUntil(window.isActiveWindow, timeout=5_000)
        return colors, steps

    yield show
    actions.close()


@needs_qt
@pytest.mark.parametrize("name", ["light", "dark"])
def test_the_list_of_steps_has_a_mark_while_it_has_the_focus(shown_steps, name) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.theme import contrast_ratio

    colors, steps = shown_steps(name)
    window, surface = colors.color("window"), colors.color("surface")
    control = steps.step_list

    def around():
        """The list as drawn, with the 4 px on each side of it."""
        QtWidgets.QApplication.processEvents()
        area = control.geometry().adjusted(-4, -4, 4, 4)
        return control.parentWidget().grab(area).toImage()

    for text in ("", "rotate 90, flip h"):
        steps.field.setText(text)
        steps.field.setFocus()
        without = around()
        control.setFocus(QtCore.Qt.FocusReason.TabFocusReason)
        marked = around()
        assert control.hasFocus() and control.selectedIndexes() == []
        right, bottom = marked.width() - 1, marked.height() - 1
        for x, y in ((0, bottom // 2), (right, bottom // 2), (right // 2, 0), (right // 2, bottom)):
            mark = marked.pixelColor(x, y).name()
            assert min(contrast_ratio(mark, c) for c in (window, surface)) >= 3, text
            assert without.pixelColor(x, y).name() == window, text
        # A highlighted step fills its row, inside the list. The mark is outside it, past a gap.
        assert marked.pixelColor(3, bottom // 2).name() == window, text
        inside = marked.pixelColor(right // 2, bottom - 12).name()  # below the two steps
        assert inside == without.pixelColor(right // 2, bottom - 12).name() == surface, text
        steps.field.setFocus()
        assert around() == without, text
