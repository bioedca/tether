# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Do the steps of a step list in the window of Tether, and check each result (#1581).

The driver finds each control by the text that the window shows, and sends it the same Qt
events as the mouse and the keyboard. It needs no permission of the operating system. It draws
its own pointer, because these events do not move the real one.

Each step is a generator that a timer advances. An action goes through the event loop, so a dialog
that waits for an answer does not stop the driver.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest
from step_list import Step

#: The result must show this long before the step ends, so that a viewer can see it.
SHOW = 1.0
#: The render shows a zoom for two seconds or more.
ZOOM = 2.0
#: The time in which the pointer goes to a control, and the time before it presses.
MOVE, REST = 0.6, 0.3

_FIELDS = (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QPlainTextEdit)
_KINDS: dict[str, tuple[type, ...]] = {"choose": (QtWidgets.QComboBox,), "type": _FIELDS}


class Stop(RuntimeError):
    """The window does not show what the step list says."""


@dataclass(frozen=True)
class Target:
    """One control: its widget and its place in the widget."""

    widget: QtWidgets.QWidget
    rect: QtCore.QRect

    def box(self, window: QtWidgets.QWidget) -> QtCore.QRect:
        corner = self.widget.mapToGlobal(self.rect.topLeft())
        return QtCore.QRect(window.mapFromGlobal(corner), self.rect.size())


class Pointer(QtWidgets.QWidget):
    """The drawn pointer. It is a window of its own, so it is also above menus and dialogs."""

    def __init__(self) -> None:
        kind = QtCore.Qt.WindowType
        flags = kind.ToolTip | kind.FramelessWindowHint | kind.WindowStaysOnTopHint
        super().__init__(
            None, flags | kind.WindowTransparentForInput | kind.WindowDoesNotAcceptFocus
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        points = [(0, 0), (0, 22), (5, 17), (9, 26), (13, 24), (9, 16), (16, 16)]
        self._shape = QtGui.QPolygon([QtCore.QPoint(x + 1, y + 1) for x, y in points])
        self.resize(20, 30)
        self.setMask(QtGui.QRegion(self._shape).united(QtGui.QRegion(self._shape.translated(1, 1))))

    def paintEvent(self, _event: QtGui.QPaintEvent) -> None:  # noqa: N802 - Qt API
        painter = QtGui.QPainter(self)
        painter.setPen(QtGui.QPen(QtGui.QColor("white"), 2))
        painter.setBrush(QtGui.QColor("black"))
        painter.drawPolygon(self._shape)


def _plain(text: str) -> str:
    """The text as the window shows it, without the marks of the keyboard shortcuts."""
    return re.sub("&(.)", r"\1", text)


def _call(widget: Any, name: str) -> str:
    method = getattr(widget, name, None)
    value = method() if callable(method) else ""
    return value if isinstance(value, str) else ""


def _shown(widget: QtWidgets.QWidget, name: str) -> str:
    """One text of a widget. Qt reads ``&`` as the mark of a shortcut in some widgets only."""
    marked: tuple[type, ...] = (QtWidgets.QAbstractButton, QtWidgets.QGroupBox, QtWidgets.QMenu)
    buddy = isinstance(widget, QtWidgets.QLabel) and widget.buddy() is not None
    text = _call(widget, name)
    return _plain(text) if buddy or isinstance(widget, marked) else text


def _names(widget: QtWidgets.QWidget) -> set[str]:
    """The names of a control. The content of a field is not a name."""
    found = {widget.accessibleName()}
    if not isinstance(widget, _FIELDS):
        found |= {_shown(widget, "text"), _shown(widget, "title")}
    if isinstance(widget, _FIELDS) and hasattr(widget, "placeholderText"):
        found.add(widget.placeholderText())
    return found - {""}


def _rows(view: QtWidgets.QAbstractItemView) -> Iterator[tuple[QtCore.QRect, str]]:
    """The cells of a list or a table that are in view."""
    model, area = view.model(), view.viewport().rect()
    if model is None:
        return
    if isinstance(view, QtWidgets.QListView):  # PySide6 cannot count the columns of a list model
        columns = [view.modelColumn()]
    else:
        columns = list(range(model.columnCount(view.rootIndex())))
    for row in range(model.rowCount(view.rootIndex())):
        for column in columns:
            index = model.index(row, column, view.rootIndex())
            rect = view.visualRect(index)
            if rect.isValid() and rect.intersects(area):
                yield rect & area, str(index.data() or "")


def _in_view(widget: QtWidgets.QWidget) -> bool:
    return widget.isVisible() and not widget.visibleRegion().isEmpty()


class Driver:
    """Does the steps, one after the other. ``tick`` is called by a timer."""

    def __init__(
        self,
        window: QtWidgets.QWidget,
        private: tuple[str, ...] = (),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.window = window
        self.pointer = Pointer()
        self.records: list[dict[str, Any]] = []
        self._private = [
            re.compile(rf"(?<!\w){re.escape(p)}(?!\w)", re.IGNORECASE) for p in private if p
        ]
        self._clock = clock
        # PySide6 makes the Python object of a widget unusable when the last reference to the
        # object of its parent goes, so each object that the driver reads is kept.
        self._kept: set[QtWidgets.QWidget] = set()

    # --- what the window shows ---

    def _tops(self) -> list[QtWidgets.QWidget]:
        """The windows that take input now: the open menu, else the dialog, else all."""
        app = QtWidgets.QApplication
        top = app.activePopupWidget() or app.activeModalWidget()
        return [top] if top is not None else self._windows()

    def _windows(self) -> list[QtWidgets.QWidget]:
        shown = [w for w in QtWidgets.QApplication.topLevelWidgets() if w.isVisible()]
        return [w for w in shown if w is not self.pointer]

    def _widgets(self, tops: list[QtWidgets.QWidget]) -> list[QtWidgets.QWidget]:
        every = [w for top in tops for w in (top, *top.findChildren(QtWidgets.QWidget))]
        found = list(dict.fromkeys(every))  # a dialog is also a child of its parent window
        self._kept.update(found)
        return found

    def _matches(self, name: str, kinds: tuple[type, ...]) -> list[Target]:
        found, labels = [], []
        widgets = self._widgets(self._tops())
        named = [w for w in widgets if isinstance(w, QtWidgets.QLabel) and name in _names(w)]
        buddies = [label.buddy() for label in named if label.buddy() is not None]
        for widget in widgets:
            if not widget.isVisible() or not isinstance(widget, kinds or QtWidgets.QWidget):
                continue
            if name in _names(widget) or widget in buddies:
                group = labels if isinstance(widget, QtWidgets.QLabel) else found
                place = widget.rect()
                if isinstance(widget, (QtWidgets.QCheckBox, QtWidgets.QRadioButton)):
                    place &= QtCore.QRect(QtCore.QPoint(), widget.sizeHint())  # the rest is empty
                group.append(Target(widget, place))
            if not _in_view(widget) or kinds:
                continue
            if isinstance(widget, QtWidgets.QTabBar):
                for tab in range(widget.count()):
                    if _plain(widget.tabText(tab)) == name:
                        found.append(Target(widget, widget.tabRect(tab)))
            elif isinstance(widget, QtWidgets.QAbstractItemView):
                for rect, text in _rows(widget):
                    if text == name:
                        found.append(Target(widget.viewport(), rect))
        return found or labels

    def find(self, name: str, do: str = "") -> Target:
        """The one control with this name. A control below the edge of a page is scrolled to."""
        found = self._matches(name, _KINDS.get(do, ()))
        seen = [t for t in found if _in_view(t.widget)]
        if not seen and len(found) == 1:
            area = found[0].widget.parentWidget()
            while area is not None and not isinstance(area, QtWidgets.QScrollArea):
                area = area.parentWidget()
            if area is not None:
                area.ensureWidgetVisible(found[0].widget)
                seen = found
        if len(seen) != 1:
            raise Stop(f"{len(seen)} controls with the name {name!r} are in view, and not 1")
        return seen[0]

    def texts(self) -> list[str]:
        """Each text in view, in all windows of the application."""
        out = []
        widgets = self._widgets(self._windows())
        for widget in widgets:
            if not _in_view(widget):
                continue
            methods = (
                "text",
                "title",
                "currentText",
                "currentMessage",
                "toPlainText",
                "windowTitle",
            )
            out += [_shown(widget, name) for name in methods]
            if isinstance(widget, QtWidgets.QAbstractItemView):
                out += [text for _, text in _rows(widget)]
        return [text for text in out if text]

    def check_private(self) -> None:
        """Stop when a private name is in view, or a window is outside the picture."""
        texts = self.texts()
        if any(pattern.search(text) for pattern in self._private for text in texts):
            raise Stop("the window shows a private path, an account name or the computer name")
        picture = QtCore.QRect(self.window.mapToGlobal(QtCore.QPoint()), self.window.size())
        for top in self._windows():
            if not picture.contains(QtCore.QRect(top.mapToGlobal(QtCore.QPoint()), top.size())):
                raise Stop(f"the window {top.windowTitle()!r} is not fully in the picture")

    def difference(self, expected: dict[str, str]) -> str | None:
        """What is different from one expectation, or ``None``."""
        if "text" in expected:
            if any(expected["text"] in text for text in self.texts()):
                return None
            return f"the text {expected['text']!r} does not show"
        name, state = expected["control"], expected["state"]
        try:
            widget = self.find(name).widget
        except Stop as error:
            if state == "gone" and str(error).startswith("0 "):
                return None
            return str(error)
        real = {"enabled" if widget.isEnabled() else "disabled"}
        if getattr(widget, "isCheckable", lambda: False)():
            real.add("checked" if widget.isChecked() else "unchecked")
        if state == "shown" or state in real:
            return None
        return f"{name!r} is {' and '.join(sorted(real))}, not {state}"

    # --- the actions ---

    def _go(self, place: QtCore.QPoint) -> Iterator[float]:
        start, began = self.pointer.pos(), self._clock()
        while (part := (self._clock() - began) / MOVE) < 1:
            self.pointer.move(start + (place - start) * (part * part * (3 - 2 * part)))
            self.pointer.raise_()
            yield 1 / 60
        self.pointer.move(place)
        self.pointer.raise_()
        yield REST

    def _click(self, target: Target, at: tuple[float, float] = (0.5, 0.5)) -> Iterator[float]:
        widget, rect = target.widget, target.rect
        if not widget.isEnabled():
            raise Stop("a control of the step is disabled")
        place = rect.topLeft() + QtCore.QPoint(
            round(at[0] * (rect.width() - 1)), round(at[1] * (rect.height() - 1))
        )
        yield from self._go(widget.mapToGlobal(place))
        button = QtCore.Qt.MouseButton.LeftButton
        QtCore.QTimer.singleShot(0, widget, lambda: QTest.mouseClick(widget, button, pos=place))
        yield REST

    def _menu(self, path: str) -> Iterator[float]:
        bar: Any = self.window.menuBar()
        if bar.isNativeMenuBar():
            raise Stop("the menus are not in the window, so the driver cannot open them")
        for name in path.split(" > "):
            if bar is None:
                raise Stop(f"the menu has no part {name!r}")
            shown = [a for a in bar.actions() if a.isVisible()]
            # The part after a tab is the keyboard shortcut of the entry.
            found = [a for a in shown if _plain(a.text()).split("\t")[0] == name]
            if len(found) != 1:
                raise Stop(f"the menu has {len(found)} entries with the name {name!r}, and not 1")
            if not found[0].isEnabled():
                raise Stop(f"the menu entry {name!r} is disabled")
            yield from self._click(Target(bar, bar.actionGeometry(found[0])))
            menus = [m for m in self._widgets([self.window]) if isinstance(m, QtWidgets.QMenu)]
            bar = next((m for m in menus if m.menuAction() is found[0]), None)

    def _do(self, action: dict[str, Any]) -> Iterator[float]:
        do, value = action["do"], action.get("value", "")
        if do == "menu":
            yield from self._menu(action["control"])
            return
        if do == "key":
            keys = QtGui.QKeySequence.fromString(value)
            if keys.isEmpty() or keys[0].key() == QtCore.Qt.Key.Key_unknown:
                raise Stop(f"{value!r} is not a key")
            widget = QtWidgets.QApplication.focusWidget() or self._tops()[0]
            QtCore.QTimer.singleShot(0, widget, lambda: QTest.keySequence(widget, keys))
            yield REST
            return
        target = self.find(action["control"], do)
        yield from self._click(target, tuple(action.get("at", (0.5, 0.5))))
        if do == "choose":
            view = target.widget.view()
            index = target.widget.findText(value)
            if index < 0:
                raise Stop(f"{action['control']!r} has no entry {value!r}")
            cell = target.widget.model().index(index, target.widget.modelColumn())
            view.scrollTo(cell)
            yield from self._click(Target(view.viewport(), view.visualRect(cell)))
        elif do == "type":
            target.widget.selectAll()
            for letter in value:
                QTest.keyClicks(target.widget, letter)
                yield 0.06

    # --- the steps ---

    def _step(self, step: Step, start: float, end: float) -> Iterator[float]:
        """Do one step between two times of the clock, and give its record."""
        zoom: dict[str, Any] | None = None
        for action in step.actions:
            if step.zoom and action.get("control") == step.zoom and action["do"] != "menu":
                box = self.find(step.zoom, action["do"]).box(self.window)
                yield from self._do(action)
                last = min(max(self._clock() + REST, start + ZOOM), end)
                zoom = {"start": start, "end": last, "box": box}
            else:
                yield from self._do(action)
        show = ZOOM if step.zoom and zoom is None else SHOW
        while wrong := [d for e in step.expect if (d := self.difference(e))]:
            if self._clock() > end - show:
                raise Stop(f"{'; '.join(wrong)}. The step has {end - start:.1f} s")
            yield 0.05
        if self._clock() > end - show:
            raise Stop(f"the actions do not fit into the {end - start:.1f} s of the step")
        self.check_private()
        if step.zoom and zoom is None:
            box = self.find(step.zoom).box(self.window)
            zoom = {"start": self._clock(), "end": end, "box": box}
        record: dict[str, Any] = {"id": step.id, "start": start, "end": end}
        if zoom is not None:
            zoom["box"] = list(zoom["box"].getRect())
            record["zoom"] = zoom
        if step.terms:
            record["terms"] = [{"text": t, "start": start, "end": end} for t in step.terms]
        self.records.append(record)
        while (left := end - self._clock()) > 0:
            yield left
        self.check_private()

    def run(self, steps: tuple[Step, ...], lengths: list[float], start: float) -> Iterator[float]:
        """Do all steps from a time of the clock. Each ``yield`` is a time to wait, in seconds."""
        while (left := start - self._clock()) > 0:
            yield left
        for number, (step, length) in enumerate(zip(steps, lengths, strict=True), 1):
            try:
                yield from self._step(step, start, start + length)
            except Stop as error:
                raise Stop(
                    f"stopped at step {number} of {len(steps)}, {step.id!r}: {error}"
                ) from None
            start += length
