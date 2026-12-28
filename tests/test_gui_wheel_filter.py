# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The application-wide wheel filter (#1943), headless.

The wheel changes a value only in a control that has keyboard focus: over an unfocused combo
box, spin box or slider of the Import dock or of the extraction options it scrolls the page.
Over the Import dock's frame view and the extraction page's movie viewer, both inside a
scrolling page, the wheel scrolls the page and Ctrl+wheel zooms, with a hint shown once near
the image. An image outside a scrolling page, like the Curate movie dock, keeps its zoom.

The events are sent with ``QApplication.sendEvent``, the way ``pytest-qt`` tests send any
input, and each test reads widget state; no test reads a pixel. An OpenGL canvas stands in for
the napari viewer. It is never shown, so it never asks for an OpenGL context, which the macOS
offscreen platform cannot give (``needs_gl``); a wheel event reaches a hidden widget all the
same, so these tests run on every operating system.

The filter also lets Tab stop at the drop-down lists (#2449), the tool buttons and the rows of
tabs (#2512) on a Mac. Those tests make the lists and the Tab setting as they are on a Mac, so
they too run on every operating system.
"""

from __future__ import annotations

import pytest

pytest.importorskip("numpy")

from _gui_harness import needs_qt  # noqa: E402

pytestmark = [pytest.mark.gui, needs_qt]

_DOWN = -120  # one notch of the wheel, turned towards the user


@pytest.fixture
def guard(qapp):
    from tether.gui.app import install_wheel_guard

    installed = install_wheel_guard(qapp)
    yield installed
    qapp.removeEventFilter(installed)
    installed.setParent(None)  # out of the application's children at once, so the next is new
    installed.deleteLater()


def test_a_second_install_returns_the_one_filter(qapp, guard) -> None:
    """Each shell installs it; one filter per application keeps the cost of an event flat."""
    from tether.gui.app import install_wheel_guard

    assert install_wheel_guard(qapp) is guard


def _wheel(widget, *, ctrl: bool = False) -> bool:
    """Turn the wheel one notch down over the middle of *widget*; return whether it was taken."""
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    local = QtCore.QPointF(widget.width() / 2, widget.height() / 2)
    modifiers = (
        QtCore.Qt.KeyboardModifier.ControlModifier if ctrl else QtCore.Qt.KeyboardModifier(0)
    )
    event = QtGui.QWheelEvent(
        local,
        QtCore.QPointF(widget.mapToGlobal(local)),
        QtCore.QPoint(),
        QtCore.QPoint(0, _DOWN),
        QtCore.Qt.MouseButton.NoButton,
        modifiers,
        QtCore.Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QtWidgets.QApplication.sendEvent(widget, event)
    return event.isAccepted()


def _show_small(qtbot, widget, height: int = 220):
    """Show *widget* lower than its content, so its scroll area has somewhere to go."""
    qtbot.addWidget(widget)
    widget.resize(520, height)
    widget.show()
    qtbot.waitExposed(widget)


def _bar(scroll):
    bar = scroll.verticalScrollBar()
    assert bar.maximum() > 0, "the test needs a page that scrolls"
    return bar


def _page_scroll(widget):
    from pyqtgraph.Qt import QtWidgets

    return widget.findChildren(QtWidgets.QScrollArea)[0]


# --- the Import dock ----------------------------------------------------------------------


@pytest.fixture
def import_page(qtbot, guard):
    from tether.gui.import_page import ImportPage

    page = ImportPage(status=lambda _m: None)
    _show_small(qtbot, page.widget)
    yield page
    page.close()


def _named(widget, kind, name):
    found = [w for w in widget.findChildren(kind) if w.accessibleName() == name]
    assert len(found) == 1, name
    return found[0]


def test_the_wheel_over_an_unfocused_box_of_the_import_dock_scrolls_the_dock(import_page) -> None:
    from pyqtgraph.Qt import QtWidgets

    dock = import_page.widget
    layout = _named(dock, QtWidgets.QComboBox, "Channel layout")
    time = _named(dock, QtWidgets.QDoubleSpinBox, "Frame time in seconds")
    bar = _bar(_page_scroll(dock))
    index, seconds = layout.currentIndex(), time.value()
    time.setValue(1.0)
    seconds = time.value()

    assert _wheel(layout)
    assert layout.currentIndex() == index
    moved = bar.value()
    assert moved > 0
    assert _wheel(time)
    assert time.value() == seconds
    assert bar.value() > moved


def test_a_focused_box_keeps_the_wheel(import_page, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    time = _named(import_page.widget, QtWidgets.QDoubleSpinBox, "Frame time in seconds")
    time.setValue(1.0)
    time.setFocus()
    qtbot.waitUntil(time.hasFocus)
    bar = _page_scroll(import_page.widget).verticalScrollBar()

    _wheel(time)
    assert time.value() == pytest.approx(0.99)
    assert bar.value() == 0


def test_the_wheel_no_longer_gives_a_box_focus(import_page) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    # The style decides the policy (macOS gives a combo box Tab focus only); the filter
    # takes the wheel out of it and leaves the rest.
    wheel = QtCore.Qt.FocusPolicy.WheelFocus
    strong = QtCore.Qt.FocusPolicy.StrongFocus
    dock = import_page.widget
    for box in (
        _named(dock, QtWidgets.QComboBox, "Channel layout"),
        _named(dock, QtWidgets.QDoubleSpinBox, "Frame time in seconds"),
    ):
        assert box.focusPolicy() != wheel
        assert box.focusPolicy().value & strong.value == box.focusPolicy().value


def test_an_unfocused_slider_keeps_its_value_and_scrolls_the_area(qtbot, guard) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    scroll = QtWidgets.QScrollArea()
    scroll.setWidgetResizable(True)
    content = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(content)
    slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
    slider.setRange(0, 10)
    slider.setValue(5)
    layout.addWidget(slider)
    layout.addSpacing(600)
    scroll.setWidget(content)
    _show_small(qtbot, scroll)
    bar = _bar(scroll)

    assert _wheel(slider)
    assert slider.value() == 5
    assert bar.value() > 0


def test_a_scroll_bar_is_not_guarded(import_page) -> None:
    bar = _bar(_page_scroll(import_page.widget))
    _wheel(bar)
    assert bar.value() > 0


def test_the_frame_view_scrolls_the_dock_and_ctrl_wheel_zooms(import_page, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.app import WHEEL_ZOOM_HINT

    plot = next(
        v for v in import_page.widget.findChildren(QtWidgets.QGraphicsView) if v.isVisible()
    )
    box = plot.getViewBox()
    bar = _bar(_page_scroll(import_page.widget))
    before = box.viewRange()

    QtWidgets.QToolTip.hideText()
    assert _wheel(plot.viewport())
    assert box.viewRange() == before
    assert bar.value() > 0
    assert QtWidgets.QToolTip.text() == WHEEL_ZOOM_HINT

    # The hint is shown once: a second turn scrolls again and does not show it again.
    QtWidgets.QToolTip.hideText()
    qtbot.waitUntil(lambda: not QtWidgets.QToolTip.isVisible())
    _wheel(plot.viewport())
    assert not QtWidgets.QToolTip.isVisible()

    scrolled = bar.value()
    _wheel(plot.viewport(), ctrl=True)
    assert box.viewRange() != before
    assert bar.value() == scrolled


# --- the extraction page ------------------------------------------------------------------


@pytest.fixture
def extraction(qtbot, guard):
    from tether.gui.extraction import ExtractionSection

    section = ExtractionSection(status=lambda _m: None, panel_factory=lambda: None)
    _show_small(qtbot, section.widget, height=260)
    yield section
    section.close()


def test_the_wheel_over_an_unfocused_extraction_option_scrolls_the_page(extraction) -> None:
    from pyqtgraph.Qt import QtWidgets

    page = extraction.widget
    options = [w for w in page.findChildren(QtWidgets.QComboBox) if w.accessibleName() != "Overlay"]
    assert options
    scrolls = page.findChildren(QtWidgets.QScrollArea)
    before = [s.verticalScrollBar().value() for s in scrolls]
    indexes = [w.currentIndex() for w in options]

    for widget in options:
        _wheel(widget)

    assert [w.currentIndex() for w in options] == indexes
    assert [s.verticalScrollBar().value() for s in scrolls] != before


def _canvas_class():
    from PySide6.QtOpenGLWidgets import QOpenGLWidget

    class Canvas(QOpenGLWidget):
        """An OpenGL canvas that records the wheel events it receives, as napari's would."""

        def __init__(self) -> None:
            super().__init__()
            self.setMinimumSize(120, 120)
            self.wheels: list[object] = []

        def wheelEvent(self, event) -> None:  # noqa: N802 - Qt API
            self.wheels.append(event.modifiers())
            event.accept()

    return Canvas


def test_the_movie_viewer_scrolls_the_page_and_zooms_on_ctrl_wheel(extraction, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    canvas = _canvas_class()()
    canvas.setVisible(False)  # no OpenGL context is made for a canvas never shown
    # Where the page puts the napari viewer once a preview has spots to show.
    extraction._viewer_host.addWidget(canvas)
    assert canvas.isHidden()
    page_bar = _bar(_page_scroll(extraction.widget))

    _wheel(canvas)
    assert canvas.wheels == []
    assert page_bar.value() > 0

    _wheel(canvas, ctrl=True)
    # napari zooms only on a wheel with no modifier, so the zoom is given none.
    assert canvas.wheels == [QtCore.Qt.KeyboardModifier(0)]


# --- an image outside a scrolling page ----------------------------------------------------


def test_an_image_outside_a_scrolling_page_keeps_its_zoom(qtbot, guard) -> None:
    import numpy as np
    import pyqtgraph as pg

    plot = pg.PlotWidget()
    plot.addItem(pg.ImageItem(np.zeros((16, 16))))
    _show_small(qtbot, plot)
    before = plot.getViewBox().viewRange()

    _wheel(plot.viewport())
    assert plot.getViewBox().viewRange() != before


def test_a_canvas_outside_a_scrolling_page_keeps_its_zoom_like_the_curate_movie_dock(
    qtbot, guard
) -> None:
    from pyqtgraph.Qt import QtWidgets

    dock = QtWidgets.QDockWidget("Movie")
    canvas = _canvas_class()()
    dock.setWidget(canvas)
    canvas.setVisible(False)  # no OpenGL context is made for a canvas never shown
    _show_small(qtbot, dock)
    assert canvas.isHidden()

    _wheel(canvas)
    assert len(canvas.wheels) == 1


def test_a_trace_plot_in_a_scrolling_page_is_not_changed(qtbot, guard) -> None:
    import pyqtgraph as pg
    from pyqtgraph.Qt import QtWidgets

    scroll = QtWidgets.QScrollArea()
    scroll.setWidgetResizable(True)
    content = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(content)
    plot = pg.PlotWidget()
    plot.plot([0, 1, 2], [0, 1, 0])
    plot.setMinimumHeight(300)
    layout.addWidget(plot)
    layout.addSpacing(400)
    scroll.setWidget(content)
    _show_small(qtbot, scroll)
    before = plot.getViewBox().viewRange()

    _wheel(plot.viewport())
    assert plot.getViewBox().viewRange() != before
    assert scroll.verticalScrollBar().value() == 0


# --- Tab to the drop-down lists on a Mac (#2449) --------------------------------------------


@pytest.fixture
def mac_keyboard(qapp, guard):
    """The Tab setting of a Mac, and drop-down lists with the focus policy Qt gives them there."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    policy = QtCore.Qt.FocusPolicy

    class MacLists(QtCore.QObject):
        def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
            if (
                event.type() == QtCore.QEvent.Type.Polish
                and isinstance(watched, QtWidgets.QComboBox)
                and watched.focusPolicy() == policy.WheelFocus
            ):
                watched.setFocusPolicy(policy.TabFocus)
            return False

    hints = qapp.styleHints()
    before = hints.tabFocusBehavior()
    lists = MacLists()
    qapp.installEventFilter(lists)  # installed after the guard, so it sees each event first
    # Text fields and lists, not all controls: "Keyboard navigation" is off.
    hints.setTabFocusBehavior(QtCore.Qt.TabFocusBehavior(3))
    yield
    hints.setTabFocusBehavior(before)
    qapp.removeEventFilter(lists)


def _tab_stops(qtbot, window, *, back: bool = False) -> set:
    """Press Tab until the focus comes round; return the controls that Tab came to.

    With ``back`` it presses Shift+Tab.

    The control that has the focus at the start counts only when Tab comes back to it. The focus
    may stay for one press, on a label with a link; a table that keeps Tab ends the round.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    press = (QtCore.Qt.Key.Key_Tab,)
    if back:
        press = (QtCore.Qt.Key.Key_Backtab, QtCore.Qt.KeyboardModifier.ShiftModifier)
    stops: set = set()
    focus, stays = QtWidgets.QApplication.focusWidget() or window, 0
    while stays < 3:
        qtbot.keyClick(focus, *press)
        before, focus = focus, QtWidgets.QApplication.focusWidget()
        if focus is before:
            stays += 1
            continue
        if focus in stops:
            break
        stops.add(focus)
        stays = 0
    return stops


@pytest.mark.parametrize(
    ("section", "dock", "names"),
    [
        ("prepare", None, {"Channel layout", "Registration source", "Condition name"}),
        ("curate", None, {"Movie", "Show molecules"}),
        ("curate", "curate-factor-review", {"Factor review page"}),
        ("analyze", None, {"Plot"}),
    ],
    ids=["prepare", "curate", "factor-review", "analyze"],
)
def test_tab_stops_at_the_drop_down_lists_on_a_mac(
    mac_keyboard, section_shell, qtbot, section, dock, names
) -> None:
    """Tab stops at each list of the section that takes the keyboard focus on Linux."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from test_shell_basics import _activate

    # Prepare and Analyze show their lists with no project too, and are built faster without one.
    shell = section_shell(project=section == "curate", movie=False)
    shell.set_section(section)
    _activate(shell, qtbot)
    behind = "curate-factor-review"  # it shares its place with the Browser, which is in front
    if dock is not None:
        shell.window.findChild(QtWidgets.QDockWidget, dock).raise_()
        behind = "curate-browser"
    covered = shell.window.findChild(QtWidgets.QDockWidget, behind)

    stops = _tab_stops(qtbot, shell.window)

    lists = {
        box
        for box in shell.window.findChildren(QtWidgets.QComboBox)
        if box.isVisible()
        and box.isEnabled()
        and not covered.isAncestorOf(box)
        and box.focusPolicy() != QtCore.Qt.FocusPolicy.NoFocus
        # It comes after the table "Extraction stages", which keeps Tab on each system.
        and box.accessibleName() != "Overlay"
    }
    assert names <= {box.accessibleName() for box in lists}
    assert [box.accessibleName() for box in lists - stops] == []


def test_the_wheel_changes_no_unfocused_list_on_a_mac(mac_keyboard, import_page) -> None:
    """The focus policy that lets Tab in gives the wheel nothing (#1943)."""
    from pyqtgraph.Qt import QtWidgets

    layout = _named(import_page.widget, QtWidgets.QComboBox, "Channel layout")
    index = layout.currentIndex()
    assert index + 1 < layout.count()  # one notch down has a next entry to go to

    assert _wheel(layout)
    assert not layout.hasFocus()
    assert layout.currentIndex() == index
    assert _bar(_page_scroll(import_page.widget)).value() > 0


# --- Tab to the tool buttons on a Mac (#2512) -----------------------------------------------


def _dock_buttons(name: str) -> set[str]:
    return {f"Help for the {name} dock", f"Float the {name} dock", f"Close the {name} dock"}


@pytest.mark.parametrize(
    ("section", "title", "names"),
    [
        ("prepare", "Prepare", _dock_buttons("Import")),
        ("curate", "Curate and correct", {"Go to Prepare"} | _dock_buttons("Browser")),
        ("analyze", "Analyze", set()),
    ],
    ids=["prepare", "curate", "analyze"],
)
def test_tab_stops_at_the_tool_buttons_on_a_mac(
    mac_keyboard, section_shell, qtbot, monkeypatch, section, title, names
) -> None:
    """Tab and Shift+Tab stop at each tool button and row of tabs; a click takes no focus."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from test_shell_basics import _activate
    from tether.gui import about

    shell = section_shell(project=section == "curate", movie=False)
    shell.set_section(section)
    _activate(shell, qtbot)
    policy = QtCore.Qt.FocusPolicy

    start = QtWidgets.QApplication.focusWidget() or shell.window
    forward = _tab_stops(qtbot, shell.window)
    start.setFocus()
    backward = _tab_stops(qtbot, shell.window, back=True)

    buttons = {
        button.accessibleName() or button.text(): button
        for button in shell.window.findChildren(QtWidgets.QToolButton)
        if button.isVisible()
        and button.isEnabled()
        and not button.visibleRegion().isEmpty()
        and button.focusPolicy() != policy.NoFocus
    }
    bar = {"Prepare", "Curate and correct", "Analyze", f"Help for the {title} section"}
    assert bar | names <= set(buttons)
    tabs = [
        row
        for row in shell.window.findChildren(QtWidgets.QTabBar)
        if row.isVisible() and row.count()
    ]
    assert len(tabs) == (section == "curate")  # the Browser and Factor review share one place
    wanted = {*buttons.values(), *tabs}
    if section == "prepare":  # the table "Extraction stages" keeps Tab, so each way stops there
        assert wanted <= forward | backward
    else:
        assert wanted <= forward
        assert wanted <= backward

    assert {control.focusPolicy() for control in wanted} == {policy.TabFocus}
    field = next(w for w in forward if not isinstance(w, QtWidgets.QToolButton | QtWidgets.QTabBar))
    field.setFocus()
    assert field.hasFocus()
    opened = []
    monkeypatch.setattr(about, "open_external", lambda url: opened.append(url) or True)
    for name in (title, f"Help for the {title} section"):
        qtbot.mouseClick(buttons[name], QtCore.Qt.MouseButton.LeftButton)
        assert field.hasFocus()
    assert len(opened) == 1


@pytest.fixture
def tab_dialog(mac_keyboard, qtbot):
    """A dialog: a text field, a **?**, a button that takes no focus, and a second text field."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.help_links import dialog_topic, help_button

    dialog = QtWidgets.QDialog()
    dialog.first, dialog.last = QtWidgets.QLineEdit(), QtWidgets.QLineEdit()
    dialog.opened = []
    dialog.help = help_button(dialog_topic("Idealize project"), dialog.opened.append)
    dialog.silent = QtWidgets.QToolButton()
    dialog.silent.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
    layout = QtWidgets.QVBoxLayout(dialog)
    for widget in (dialog.first, dialog.help, dialog.silent, dialog.last):
        layout.addWidget(widget)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    dialog.first.setFocus()
    qtbot.waitUntil(dialog.first.hasFocus)
    return dialog


def test_tab_stops_at_the_help_button_of_a_dialog_on_a_mac(tab_dialog, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    policy = QtCore.Qt.FocusPolicy
    d = tab_dialog
    # What runs when a field loses the focus may open a window of its own, so the button must
    # have its own policy again by then.
    seen: list[object] = []
    d.first.editingFinished.connect(lambda: seen.append(d.help.focusPolicy()))
    qtbot.keyClicks(d.first, "edited")

    assert _tab_stops(qtbot, d) == {d.first, d.help, d.last}
    assert _tab_stops(qtbot, d, back=True) == {d.first, d.help, d.last}
    assert set(seen) == {policy.TabFocus}
    assert (d.help.focusPolicy(), d.silent.focusPolicy()) == (policy.TabFocus, policy.NoFocus)

    d.last.setFocus()
    qtbot.mouseClick(d.help, QtCore.Qt.MouseButton.LeftButton)
    assert len(d.opened) == 1
    assert d.last.hasFocus()


def test_a_button_deleted_while_tab_is_handled_does_no_harm(tab_dialog, qtbot) -> None:
    from pyqtgraph.Qt import QtCore
    from shiboken6 import delete, isValid

    d = tab_dialog

    class Deletes(QtCore.QObject):
        def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
            if event.type() == QtCore.QEvent.Type.KeyPress and isValid(d.help):
                delete(d.help)
            return False

    deletes = Deletes()
    d.first.installEventFilter(deletes)  # it sees the press after the application's filter
    qtbot.keyClick(d.first, QtCore.Qt.Key.Key_Tab)

    assert not isValid(d.help)
    assert d.last.hasFocus()


def test_a_press_of_tab_with_nowhere_to_go_reaches_the_window_once(mac_keyboard, qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    class Page(QtWidgets.QWidget):
        presses = 0

        def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
            self.presses += 1
            event.ignore()

        def focusNextPrevChild(self, _next) -> bool:  # noqa: N802 - Qt API
            return False

    page = Page()
    layout = QtWidgets.QVBoxLayout(page)
    label = QtWidgets.QLabel("No control")
    button = QtWidgets.QToolButton()
    layout.addWidget(label)
    layout.addWidget(button)
    qtbot.addWidget(page)

    qtbot.keyClick(label, QtCore.Qt.Key.Key_Tab)
    assert page.presses == 1
    assert button.focusPolicy() == QtCore.Qt.FocusPolicy.TabFocus
