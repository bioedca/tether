# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The start page offers every way into the application (#1929).

Each acceptance criterion of #1929 is a test here or in ``tests/test_shell_basics.py``: the
page's entries, each with a label and one line that says what it does, reached by Tab and
activated by Enter or Space; the recent list and its one line when it is empty; and the
sample-data entry, which shows only when the shell hands the page that action (#665).

All ``@pytest.mark.gui`` and headless. The page is built on its own where only the page is
under test, and inside a real :class:`TetherShell` where the keys are, since the shell's
event filter is what lets a focused button keep Enter (#832). Nothing here is a scientific
oracle.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

pytestmark = [pytest.mark.gui, _needs_qt]

#: The entries #1929 names, in the order the page shows them, without the sample data.
_ENTRIES = (
    "New project from a movie",
    "Import existing analysis",
    "Open project…",
    "Read the tutorial",
)
#: Set to the literal ``1`` by the required CI ``test`` job (#855); see ``_activate``.
_REQUIRE_ACTIVATION_ENV = "TETHER_REQUIRE_WINDOW_ACTIVATION"


def _page(qtbot, **overrides):
    from tether.gui.start_page import StartPage

    calls: list[object] = []
    kwargs = {
        "on_open": lambda: calls.append("open"),
        "on_tutorial": lambda: calls.append("tutorial"),
        "on_new_from_movie": lambda: calls.append("new"),
        "on_import": lambda: calls.append("import"),
        "on_open_recent": calls.append,
    }
    kwargs.update(overrides)
    page = StartPage(**kwargs)
    qtbot.addWidget(page.widget)
    return page, calls


def _label(button) -> str:
    return button.text().replace("&", "")


# --- the entries --------------------------------------------------------------------------


def test_each_entry_has_a_label_and_a_line_that_says_what_it_does(qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    page, _calls = _page(qtbot)
    page.widget.resize(900, 900)
    page.widget.show()
    qtbot.waitExposed(page.widget)
    entries = page.entries()
    assert [_label(button) for button, _text in entries] == list(_ENTRIES)
    shown = {
        label.text() for label in page.widget.findChildren(QtWidgets.QLabel) if label.isVisible()
    }
    for button, text in entries:
        assert button.isVisible()
        assert text  # one line, and on screen under its button
        assert "\n" not in text
        assert text in shown
        assert button.accessibleDescription() == text


def test_each_entry_calls_its_action(qtbot) -> None:
    page, calls = _page(qtbot, on_sample_data=lambda: calls.append("sample"))
    for button, _text in page.entries():
        button.click()
    assert calls == ["new", "import", "open", "sample", "tutorial"]


# --- open sample data (#665) --------------------------------------------------------------


def test_without_the_sample_data_action_the_page_shows_no_sample_control(qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    page, _calls = _page(qtbot)
    assert page.sample_button is None
    texts = [_label(b) for b in page.widget.findChildren(QtWidgets.QPushButton)]
    texts += [label.text() for label in page.widget.findChildren(QtWidgets.QLabel)]
    assert not any("sample" in text.lower() for text in texts)


def test_with_the_sample_data_action_its_entry_sits_before_the_tutorial(qtbot) -> None:
    page, calls = _page(qtbot, on_sample_data=lambda: calls.append("sample"))
    labels = [_label(button) for button, _text in page.entries()]
    assert labels == [*_ENTRIES[:3], "Open sample data", _ENTRIES[3]]
    page.sample_button.click()
    assert calls == ["sample"]


# --- the recent list ----------------------------------------------------------------------


def test_an_empty_recent_list_says_so_in_one_line(qtbot) -> None:
    from tether.gui.start_page import NO_RECENT

    page, _calls = _page(qtbot)
    page.widget.show()
    page.set_recent_projects([])
    assert page.recent_buttons == ()
    assert page.no_recent_label.text() == NO_RECENT
    assert "\n" not in NO_RECENT
    assert page.no_recent_label.isVisible()


def test_the_recent_list_opens_a_project_and_shows_a_missing_one_disabled(qtbot, tmp_path) -> None:
    page, calls = _page(qtbot)
    page.widget.show()
    here = tmp_path / "here.tether"
    here.write_bytes(b"")
    gone = tmp_path / "gone.tether"
    page.set_recent_projects([here, gone])
    first, second = page.recent_buttons
    assert not page.no_recent_label.isVisible()
    assert _label(first) == "here.tether"
    assert first.isEnabled()
    assert first.toolTip() == str(here)
    assert str(gone) in second.text()
    assert "(missing)" in second.text()
    assert not second.isEnabled()
    first.click()
    assert calls == [here]
    # Filled again, the list keeps no button of the last fill.
    page.set_recent_projects([])
    assert page.recent_buttons == ()
    assert page.no_recent_label.isVisible()


def test_the_recent_list_is_read_again_each_time_the_page_shows(qtbot, tmp_path) -> None:
    listed: list[Path] = []
    page, _calls = _page(qtbot, recent_projects=lambda: list(listed))
    page.widget.show()
    qtbot.waitExposed(page.widget)
    assert page.recent_buttons == ()
    back = tmp_path / "back.tether"
    listed.append(back)  # listed while its file is missing, as File -> Open recent may be
    page.widget.hide()
    page.widget.show()
    (button,) = page.recent_buttons
    assert not button.isEnabled()
    back.write_bytes(b"")  # the file comes back
    page.widget.hide()
    page.widget.show()
    (button,) = page.recent_buttons
    assert button.isEnabled()
    assert button.text() == "back.tether"


def test_an_ampersand_in_a_project_name_is_shown_not_taken_as_a_mnemonic(qtbot, tmp_path) -> None:
    page, _calls = _page(qtbot)
    path = tmp_path / "a&b.tether"
    path.write_bytes(b"")
    page.set_recent_projects([path])
    (button,) = page.recent_buttons
    assert button.text() == "a&&b.tether"


# --- the keys, in the real shell ----------------------------------------------------------


@pytest.fixture
def shell(qapp, qtbot, tmp_path):
    from tether.gui import preferences
    from tether.gui.shell import TetherShell

    prefs = tmp_path / "preferences.json"
    recent = tmp_path / "recent.tether"
    recent.write_bytes(b"")
    preferences.add_recent_project(recent, prefs)
    s = TetherShell(preferences_file=prefs)
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _activate(shell, qtbot) -> None:
    """Show and activate the window, for a test that sends real keys (see #855)."""
    from pyqtgraph.Qt import QtWidgets

    shell.show()
    qtbot.waitExposed(shell.window)
    shell.window.activateWindow()
    try:
        qtbot.waitUntil(lambda: QtWidgets.QApplication.activeWindow() is shell.window, timeout=2000)
    except qtbot.TimeoutError:
        if os.environ.get(_REQUIRE_ACTIVATION_ENV) == "1":
            pytest.fail(
                f"{_REQUIRE_ACTIVATION_ENV}=1 but the platform plugin did not activate the window",
                pytrace=False,
            )
        pytest.skip("the platform plugin did not activate the window")


def _stub_actions(shell, monkeypatch) -> list[str]:
    """Replace what each entry does with a record, so nothing leaves the test."""
    pressed: list[str] = []
    monkeypatch.setattr(shell, "new_project_from_movie", lambda: pressed.append("new"))
    monkeypatch.setattr(shell, "import_deeplasi_bundle", lambda: pressed.append("import"))
    monkeypatch.setattr(shell, "_open_project_dialog", lambda: pressed.append("open"))
    monkeypatch.setattr(shell, "load_project", lambda path: pressed.append(Path(path).name))
    monkeypatch.setattr("tether.gui.about.open_external", lambda url: pressed.append("tutorial"))
    return pressed


def test_back_on_the_start_page_the_list_has_a_project_opened_meanwhile(
    shell, qtbot, tmp_path
) -> None:
    from tether.gui import preferences
    from tether.gui.shell import CURATE_SECTION, PREPARE_SECTION

    shell.show()
    qtbot.waitExposed(shell.window)
    assert [b.text() for b in shell.start_page.recent_buttons] == ["recent.tether"]
    shell.set_section(PREPARE_SECTION)
    other = tmp_path / "other.tether"
    other.write_bytes(b"")
    # Another window of Tether opens a project, so File -> Open recent lists it first.
    preferences.add_recent_project(other, shell.preferences_file)
    shell.set_section(CURATE_SECTION)
    assert shell.start_page_visible
    assert [b.text() for b in shell.start_page.recent_buttons] == [
        "other.tether",
        "recent.tether",
    ]


def test_tab_reaches_every_entry_in_order(shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    page = shell.start_page
    assert shell.start_page_visible
    _activate(shell, qtbot)
    expected = [button for button, _text in page.entries()]
    expected[3:3] = list(page.recent_buttons)  # the recent list follows Open project…
    assert len(page.recent_buttons) == 1
    expected[0].setFocus()
    qtbot.waitUntil(lambda: expected[0].hasFocus())
    reached = [QtWidgets.QApplication.focusWidget()]
    for _ in expected[1:]:
        qtbot.keyClick(reached[-1], QtCore.Qt.Key.Key_Tab)
        reached.append(QtWidgets.QApplication.focusWidget())
    assert reached == expected


def test_each_entry_shows_the_keyboard_focus_in_each_theme(qtbot, tmp_path) -> None:
    """**Open project…** is the default button and a recent entry is flat (#2510)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui import theme

    theme.install()
    recent = tmp_path / "recent.tether"
    recent.write_bytes(b"")
    page, calls = _page(qtbot, recent_projects=lambda: [recent])
    page.widget.resize(900, 900)
    page.widget.show()
    page.widget.activateWindow()
    QtWidgets.QApplication.processEvents()  # the recent list, made at the show, gets its place
    (entry,) = page.recent_buttons
    buttons = [button for button, _text in page.entries()]
    buttons[3:3] = [entry]
    plain = QtWidgets.QPushButton(entry.text(), page.widget)
    plain.setFlat(True)
    plain.hide()

    def pictures():
        return [button.grab().toImage() for button in buttons]

    for name in theme.THEME_NAMES:
        # theme.set_mode would restyle each widget that earlier tests left: seconds a call.
        for button in (*buttons, plain):
            button.setPalette(theme._palette(theme.theme(name)))
        page.widget.setFocus()
        qtbot.waitUntil(lambda: not any(button.hasFocus() for button in buttons))
        sizes, without = [button.size() for button in buttons], pictures()
        plain.resize(entry.size())
        assert without[3] == plain.grab().toImage(), name  # no focus: a flat button of Qt
        buttons[0].setFocus(QtCore.Qt.FocusReason.TabFocusReason)
        qtbot.waitUntil(buttons[0].hasFocus)
        for before, button, picture in zip(buttons, buttons[1:], without[1:], strict=False):
            qtbot.keyClick(before, QtCore.Qt.Key.Key_Tab)
            assert button.hasFocus()
            assert button.grab().toImage() != picture, (name, button.text())
        assert [button.size() for button in buttons] == sizes
    # A click gives the focus too, but Qt marks only a focus that the keyboard moved.
    qtbot.mouseClick(entry, QtCore.Qt.MouseButton.LeftButton)
    assert calls == [recent] and entry.hasFocus()
    assert entry.grab().toImage() == without[3]
    page.close()


@pytest.mark.parametrize("key", ["Key_Space", "Key_Return", "Key_Enter"])
def test_a_focused_entry_activates_on_enter_or_space(shell, qtbot, monkeypatch, key) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import CurationController

    page = shell.start_page
    pressed = _stub_actions(shell, monkeypatch)
    dispatched: list[object] = []
    monkeypatch.setattr(
        CurationController, "dispatch", lambda self, command: dispatched.append(command)
    )
    _activate(shell, qtbot)
    buttons = [button for button, _text in page.entries()]
    buttons[3:3] = list(page.recent_buttons)
    for button in buttons:
        button.setFocus()
        qtbot.keyClick(button, getattr(QtCore.Qt.Key, key))
    assert pressed == ["new", "import", "open", "recent.tether", "tutorial"]
    assert dispatched == []


def test_the_height_of_the_page_leaves_no_layout_item_to_the_garbage_collector(qtbot) -> None:
    """PySide6 would delete such an item while the layout still uses it (#2749)."""
    import gc

    from pyqtgraph.Qt import QtWidgets

    page, _calls = _page(qtbot)
    outer = page.widget.layout()
    height = page.whole_height()
    # A layout refers to the Python object of each item that was read from it.
    assert not [o for o in gc.get_referents(outer) if isinstance(o, QtWidgets.QSpacerItem)]
    # The entries start where the page says: under the top margin and the space of the art.
    (scroll,) = page.widget.findChildren(QtWidgets.QScrollArea)
    outer.activate()
    below = outer.spacing() + outer.contentsMargins().bottom()
    assert height == scroll.y() + scroll.widget().sizeHint().height() + below
