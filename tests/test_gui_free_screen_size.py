# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The screen of a window and its free size, read without a dangling screen object (#2438)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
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


@pytest.fixture
def two_screens(monkeypatch):
    """A large main screen, a small one on its right, and nothing below the small one."""
    from pyqtgraph.Qt import QtCore, QtGui

    def _screen(*area: int) -> SimpleNamespace:
        place = QtCore.QRect(*area)
        return SimpleNamespace(geometry=lambda: place, availableSize=place.size)

    large, small = _screen(0, 0, 1920, 1080), _screen(1920, 0, 1366, 768)
    both = [large, small]
    application = QtGui.QGuiApplication
    monkeypatch.setattr(application, "screens", staticmethod(lambda: both))
    monkeypatch.setattr(application, "primaryScreen", staticmethod(lambda: large))
    monkeypatch.setattr(
        application,
        "screenAt",
        staticmethod(lambda point: next((s for s in both if s.geometry().contains(point)), None)),
    )
    return SimpleNamespace(large=large, small=small)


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
