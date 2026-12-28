# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ring of a radio button and the frame of a check box in every theme (#2500).

Qt Fusion makes both from the ``Window`` color of the palette, darker. In a dark theme that
was almost black on black, so an option that was not chosen looked like a line of text. Each
test draws the controls and reads the pixels of their edge, not those of the dot or the mark.
"""

from __future__ import annotations

import importlib.util
from itertools import product

import pytest

from tether.gui import theme

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

DARK = tuple(name for name in theme.THEME_NAMES if theme.theme(name).base == "dark")
ENABLED_FLOOR = 3.0  # WCAG 2.x, 1.4.11, as LINE_FLOOR in tests/test_gui_theme.py
DISABLED_FLOOR = 1.6
#: What Fusion drew in each light theme before #2500: a ring, a frame, and a frame in a menu.
LIGHT_FLOORS = {
    "light": (2.09, 1.66, 1.83),
    "catppuccin-latte": (2.08, 1.65, 2.01),
    "everforest-light": (2.08, 1.65, 1.86),
    "rose-pine-dawn": (2.09, 1.66, 1.81),
}


@pytest.fixture
def themed(qapp):
    """The application with Tether's theme; the mode of the session is back after the test."""
    before = theme.mode()
    theme.install(qapp)
    yield qapp
    theme.set_mode(before)


def _options(qtbot):
    """A window with a radio button and a check box, each off and on, enabled and disabled."""
    from pyqtgraph.Qt import QtWidgets

    window = QtWidgets.QWidget()
    qtbot.addWidget(window)
    layout = QtWidgets.QVBoxLayout(window)
    controls = []
    kinds = (QtWidgets.QRadioButton, QtWidgets.QCheckBox)
    for kind, chosen, enabled in product(kinds, (False, True), (True, False)):
        control = kind("Text")
        control.setAutoExclusive(False)
        control.setChecked(chosen)
        control.setEnabled(enabled)
        layout.addWidget(control)
        controls.append(control)
    window.resize(window.sizeHint())
    layout.activate()
    return window, controls


def _menu(qtbot):
    """A menu with one entry that is off and has no text, so only its box is drawn."""
    from pyqtgraph.Qt import QtWidgets

    menu = QtWidgets.QMenu()
    qtbot.addWidget(menu)
    menu.addAction("").setCheckable(True)
    menu.resize(menu.sizeHint())
    return menu


def _indicator(control):
    """The place of the button or box in the window that holds ``control``."""
    from pyqtgraph.Qt import QtWidgets

    option = QtWidgets.QStyleOptionButton()
    control.initStyleOption(option)
    part = QtWidgets.QStyle.SubElement
    radio = isinstance(control, QtWidgets.QRadioButton)
    element = part.SE_RadioButtonIndicator if radio else part.SE_CheckBoxIndicator
    return control.style().subElementRect(element, option, control).translated(control.pos())


def _edge_contrast(image, rect, background: str) -> float:
    """The best contrast with ``background`` in the outer two pixels of ``rect``."""
    inner = rect.adjusted(2, 2, -2, -2)
    edge = {
        image.pixelColor(x, y).name()
        for x in range(rect.left(), rect.right() + 1)
        for y in range(rect.top(), rect.bottom() + 1)
        if not inner.contains(x, y)
    }
    return round(max(theme.contrast_ratio(color, background) for color in edge), 2)


@pytest.mark.parametrize("name", theme.THEME_NAMES)
def test_the_edge_of_each_option_is_easy_to_see(themed, qtbot, name) -> None:
    from pyqtgraph.Qt import QtWidgets

    theme.set_mode(name)
    window, controls = _options(qtbot)
    image = window.grab().toImage()
    background = theme.current().color("window")
    assert image.pixelColor(1, 1).name() == background
    for control in controls:
        radio, enabled = isinstance(control, QtWidgets.QRadioButton), control.isEnabled()
        if name in DARK:
            floor = ENABLED_FLOOR if enabled else DISABLED_FLOOR
        else:
            floor = LIGHT_FLOORS[name][0 if radio else 1]
        ratio = _edge_contrast(image, _indicator(control), background)
        assert ratio >= floor, (type(control).__name__, control.isChecked(), enabled)


@pytest.mark.parametrize("name", theme.THEME_NAMES)
def test_the_box_of_a_menu_entry_that_is_off_is_easy_to_see(themed, qtbot, name) -> None:
    theme.set_mode(name)
    menu = _menu(qtbot)
    image = menu.grab().toImage()
    entry = menu.actionGeometry(menu.actions()[0]).adjusted(2, 2, -2, -2)  # not the menu's line
    background = image.pixelColor(entry.right(), entry.center().y()).name()
    row = {
        image.pixelColor(x, entry.center().y()).name() for x in range(entry.left(), entry.right())
    }
    ratio = round(max(theme.contrast_ratio(color, background) for color in row), 2)
    assert ratio >= (ENABLED_FLOOR if name in DARK else LIGHT_FLOORS[name][2])


@pytest.mark.parametrize("name", DARK)
def test_only_the_buttons_and_boxes_change(themed, qtbot, monkeypatch, name) -> None:
    theme.set_mode(name)
    window, controls = _options(qtbot)
    after = window.grab().toImage()
    places = [_indicator(control) for control in controls]
    plain = {kind: theme._palette(theme.current()) for kind in ("QRadioButton", "QCheckBox")}
    monkeypatch.setattr(theme, "_option_palettes", lambda *_: plain)
    theme._apply(theme.current())
    before = window.grab().toImage()
    monkeypatch.undo()
    theme._apply(theme.current())
    assert before != after
    assert before.size() == after.size()
    assert [_indicator(control) for control in controls] == places
    changed = [
        (x, y)
        for x in range(before.width())
        for y in range(before.height())
        if before.pixel(x, y) != after.pixel(x, y)
        and not any(place.contains(x, y) for place in places)
    ]
    assert changed == []


def test_an_open_window_takes_the_edges_of_a_new_theme(themed, qtbot) -> None:
    theme.set_mode("light")
    window, _ = _options(qtbot)
    menu = _menu(qtbot)
    window.grab(), menu.grab()
    for name in ("dark", "tokyo-night", "light"):
        theme.set_mode(name)
        themed.processEvents()  # Qt can give a window its new palette with a posted event
        assert window.grab().toImage() == _options(qtbot)[0].grab().toImage(), name
        assert menu.grab().toImage() == _menu(qtbot).grab().toImage(), name


@pytest.mark.parametrize("name", theme.THEME_NAMES)
def test_a_dark_operating_system_gives_a_box_the_same_frame(name) -> None:
    # The offscreen platform has no dark scheme, so this repeats what Fusion computes there.
    from pyqtgraph.Qt import QtGui

    active, role = theme.theme(name), QtGui.QPalette.ColorRole.Window
    in_light, in_dark = (theme._option_palettes(active, dark) for dark in (False, True))
    for kind, group in product(
        ("QCheckBox", "QMenu"),
        (QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorGroup.Disabled),
    ):
        light = in_light[kind].color(group, role).darker(140).lighter(110)
        dark = in_dark[kind].color(group, role).darker(140).lighter(240)
        pairs = zip(light.getRgb(), dark.getRgb(), strict=True)
        assert max(abs(a - b) for a, b in pairs) <= 3, (kind, group)
    ring = [p["QRadioButton"].color(role) for p in (in_light, in_dark)]
    assert ring[0] == ring[1]


def test_a_fixed_theme_follows_the_scheme_of_the_system(themed, monkeypatch) -> None:
    from pyqtgraph.Qt import QtGui

    def window_of_a_box() -> str:
        return themed.palette("QCheckBox").color(QtGui.QPalette.ColorRole.Window).name()

    theme.set_mode("dark")
    seen = []
    for scheme in ("light", "dark", "light"):
        monkeypatch.setattr(theme, "system_theme_name", lambda scheme=scheme: scheme)
        theme._on_system_scheme_changed()
        seen.append(window_of_a_box())
    monkeypatch.undo()
    theme._on_system_scheme_changed()
    assert seen[0] == seen[2] != seen[1]
