# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A closed and deleted application window is freed, with its plots and their menus (#2095).

A test session builds a window in most GUI tests. While each closed window stayed alive, the
session kept every widget it had made, and a change of the theme restyled all of them. The
tests here build windows in the states a user leaves them in, close and delete them, and look
for what is still alive after one pass of the garbage collector.

Two kinds of reference are not visible to Python's collector, so a cycle through one is never
freed. Each held a closed window:

* A slot that PySide holds for a connection or for ``QTimer.singleShot``. A connection goes
  with its sender, so a sender that is no child of the window keeps the slot. A single shot
  whose context is deleted before it fires keeps its slot for good.
* A class of a ``QObject``. PySide 6.11 takes two references to the class for each object and
  shows the collector one of them. So a class made inside a function for one object must not
  hold that object in a closure. ``test_a_class_that_holds_its_own_object_is_not_freed`` pins
  this, and when it fails, the rule is not needed any more.
"""

from __future__ import annotations

import gc
import weakref
from pathlib import Path

import pytest

from _gui_harness import build_project, needs_qt

pytest.importorskip("h5py")

pytestmark = [pytest.mark.gui, needs_qt]


def _deliver_deletes() -> None:
    """Deliver the deletes that ``deleteLater`` asked for; ``processEvents`` does not."""
    from pyqtgraph.Qt import QtCore

    QtCore.QCoreApplication.sendPostedEvents(None, int(QtCore.QEvent.Type.DeferredDelete))


def _bare(shell, tmp_path: Path) -> None:
    """The start page."""


def _with_a_project(shell, tmp_path: Path) -> None:
    loaded = shell.load_project(build_project(tmp_path).path)
    assert loaded is not None, shell.status_message
    for section_id in shell.sections.visible_ids:
        shell.set_section(section_id)


def _with_the_shortcut_editor(shell, tmp_path: Path) -> None:
    shell.show_keymap_editor()


def _with_a_line_to_fit(shell, tmp_path: Path) -> None:
    """The status bar asks to fit its line, and the window goes before the event loop runs."""
    from pyqtgraph.Qt import QtCore

    bar = shell.window.statusBar()
    QtCore.QCoreApplication.sendEvent(bar, QtCore.QEvent(QtCore.QEvent.Type.LayoutRequest))


def _with_an_update_check_to_start(shell, tmp_path: Path) -> None:
    """The start of the update notice is queued, and the window goes before it runs."""
    from tether.gui.update_notice import install_update_notice

    install_update_notice(shell.window, quit_app=shell.quit)


@pytest.mark.parametrize(
    "states",
    [
        pytest.param((_bare, _with_a_project, _bare), id="one-with-a-project"),
        pytest.param((_with_the_shortcut_editor,), id="shortcut-editor"),
        pytest.param((_with_a_line_to_fit,), id="line-to-fit"),
        pytest.param((_with_an_update_check_to_start,), id="update-check-to-start"),
    ],
)
def test_a_closed_window_is_freed(qtbot, tmp_path: Path, states) -> None:
    import pyqtgraph as pg
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.shell import TetherShell

    _deliver_deletes()  # the windows of earlier tests
    before = set(QtWidgets.QApplication.allWidgets())
    for use in states:
        shell = TetherShell(preferences_file=tmp_path / "preferences.json")
        try:
            shell.window.show()
            QtWidgets.QApplication.processEvents()
            use(shell, tmp_path)
        finally:
            shell.close()
            shell.window.deleteLater()
            _deliver_deletes()
        del shell
    gc.collect()

    alive = [o for o in gc.get_objects() if isinstance(o, (TetherShell, pg.ViewBox))]
    assert [type(o).__name__ for o in alive] == []
    left = [w for w in QtWidgets.QApplication.allWidgets() if w not in before]
    assert sorted(type(w).__name__ for w in left) == []


def test_a_class_that_holds_its_own_object_is_not_freed(qapp) -> None:
    from pyqtgraph.Qt import QtCore

    class Owner:
        """What makes one ``QObject`` and keeps it, as an event filter of a window does."""

        made: QtCore.QObject

    def build(*, weakly: bool) -> weakref.ref[Owner]:
        owner = Owner()
        held = weakref.ref(owner) if weakly else owner

        class Made(QtCore.QObject):
            def owner(self) -> object:
                return held

        owner.made = Made()
        return weakref.ref(owner)

    strong, weak = build(weakly=False), build(weakly=True)
    gc.collect()
    assert weak() is None
    assert strong() is not None
    del strong().made  # so this test leaves nothing
    gc.collect()
    assert strong() is None
