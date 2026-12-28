# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The message log of the window (#627, #1925): panel, held warnings, log file, task progress."""

from __future__ import annotations

import ast
import importlib.util
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from tether.gui import messages
from tether.gui.messages import EmptyState, Level, Place, RefusalMessage, classify, show_refusal

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

# --- the level of a message -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("Open project failed: [Errno 2] No such file", Level.ERROR),
        ("Could not open the log folder", Level.ERROR),
        ("Idealize unavailable: wait for idealization to finish", Level.WARNING),
        ("Drop refused: x.txt is not a .tether project file", Level.WARNING),
        ("Project became read-only: session lock lost", Level.WARNING),
        ("Curator name not changed: empty", Level.WARNING),
        ("Channel map not made: stopped", Level.WARNING),
        ("Notes saved", Level.INFO),  # a whole word only
        ("Opened a.tether — 3 molecule(s)", Level.INFO),
        ("Open project cancelled", Level.INFO),
        # Only the part before the reason gives the level: a reason may quote anything.
        ("Idealize: select a molecule first (the last one failed)", Level.INFO),
        ("Hand-off unavailable: the export failed", Level.WARNING),
        # A line with no reason names things whose names may hold any word.
        ("Opened failed.tether — 1 molecule(s)", Level.INFO),
        ("Molecule not-yet (2/3)", Level.INFO),
        ("Closed lost data.tether", Level.INFO),
        ("Could not open https://example.org/a", Level.ERROR),
    ],
)
def test_the_level_comes_from_the_action_not_the_reason(text, level) -> None:
    assert classify(text) is level


def test_the_log_folder_follows_the_override(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(messages.LOG_DIR_ENV, str(tmp_path / "here"))
    assert messages.log_folder_path() == tmp_path / "here"


# --- the shell ---------------------------------------------------------------------------


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _rows(shell) -> list[tuple[str, str]]:
    table = shell.messages_panel.table
    return [
        (table.topLevelItem(i).text(1), table.topLevelItem(i).text(2))
        for i in range(table.topLevelItemCount())
    ]


def test_every_status_message_is_in_the_panel_with_time_and_level(shell) -> None:
    startup = shell.window.statusBar().currentMessage()
    shell._status("Closed a.tether")
    shell._status("Open project failed: no such file")
    rows = _rows(shell)
    assert rows[-2:] == [
        ("Information", "Closed a.tether"),
        ("Error", "Open project failed: no such file"),
    ]
    table = shell.messages_panel.table
    stamp = table.topLevelItem(table.topLevelItemCount() - 1).text(0)
    assert len(stamp) == 8 and stamp[2] == stamp[5] == ":"  # HH:MM:SS
    assert rows[0] == ("Information", startup)


def test_an_info_line_offers_its_action_while_it_is_the_latest(shell) -> None:
    """A result line can offer an action (#1979); a held warning keeps its own behind it."""
    center, button, ran = shell.messages, shell.messages.action_button, []

    center.post("Exported a.csv", Level.INFO, action=("Open folder", lambda: ran.append("a")))
    assert not button.isHidden() and button.text() == "Open folder"
    assert button.accessibleName() == "Open folder"
    assert center.held == [] and center.dismiss_button.isHidden()  # a result is not held
    shell._status("Molecule mol-1 (2/3)")
    assert button.isHidden()  # the line is gone, and its offer with it

    center.post(
        "Set category unavailable: no categories",
        action=("Add categories…", lambda: ran.append("held")),
    )
    center.post("Exported b.csv", Level.INFO, action=("Open folder", lambda: ran.append("b")))
    assert button.text() == "Open folder"
    button.click()
    assert ran == ["b"]
    assert not button.isHidden() and button.text() == "Add categories…"
    assert button.accessibleName() == "Add categories"
    assert button.toolTip() == "Add categories: Set category unavailable: no categories"
    assert len(center.held) == 1  # the offer of the result line did not dismiss the warning
    button.click()
    assert ran == ["b", "held"]
    assert button.isHidden() and center.held == []


def test_the_messages_dock_is_hidden_by_default_and_in_the_view_menu(shell) -> None:
    assert shell.messages_dock.isHidden()
    toggles = [action for action in shell.view_menu.actions() if action.text() == "&Messages"]
    assert toggles == [shell.messages_dock.toggleViewAction()]
    toggles[0].trigger()
    assert not shell.messages_dock.isHidden()
    # It belongs to the whole window: every section offers it and keeps it shown.
    for section in ("prepare", "curate", "analyze"):
        shell.set_section(section)
        assert not shell.messages_dock.isHidden()
        menu = shell.window.createPopupMenu()
        assert "&Messages" in [a.text() for a in menu.actions() if a.isVisible()]
        menu.deleteLater()
    shell.reset_layout()
    assert shell.messages_dock.isHidden()


def test_an_error_can_be_copied_as_text(shell, qapp) -> None:
    shell._status("Hand-off failed: disk full")
    table = shell.messages_panel.table
    table.topLevelItem(table.topLevelItemCount() - 1).setSelected(True)
    shell.messages_panel.copy_button.click()
    copied = qapp.clipboard().text()
    assert copied.endswith(" ERROR Hand-off failed: disk full")
    assert "\n" not in copied  # only the selected row
    table.clearSelection()
    assert len(shell.messages_panel.copy().splitlines()) == table.topLevelItemCount()


def test_markup_in_a_message_is_shown_as_typed(shell) -> None:
    shell._status("Closed <b>a</b>.tether")
    assert _rows(shell)[-1][1] == "Closed <b>a</b>.tether"


def test_a_later_line_replaces_a_held_warning_which_stays_reachable(shell) -> None:
    # #1925: a held warning no longer hides every later line.
    bar = shell.window.statusBar()
    center = shell.messages
    warned = "Idealize unavailable: wait for idealization to finish"
    shell._status(warned)
    assert bar.currentMessage() == warned
    assert center.show_button.isHidden()  # the bar shows the warning itself
    shell._status("Molecule mol-1 (2/3)")
    assert bar.currentMessage() == "Molecule mol-1 (2/3)"
    assert shell.status_message == "Molecule mol-1 (2/3)"
    # The warning stays held and in the panel, and Show warning opens it there.
    assert center.sticky.text == warned
    assert not center.dismiss_button.isHidden()
    assert not center.show_button.isHidden() and center.show_button.text() == "Show warning"
    assert _rows(shell)[-2:] == [("Warning", warned), ("Information", "Molecule mol-1 (2/3)")]
    assert shell.messages_dock.isHidden()
    center.show_button.click()
    assert not shell.messages_dock.isHidden()
    current = shell.messages_panel.table.currentItem()
    assert current.text(2) == warned and current.isSelected()
    # A second one adds to what is held; Dismiss releases both.
    shell._status("Open project failed: no such file")
    shell._status("Molecule mol-2 (3/3)")
    assert bar.currentMessage() == "Molecule mol-2 (3/3)"
    assert center.show_button.text() == "Show 2 warnings and errors"
    assert [m.text for m in center.held] == [warned, "Open project failed: no such file"]
    center.dismiss_button.click()
    assert center.sticky is None and center.held == []
    assert center.dismiss_button.isHidden() and center.show_button.isHidden()
    assert bar.currentMessage() == "Molecule mol-2 (3/3)"


def test_a_message_behind_the_line_leaves_the_status_bar_as_it_is(shell) -> None:
    """#2514: the panel and the log get it in its turn, and a warning is held as always."""
    bar, center, button = shell.window.statusBar(), shell.messages, shell.messages.action_button
    ran: list[str] = []
    center.post("Exported a.csv", Level.INFO, action=("Open folder", lambda: ran.append("a")))
    with center.behind_the_line():
        center.post("Ranker: sorted", Level.INFO, action=("Undo", lambda: ran.append("behind")))
        center.post("Ranker: the fit failed: boom", Level.WARNING)
    assert bar.currentMessage() == shell.status_message == "Exported a.csv"
    assert not button.isHidden() and button.text() == "Open folder"
    expected = ["Exported a.csv", "Ranker: sorted", "Ranker: the fit failed: boom"]
    assert [text for _level, text in _rows(shell)[-3:]] == expected
    assert [
        re.split(" (?:INFO|WARNING) ", line)[1] for line in _log_text(shell).splitlines()[-3:]
    ] == (expected)
    # The warning is held: Show warning opens it, and Dismiss releases it.
    assert center.sticky.text == expected[-1]
    assert not center.dismiss_button.isHidden() and not center.show_button.isHidden()
    center.show_button.click()
    assert shell.messages_panel.table.currentItem().text(2) == expected[-1]
    center.dismiss_button.click()
    assert center.held == [] and center.show_button.isHidden()
    assert bar.currentMessage() == "Exported a.csv"
    button.click()
    assert ran == ["a"]

    # A caller can give the line to the newest message after all.
    with center.behind_the_line():
        shell._status("Open project failed: gone")
    assert bar.currentMessage() == "Exported a.csv"
    center.show_newest()
    assert bar.currentMessage() == shell.status_message == "Open project failed: gone"
    assert center.show_button.isHidden() and not center.dismiss_button.isHidden()

    # The next message, and one in a block that keeps nothing, take the line as always.
    shell._status("Molecule mol-1 (2/3)")
    assert bar.currentMessage() == "Molecule mol-1 (2/3)"
    with center.behind_the_line(False):
        shell._status("Molecule mol-2 (3/3)")
    assert bar.currentMessage() == shell.status_message == "Molecule mol-2 (3/3)"


def test_a_held_warning_keeps_its_panel_row_past_the_history_limit(qapp, qtbot, monkeypatch):
    # Codex review on PR #2053: the panel drops its oldest rows past the limit, but never
    # one that is held, so Show warning still opens it.
    from pyqtgraph.Qt import QtWidgets

    monkeypatch.setattr(messages, "_HISTORY_LIMIT", 5)
    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    center = messages.MessageCenter(window, log_folder=None)
    panel = messages.MessagesPanel(center)
    center.post("Closed a.tether")
    warned = center.post("Idealize unavailable: wait for idealization to finish")
    for i in range(12):
        center.post(f"Molecule mol-{i} (1/12)")
    table = panel.table
    assert table.topLevelItemCount() == 5
    assert panel.item_of(warned) is not None
    center.show_button.click()
    assert table.currentItem().text(2) == warned.text
    # Once dismissed, it ages out like any other row.
    center.acknowledge()
    center.post("Molecule mol-0 (1/12)")
    assert panel.item_of(warned) is None and table.topLevelItemCount() == 5
    center.close()


def test_show_names_what_is_held(shell) -> None:
    shell._status("Hand-off failed: disk full")
    shell._status("Molecule mol-1 (2/3)")
    assert shell.messages.show_button.text() == "Show error"
    shell._status("Open project failed: no such file")
    shell._status("Molecule mol-2 (3/3)")
    assert shell.messages.show_button.text() == "Show 2 errors"
    shell.messages.acknowledge()
    shell._status("Idealize unavailable: wait for idealization to finish")
    shell._status("Drop refused: drop one .tether project file at a time")
    shell._status("Molecule mol-1 (2/3)")
    assert shell.messages.show_button.text() == "Show 2 warnings"


def _shown_window(qtbot, width: int):
    """A shown main window with a message center and a Messages dock."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    window.setCentralWidget(QtWidgets.QWidget())
    center = messages.MessageCenter(window, log_folder=None)
    panel = messages.MessagesPanel(center)
    dock = QtWidgets.QDockWidget("Messages", window)
    dock.setWidget(panel.widget)
    window.addDockWidget(QtCore.Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    dock.hide()
    window.resize(width, 400)
    window.show()
    qtbot.waitExposed(window)
    return window, center, panel, dock


def _in_view(panel, item) -> bool:
    table = panel.table
    box = table.visualItemRect(item)
    return box.top() >= 0 and box.bottom() < table.viewport().height()


def _wait_for_the_opening(qtbot, panel) -> None:
    """Wait until the panel has done what it does when it is shown or hidden."""
    from pyqtgraph.Qt import QtCore

    timers = panel.table.findChildren(QtCore.QTimer)
    qtbot.waitUntil(lambda: not any(timer.isActive() for timer in timers), timeout=2000)


def _more_messages_than_fit(center) -> list:
    """Give 60 messages, some of them long, and then an error with two details."""
    given = [center.post(f"Molecule mol-{i} " + "of a long line " * (i % 5 * 8)) for i in range(60)]
    return [*given, center.post("Add movies failed: 2 files", details=("a.tif", "b.tif"))]


def test_the_panel_opens_at_its_newest_message(qtbot) -> None:
    # #2277: the messages of a hidden panel moved it, but not to where its rows are once shown.
    _window, center, panel, dock = _shown_window(qtbot, 900)
    newest = panel.item_of(_more_messages_than_fit(center)[-1])
    dock.toggleViewAction().trigger()
    _wait_for_the_opening(qtbot, panel)
    assert panel.table.verticalScrollBar().maximum() > 0  # they do not all fit
    assert _in_view(panel, newest)
    assert _in_view(panel, newest.child(0)) and _in_view(panel, newest.child(1))
    center.close()


def test_a_hidden_panel_opened_on_a_message_stays_at_it(qtbot) -> None:
    _window, center, panel, dock = _shown_window(qtbot, 900)
    given = _more_messages_than_fit(center)
    assert center.reveal(given[30])
    _wait_for_the_opening(qtbot, panel)
    assert _in_view(panel, panel.item_of(given[30]))
    assert not _in_view(panel, panel.item_of(given[-1]))
    # The next opening names no message, so it is at the newest one again.
    dock.hide()
    _wait_for_the_opening(qtbot, panel)
    dock.show()
    _wait_for_the_opening(qtbot, panel)
    assert _in_view(panel, panel.item_of(given[-1]))
    center.close()


def test_a_panel_that_floats_stays_where_the_person_scrolled_it(qtbot) -> None:
    # Qt hides and shows a dock to make it float; that is not an opening.
    _window, center, panel, dock = _shown_window(qtbot, 900)
    _more_messages_than_fit(center)
    dock.show()
    _wait_for_the_opening(qtbot, panel)
    bar = panel.table.verticalScrollBar()
    bar.setValue(bar.minimum())
    for floating in (True, False):
        dock.setFloating(floating)
        _wait_for_the_opening(qtbot, panel)
        assert bar.value() == bar.minimum()
    center.close()


def test_a_long_line_is_elided_with_a_mark_and_opens_whole(qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    window, center, panel, dock = _shown_window(qtbot, 480)
    bar = window.statusBar()
    long = "Add movies refused: " + ", ".join(f"movie-{i}.tif cannot be read" for i in range(12))
    center.post(long)
    shown = bar.currentMessage()
    assert shown.endswith("…") and long.startswith(shown[:-1]) and len(shown) < len(long)
    width = center.message_width()
    assert bar.fontMetrics().horizontalAdvance(shown) <= width
    assert bar.toolTip() == long
    assert center.latest.text == long  # the message is kept whole
    # A short line is not elided, and the tool tip goes.
    center.post("Closed a.tether")
    assert bar.currentMessage() == "Closed a.tether" and bar.toolTip() == ""
    center.post(long)
    # A wider window gives the line more room.
    window.resize(1600, 400)
    qtbot.waitUntil(lambda: len(bar.currentMessage()) > len(shown), timeout=2000)
    # A click on the line opens it whole in the panel.
    window.resize(480, 400)
    qtbot.waitUntil(lambda: bar.currentMessage().endswith("…"), timeout=2000)
    qtbot.mouseClick(
        bar, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(20, bar.height() // 2)
    )
    assert dock.isVisible()
    assert panel.table.currentItem().text(2) == long
    center.close()


def test_a_wider_progress_row_elides_the_line_again(qtbot) -> None:
    # Greptile review on PR #2053: a busy indicator that starts to show its progress takes
    # more of the bar without resizing it; the line is elided again to the room left.
    from tether.gui.indicators import BusyIndicator

    window, center, _panel, _dock = _shown_window(qtbot, 700)
    bar = window.statusBar()
    busy = BusyIndicator()
    bar.addPermanentWidget(busy)
    long = "Add movies refused: " + ", ".join(f"movie-{i}.tif cannot be read" for i in range(12))
    center.post(long)
    busy.start("Idealizing project")
    qtbot.waitUntil(
        lambda: bar.fontMetrics().horizontalAdvance(bar.currentMessage()) <= center.message_width(),
        timeout=2000,
    )
    before = center.message_width()
    busy.set_progress(0.5)
    qtbot.waitUntil(lambda: center.message_width() < before, timeout=2000)
    qtbot.waitUntil(
        lambda: bar.fontMetrics().horizontalAdvance(bar.currentMessage()) <= center.message_width(),
        timeout=2000,
    )
    assert bar.currentMessage().endswith("…")
    busy.stop()
    center.close()


def test_the_panel_wraps_a_long_message_onto_lines_of_its_own(qtbot) -> None:
    window, center, panel, dock = _shown_window(qtbot, 600)
    dock.show()
    table = panel.table
    assert table.wordWrap() and not table.uniformRowHeights()
    center.post("Closed a.tether")
    center.post(" ".join(["Idealize failed for a molecule whose trace is long:"] * 12))
    qtbot.waitUntil(lambda: table.visualItemRect(table.topLevelItem(1)).height() > 0, timeout=2000)
    short = table.visualItemRect(table.topLevelItem(0)).height()
    assert table.visualItemRect(table.topLevelItem(1)).height() >= 2 * short
    center.close()


def test_each_affected_file_is_an_entry_of_its_own(shell, qapp) -> None:
    files = [
        f"movie-{i}.tif: Tether cannot read how this file stores its frames." for i in range(6)
    ]
    messages.post(shell.window, "Not added: 6 file(s), listed on the Import panel.", details=files)
    table = shell.messages_panel.table
    item = table.topLevelItem(table.topLevelItemCount() - 1)
    assert item.text(2) == "Not added: 6 file(s), listed on the Import panel."
    assert [item.child(i).text(2) for i in range(item.childCount())] == files
    assert item.isExpanded()
    # Copy of a selected entry gives its whole message, one line per file after it.
    item.child(3).setSelected(True)
    copied = shell.messages_panel.copy().splitlines()
    assert copied[0].endswith("WARNING Not added: 6 file(s), listed on the Import panel.")
    assert [line.split(" WARNING   - ", 1)[1] for line in copied[1:]] == files
    # The log has the same lines.
    logged = shell.messages.log_file.read_text(encoding="utf-8").splitlines()
    assert logged[-7:] == copied


def test_space_on_the_focused_dismiss_button_dismisses_and_does_not_curate(shell, qtbot) -> None:
    # The curation keys bind Space to accept; a focused push button keeps it (#832).
    from pyqtgraph.Qt import QtCore

    shell.set_section("curate")
    shell._status("Drop refused: drop one .tether project file at a time")
    button = shell.messages.dismiss_button
    qtbot.keyClick(button, QtCore.Qt.Key.Key_Space)
    assert shell.messages.sticky is None and button.isHidden()


# --- the focus after a button of the status bar hides (#2504) -----------------------------

_WARNING = "Drop refused: drop one .tether project file at a time"


@pytest.fixture
def curating(shell, qtbot, tmp_path):
    """A shown window in Curate and correct, with three molecules and the list in focus."""
    import numpy as np

    from _analysis_store import build_store_with_channels

    donor = np.random.default_rng(1).uniform(400.0, 800.0, size=(3, 12))
    project, keys = build_store_with_channels(tmp_path, donor, donor / 2, name="focus.tether")
    assert shell.load_project(project.path) is not None
    shell.window.resize(1400, 900)
    with qtbot.waitActive(shell.window):
        shell.window.show()
        shell.window.activateWindow()
    shell.molecule_list.setCurrentRow(1)
    shell.molecule_list.setFocus()
    return SimpleNamespace(shell=shell, project=project, keys=keys)


def _focus() -> object:
    from pyqtgraph.Qt import QtWidgets

    return QtWidgets.QApplication.focusWidget()


def _press_button(qtbot, button, way: str) -> None:
    """Click ``button``, or go to it with Tab from the focused control and press Space."""
    from pyqtgraph.Qt import QtCore

    if way == "click":
        qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        return
    for _step in range(200):
        qtbot.keyClick(_focus(), QtCore.Qt.Key.Key_Tab)
        if _focus() is button:
            break
    assert _focus() is button
    qtbot.keyClick(button, QtCore.Qt.Key.Key_Space)


@pytest.mark.parametrize("way", ["click", "tab"])
def test_a_status_bar_button_gives_the_focus_back_to_the_list(curating, qtbot, way) -> None:
    from pyqtgraph.Qt import QtCore

    shell, center = curating.shell, curating.shell.messages
    ran: list[str] = []
    shell._status(_WARNING)
    _press_button(qtbot, center.dismiss_button, way)
    assert center.sticky is None and center.dismiss_button.isHidden()
    assert _focus() is shell.molecule_list

    center.post("Exported a.csv", Level.INFO, action=("Copy name", lambda: ran.append("copy")))
    _press_button(qtbot, center.action_button, way)
    assert ran == ["copy"] and center.action_button.isHidden()
    assert _focus() is shell.molecule_list

    qtbot.keyClick(_focus(), QtCore.Qt.Key.Key_Space)
    assert curating.project.curation_label(curating.keys[1]) == 1
    assert shell.section == "curate"


def test_a_focused_show_warning_button_that_hides_gives_the_focus_back(curating) -> None:
    shell, center = curating.shell, curating.shell.messages
    shell._status(_WARNING)
    shell._status("Molecule mol-1 (2/3)")
    center.show_button.setFocus()
    shell._status(_WARNING)  # the latest line is a warning again, so there is none to show
    assert center.show_button.isHidden()
    assert _focus() is shell.molecule_list


def test_dismiss_gives_the_focus_back_to_the_search_box(curating, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    shell, box = curating.shell, curating.shell._molecule_view.go_to_field
    box.setFocus()
    shell._status(_WARNING)
    _press_button(qtbot, shell.messages.dismiss_button, "click")
    assert _focus() is box
    last = shell.controller.last
    qtbot.keyClick(_focus(), QtCore.Qt.Key.Key_Space)
    qtbot.keyClicks(_focus(), "mol")
    assert box.text() == " mol" and shell.controller.last == last


def test_dismiss_gives_the_focus_to_the_main_control_when_the_earlier_one_is_gone(
    curating, qtbot
) -> None:
    from pyqtgraph.Qt import QtWidgets, isQObjectAlive

    shell, dismiss = curating.shell, curating.shell.messages.dismiss_button

    def dismiss_after(control, change) -> None:
        control.show()
        control.setFocus()
        assert _focus() is control
        shell._status(_WARNING)
        dismiss.setFocus()
        change()
        _press_button(qtbot, dismiss, "click")
        assert dismiss.isHidden()

    field = QtWidgets.QLineEdit()
    shell._browser_panel.widget().layout().addWidget(field)
    dismiss_after(field, field.hide)
    assert _focus() is shell.molecule_list
    dismiss_after(field, lambda: field.setEnabled(False))
    assert _focus() is shell.molecule_list
    field.setEnabled(True)
    dismiss_after(field, lambda: _delete(field))
    assert not isQObjectAlive(field) and _focus() is shell.molecule_list

    # Behind another tab Qt moves a dock out of the window, and still calls it visible.
    review = shell._factor_review_dock
    inside = QtWidgets.QLineEdit(review)
    review.raise_()
    qtbot.waitUntil(lambda: review.geometry().right() > 0, timeout=5000)
    dismiss_after(inside, shell._browser_dock.raise_)
    assert _focus() is shell.molecule_list

    # With the list behind that tab, the trace view of the page is next.
    dismiss_after(shell.molecule_list, review.raise_)
    assert shell.section_page("curate").isAncestorOf(_focus())

    # A section with no molecule list: the first control of its page.
    dismiss_after(shell.molecule_list, lambda: shell.set_section("analyze"))
    assert shell.section_page("analyze").isAncestorOf(_focus())


def _delete(widget) -> None:
    from pyqtgraph.Qt import QtCore

    widget.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(widget, QtCore.QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("used", ["", "key", "click", "click in a table"])
def test_dismiss_gives_the_focus_back_to_a_control_in_a_floating_dock(
    curating, qtbot, used
) -> None:
    """The click makes the main window active first, which moves the focus to its last control."""
    from pyqtgraph import GraphicsLayoutWidget
    from pyqtgraph.Qt import QtCore, QtWidgets

    shell = curating.shell
    # The plots, which a click on the trace view gives the focus to. They pass the click on to
    # their parent, and a table does not.
    last = shell.trace_dock.widget.findChild(GraphicsLayoutWidget)
    if used == "click in a table":
        shell.messages_dock.show()
        last = shell.messages_panel.table
    shell._browser_dock.setFloating(True)
    box = shell._molecule_view.go_to_field
    floating = box.window()
    assert floating is not shell.window
    shell.window.activateWindow()
    last.setFocus()
    qtbot.waitUntil(lambda: _focus() is last, timeout=5000)
    floating.activateWindow()
    box.setFocus()
    qtbot.waitUntil(lambda: _focus() is box, timeout=5000)
    shell._status(_WARNING)

    shell.window.activateWindow()
    qtbot.waitUntil(lambda: _focus() is last, timeout=5000)
    if used == "key":
        qtbot.keyClick(last, QtCore.Qt.Key.Key_Space)  # a curation key
    elif used:
        qtbot.mouseClick(last.viewport(), QtCore.Qt.MouseButton.LeftButton)
    _press_button(qtbot, shell.messages.dismiss_button, "click")
    if used:  # the person was at that control, after all
        assert _focus() is last
        return
    qtbot.waitUntil(lambda: QtWidgets.QApplication.activeWindow() is floating, timeout=5000)
    assert _focus() is box


@pytest.mark.parametrize("active", ["before the click", "after the click"])
def test_a_desktop_that_keeps_a_floating_dock_inactive_leaves_the_keys_here(
    curating, qtbot, monkeypatch, active
) -> None:
    """Sway refuses by default to activate a window that asks for it."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    shell, box = curating.shell, curating.shell._molecule_view.go_to_field
    shell._browser_dock.setFloating(True)
    floating = box.window()
    floating.activateWindow()
    box.setFocus()
    qtbot.waitUntil(lambda: _focus() is box, timeout=5000)
    shell._status(_WARNING)
    asked: list[bool] = []
    monkeypatch.setattr(floating, "activateWindow", lambda: asked.append(True))

    def main_is_active() -> bool:
        return QtWidgets.QApplication.activeWindow() is shell.window

    shell.window.activateWindow()
    if active == "before the click":
        qtbot.waitUntil(main_is_active, timeout=5000)
    _press_button(qtbot, shell.messages.dismiss_button, "click")
    qtbot.waitUntil(main_is_active, timeout=5000)
    assert asked == [True] and _focus().window() is shell.window
    qtbot.keyClick(_focus(), QtCore.Qt.Key.Key_Space)
    assert curating.project.curation_label(curating.keys[1]) == 1
    assert shell.section == "curate"


def test_a_line_that_hides_a_button_takes_no_focus_from_a_floating_dock(curating, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    shell, center = curating.shell, curating.shell.messages
    shell._browser_dock.setFloating(True)
    box = shell._molecule_view.go_to_field
    earlier = shell.trace_dock.widget
    earlier.setFocus()
    center.post("Exported a.csv", Level.INFO, action=("Open folder", lambda: None))
    center.action_button.setFocus()
    box.window().activateWindow()
    box.setFocus()
    qtbot.waitUntil(
        lambda: QtWidgets.QApplication.activeWindow() is box.window() and _focus() is box,
        timeout=5000,
    )
    assert shell.window.focusWidget() is center.action_button  # for when the window is next used
    shell._status("Molecule mol-1 (2/3)")
    assert center.action_button.isHidden() and _focus() is box
    shell.window.activateWindow()
    qtbot.waitUntil(lambda: _focus() is not box, timeout=5000)
    # The control of this window that had the focus before the button, not the section bar.
    assert _focus() is earlier


def test_a_closed_dialog_is_not_the_control_to_go_back_to(curating, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    shell, dismiss = curating.shell, curating.shell.messages.dismiss_button
    box = shell._molecule_view.go_to_field
    box.setFocus()
    shell._status(_WARNING)
    dismiss.setFocus()
    dialog = QtWidgets.QDialog(shell.window)
    field = QtWidgets.QLineEdit(dialog)
    dialog.show()
    dialog.activateWindow()
    field.setFocus()
    qtbot.waitUntil(lambda: _focus() is field, timeout=5000)
    shell.window.activateWindow()
    qtbot.waitUntil(lambda: _focus() is dismiss, timeout=5000)
    _press_button(qtbot, dismiss, "click")
    assert _focus() is box
    dialog.close()


def test_a_cleared_status_bar_shows_the_held_warning_again(shell, qtbot) -> None:
    # A menu's status tip clears the bar when the pointer leaves an item.
    bar = shell.window.statusBar()
    shell._status("Drop refused: drop one .tether project file at a time")
    bar.clearMessage()
    qtbot.waitUntil(lambda: bar.currentMessage() != "", timeout=2000)
    assert bar.currentMessage() == "Drop refused: drop one .tether project file at a time"


def test_an_explicit_level_wins_over_the_text(shell) -> None:
    shell._status("Something odd", Level.WARNING)
    assert shell.messages.sticky.text == "Something odd"


def test_the_messages_go_to_a_rotating_log_file(shell, monkeypatch) -> None:
    log = shell.messages.log_file
    assert log is not None and log.parent == messages.log_folder_path()
    shell._status("Opened <C:\\data\\a.tether> — 3 molecule(s)")
    shell._status("Idealize failed for m0: boom")
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[-2].endswith(" INFO Opened <C:\\data\\a.tether> — 3 molecule(s)")
    assert lines[-1].endswith(" ERROR Idealize failed for m0: boom")
    # Help -> Open log folder shows now that the folder exists.
    from tether.gui import about

    assert about.log_folder() == log.parent
    shell.help_menu.aboutToShow.emit()
    assert shell._act_log_folder.isVisible()
    # The handler rotates: past its size the file moves to tether.log.1.
    monkeypatch.setattr(shell.messages._log, "maxBytes", 200)
    for index in range(10):
        shell._status(f"Molecule mol-{index} (1/10)")
    assert (log.parent / f"{messages.LOG_FILE_NAME}.1").is_file()
    assert log.stat().st_size <= 400


def test_a_message_with_a_line_break_is_one_line_in_the_log_and_the_copy(shell) -> None:
    log = shell.messages.log_file
    assert log is not None
    shell._status("Idealize failed for m0: sidecar said\nTraceback (most recent call last)")
    line = shell.messages.latest.as_text()
    assert "\n" not in line
    assert line.endswith(
        " ERROR Idealize failed for m0: sidecar said Traceback (most recent call last)"
    )
    assert log.read_text(encoding="utf-8").splitlines()[-1] == line


def test_a_path_the_file_system_cannot_decode_is_escaped_and_the_log_stays_on(shell) -> None:
    log = shell.messages.log_file
    assert log is not None
    # os.fsdecode gives a byte that does not decode a lone surrogate (Linux, macOS).
    shell._status("Opened /data/data\udce9.tether — 1 molecule(s)")
    shell._status("Closed a.tether")
    assert shell.messages.log_file == log
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[-2].endswith(" INFO Opened /data/data\\udce9.tether — 1 molecule(s)")
    assert lines[-1].endswith(" INFO Closed a.tether")


def test_a_log_that_cannot_be_written_does_not_stop_the_messages(qapp, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtWidgets

    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    center = messages.MessageCenter(window, log_folder=blocker / "logs")
    center.post("Closed a.tether")
    assert center.log_file is None
    assert [m.text for m in center.history] == ["Closed a.tether"]
    messages.post(window, "Could not save the answer.")
    assert center.sticky is not None and center.sticky.level is Level.ERROR
    center.close()
    # After close the window's status bar still takes a message.
    messages.post(window, "Closed b.tether")
    assert window.statusBar().currentMessage() == "Closed b.tether"


# --- progress and cancel of a background task ---------------------------------------------


def test_a_running_task_shows_its_name_progress_and_cancel(shell, qtbot) -> None:
    from tether.gui.tasks import TaskCancelled, TaskState

    busy = shell.busy_indicator
    reported = threading.Event()
    outcomes = []

    def work(*, cancel, progress):
        progress.report(1, 4)
        reported.set()
        while not cancel.cancelled:
            threading.Event().wait(0.01)
        raise TaskCancelled

    task = shell._tasks.start(
        work,
        label="Exporting 4 molecules",
        on_finished=outcomes.append,
        cancellable=True,
        reports_progress=True,
    )
    assert task is not None
    try:
        assert busy.label.text() == "Exporting 4 molecules"
        assert not busy.cancel_button.isHidden()
        reported.wait(timeout=5)
        qtbot.waitUntil(lambda: not busy.progress_row.isHidden(), timeout=3000)
        assert busy.progress_row.value() == 25 and busy.mark.isHidden()
        busy.cancel_button.click()
        assert not busy.cancel_button.isEnabled()
        qtbot.waitUntil(lambda: bool(outcomes), timeout=5000)
    finally:
        task.cancel()  # a failed assertion above must not leave the worker looping
    assert outcomes[0].state is TaskState.CANCELLED
    assert not busy.is_running() and busy.cancel_button.isHidden()
    assert busy.progress_row.isHidden() and not busy.mark.isHidden()


def test_a_task_that_cannot_be_cancelled_offers_no_cancel(shell, qtbot) -> None:
    gate = threading.Event()
    outcomes = []
    shell._tasks.start(gate.wait, 5, label="Idealizing mol-0", on_finished=outcomes.append)
    assert shell.busy_indicator.is_running()
    assert shell.busy_indicator.cancel_button.isHidden()
    assert shell._tasks.cancel() is False
    gate.set()
    qtbot.waitUntil(lambda: bool(outcomes), timeout=5000)


def test_a_log_that_fails_later_keeps_the_window_routed(qapp, qtbot, tmp_path, monkeypatch) -> None:
    # Codex review on PR #1274: a write that fails after the log opened (a full disk) turns
    # the log off, and code that holds only the window still reaches the panel and the
    # sticky status line.
    from pyqtgraph.Qt import QtWidgets

    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    center = messages.MessageCenter(window, log_folder=tmp_path / "logs")
    center.post("Closed a.tether")
    assert center.log_file is not None

    def disk_full(_record):
        raise OSError("No space left on device")

    monkeypatch.setattr(center._log, "shouldRollover", disk_full)
    center.post("Closed b.tether")
    assert center.log_file is None
    messages.post(window, "Could not save the answer.")
    assert center.latest.text == "Could not save the answer."
    assert center.sticky is not None and center.sticky.level is Level.ERROR
    center.close()


def test_a_log_whose_close_fails_too_still_delivers_the_message(qapp, qtbot, tmp_path) -> None:
    # Codex review on PR #1274: on a full disk the flush inside close() fails again; that
    # must not escape post() or keep the message from the panel.
    from pyqtgraph.Qt import QtWidgets

    class FullDisk:
        def write(self, _text):
            return None

        def flush(self):
            raise OSError("No space left on device")

        def close(self):
            self.flush()

    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    center = messages.MessageCenter(window, log_folder=tmp_path / "logs")
    center.post("Closed a.tether")
    center._log.stream = FullDisk()
    received = []
    center.subscribe(received.append)
    center.post("Closed b.tether")
    assert center.log_file is None
    assert [m.text for m in received] == ["Closed b.tether"]
    center.close()


def test_add_movies_lists_each_refused_file_in_the_panel(qapp, qtbot, tmp_path) -> None:
    # The six-movie refusal of #1925: the status line is short, the panel has every file.
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.import_page import ImportPage

    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    center = messages.MessageCenter(window, log_folder=None)
    panel = messages.MessagesPanel(center)
    lines: list[str] = []
    page = ImportPage(status=lines.append, window=window)
    qtbot.addWidget(page.widget)
    junk = []
    for i in range(6):
        path = tmp_path / f"junk-{i}.tif"
        path.write_bytes(b"not a movie")
        junk.append(path)
    try:
        assert page.add_movies(junk)
        qtbot.waitUntil(lambda: not page.busy, timeout=10_000)
        assert center.latest.text == "Not added: 6 file(s), listed on the Import panel."
        # The window's center took the line with its entries; the callback, only the "Reading" one.
        assert lines == ["Reading 6 movie(s)…"]
        table = panel.table
        item = table.topLevelItem(table.topLevelItemCount() - 1)
        entries = [item.child(i).text(2) for i in range(item.childCount())]
        assert len(entries) == 6
        assert [e.split(":", 1)[0] for e in entries] == [p.name for p in junk]
    finally:
        page.close()
        center.close()


# --- refusals and empty states (#1924) -----------------------------------------------------

_REFUSAL = RefusalMessage(
    "No traces like mol-1 in its movie",
    "the project has no feature values",
    "press Compute now to compute them",
    details=("no /features/table in a.tether (run compute_features first)",),
)


def _log_text(shell) -> str:
    return shell.messages.log_file.read_text(encoding="utf-8")


def test_a_refusal_says_what_why_and_what_to_do() -> None:
    assert _REFUSAL.text.splitlines() == [
        "No traces like mol-1 in its movie.",
        "Why: the project has no feature values.",
        "What to do: press Compute now to compute them.",
    ]
    assert _REFUSAL.line == (
        "No traces like mol-1 in its movie. The project has no feature values. "
        "Press Compute now to compute them."
    )
    assert "compute_features" not in _REFUSAL.text + _REFUSAL.line
    for parts in (("", "b", "c"), ("a", " ", "c"), ("a", "b", "")):
        with pytest.raises(ValueError, match="what to do next"):
            RefusalMessage(*parts)


def test_an_inline_refusal_shows_on_the_page_and_is_logged_whole_once(shell) -> None:
    from pyqtgraph.Qt import QtWidgets

    # A label of a dialog: the log is that of the window the dialog belongs to.
    dialog = QtWidgets.QDialog(shell.window)
    label = QtWidgets.QLabel(dialog)
    before = len(shell.messages.history)
    for _again in range(2):
        assert show_refusal(_REFUSAL, Place.INLINE, label) is None
    assert label.text() == _REFUSAL.text and label.wordWrap()
    assert len(shell.messages.history) == before  # the status bar and the panel keep theirs
    log = _log_text(shell)
    assert log.count(_REFUSAL.line) == 1 and log.count(_REFUSAL.details[0]) == 1
    # With no window there is no log, and the page still shows it.
    alone = QtWidgets.QLabel()
    show_refusal(_REFUSAL, Place.INLINE, alone)
    assert alone.text() == _REFUSAL.text


def test_a_banner_refusal_is_held_in_the_status_bar_with_its_details(shell) -> None:
    show_refusal(_REFUSAL, Place.BANNER, shell.window, source="Find similar")
    message = shell.messages.sticky
    assert message is shell.messages.latest and message.level is Level.WARNING
    assert message.text == f"Find similar: {_REFUSAL.line}"
    assert message.details == _REFUSAL.details
    assert _REFUSAL.details[0] in _log_text(shell)
    shell.messages.acknowledge()
    show_refusal(_REFUSAL, Place.BANNER, shell.window, level=Level.INFO)
    assert shell.messages.latest.text == _REFUSAL.line and shell.messages.sticky is None


def test_a_dialog_refusal_shows_the_cause_under_its_details(shell, qtbot) -> None:
    box = show_refusal(_REFUSAL, Place.DIALOG, shell.window)
    try:
        assert box.isVisible()  # open, and the call did not wait for it
        assert box.text() == "No traces like mol-1 in its movie."
        assert box.informativeText() == _REFUSAL.reason
        assert box.detailedText() == _REFUSAL.details[0]
        assert "compute_features" not in box.text() + box.informativeText()
        assert _REFUSAL.line in _log_text(shell)
    finally:
        box.close()


def test_an_empty_state_is_a_line_and_at_most_one_action(qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    pressed: list[int] = []
    empty = EmptyState("Traces", ("Compute now", lambda: pressed.append(1)), takes_focus=False)
    qtbot.addWidget(empty.widget)
    assert empty.text is None and empty.widget.isHidden()
    empty.show("No traces yet.")
    assert empty.text == "No traces yet."
    assert [b.text() for b in empty.widget.findChildren(QtWidgets.QPushButton)] == ["Compute now"]
    assert empty.button.accessibleName() == "Compute now"
    assert empty.button.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus
    empty.button.click()
    assert pressed == [1]
    empty.show("Nothing to compute.", offer=False)
    assert empty.button.isHidden()
    empty.hide()
    assert empty.text is None
    plain = EmptyState("Stages")
    qtbot.addWidget(plain.widget)
    plain.show("No preview has run.")
    assert plain.button is None and plain.text == "No preview has run."


# --- the four messages the issue names ------------------------------------------------------


def test_the_extraction_page_says_that_no_preview_has_run(qtbot) -> None:
    from tether.gui.extraction import NO_PREVIEW_TEXT, ExtractionSection

    section = ExtractionSection(status=lambda _text: None, open_project=lambda path: path)
    qtbot.addWidget(section.widget)
    try:
        empty = section._no_preview
        assert empty.text == NO_PREVIEW_TEXT and empty.button is None
        # A preview that ran takes its place, whatever its stages gave.
        section._show_stages(SimpleNamespace(stage=lambda _name: None))
        assert empty.text is None
        section._show_stages(None)
        assert empty.text == NO_PREVIEW_TEXT
    finally:
        section.close()


def test_the_retrain_refusal_names_the_button_and_logs_the_cause(shell, qtbot, tmp_path) -> None:
    """The Ranker says "press Compute now", not the name of a function (#2142)."""
    from test_services_ranking import ranked_store

    project, _ = ranked_store(tmp_path, features=False)
    assert shell.load_project(project.path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20_000)
    assert shell.finish_movie()
    assert not shell.retrain_model()
    said = (
        "Retrain unavailable: the project has no feature values; press Compute now to compute them."
    )
    assert shell.ranker_panel.offer_text == said
    message = shell.messages.latest
    assert message.text == f"Ranker: {said}" and message.level is Level.WARNING
    assert "compute_features" in message.details[0] and message.details[0] in _log_text(shell)


def test_a_retrain_refused_for_the_values_shows_compute_now(shell, qtbot, tmp_path) -> None:
    """The values were there at the open; a window edit since took them away (#2142)."""
    from test_services_ranking import ranked_store

    project, _ = ranked_store(tmp_path)
    assert shell.load_project(project.path) is not None
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20_000)
    panel = shell.ranker_panel
    assert panel.missing_text is None and panel.button("compute").isHidden()
    shell._nudge_window(1, -1)
    assert shell.finish_movie()
    assert not shell.retrain_model()
    assert panel.offer_text.endswith("press Compute now to compute them.")
    assert not panel.button("compute").isHidden()
    assert panel.missing_text.startswith("The project has no feature values yet.")
    panel.button("compute").click()
    qtbot.waitUntil(lambda: not shell.feature_values_busy, timeout=20_000)
    qtbot.waitUntil(lambda: not shell.ranker_busy, timeout=20_000)
    assert panel.missing_text is None and panel.button("compute").isHidden()


@pytest.mark.parametrize(
    ("state", "words"),
    [
        ("CALIBRATION_BLOCKED", "The corrections are blocked, so corrected analysis waits."),
        ("BLEEDTHROUGH_REQUIRED", "There is no valid leakage factor α yet."),
    ],
)
def test_the_correction_banner_and_summary_name_no_state(state, words) -> None:
    from tether.gui.corrections import failure_banner_text, summary_fields
    from tether.project.correct import CorrectionSummary
    from tether.services.corrections import CorrectionFailure, CorrectionPassResult

    text = failure_banner_text(CorrectionFailure(state, ("a",), False, ""))
    assert words in text and _CAPITALS.search(text) is None
    summary = SimpleNamespace(**dict.fromkeys(CorrectionSummary.__dataclass_fields__, 0))
    shown = dict(summary_fields(CorrectionPassResult(summary, state)))["Correction state"]
    assert " " in shown and _CAPITALS.search(shown) is None


def test_the_import_refusal_has_the_readers_words_in_its_details_only() -> None:
    from tether.gui.import_page import Refusal, refusal_text

    cause = "/data/a.tif is not memory-mappable; (the reference movie format, PRD Appendix A)."
    message = refusal_text(0, [Refusal("a.tif", "a.tif: Tether cannot read it.", cause, True)])
    assert isinstance(message, RefusalMessage) and message.details == (cause,)
    what, why, todo = message.text.split("\nWhy: ")[0], message.why, message.todo
    assert what == "1 file(s) not added:\n• a.tif: Tether cannot read it."
    assert "memory-mappable" not in message.text and "PRD" not in message.text
    assert why.startswith("Tether reads a movie in place") and todo.startswith("open a.tif in Fiji")


def test_the_sidecar_refusal_names_no_variable_and_logs_the_cause(shell) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.idealize_project import IdealizeProjectDialog
    from tether.services.idealize import FitFacts

    cause = "no sidecar interpreter: pass sidecar_python= or set TETHER_SIDECAR_PYTHON"
    facts = FitFacts(
        conditions=("A",), accepted={None: 1, "A": 1}, models={}, sidecar_problem=cause
    )
    dialog = IdealizeProjectDialog(facts, parent=shell.window)
    label = dialog.dialog.findChild(QtWidgets.QLabel, "idealize-project-reason")
    what, why, todo = label.text().splitlines()
    assert what.startswith("Tether cannot find the sidecar")
    assert why.startswith("Why: ") and todo.startswith("What to do: choose its Python with Locate…")
    assert "TETHER_" not in label.text() and "sidecar_python" not in label.text()
    assert cause in _log_text(shell)
    dialog.dialog.close()


# --- no developer word in a message of the window --------------------------------------------

_GUI = Path(messages.__file__).parent

#: Names that no string of the window may hold, whatever the string is for.
_NAMES = re.compile(r"compute_features|sidecar_python=|PRD Appendix")
#: A name in capitals with an underscore, such as an environment variable or a state name.
_CAPITALS = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")

#: The messages that still name one: none since #2142. Add none.
_STILL_NAMED: set[tuple[str, str]] = set()
#: Strings with a space that are not messages: an error for a caller, and a script.
_NOT_SHOWN = {("curation.py", "ASSIGN_CATEGORY"), ("curation.py", "CLEAR_CATEGORY")}
_NOT_SHOWN |= {("update_handoff.py", "TETHER_LNK")}


def _strings(source: str) -> list[str]:
    """Every string of a module but its docstrings; an f-string is one, a value in it ``{}``."""
    tree = ast.parse(source)
    skipped: set[int] = set()
    found = []
    for node in ast.walk(tree):  # a parent comes before its children
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            skipped.add(id(node.value))
        elif isinstance(node, ast.JoinedStr):
            parts = [v for v in node.values if isinstance(v, ast.Constant)]
            skipped.update(id(v) for v in parts)
            found.append(
                "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values)
            )
        elif isinstance(getattr(node, "value", None), str) and id(node) not in skipped:
            found.append(node.value)
    return found


def _developer_words(source: str) -> set[str]:
    """The developer words in the strings of a module that a user can read.

    A name in capitals counts only in a string with a space: a string that is a name alone is
    a key, a state or an environment variable that the code compares, not a message.
    """
    words: set[str] = set()
    for text in _strings(source):
        words.update(_NAMES.findall(text))
        if re.search(r"\s", text.strip()):
            words.update(_CAPITALS.findall(text))
    return words


def test_the_check_finds_a_developer_word_in_a_message() -> None:
    for bad, word in (
        ('x = "no values (run compute_features on it)"', "compute_features"),
        ('x = f"{y}: pass sidecar_python= or set TETHER_{z}"', "sidecar_python="),
        ('x = f"{y}: set TETHER_SIDECAR_PYTHON"', "TETHER_SIDECAR_PYTHON"),
        ('x = "the movie format, " "PRD Appendix A"', "PRD Appendix"),
    ):
        assert word in _developer_words(bad), bad
    good = '"""Run compute_features (PRD Appendix A)."""\n__all__ = ["LOG_DIR_ENV"]\nx = "Press OK"'
    assert _developer_words(good) == set()


def test_no_message_of_the_window_names_a_developer_word() -> None:
    found = {
        (path.relative_to(_GUI).as_posix(), word)
        for path in sorted(_GUI.rglob("*.py"))
        for word in _developer_words(path.read_text(encoding="utf-8"))
    }
    allowed = _STILL_NAMED | _NOT_SHOWN
    assert found - allowed == set(), "say it in the user's words (rule 11 of the writing guide)"
    assert allowed - found == set(), "converted: remove the entry"
