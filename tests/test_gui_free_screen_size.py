# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The screen of a window and its free size, read without a dangling screen object (#2438)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tether.gui import screens

pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(
        any(importlib.util.find_spec(m) is None for m in ("pyqtgraph", "PySide6")),
        reason="needs Qt",
    ),
]

#: Each window is in a cycle, so that only the garbage collector deletes it. The fault needs two or
#: more windows in one collection.
_DROP_DIALOGS = """
import faulthandler
import gc
from types import SimpleNamespace

faulthandler.enable()
from pyqtgraph.Qt import QtWidgets

from tether.gui.exports import ExportDialog
from tether.gui.idealize_project import IdealizeProjectDialog
from tether.gui.keymap_editor import fit_to_table
from tether.gui.shell import TetherShell

app = QtWidgets.QApplication([])


def sheet():
    dialog = QtWidgets.QDialog()
    table = QtWidgets.QTableWidget(2, 2)
    QtWidgets.QVBoxLayout(dialog).addWidget(table)
    fit_to_table(dialog, table)
    return dialog


def export():
    dialog = QtWidgets.QDialog()
    path = QtWidgets.QLineEdit(dialog)
    ExportDialog._fit_to_path(SimpleNamespace(_dialog=dialog, _destination=path))
    return dialog


def main_window():
    window = QtWidgets.QMainWindow()
    TetherShell._shown_screen(
        SimpleNamespace(_window=window, _on_wayland=TetherShell._on_wayland)
    )
    return window


def idealize():
    dialog = QtWidgets.QDialog()
    QtWidgets.QVBoxLayout(dialog).addWidget(QtWidgets.QLabel("text"))
    dialog.show()
    IdealizeProjectDialog._hold(SimpleNamespace(_dialog=dialog))
    return dialog


gc.disable()
for count in range(1, 301):
    window = {caller}()
    window.holder = window
    del window
    if count % 10 == 0:
        gc.collect()
print("no crash")
"""


@pytest.mark.parametrize("caller", ["sheet", "export", "main_window", "idealize"])
def test_windows_that_are_deleted_leave_no_dangling_screen(caller: str) -> None:
    """In a process of its own, because the fault ends the process.

    The debug allocator fills freed memory, so a read of it fails each time and not by chance.
    """
    done = subprocess.run(
        [sys.executable, "-c", _DROP_DIALOGS.replace("{caller}", caller)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONMALLOC": "debug"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split("\n")[0] == "no crash"


def _desktop(monkeypatch, *areas: tuple[int, int, int, int], main: int) -> list[SimpleNamespace]:
    """Give Qt one screen for each of ``areas``, with no taskbar, and name the main one."""
    from pyqtgraph.Qt import QtCore, QtGui

    def _screen(area: tuple[int, int, int, int]) -> SimpleNamespace:
        place = QtCore.QRect(*area)
        return SimpleNamespace(
            geometry=lambda: place,
            availableGeometry=lambda: place,
            availableSize=place.size,
            devicePixelRatio=lambda: 1.0,
        )

    found = [_screen(area) for area in areas]
    application = QtGui.QGuiApplication
    monkeypatch.setattr(application, "screens", staticmethod(lambda: found))
    monkeypatch.setattr(application, "primaryScreen", staticmethod(lambda: found[main]))
    monkeypatch.setattr(
        application,
        "screenAt",
        staticmethod(lambda point: next((s for s in found if s.geometry().contains(point)), None)),
    )
    return found


@pytest.fixture
def two_screens(monkeypatch):
    """A large main screen, a small one on its right, and nothing below the small one."""
    large, small = _desktop(monkeypatch, (0, 0, 1920, 1080), (1920, 0, 1366, 768), main=0)
    return SimpleNamespace(large=large, small=small)


@pytest.fixture
def main_on_the_right(monkeypatch):
    """A screen at the corner (0, 0) of the desktop, and the larger main one on its right."""
    corner, main = _desktop(monkeypatch, (0, 0, 1200, 1000), (1200, 0, 1600, 1100), main=1)
    return SimpleNamespace(corner=corner, main=main)


@pytest.mark.parametrize(
    ("place", "wayland", "expected"),
    [
        ((100, 100, 800, 600), False, "large"),
        ((2000, 100, 800, 600), False, "small"),
        ((1700, 100, 800, 600), False, "small"),  # most of it, and its middle
        ((1920, 0, 2800, 700), False, "small"),  # its middle is right of every screen
        ((3000, 700, 800, 600), False, "small"),  # its middle is below the small screen
        ((9000, 9000, 800, 600), False, "large"),  # on no screen: the main one
        ((0, 0, 3900, 700), True, "large"),  # Wayland: the corner, not the middle
        ((1920, 0, 800, 600), True, "small"),
    ],
)
def test_the_screen_of_a_window(qtbot, monkeypatch, two_screens, place, wayland, expected) -> None:
    from pyqtgraph.Qt import QtWidgets

    monkeypatch.setattr(screens, "on_wayland", lambda: wayland)
    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    window.setGeometry(*place)
    inside = QtWidgets.QLabel(window)
    assert screens.screen_of(window) is getattr(two_screens, expected)
    assert screens.screen_of(inside) is getattr(two_screens, expected)


@pytest.fixture
def start(qtbot, tmp_path):
    """Start Tether over one preferences file; every shell started is closed at the end."""
    from tether.gui.shell import TetherShell

    shells: list[TetherShell] = []

    def _start() -> TetherShell:
        shells.append(TetherShell(preferences_file=Path(tmp_path, "preferences.json")))
        qtbot.addWidget(shells[-1].window)
        return shells[-1]

    yield _start
    for shell in shells:
        shell.close()


def test_the_first_window_opens_in_the_middle_of_the_main_screen(start, main_on_the_right) -> None:
    """It opened on the screen at the corner of the desktop (#2777)."""
    from pyqtgraph.Qt import QtCore

    window = start().window
    frame = QtCore.QRect(window.pos(), window.size() + QtCore.QSize(*screens.FRAME_ROOM))
    main = main_on_the_right.main.geometry()
    assert main.contains(frame), (main, frame)
    # In the middle, to a pixel.
    assert (frame.center() - main.center()).manhattanLength() <= 2
    # Sized for it: wider than the other screen has room for.
    assert window.width() > main_on_the_right.corner.geometry().width()


def test_a_stored_layout_puts_the_window_back_on_the_other_screen(start, main_on_the_right) -> None:
    first = start()
    first.show()
    # Well inside the offscreen screen, so that restoreGeometry neither shrinks nor moves it.
    first.window.resize(first.window.minimumSizeHint())
    first.window.move(20, 60)
    stored = first.window.geometry()
    first.close()
    assert main_on_the_right.corner.geometry().contains(stored)
    assert start().window.geometry() == stored


@pytest.mark.parametrize(("wayland", "expected"), [(False, "main"), (True, "corner")])
def test_the_screen_of_a_window_that_has_no_place_yet(
    qtbot, monkeypatch, main_on_the_right, wayland, expected
) -> None:
    """On Wayland the desktop chooses the screen, so Qt's own answer stays (#2290)."""
    from pyqtgraph.Qt import QtWidgets

    monkeypatch.setattr(screens, "on_wayland", lambda: wayland)
    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    assert screens.screen_of(window) is getattr(main_on_the_right, expected)
    window.move(0, 0)
    assert screens.screen_of(window) is main_on_the_right.corner


def test_a_dialog_takes_the_free_size_of_its_parents_screen(qtbot, two_screens) -> None:
    from pyqtgraph.Qt import QtWidgets

    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    window.setGeometry(2000, 100, 800, 600)
    dialog = QtWidgets.QDialog(window)
    # Less 16 px for the side borders, and 40 px for the title bar and the lower border.
    assert screens.free_size(dialog).toTuple() == (1366 - 16, 768 - 40)
    alone = QtWidgets.QDialog()
    qtbot.addWidget(alone)
    assert screens.free_size(alone).toTuple() == (1920 - 16, 1080 - 40)
    # Qt puts it over its parent again at the next show, also after the user moved it.
    with qtbot.waitExposed(dialog):
        dialog.show()
    dialog.setGeometry(100, 100, 300, 200)
    assert screens.free_size(dialog).toTuple() == (1366 - 16, 768 - 40)


@pytest.mark.parametrize("name", ["sheet", "export", "conditions"])
def test_a_dialog_as_large_as_its_screen_keeps_its_borders_on_it(qtbot, monkeypatch, name) -> None:
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    monkeypatch.setattr(QtGui.QScreen, "availableSize", lambda _screen: QtCore.QSize(300, 150))
    if name == "sheet":
        from tether.gui.keymap_editor import fit_to_table

        dialog = QtWidgets.QDialog()
        table = QtWidgets.QTableWidget(40, 20)
        QtWidgets.QVBoxLayout(dialog).addWidget(table)
        fit_to_table(dialog, table)
    elif name == "export":
        from tether.gui.exports import ExportDialog

        dialog = QtWidgets.QDialog()
        path = QtWidgets.QLineEdit("a" * 200, dialog)
        ExportDialog._fit_to_path(SimpleNamespace(_dialog=dialog, _destination=path))
    else:
        from tether.gui.conditions import ConditionValidationDialog

        dialog = QtWidgets.QDialog()
        table = QtWidgets.QTableWidget(40, 20)
        QtWidgets.QVBoxLayout(dialog).addWidget(table)
        ConditionValidationDialog._fit_to_table(SimpleNamespace(_dialog=dialog, _table=table))
    qtbot.addWidget(dialog)
    assert dialog.width() == 300 - 16
    assert dialog.height() <= 150 - 40
