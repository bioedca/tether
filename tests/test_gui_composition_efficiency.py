# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A saved composition keeps the apparent/corrected E choice of the Analyze page (#1765).

Headless ``pytest-qt`` tests on a real store, in the shell, so the trace dock's toggle is
on the page as well (#362). They check that:

* *Save composition…* of a histogram drawn in corrected E opens again in corrected E, with
  apparent E chosen in between, and the trace dock follows the page;
* a composition saved in corrected E is refused, with the correction state in the words of
  the window (#2388), while the state does not allow corrected E, and the page is left as it was;
* the whole notice can be read at the smallest window size, by scrolling, and a long notice does
  not make the smallest window larger (#2388);
* the line that shows the focus of the notice is whole at each window height (#1962);
* a notice that has room shows whole with no scroll bar, and one that has not gets its bar (#2600);
* a file name that is wider than the notice breaks, and is read out as it is (#2618);
* a file saved before the choice was kept (version 1) opens in apparent E;
* a plot that pools apparent E only leaves the choice as it is when opened.
"""

from __future__ import annotations

import importlib.util
import json

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

HISTOGRAM = "population_apparent_e_histogram"
CORRECTED_LABEL = "Corrected FRET efficiency $E$"
APPARENT_LABEL = "Apparent FRET efficiency $E$"


def _store(tmp_path):
    """Four molecules with applied α and γ, in GAMMA_REVIEW (ADR-0131 §6), not approved."""
    import h5py

    from _analysis_store import build_store_with_channels
    from tether.project.correct import METHOD_APPARENT_UNAVAILABLE, METHOD_CORRECTED

    rng = np.random.default_rng(7)
    donor = rng.normal(600.0, 15.0, size=(4, 40))
    acceptor = rng.normal(400.0, 15.0, size=(4, 40))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name="view.tether")
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"] = [0.1, 0.1, 0.1, float("nan")]
        table["gamma"] = [1.2, 0.9, float("nan"), 1.1]
        table["correction_method"] = [METHOD_CORRECTED] * 2 + [METHOD_APPARENT_UNAVAILABLE] * 2
        f["molecules"]["table"][:] = table
        f["settings"].create_group("leakage").attrs["alpha"] = 0.1
        f["settings"].create_group("gamma").attrs["gamma"] = 1.1
    return project


@pytest.fixture
def shell(qapp, qtbot, tmp_path):
    from tether.gui.shell import TetherShell

    s = TetherShell(preferences_file=tmp_path / "user" / "preferences.json")
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _approve(shell) -> None:
    from tether.project import correction_states as cs

    cs.send_event(
        shell.curation_project,
        "approve",
        cs.Actor.person("curator"),
        gamma=1.1,
        factor_version="f1",
    )
    shell.refresh_readiness()


def _write_composition(path, project, *, efficiency: str, plot: str = HISTOGRAM) -> None:
    from tether.services.compositions import PlotComposition
    from tether.services.plots import ALL_MOLECULES, PlotSeries

    composition = PlotComposition(
        plot=plot,
        project_path=str(project),
        series=(PlotSeries(ALL_MOLECULES, None),),
        efficiency=efficiency,
    )
    path.write_text(composition.to_text(), encoding="utf-8")


def test_a_composition_saved_in_corrected_e_opens_in_corrected_e(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.services.plots import ALL_MOLECULES, PlotSeries

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    _approve(shell)
    page, dock = shell.analysis_section, shell.trace_dock
    page.set_plot(HISTOGRAM)
    page.add_series(PlotSeries(ALL_MOLECULES, None))
    page.efficiency_box.click()
    assert page.efficiency == "corrected"
    out = tmp_path / "corrected.json"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    qtbot.mouseClick(page.save_button, QtCore.Qt.MouseButton.LeftButton)
    assert json.loads(out.read_text(encoding="utf-8"))["parameters"]["efficiency"] == "corrected"

    page.efficiency_box.click()  # back on apparent E, on both views
    assert page.efficiency == "apparent"
    assert dock.efficiency_preference == "apparent"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *a, **k: (str(out), ""))
    qtbot.mouseClick(page.open_button, QtCore.Qt.MouseButton.LeftButton)

    assert page.notice_text.startswith("Opened corrected.json"), page.notice_text
    assert page.efficiency == "corrected"
    assert page.efficiency_box.isChecked()
    assert page.figure.axes[0].get_xlabel() == CORRECTED_LABEL
    assert dock.efficiency_preference == "corrected"  # one choice drives both views


def test_corrected_e_is_refused_while_the_state_does_not_allow_it(shell, tmp_path) -> None:
    from tether.gui.corrected_review import STATE_WORDS
    from tether.services.plots import ALL_MOLECULES, PlotSeries

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None  # GAMMA_REVIEW, not approved
    page = shell.analysis_section
    page.remove_series(0)  # the default layer (#1973): the layer list holds only "kept"
    page.set_plot("population_raw_fret_cloud")
    page.add_series(PlotSeries("kept", None))
    out = tmp_path / "corrected.json"
    _write_composition(out, project.path, efficiency="corrected")

    assert page.open_composition(out) is None
    assert page.notice_text.startswith("corrected.json was not opened: "), page.notice_text
    assert "cannot be drawn in corrected E" in page.notice_text
    assert (
        "the correction state is “the γ evidence waits for your review”; apparent E stays available"
    ) in page.notice_text
    assert not [name for name in STATE_WORDS if name in page.notice_text]
    # Nothing of the file was taken: the plot, the layer list and the choice stay.
    assert page.plot_id == "population_raw_fret_cloud"
    assert page.series_labels == ["kept"]
    assert page.efficiency_preference == "apparent"
    assert ALL_MOLECULES not in page.series_labels


@pytest.mark.parametrize(
    "plot", [HISTOGRAM, "population_raw_fret_cloud", "population_state_number"]
)
def test_the_whole_notice_can_be_read_in_the_smallest_window(shell, qtbot, tmp_path, plot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    def settle() -> None:
        for _ in range(5):
            QtWidgets.QApplication.processEvents()

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None  # GAMMA_REVIEW, not approved
    page, window = shell.analysis_section, shell.window
    label = page.widget.findChild(QtWidgets.QLabel, "analysis-composition-notice")
    area = page.widget.findChild(QtWidgets.QScrollArea, "analysis-notice-scroll")
    page.set_plot(plot)
    shell.set_section("analyze")
    window.show()
    settle()
    smallest = window.minimumSizeHint().height()
    assert area.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus  # no text, no stop of Tab

    out = tmp_path / "corrected.json"
    _write_composition(out, project.path, efficiency="corrected")
    refusal = f"{out.name} was not opened: "
    exported = "Exported the figure to " + ", ".join(f"a-long-name-{i}.pdf" for i in range(12))
    bar = area.verticalScrollBar()
    for start in (refusal, exported):
        shell.set_section("prepare")  # a text can also come while another section is shown
        if start is refusal:
            assert page.open_composition(out) is None
        else:
            label.setText(exported)
        assert page.notice_text.startswith(start)
        shell.set_section("analyze")
        settle()
        assert window.minimumSizeHint().height() == smallest
        window.resize(window.width(), smallest)
        settle()
        # The label has the height of its text, and the area shows it from the first line on.
        assert label.height() >= label.heightForWidth(label.width()) > area.viewport().height()
        assert bar.value() == 0
        assert bar.maximum() == label.height() - area.viewport().height()
        assert area.focusPolicy() == QtCore.Qt.FocusPolicy.StrongFocus
        # Each key by itself, from the other end of the text.
        keys = QtCore.Qt.Key
        for key in (keys.Key_End, keys.Key_PageDown, keys.Key_Down):
            bar.setValue(0)
            qtbot.keyClick(area, key)
            assert bar.value() > 0, key
            assert key != keys.Key_End or bar.value() == bar.maximum()
        for key in (keys.Key_Home, keys.Key_PageUp, keys.Key_Up):
            bar.setValue(bar.maximum())
            qtbot.keyClick(area, key)
            assert bar.value() < bar.maximum(), key
            assert key != keys.Key_Home or bar.value() == 0
        # With more room, nothing is left to scroll.
        window.resize(window.width(), smallest + 200)
        settle()
        assert bar.maximum() == 0 and area.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus


def test_a_line_shows_the_focus_of_a_notice_that_scrolls(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtGui, QtWidgets

    from tether.gui import theme

    page = shell.analysis_section
    label = page.widget.findChild(QtWidgets.QLabel, "analysis-composition-notice")
    area = page.widget.findChild(QtWidgets.QScrollArea, "analysis-notice-scroll")

    def edge() -> set[str]:
        """The colors along the four edges of the part that shows the text."""
        QtWidgets.QApplication.processEvents()
        image = area.grab().toImage()
        ratio, shown = image.devicePixelRatio(), area.viewport().geometry()
        right, bottom = shown.width() - 1, shown.height() - 1
        points = [(x, y) for x in (0, right) for y in range(bottom + 1)]
        points += [(x, y) for y in (0, bottom) for x in range(right + 1)]
        return {image.pixelColor(int(x * ratio), int(y * ratio)).name() for x, y in points}

    shell.set_section("analyze")
    shell.window.show()
    shell.window.activateWindow()
    label.setText(f"Exported the figure to {', '.join(['a-long-name.pdf'] * 12)}")
    QtWidgets.QApplication.processEvents()
    shell.window.resize(shell.window.width(), shell.window.minimumSizeHint().height())
    for name in ("light", "dark"):
        # The colors of the theme on the notice only: to change the theme of the application
        # colors each widget of the process again, which took 20 s on macOS.
        colors, palette = theme.theme(name), area.palette()
        palette.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(colors.color("text")))
        palette.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(colors.color("window")))
        for widget in (area, *area.findChildren(QtWidgets.QWidget)):
            widget.setPalette(palette)
        page.layers.setFocus()
        ink = colors.color("text").lower()
        assert edge() != {ink}
        assert area.verticalScrollBar().maximum() > 0
        sizes = area.size(), label.size()
        area.setFocus()
        qtbot.waitUntil(area.hasFocus)
        assert edge() == {ink}
        assert theme.contrast_ratio(ink, colors.color("window")) >= 3  # WCAG 2.1, 1.4.11
        assert (area.size(), label.size()) == sizes
        page.layers.setFocus()
        assert edge() != {ink}


def test_the_line_of_the_focus_is_whole_at_each_window_height(shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtWidgets

    page, window = shell.analysis_section, shell.window
    assert shell.load_project(_store(tmp_path).path) is not None  # its plot has settings
    area = page.widget.findChild(QtWidgets.QScrollArea, "analysis-notice-scroll")
    shell.set_section("analyze")
    window.show()
    window.activateWindow()
    label = page.widget.findChild(QtWidgets.QLabel, "analysis-composition-notice")
    label.setText(f"Exported the figure to {', '.join(['a-long-name.pdf'] * 12)}")
    QtWidgets.QApplication.processEvents()
    line = next(
        frame
        for frame in area.findChildren(QtWidgets.QFrame)
        if frame.frameShape() == QtWidgets.QFrame.Shape.Box
    )
    smallest = window.minimumSizeHint().height()
    # The rows of the panel can be 1 pixel too tall together at some heights (#1962). The panel can
    # also change its height alone, with the notice as it was, so the window grows and shrinks.
    for height in (*range(smallest, smallest + 9), *range(smallest + 8, smallest - 1, -1)):
        window.resize(window.width(), height)
        QtWidgets.QApplication.processEvents()
        assert area.verticalScrollBar().maximum() > 0
        area.setFocus()
        assert line.visibleRegion().boundingRect() == line.rect(), height


def _show_notice(shell, tmp_path):
    """Show Analyze at 1000 x 900; return its notice, the area of it, and a function to settle."""
    from pyqtgraph.Qt import QtWidgets

    assert shell.load_project(_store(tmp_path).path) is not None
    page, window = shell.analysis_section, shell.window
    page.set_plot("population_state_number")  # with no model, no figure is drawn: faster
    shell.set_section("analyze")
    window.show()

    def settle(height: int | None = None) -> None:
        if height is not None:
            window.resize(1000, height)
        for _ in range(3):
            QtWidgets.QApplication.processEvents()

    settle(900)
    label = page.widget.findChild(QtWidgets.QLabel, "analysis-composition-notice")
    return label, page.widget.findChild(QtWidgets.QScrollArea, "analysis-notice-scroll"), settle


@pytest.mark.parametrize("before", ["empty", "small window", "another notice"])
def test_a_notice_that_has_room_shows_whole_with_no_scroll_bar(shell, tmp_path, before) -> None:
    from pyqtgraph.Qt import QtCore

    label, area, settle = _show_notice(shell, tmp_path)
    bar, width = area.verticalScrollBar(), area.width()
    beside_bar = width - bar.sizeHint().width()
    # The texts that need one more line beside a scroll bar: they kept the bar (#2600).
    texts = []
    for length in range(10, 250):
        text = f"Saved the composition to {('movie day two buffer ' * 12)[:length]}.json."
        label.setText(text)
        if label.heightForWidth(beside_bar) > label.heightForWidth(width):
            texts.append(text)
    assert texts
    for text in texts:
        label.setText("Saved the composition to a.json." if before == "another notice" else "")
        settle(900)
        label.setText(text)
        settle()
        if before == "small window":
            settle(shell.window.minimumSizeHint().height())
            settle(900)
        assert (bar.isVisible(), bar.maximum()) == (False, 0), text
        assert area.viewport().height() >= label.heightForWidth(width), text
        assert area.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus


def test_a_longer_notice_gets_its_scroll_bar_at_each_window_height(shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    label, area, settle = _show_notice(shell, tmp_path)
    bar, focus = area.verticalScrollBar(), QtCore.Qt.FocusPolicy

    def show(text: str) -> None:
        label.setText(text)
        settle()
        scrolls = label.heightForWidth(area.width()) > area.height()
        assert (bar.isVisible(), bar.maximum() > 0) == (scrolls, scrolls), (height, text)
        assert area.focusPolicy() == (focus.StrongFocus if scrolls else focus.NoFocus)

    texts = [f"Exported the figure to {', '.join(['a-name.pdf'] * n)}" for n in range(1, 40)]
    by_height = {}  # one text of each height
    for text in texts:
        label.setText(text)
        by_height.setdefault(label.heightForWidth(area.width()), text)
    smallest = shell.window.minimumSizeHint().height()
    heights = range(smallest, smallest + 4 * area.fontMetrics().height())
    just_full = 0
    for height in (*heights, *reversed(heights)):
        settle(height)
        show(texts[-1])
        room = area.height()
        assert bar.isVisible(), height
        if room in by_height:
            show(by_height[room])  # it fills the room, with no bar
            assert not bar.isVisible() and area.height() == room, height
            show(texts[-1])  # the area keeps its height: only the text can bring the bar
            assert bar.isVisible() and area.height() == room, height
            just_full += 1
    assert just_full


def _saved(label, area, length: int) -> str:
    """The notice of a file whose name of ``length`` characters or more is wider than a line."""
    name = ("movie_day_two_buffer_" * 12)[:length]
    while label.fontMetrics().horizontalAdvance(name) <= area.width():
        name += "_buffer"
    return f"Saved the composition to {name}.json."


def _ink_of_lines(label) -> list[int]:
    """The last column with ink, for each line of text that ``label`` draws."""
    image = label.grab().toImage()
    ratio, paper = image.devicePixelRatio(), image.pixelColor(image.width() - 1, 0)
    ends = [-1] * round(label.height() / label.fontMetrics().lineSpacing())
    line = image.height() / len(ends)
    for y in range(image.height()):
        row = min(int(y / line), len(ends) - 1)
        for x in range(image.width() - 1, int(ends[row] * ratio), -1):
            if image.pixelColor(x, y) != paper:
                ends[row] = int(x / ratio)
                break
    return ends


def test_a_name_wider_than_the_notice_shows_whole(shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore, QtGui

    label, area, settle = _show_notice(shell, tmp_path)
    page, bar, across = shell.analysis_section, area.verticalScrollBar(), area.horizontalScrollBar()
    width = area.width()
    for length in (60, 200):
        text = _saved(label, area, length)
        for before in ("", "Saved the composition to a.json."):  # and back to it
            label.setText(before)
            settle()
            before_height = area.height()
            label.setText(text)
            settle()
            assert (bar.isVisible(), across.isVisible()) == (False, False), length
            assert (bar.maximum(), across.maximum()) == (0, 0), length
            assert area.width() == label.width() == width, length  # the panel is not wider
            assert area.viewport().height() >= label.height() >= label.heightForWidth(width)
            assert area.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus
            # Each line of the name is drawn, and only the last one ends before the edge.
            ends = _ink_of_lines(label)
            assert len(ends) >= 3 and min(ends) >= 0, ends
            assert min(ends[1:-1]) > width - 2 * label.fontMetrics().horizontalAdvance("m"), ends
            # A screen reader and the page give the name of the file, with nothing added.
            interface = QtGui.QAccessible.queryAccessibleInterface(label)
            assert interface.text(QtGui.QAccessible.Text.Name) == text == page.notice_text
            label.setText(before)
            settle()
            assert area.height() == before_height


def test_a_long_name_scrolls_up_and_down_only_in_a_small_window(shell, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    label, area, settle = _show_notice(shell, tmp_path)
    bar, across = area.verticalScrollBar(), area.horizontalScrollBar()
    smallest = shell.window.minimumSizeHint().height()
    text = _saved(label, area, 200)
    label.setText(text)
    settle()
    assert shell.window.minimumSizeHint().height() == smallest

    def wheel(delta: int) -> None:
        middle = QtCore.QPointF(area.viewport().rect().center())
        event = QtGui.QWheelEvent(
            middle,
            QtCore.QPointF(area.viewport().mapToGlobal(middle)),
            QtCore.QPoint(),
            QtCore.QPoint(0, delta),
            QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
            QtCore.Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QtWidgets.QApplication.sendEvent(area.viewport(), event)

    settle(smallest)
    assert bar.isVisible() and bar.maximum() == label.height() - area.viewport().height() > 0
    assert label.height() >= label.heightForWidth(label.width())
    for _ in range(40):
        wheel(-120)
    assert bar.value() == bar.maximum()
    for _ in range(40):
        wheel(120)
    assert bar.value() == 0
    qtbot.keyClick(area, QtCore.Qt.Key.Key_End)
    assert bar.value() == bar.maximum()
    qtbot.keyClick(area, QtCore.Qt.Key.Key_Home)
    assert bar.value() == 0
    qtbot.keyClick(area, QtCore.Qt.Key.Key_Down)
    assert bar.value() > 0

    # One pixel at a time, taller and then lower, with a short text and the long one again at each.
    heights = range(smallest, smallest + 8 * area.fontMetrics().height())
    seen = set()
    for height in (*heights, *reversed(heights)):
        settle(height)
        for shown in (text, "Saved the composition to a.json.", text):
            label.setText(shown)
            settle()
            scrolls = label.heightForWidth(area.width()) > area.height()
            assert (bar.isVisible(), bar.maximum() > 0) == (scrolls, scrolls), (height, shown)
            assert (across.isVisible(), across.maximum()) == (False, 0), (height, shown)
            assert label.width() == area.viewport().width(), (height, shown)
        seen.add(scrolls)
    assert seen == {True, False}


def test_a_notice_with_no_long_name_breaks_its_lines_as_a_label_does(shell, tmp_path) -> None:
    from pyqtgraph.Qt import QtWidgets

    label, area, _settle = _show_notice(shell, tmp_path)
    plain = QtWidgets.QLabel(label.parentWidget())  # the notice was a QLabel before #2618
    plain.setWordWrap(True)
    plain.setFont(label.font())
    for text in (
        "Saved the composition to movie_day_two_buffer.json.",
        f"Exported the figure to {', '.join(['a-long-name.pdf'] * 12)}",
        "Opened a.json.\nLeft out condition B: it is not in the project.\n\nThe end.",
        "a.json was not opened: a rate in s⁻¹ needs a frame time; choose  Per frame  (α, γ).",
    ):
        label.setText(text)
        plain.setText(text)
        # The height changes at the widths at which a line breaks at another place. The two round
        # a height that is not whole in their own way, as for the second font of an α.
        widest = max(area.width() // 2, plain.minimumSizeHint().width())
        for width in range(widest, area.width() + 100):
            taller = label.heightForWidth(width) - plain.heightForWidth(width)
            assert abs(taller) < label.fontMetrics().height() / 2, (width, text)


def test_a_file_without_the_choice_opens_in_apparent_e(shell, tmp_path) -> None:
    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    _approve(shell)
    page, dock = shell.analysis_section, shell.trace_dock
    page.set_efficiency("corrected")
    dock.set_efficiency("corrected")
    out = tmp_path / "old.json"
    _write_composition(out, project.path, efficiency="apparent")
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == 1 and "efficiency" not in data["parameters"]

    assert page.open_composition(out) is not None, page.notice_text
    assert page.efficiency == "apparent"
    assert not page.efficiency_box.isChecked()
    assert page.figure.axes[0].get_xlabel() == APPARENT_LABEL
    assert dock.efficiency_preference == "apparent"


def test_a_plot_that_pools_apparent_e_only_leaves_the_choice(shell, tmp_path) -> None:
    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    _approve(shell)
    page, dock = shell.analysis_section, shell.trace_dock
    page.set_efficiency("corrected")
    dock.set_efficiency("corrected")
    out = tmp_path / "cloud.json"
    _write_composition(out, project.path, efficiency="apparent", plot="population_raw_fret_cloud")

    assert page.open_composition(out) is not None, page.notice_text
    assert page.plot_id == "population_raw_fret_cloud"
    assert page.efficiency_preference == "corrected"
    assert dock.efficiency_preference == "corrected"
