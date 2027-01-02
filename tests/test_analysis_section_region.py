# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""From a part of a plot to its molecules, their traces, and back (#662).

Headless ``pytest-qt`` tests of the Analyze page and of the window around it. They check:

* a drag over the figure, or the fields without a mouse, selects a part of the plot, and the
  list holds the molecules of :func:`tether.services.plots.region_molecules` for it;
* on a plot with one panel for each layer, the panel of the drag gives the layer;
* a click selects nothing, and the selected part is not in the figure an export writes;
* the listed molecules, or the others, become a layer, which a composition saves;
* one action opens a listed molecule in Curate and correct with its events marked on the
  trace, and one action returns to the plot, where the part is still selected;
* the marks follow the time axis and are not drawn on the trace of another molecule;
* a refusal says what happened, why and what to do next, and only the log has its cause.
"""

from __future__ import annotations

import importlib.util
import math

import numpy as np
import pytest

from tether.services.plots import ALL_MOLECULES, REGION_PLOTS, PlotSeries

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

MODEL = "vbconhmm"
N, FRAMES = 5, 60
OFFSET = 6
E_HISTOGRAM = "population_apparent_e_histogram"
TDP = "population_transition_density"
DWELL = "population_dwell_times"


@pytest.fixture
def store(tmp_path):
    """Five molecules at E 0.2 and 0.8; molecule ``i`` steps every ``4 + 3 i`` frames.

    The last one stays at E 0.2. Each analysis window starts at frame ``OFFSET``.
    """
    from _analysis_store import build_store_with_model
    from tether.idealize import NO_STATE

    states = np.array([[(j // (4 + 3 * i)) % 2 for j in range(FRAMES)] for i in range(N)])
    states[-1] = 0
    states[:, :OFFSET] = NO_STATE
    project, keys = build_store_with_model(
        tmp_path,
        states,
        np.array([0.2, 0.8]),
        windows=[(OFFSET, FRAMES)] * N,
        model_name=MODEL,
    )
    return project.path, keys, states


@pytest.fixture
def page(qtbot, store):
    """The Analyze page over the store, shown, so that its canvas has a size."""
    from tether.gui.analysis_section import AnalysisSection

    section = AnalysisSection()
    qtbot.addWidget(section.widget)
    section.widget.resize(1100, 900)
    with qtbot.waitExposed(section.widget):
        section.widget.show()
    section.set_project(store[0])
    yield section
    section.close()


@pytest.fixture
def shell(section_shell, store):
    """A shell on Analyze over the store. The harness checks its teardown (see ``_gui_harness``)."""
    return section_shell("analyze", project=store[0])


def _drag(qtbot, section, axes, start, stop) -> None:
    """Drag with the left button over the figure, between two points in data units."""
    from pyqtgraph.Qt import QtCore

    canvas = section.canvas
    canvas.draw()  # places the axes
    ratio = canvas.device_pixel_ratio
    points = []
    for point in (start, stop):
        x, y = axes.transData.transform(point) / ratio
        points.append(QtCore.QPoint(round(x), round(canvas.height() - y)))
    left = QtCore.Qt.MouseButton.LeftButton
    qtbot.mousePress(canvas, left, pos=points[0])
    qtbot.mouseMove(canvas, points[1])
    qtbot.mouseRelease(canvas, left, pos=points[1])


def _least_height(section) -> int:
    """The least height of the figure: 200 pixels for the plot, and its footer under them."""
    from tether.services.plots import footer_height

    return 200 + math.ceil(footer_height(section.figure) / section.canvas.device_pixel_ratio)


def _names(section) -> list[str]:
    table = section.drill.table
    return [table.item(row, 0).text() for row in range(table.rowCount())]


def _check_refusal(shell, what: str, why: str, todo: str, cause: str | None = None) -> None:
    """The line under the figure has the three parts, and only the log has the ``cause``."""
    summary = shell.analysis_section.drill.summary
    assert summary.text().splitlines() == [what, f"Why: {why}", f"What to do: {todo}"]
    assert not summary.isHidden()
    log = shell.messages.log_file.read_text(encoding="utf-8")
    assert log.count(what) == 1
    if cause is not None:
        assert cause not in summary.text() and log.count(cause) == 1


def _set_fields(section, *values) -> None:
    for box, value in zip(section.drill.fields, values, strict=False):
        box.setValue(value)


def test_a_drag_lists_the_molecules_behind_a_part_of_the_histogram(qtbot, page) -> None:
    drill = page.drill
    page.set_plot(E_HISTOGRAM)
    assert not drill.widget.isHidden() and drill.region is None
    assert drill.clear_button.isHidden() and drill.results.isHidden()
    _drag(qtbot, page, page.figure.axes[0], (0.6, 1.0), (0.95, 2.0))
    assert drill.region.x == pytest.approx((0.6, 0.95), abs=0.01)
    assert drill.region.y is None and len(drill.overlay.rects()) == 1
    assert drill.found is None  # nothing is listed before it is asked for

    drill.show_button.click()
    # The last molecule never leaves E 0.2, so it has nothing here.
    assert sorted(_names(page)) == ["mol-0", "mol-1", "mol-2", "mol-3"]
    counts = [int(drill.table.item(row, 1).text()) for row in range(4)]
    assert counts == sorted(counts, reverse=True) and sum(counts) == drill.found.total
    assert f"{sum(counts)} frames from 4 molecules" in drill.summary.text()
    assert ALL_MOLECULES in drill.summary.text()

    drill.clear_button.click()
    assert drill.region is None and drill.found is None and drill.overlay.rects() == []
    assert drill.results.isHidden() and drill.summary.isHidden()


@pytest.mark.parametrize("plot_id", REGION_PLOTS)
def test_the_fields_select_without_a_mouse(page, plot_id) -> None:
    """With nothing selected, the fields hold what the axes show, and that is listed."""
    drill = page.drill
    page.set_plot(plot_id)
    two = REGION_PLOTS[plot_id][1] is not None
    assert [box.isHidden() for box in drill.fields] == [False, False, not two, not two]
    assert all(box.accessibleName() for box in drill.fields)
    drill.show_button.click()
    everything = drill.found
    assert everything.total > 0 and len(_names(page)) == len(everything.molecules)
    # The upper half of the first range holds a part of it.
    low, high = drill.fields[0].value(), drill.fields[1].value()
    drill.fields[0].setValue((low + high) / 2)
    assert drill.found is None and drill.results.isHidden()  # the list was of another part
    drill.show_button.click()
    assert drill.found.total < everything.total


def test_a_part_of_a_time_axis_is_in_seconds_when_the_plot_is(qtbot, store) -> None:
    from tether.gui.analysis_section import AnalysisSection

    section = AnalysisSection(frame_times=lambda _project: {"mov-1": 0.1})
    qtbot.addWidget(section.widget)
    section.set_project(store[0])
    section.set_plot(DWELL)
    _set_fields(section, 0, 0.5)  # molecule 0 stays 4 frames, 0.4 s; molecule 1 stays 0.7 s
    section.drill.show_button.click()
    assert _names(section) == ["mol-0"]
    assert section.drill.summary.text().startswith("Dwell (s) 0 to 0.5, ")
    section.close()


def test_a_drag_over_a_panel_selects_its_layer(qtbot, page, store) -> None:
    from tether.analysis.saved_selection import SavedSelection

    path, keys, _states = store
    page.set_plot(TDP)
    page.add_series(PlotSeries("two", SavedSelection("two", path, keys[:2])))
    page.layers.setCurrentRow(0)
    panels = [axes for axes in page.figure.axes if axes.get_label() != "<colorbar>"]
    _drag(qtbot, page, panels[1], (0.1, 0.7), (0.3, 0.9))
    assert page.layers.currentRow() == 1
    assert page.drill.region.x == pytest.approx((0.1, 0.3), abs=0.02)
    assert page.drill.region.y == pytest.approx((0.7, 0.9), abs=0.02)
    page.drill.show_button.click()
    assert sorted(_names(page)) == ["mol-0", "mol-1"]
    # The other layer is chosen in the list, with the same part selected.
    page.layers.setCurrentRow(0)
    page.drill.show_button.click()
    assert sorted(_names(page)) == ["mol-0", "mol-1", "mol-2", "mol-3"]


def test_a_click_selects_nothing_and_a_drag_stops_at_the_axes(qtbot, page) -> None:
    page.set_plot(E_HISTOGRAM)
    axes = page.figure.axes[0]
    _drag(qtbot, page, axes, (0.5, 1.0), (0.5, 1.0))
    assert page.drill.region is None
    low = axes.get_xlim()[0]
    _drag(qtbot, page, axes, (0.5, 1.0), (low - 0.05, 1.0))
    assert page.drill.region.x == pytest.approx((low, 0.5), abs=0.01)
    kept = page.drill.region
    _drag(qtbot, page, axes, (0.7, 1.0), (0.7, 1.0))
    assert page.drill.region == kept


def test_an_empty_part_says_so(page) -> None:
    page.set_plot(E_HISTOGRAM)
    _set_fields(page, 0.4, 0.6)
    page.drill.show_button.click()
    assert "no frame, so no molecule" in page.drill.summary.text()
    assert page.drill.results.isHidden() and _names(page) == []


def test_the_selected_part_is_not_in_the_figure(page) -> None:
    page.set_plot(DWELL)
    before = page.figure.findobj()
    page.drill.show_button.click()
    assert page.drill.found is not None and page.figure.findobj() == before


def test_a_plot_with_no_parts_offers_none(page) -> None:
    page.set_plot(DWELL)
    page.drill.show_button.click()
    page.set_plot("population_cross_correlation")
    assert page.outcome.drawn and page.drill.widget.isHidden()
    page.set_plot(DWELL)  # another plot: nothing is selected on it any more
    assert page.drill.region is None and page.drill.found is None


def test_the_listed_molecules_become_a_layer(page, store, tmp_path) -> None:
    _path, keys, _states = store
    drill = page.drill
    page.set_plot(DWELL)
    _set_fields(page, 0, 5)
    drill.show_button.click()
    assert _names(page) == ["mol-0"]
    drill.only_button.click()
    drill.others_button.click()
    assert page.series_labels == [
        ALL_MOLECULES,
        "Dwell (frames) 0 to 5",
        "Without Dwell (frames) 0 to 5",
    ]
    assert page.series[1].selection.molecule_keys == (keys[0],)
    assert keys[0] not in page.series[2].selection.molecule_keys
    # The list is still the one of the first layer, on the plot that was drawn again.
    assert _names(page) == ["mol-0"] and f"{ALL_MOLECULES}:" in drill.summary.text()

    saved = tmp_path / "layers.json"
    page.save_composition(saved)
    labels = page.series_labels
    page.remove_series(2)
    page.remove_series(1)
    page.open_composition(saved)
    assert page.series_labels == labels
    assert page.series[1].selection.molecule_keys == (keys[0],)


def test_a_layer_of_no_molecules_says_what_to_do(shell) -> None:
    page = shell.analysis_section
    page.set_plot(E_HISTOGRAM)
    page.drill.show_button.click()
    page.drill.others_button.click()  # all molecules are in the part: there are no others
    assert page.series_labels == [ALL_MOLECULES]
    _check_refusal(
        shell,
        "Tether cannot make the layer.",
        "the list has all the molecules that the plot draws of this layer.",
        "select a smaller part, press Show molecules, then press Add layer without them.",
        "ValueError: it would have no molecules",
    )
    # The list stays, and the step that the message gives works.
    assert len(_names(page)) == N
    _set_fields(page, 0.6, 0.95)
    page.drill.show_button.click()
    page.drill.others_button.click()
    assert len(page.series_labels) == 2


@pytest.mark.parametrize("button", ["only_button", "others_button"])
def test_a_layer_that_would_draw_a_copy_says_what_to_do(section_shell, store, button) -> None:
    import h5py

    path, keys, _states = store
    with h5py.File(path, "r+") as f:  # the last molecule, alone out of the part, is a copy
        table = f["molecules/table"]
        rows = table[:]
        rows["molecule_key"][-1] = keys[0]
        table[:] = rows
    shell = section_shell("analyze", project=path)
    page = shell.analysis_section
    page.set_plot(E_HISTOGRAM)
    _set_fields(page, 0.6, 0.95)
    page.drill.show_button.click()
    assert len(_names(page)) == N - 1
    getattr(page.drill, button).click()
    assert page.series_labels == [ALL_MOLECULES]
    _check_refusal(
        shell,
        "Tether cannot make the layer.",
        "the project holds a second copy of a molecule of this layer, and the layer would draw "
        "that copy too.",
        "select a part that has both copies or none of them, press Show molecules, then press "
        f"{getattr(page.drill, button).text()}.",
        "ValueError: 1 of its molecules share a key",
    )


def test_a_project_that_cannot_be_read_says_what_to_do(shell, monkeypatch) -> None:
    from tether.gui import analysis_section

    def unread(*_args, **_kwargs):
        raise OSError("unable to open file: errno = 2")

    page = shell.analysis_section
    page.set_plot(E_HISTOGRAM)
    page.drill.show_button.click()
    cause = "OSError: unable to open file: errno = 2"
    with monkeypatch.context() as patch:
        patch.setattr(analysis_section, "region_layer", unread)
        page.drill.only_button.click()
    assert page.series_labels == [ALL_MOLECULES]
    _check_refusal(
        shell,
        "Tether cannot make the layer.",
        "it could not read the molecules from the project.",
        "make sure that the project file is still in its folder, then press Add as layer again.",
        cause,
    )
    shell.messages.log_file.write_text("", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(analysis_section, "region_molecules", unread)
        page.drill.show_button.click()
    assert page.drill.found is None and page.drill.results.isHidden()
    _check_refusal(
        shell,
        "Tether cannot list the molecules.",
        "it could not read them from the project.",
        "make sure that the project file is still in its folder, then press Show molecules again.",
        cause,
    )
    page.drill.show_button.click()  # it can be read again
    assert len(_names(page)) == N and "Tether cannot" not in page.drill.summary.text()


def test_a_project_that_keeps_changing_says_what_to_do(shell, monkeypatch) -> None:
    from tether.gui import analysis_section

    page = shell.analysis_section
    page.set_plot(E_HISTOGRAM)
    monkeypatch.setattr(analysis_section, "region_molecules", lambda *_args: None)
    page.drill.show_button.click()
    assert page.drill.found is None and page.drill.results.isHidden()
    _check_refusal(
        shell,
        "Tether cannot list the molecules.",
        "the project changed again while Tether drew the plot.",
        "wait until the other work on the project ends, then press Show molecules.",
    )


def test_a_change_of_the_project_draws_the_plot_again_before_the_list(page, store) -> None:
    from tether.project import Project

    path, keys, _states = store
    page.set_plot(E_HISTOGRAM)
    drawn = page.figure
    Project.open(path).reject(keys[0])
    page.drill.show_button.click()
    assert page.figure is not drawn
    assert "mol-0" not in _names(page) and len(_names(page)) == N - 1


def test_another_project_forgets_the_part(page) -> None:
    page.set_plot(E_HISTOGRAM)
    page.drill.show_button.click()
    page.set_project(None)
    assert page.drill.region is None and page.drill.found is None
    assert page.drill.widget.isHidden()


@pytest.mark.parametrize("step", [1, 4])
def test_the_whole_dwell_plot_lists_its_longest_dwells_too(qtbot, page, tmp_path, step) -> None:
    """A survival curve ends one frame before the longest dwell; a curve of 1 is one point."""
    from _analysis_store import build_store_with_model

    (tmp_path / "short").mkdir()
    states = np.array([[(j // step) % 2 for j in range(FRAMES)]] * 2)
    project, _keys = build_store_with_model(
        tmp_path / "short", states, np.array([0.2, 0.8]), model_name=MODEL
    )
    page.set_project(project.path)
    page.set_plot(DWELL)
    result = page.outcome.results[0][1]
    assert result.dwell_lengths.max() == step
    assert page.figure.axes[0].get_xlim()[1] < step  # what the axis shows leaves them out
    page.drill.show_button.click()
    assert page.drill.found.total == result.n_dwells > 0
    # Limits that the user gives are kept.
    _set_fields(page, 0, step - 0.5)
    page.drill.show_button.click()
    assert page.drill.found.total == 0


def test_a_molecule_opens_with_its_events_marked_and_the_plot_comes_back(shell, store) -> None:
    from tether.gui.analysis_section import BACK_TO_PLOT_TEXT

    _path, keys, states = store
    page = shell.analysis_section
    drill, dock = page.drill, shell.trace_dock
    page.set_plot(TDP)
    _set_fields(page, 0.1, 0.3, 0.7, 0.9)
    drill.show_button.click()
    listed = _names(page)
    # The list names a molecule as Curate and correct does.
    rows = [m.row for m in drill.found.molecules]
    assert listed == [shell.molecule_name(keys[row]) for row in rows]

    row = listed.index("mol-2")
    drill.table.setCurrentCell(row, 0)
    drill.open_button.click()
    assert shell.section == "curate"
    assert dock.trace.molecule_key == keys[2]
    marks = drill.marks
    assert not marks.bar.isHidden() and "mol-2: " in marks.label.text()
    # The frame before each step from E 0.2 to E 0.8, and the two that the plot reads after it.
    steps = np.flatnonzero((states[2, :-1] == 0) & (states[2, 1:] == 1))
    expected = [(s - 0.5, s + 2.5) for s in steps]
    assert len(expected) > 1
    for band in marks.bands:
        assert band.isVisible() and band.spans == pytest.approx(expected)

    assert marks.back_button.text() == BACK_TO_PLOT_TEXT
    marks.back_button.click()
    assert shell.section == "analyze"
    assert drill.region.x == pytest.approx((0.1, 0.3), abs=0.02)
    assert _names(page) == listed and drill.table.currentRow() == row
    assert len(drill.overlay.boxes) == 1


@pytest.mark.parametrize("key", ["Key_Return", "Key_Enter"])
@pytest.mark.parametrize("activates", [True, False], ids=["qt-activates", "as-on-macos"])
def test_enter_in_the_list_opens_the_trace(qtbot, shell, monkeypatch, key, activates) -> None:
    from pyqtgraph.Qt import QtCore

    with qtbot.waitExposed(shell.window):
        shell.window.show()
    page = shell.analysis_section
    page.set_plot(E_HISTOGRAM)
    page.drill.show_button.click()
    opened = []
    monkeypatch.setattr(page.drill, "_open_molecule", opened.append)
    table = page.drill.table
    table.setFocus()
    qtbot.waitUntil(table.hasFocus)
    # Qt on macOS sends no "activated" for this key.
    table.blockSignals(not activates)
    qtbot.keyClick(table, QtCore.Qt.Key.Key_Down)
    qtbot.keyClick(table, getattr(QtCore.Qt.Key, key))
    assert opened == [page.drill.found.molecules[1].molecule_id]  # once


@pytest.mark.parametrize("plot_id", REGION_PLOTS)
def test_the_list_never_widens_the_window(qtbot, page, plot_id) -> None:
    page.set_plot(plot_id)
    page.drill.show_button.click()
    assert not page.drill.results.isHidden()
    qtbot.wait(1)  # the layouts take the change
    needed = page.widget.minimumSizeHint().width()
    page.drill.widget.hide()
    qtbot.wait(1)
    assert page.widget.minimumSizeHint().width() == needed


@pytest.mark.parametrize("plot_id", REGION_PLOTS)
def test_a_small_window_shows_the_figure_and_the_list(qtbot, page, plot_id) -> None:
    page.set_plot(plot_id)
    drill, table = page.drill, page.drill.table
    page.widget.resize(660, 420)
    qtbot.wait(1)  # the layouts take the size
    drill.show_button.click()
    # The least height of the plot, and the lines of the footer under it (#946).
    qtbot.waitUntil(lambda: page.canvas.height() == _least_height(page))
    assert not table.visibleRegion().isEmpty()  # the page scrolled to the list
    assert not drill.others_button.visibleRegion().isEmpty()
    assert drill.only_button.y() > table.geometry().bottom()  # below the list, not cut off
    header = table.horizontalHeader()
    assert header.length() <= table.viewport().width()  # the numbers show whole
    assert all(header.sectionSize(i) >= table.sizeHintForColumn(i) for i in (1, 2))

    page.widget.resize(1400, 1200)
    qtbot.waitUntil(lambda: drill.only_button.x() > table.geometry().right())
    qtbot.waitUntil(lambda: _scroll(page).verticalScrollBar().maximum() == 0)
    assert page.canvas.height() > 400


def test_the_footer_takes_no_height_from_the_plot_in_a_small_window(qtbot, page) -> None:
    """A narrow page wraps the footer into many lines (#946). The page scrolls instead."""
    page.set_plot(DWELL)
    page.widget.resize(660, 420)
    heights = {}
    for footer in ("", None, "A footer of my own. " * 60):
        page.set_setting("footer", footer)
        page.canvas.draw()
        qtbot.waitUntil(lambda: page.canvas.height() == _least_height(page))
        page.canvas.draw()
        heights[footer] = page.figure.axes[0].bbox.height / page.canvas.device_pixel_ratio
    hidden = heights.pop("")
    assert hidden > 60 and page.canvas.height() > 400
    assert all(height > 0.95 * hidden for height in heights.values()), (hidden, heights)
    page.show_footer(False)
    page.canvas.draw()
    qtbot.waitUntil(lambda: page.canvas.height() == 200)


def _scroll(section):
    """The scroll area of the figure's column."""
    from pyqtgraph.Qt import QtWidgets

    return section.widget.findChild(QtWidgets.QScrollArea, "analysis-figure-scroll")


@pytest.fixture
def scrolled(qtbot, page):
    """The page in a small window, with a list, scrolled down to it."""
    page.widget.resize(660, 420)
    page.set_plot(TDP)
    page.drill.show_button.click()
    qtbot.waitUntil(lambda: page.canvas.height() == _least_height(page))
    assert _scroll(page).verticalScrollBar().value() > 0
    return page


def test_a_drag_in_a_scrolled_page_selects_what_is_under_the_pointer(qtbot, scrolled) -> None:
    from pyqtgraph.Qt import QtCore

    page, drill = scrolled, scrolled.drill
    canvas, viewport = page.canvas, _scroll(page).viewport()
    _scroll(page).verticalScrollBar().setValue(40)  # the top of the figure is cut off
    canvas.draw()
    box, ratio = page.figure.axes[0].bbox, canvas.device_pixel_ratio
    corners = [(0.25, 0.4), (0.75, 0.1)]
    points = [
        QtCore.QPoint(
            round((box.x0 + across * box.width) / ratio),
            round(canvas.height() - (box.y0 + up * box.height) / ratio),
        )
        for across, up in corners
    ]
    on_page = [canvas.mapTo(viewport, point) for point in points]
    # The pointer is on the canvas there, and the overlay lets it through.
    assert all(viewport.childAt(point) is canvas for point in on_page)
    left = QtCore.Qt.MouseButton.LeftButton
    qtbot.mousePress(canvas, left, pos=points[0])
    qtbot.mouseMove(canvas, points[1])
    (shown,) = drill.overlay.rects()
    at = [
        drill.overlay.mapTo(viewport, p.toPoint()) for p in (shown.topLeft(), shown.bottomRight())
    ]
    for corner, pointer in zip(at, on_page, strict=True):
        assert (corner - pointer).manhattanLength() <= 2
    qtbot.mouseRelease(canvas, left, pos=points[1])

    region = drill.region
    expected = [page.figure.axes[0].transAxes.transform(corner) for corner in corners]
    expected = page.figure.axes[0].transData.inverted().transform(expected)
    one_pixel = 1.5 / box.width, 1.5 / box.height
    assert region.x == pytest.approx((expected[0][0], expected[1][0]), abs=1.5 * one_pixel[0])
    assert region.y == pytest.approx((expected[1][1], expected[0][1]), abs=1.5 * one_pixel[1])


@pytest.fixture
def wheel_guard(qapp):
    """The app's wheel filter (#1943), installed before the page is built, as in the app."""
    from tether.gui.app import install_wheel_guard

    guard = install_wheel_guard(qapp)
    yield
    qapp.removeEventFilter(guard)
    guard.setParent(None)
    guard.deleteLater()


def test_a_drag_that_closes_the_list_does_not_move_the_plot(qtbot, scrolled) -> None:
    from pyqtgraph.Qt import QtCore

    page, drill, bar = scrolled, scrolled.drill, _scroll(scrolled).verticalScrollBar()

    def place() -> tuple[int, ...]:
        qtbot.wait(20)  # the layouts take a change
        corner = page.canvas.mapTo(page.widget, QtCore.QPoint(0, 0))
        return corner.x(), corner.y(), page.canvas.width(), page.canvas.height()

    for size in ((660, 420), (1100, 900)):
        page.widget.resize(*size)
        drill.show_button.click()
        before = place()
        _drag(qtbot, page, page.figure.axes[0], (0.1, 0.6), (0.4, 0.9))
        assert drill.found is None and drill.results.isHidden() and drill.summary.isHidden()
        assert place() == before
        _drag(qtbot, page, page.figure.axes[0], (0.1, 0.5), (0.3, 0.9))  # and once more
        assert place() == before
    # The place goes with the selected part.
    drill.clear_button.click()
    assert place()[3] > before[3] and bar.maximum() == 0


@pytest.mark.parametrize("width", [300, 270])
@pytest.mark.parametrize("plot_id", REGION_PLOTS)
def test_a_plot_chosen_in_a_small_window_keeps_its_size(qtbot, page, plot_id, width) -> None:
    """The writing inside the axes is wider than they are here, and must not push them."""
    page.set_plot("population_state_number")
    page.widget.resize(660, 420)
    qtbot.wait(20)
    page.set_plot(plot_id)
    canvas, axes, paper = page.canvas, page.figure.axes[0], page.figure.bbox
    canvas.setFixedSize(width, 200)
    qtbot.waitUntil(lambda: paper.width == pytest.approx(width * canvas.device_pixel_ratio, abs=2))
    # The page gives the lines of the footer their own height, under the 200 pixels (#946).
    canvas.draw()
    height = _least_height(page)
    canvas.setFixedSize(width, height)
    qtbot.waitUntil(lambda: paper.height == pytest.approx(height * canvas.device_pixel_ratio))
    plot_height = 200 * canvas.device_pixel_ratio
    sizes = []
    for _ in range(3):
        canvas.draw()
        sizes.append((axes.bbox.width / paper.width, axes.bbox.height / plot_height))
    assert sizes[1:] == [pytest.approx(sizes[0], abs=0.02)] * 2  # no draw makes it smaller
    assert min(sizes[-1][0] / 0.4, sizes[-1][1] / 0.35) >= 1  # and it is there to be read


def test_the_wheel_scrolls_the_page_and_changes_no_value(qtbot, wheel_guard, scrolled) -> None:
    """The wheel is turned over the figure, and over a field that has no focus."""
    from pyqtgraph.Qt import QtCore
    from PySide6 import QtTest

    page, bar = scrolled, _scroll(scrolled).verticalScrollBar()
    before = [box.value() for box in page.drill.fields]
    limits = page.figure.axes[0].viewLim.frozen().bounds
    for widget in (page.canvas, page.drill.fields[0]):
        for notch in (120, -120):
            _scroll(page).ensureWidgetVisible(widget)
            bar.setValue(min(max(bar.value(), 30), bar.maximum() - 30))  # room both ways
            start = bar.value()
            assert not widget.visibleRegion().isEmpty() and not widget.hasFocus()
            shown = widget.visibleRegion().boundingRect().center()
            at = QtCore.QPointF(widget.mapTo(page.widget, shown))
            QtTest.QTest.wheelEvent(page.widget.windowHandle(), at, QtCore.QPoint(0, notch))
            qtbot.waitUntil(lambda s=start, n=notch: (bar.value() - s) * n < 0)
    assert [box.value() for box in page.drill.fields] == before
    assert page.figure.axes[0].viewLim.bounds == limits
    assert page.drill.found is not None  # the list still shows


def test_a_preview_scrolled_out_of_view_is_drawn_when_it_shows(qtbot, qapp, scrolled) -> None:
    """#2259 holds in the scroll area: a hidden page draws nothing, and draws once when shown."""
    page, bar = scrolled, _scroll(scrolled).verticalScrollBar()
    bar.setValue(bar.maximum())
    qtbot.wait(20)
    drawn: list[int] = []
    page.canvas.mpl_connect("draw_event", lambda _event: drawn.append(1))
    page.widget.hide()
    page.canvas.draw_idle()
    qapp.processEvents()
    assert drawn == []
    page.widget.show()
    bar.setValue(0)
    qtbot.waitUntil(lambda: bool(drawn), timeout=5000)
    qtbot.wait(50)
    assert drawn == [1]


def test_the_export_is_the_same_for_every_size_of_the_window(qtbot, page, tmp_path) -> None:
    from PySide6 import QtGui

    page.set_plot(TDP)
    written = []
    for number, size in enumerate([(660, 420), (1750, 1000)]):
        page.widget.resize(*size)
        page.drill.show_button.click()
        qtbot.wait(20)
        (tmp_path / str(number)).mkdir()
        result = page.export_figure(
            tmp_path / str(number) / "figure", created_utc="2026-01-01T00:00:00Z"
        )
        image = QtGui.QImage(str(result.paths["png"]))
        assert not image.isNull()
        written.append((image.size().toTuple(), result.paths["png"].stat().st_size))
    assert written[0] == written[1]


@pytest.mark.parametrize("plot_id", REGION_PLOTS)
def test_a_window_of_normal_size_has_no_scroll_bar(qtbot, page, plot_id) -> None:
    page.widget.resize(1750, 1000)
    page.set_plot(plot_id)
    page.drill.show_button.click()
    qtbot.wait(20)
    scroll = _scroll(page)
    assert scroll.verticalScrollBar().maximum() == scroll.horizontalScrollBar().maximum() == 0
    assert scroll.widget().size() == scroll.size() and page.canvas.width() == scroll.width()
    assert page.canvas.height() > 400


def test_the_marks_are_of_the_opened_molecule_alone(shell, store) -> None:
    _path, keys, _states = store
    drill, dock = shell.analysis_section.drill, shell.trace_dock
    shell.analysis_section.set_plot(E_HISTOGRAM)
    _set_fields(shell.analysis_section, 0.6, 0.95)
    drill.show_button.click()
    assert drill.open_selected()
    marks, opened = drill.marks, dock.trace.molecule_key
    spans = marks.bands[0].spans
    assert spans
    other = next(row for row in range(N) if keys[row] != opened)
    shell.open_molecule(drill.found.molecules[0].molecule_id)
    shell._molecule_list.setCurrentRow(other)
    assert dock.trace.molecule_key == keys[other]
    assert marks.bands[0].spans == [] and "not opened from the plot" in marks.label.text()
    assert not marks.bar.isHidden()  # the way back stays

    # No second molecule is marked, and opening one again uses the same bar.
    assert drill.open_selected() and drill.marks is marks
    assert marks.bands[1].spans == spans
    drill.clear()
    assert marks.bar.isHidden() and marks.bands[1].spans == []


def test_the_marks_follow_the_time_axis(qtbot) -> None:
    from tether.gui.analysis_section import _TraceMarks
    from tether.gui.trace_dock import TraceDock, TraceView

    dock = TraceDock()
    qtbot.addWidget(dock.widget)
    signal = np.linspace(100.0, 200.0, 30)
    # The dock shows frames 10 to 40 of the stored trace.
    dock.set_trace(TraceView(signal, signal, frame_time=0.5, frame_offset=10))
    back = []
    marks = _TraceMarks(dock, lambda: back.append(True))
    marks.mark(((12, 14),), "two frames")
    dock.set_time_mode("frames")
    assert marks.bands[0].spans == [(1.5, 3.5)]
    dock.set_time_mode("seconds")
    assert marks.bands[0].spans == [(0.75, 1.75)]
    marks.back_button.click()
    assert back == [True]
    marks.close()
    assert marks.bands[0].scene() is None and marks.bar.parent() is None
    dock.set_time_mode("frames")  # nothing follows the dock any more
    assert marks.bands[0].spans == [(0.75, 1.75)]


def test_a_molecule_the_list_does_not_have_is_not_opened(shell, store, tmp_path) -> None:
    page = shell.analysis_section
    page.set_plot(E_HISTOGRAM)
    page.set_setting("bins", 20)
    _set_fields(page, 0.6, 0.95)
    page.drill.show_button.click()
    page.drill.only_button.click()
    listed, labels = _names(page), page.series_labels
    assert shell.open_molecule("mol-" + "0" * 32) is None
    assert shell.section == "analyze"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(page.drill, "_open_molecule", lambda _id: None)
        assert not page.drill.open_selected()
    _check_refusal(
        shell,
        f"Tether cannot open the trace of {listed[0]}.",
        "this molecule is not in the molecule list of Curate and correct.",
        "press Save composition… to keep the layers and the settings. Open this project again "
        "with File → Open project…, and press Open composition…. Then select this part again and "
        "press Show molecules.",
    )
    # The steps of the message lead back to the same list, on the same plot.
    page.save_composition(tmp_path / "layers.json")
    shell.load_project(store[0])
    assert page.series_labels == [ALL_MOLECULES] and page.settings == {}
    page.open_composition(tmp_path / "layers.json")
    assert page.series_labels == labels and page.settings == {"bins": 20}
    _set_fields(page, 0.6, 0.95)
    page.drill.show_button.click()
    assert _names(page) == listed and page.drill.open_selected()


def test_the_page_alone_opens_no_trace(page) -> None:
    page.set_plot(E_HISTOGRAM)
    page.drill.show_button.click()
    assert page.drill.open_button.isHidden() and not page.drill.open_selected()


def test_the_page_leaves_no_layout_item_to_the_garbage_collector(page) -> None:
    """PySide6 would delete such an item while the layout still uses it (#2749)."""
    import gc

    from pyqtgraph.Qt import QtWidgets

    scroll, drill = _scroll(page), page.drill
    scroll.follow()
    drill.fit(scroll.viewport().width())
    for layout in (scroll.widget().layout(), drill._field_row, drill._list_row):
        # A layout refers to the Python object of each item that was read from it, and to those
        # that ``addLayout`` read from a layout inside it, which are not its own.
        read = [one for one in gc.get_referents(layout) if isinstance(one, QtWidgets.QWidgetItem)]
        assert not [item for item in read if layout.indexOf(item.widget()) >= 0]
