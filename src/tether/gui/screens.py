# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The screen that a window is on, and its free size (#2438).

Read both here, and never with ``screen()`` of a widget or of a window. PySide 6.11.1 ties the
Python object of the screen to the object that was asked. When the garbage collector deletes
that one, the screen object goes with it, but PySide keeps its address. The next call that
returns the same screen, from anywhere in the process, reads freed memory. A screen from a
function of the application, as here, is tied to nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

__all__ = ["FRAME_ROOM", "free_size", "on_wayland", "screen_of"]

#: The room, in logical pixels, that the title bar and the borders of a window take beside its
#: size (#2144). Qt knows them only once the window shows. Windows takes the most: 8 px on the
#: left, on the right and at the bottom, and 31 px at the top.
FRAME_ROOM = (16, 40)


def on_wayland() -> bool:
    """Whether the desktop, and not Tether, chooses the screen and the place of a window."""
    from pyqtgraph.Qt import QtGui

    return QtGui.QGuiApplication.platformName().startswith("wayland")


def screen_of(widget: QtWidgets.QWidget) -> QtGui.QScreen | None:
    """Return the screen that the window of ``widget`` is on, as Qt names it.

    That is the screen under the middle of the window. Wayland tells no place, and Qt puts the
    window at the top left of its screen there. A window whose middle is on no screen is on the
    one that it covers most, or on the main screen where it covers none.

    A window that has no place yet is for the main screen: its geometry starts at the corner
    (0, 0) of the desktop, which can be on another one (#2777). On Wayland the desktop chooses.
    """
    from pyqtgraph.Qt import QtCore, QtGui

    application = QtGui.QGuiApplication
    window = widget.window()
    placed = window.testAttribute(QtCore.Qt.WidgetAttribute.WA_Moved)
    if not placed and window.windowHandle() is None and not on_wayland():
        return application.primaryScreen()
    # Once it has shown, the native window knows its place first.
    place = (window.windowHandle() or window).geometry()
    found = application.screenAt(place.topLeft() if on_wayland() else place.center())
    if found is not None:
        return found

    def covered(screen: QtGui.QScreen) -> int:
        shared = screen.geometry().intersected(place)
        return shared.width() * shared.height()

    most = max(application.screens(), key=covered, default=None)
    return most if most is not None and covered(most) else application.primaryScreen()


def free_size(dialog: QtWidgets.QDialog) -> QtCore.QSize:
    """Return the largest size of ``dialog`` that keeps its borders on its screen.

    That is the screen of its parent, or the main one with no parent: Qt puts a dialog over its
    parent at each show, also one that the user moved to another screen before.
    """
    from pyqtgraph.Qt import QtCore, QtGui

    parent = dialog.parentWidget()
    screen = QtGui.QGuiApplication.primaryScreen() if parent is None else screen_of(parent)
    frame = QtCore.QSize(*FRAME_ROOM).expandedTo(dialog.frameSize() - dialog.size())
    return screen.availableSize() - frame
