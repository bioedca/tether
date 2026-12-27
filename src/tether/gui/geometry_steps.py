# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The list of geometry steps that a user sets for a movie, a channel or a map (#1437).

[`StepsEditor`][] is one control for each place that takes geometry steps: the whole frame before
the channel split, a channel after it, and the default steps of a channel map. The import page
([`ImportPage`][tether.gui.import_page.ImportPage]) shows one for all of its places, and the
mapping page ([`MappingPage`][tether.gui.mapping_page.MappingPage]) one for the map.

The steps are kept in their text form, such as ``"rotate 90, flip h"``, which is what a recipe
and the command line take. The list shows them in words. Each button changes the text, so the
user can also type it, and **Undo** takes either change back. The control applies nothing: its
owner shows the result of each change and says what is wrong with a step.

`_FocusRing` marks the list while it has the keyboard focus, also when it is empty (#2396). The
import page puts its other lists, its tables and its image views in the same frame (#2322).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tether.services import movie_import as mi
from tether.services.base import RequestRefused

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["STEP_CHOICES", "StepsEditor", "step_words"]

#: What **Add step** offers: the words, the step, and its value, or what the user types for it.
STEP_CHOICES: tuple[tuple[str, str, Any], ...] = (
    ("Rotate 90° clockwise", "rotate", 90),
    ("Rotate 180°", "rotate", 180),
    ("Rotate 270° clockwise", "rotate", 270),
    ("Flip left-right", "flip", (0, 1)),
    ("Flip top-bottom", "flip", (1, 0)),
    ("Move", "translate", "rows down, columns right"),
    ("Crop", "crop", "y1, x1, y2, x2"),
)

#: The line that marks the control with the keyboard focus, and its gap to the control, in px.
_FOCUS_LINE, _FOCUS_GAP = 2, 2

_FLIPS = {(0, 0): "Flip nothing", (1, 1): "Flip left-right and top-bottom"}
_ROWS_SHOWN = 4
_SELECT_FIRST = "Not changed: select a step in the list first"


def step_words(name: str, value: Any) -> str:
    """Return one step in words, such as ``"Move 2 px down, 1 px left"``."""
    if name == "translate":
        down, right = value
        rows = f"{abs(down)} px {'up' if down < 0 else 'down'}"
        return f"Move {rows}, {abs(right)} px {'left' if right < 0 else 'right'}"
    if name == "crop":
        y1, x1, y2, x2 = value
        return f"Crop to rows {y1} to {y2}, columns {x1} to {x2}"
    for words, step, fixed in STEP_CHOICES:
        if (step, fixed) == (name, value):
            return words
    return _FLIPS[value] if name == "flip" else f"Rotate {value}°"


class StepsEditor:
    """A list of geometry steps with the buttons that change it.

    ``targets`` maps each place that takes steps to its words; with more than one, the list
    **Steps for** chooses the place on show. ``changed`` is called after each change of the
    steps or of the place, and ``say`` gets the reason when a button does nothing. ``name`` is
    the accessible name of the text field. Create this on the main thread, after the
    ``QApplication``; the control is [`widget`][].
    """

    def __init__(
        self,
        *,
        changed: Callable[[], None],
        say: Callable[[str], None],
        targets: Mapping[str, str],
        name: str = "Steps as text",
    ) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._changed = changed
        self._say = say
        self._texts = dict.fromkeys(targets, "")
        self._fixed: dict[str, str] = {}
        self._target = next(iter(targets))
        self._widget = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(self._widget)
        column.setContentsMargins(0, 0, 0, 0)
        self._targets = _narrow_combo("Steps for")
        for key, words in targets.items():
            self._targets.addItem(words, key)
        column.addWidget(self._targets)
        self._targets.setHidden(len(targets) < 2)
        self._targets.currentIndexChanged.connect(self._target_changed)
        self._list = QtWidgets.QListWidget()
        self._list.setAccessibleName("Geometry steps, in the order they run")
        self._list.setFixedHeight(self._list.fontMetrics().lineSpacing() * (_ROWS_SHOWN + 1))
        column.addWidget(_FocusRing(self._list))

        self._add_box = QtWidgets.QWidget()
        controls = QtWidgets.QGridLayout(self._add_box)
        controls.setContentsMargins(0, 0, 0, 0)
        self._choice = _narrow_combo("Step to add")
        for words, step, value in STEP_CHOICES:
            self._choice.addItem(words, (step, value))
        self._choice.currentIndexChanged.connect(self._choice_changed)
        controls.addWidget(self._choice, 0, 0, 1, 2)
        self._values = _value_field()
        self._values.setAccessibleName("Values of the step to add")
        self._values.returnPressed.connect(self.add)
        controls.addWidget(self._values, 1, 0, 1, 3)
        self._buttons = {}
        for text, meaning, slot, row, col in (
            ("Add step", "Add the step at the end of the list", self.add, 0, 2),
            ("Up", "Run the selected step earlier", self.move_up, 2, 0),
            ("Down", "Run the selected step later", self.move_down, 2, 1),
            ("Remove", "Remove the selected step", self.remove, 2, 2),
            ("Clear", "Remove each step", self.clear, 3, 0),
            ("Undo", "Take the last change of these steps back", self.undo, 3, 1),
        ):
            button = self._buttons[text] = QtWidgets.QPushButton(text)
            button.setToolTip(meaning)
            button.clicked.connect(slot)
            controls.addWidget(button, row, col)
        column.addWidget(self._add_box)
        self._field = QtWidgets.QLineEdit()
        self._field.setAccessibleName(name)
        self._field.setPlaceholderText("none, or for example: rotate 90, flip h")
        self._field.textChanged.connect(self._text_changed)
        column.addWidget(self._field)
        self._choice_changed()

    # --- the state ----------------------------------------------------------------

    @property
    def widget(self) -> Any:
        """The control, a ``QWidget``."""
        return self._widget

    @property
    def target(self) -> str:
        """The place whose steps are on show, a key of ``targets``."""
        return self._target

    @property
    def field(self) -> Any:
        """The text form of the steps on show, a ``QLineEdit``."""
        return self._field

    @property
    def step_list(self) -> Any:
        """The steps on show in words, a ``QListWidget``."""
        return self._list

    @property
    def values_field(self) -> Any:
        """The values of a move or a crop to add, a ``QLineEdit``; Return adds the step."""
        return self._values

    @property
    def buttons(self) -> dict[str, Any]:
        """Each button by its text."""
        return dict(self._buttons)

    def text(self, target: str | None = None) -> str:
        """Return the steps set for ``target`` (default: the place on show), as text."""
        return self._texts[self._target if target is None else target].strip()

    def set_texts(self, texts: Mapping[str, str]) -> None:
        """Set the steps of each place in ``texts``, and call ``changed`` for none of them."""
        self._texts.update(texts)
        self._show()

    def set_fixed(self, target: str, text: str | None) -> None:
        """Show ``text`` for ``target`` in place of its own steps, which then do not change.

        That is for steps that are set elsewhere, such as the default steps of a map. ``None``
        shows the steps of the place itself again, as they were.
        """
        if text is None:
            self._fixed.pop(target, None)
        else:
            self._fixed[target] = text
        self._show()

    def show_target(self, target: str) -> None:
        """Show the steps of ``target``, as a choice in **Steps for** does."""
        self._targets.setCurrentIndex(self._targets.findData(target))

    def choose(self, words: str, values: str = "") -> None:
        """Choose the step that **Add step** adds, by its words, and type its ``values``."""
        self._choice.setCurrentIndex(self._choice.findText(words))
        self._values.setText(values)

    # --- the buttons ----------------------------------------------------------------

    def add(self) -> bool:
        """**Add step**: add the chosen step at the end; return whether it was added."""
        name, value = self._choice.currentData()
        if isinstance(value, str):  # the hint for what the user types
            words = self._choice.currentText()
            try:
                value = [int(v) for v in self._values.text().replace(",", " ").split()]
            except ValueError:
                value = []
            if len(value) != value_count(name):
                self._say(
                    f"Step not added: {words} needs {value_count(name)} whole numbers "
                    f"({self._hint()})"
                )
                return False
        steps = self._steps()
        return steps is not None and self._set([*steps, (name, value)], len(steps))

    def move_up(self) -> bool:
        """**Up**: run the selected step one place earlier; return whether it moved."""
        return self._move(-1)

    def move_down(self) -> bool:
        """**Down**: run the selected step one place later; return whether it moved."""
        return self._move(1)

    def remove(self) -> bool:
        """**Remove**: remove the selected step; return whether one was removed."""
        steps = self._steps()
        row = None if steps is None else self._selected()
        if steps is None or row is None:
            return False
        del steps[row]
        return self._set(steps, min(row, len(steps) - 1))

    def clear(self) -> None:
        """**Clear**: remove each step, also a text that does not read as steps."""
        self._replace("")

    def undo(self) -> None:
        """**Undo**: take back the last change of the steps on show, by a button or typed."""
        self._field.undo()
        self._field.deselect()

    def _move(self, by: int) -> bool:
        steps = self._steps()
        row = None if steps is None else self._selected()
        if steps is None or row is None or not 0 <= row + by < len(steps):
            return False
        steps[row], steps[row + by] = steps[row + by], steps[row]
        return self._set(steps, row + by)

    def _selected(self) -> int | None:
        rows = self._list.selectionModel().selectedRows()
        if not rows:
            self._say(_SELECT_FIRST)
            return None
        return int(rows[0].row())

    def _steps(self) -> list[tuple[str, Any]] | None:
        """Return the steps on show, or ``None`` after saying why the text is no list of steps."""
        try:
            return list(mi.read_steps(self._field.text()))
        except RequestRefused as exc:
            self._say(f"Not changed: correct the text of the steps, or click Clear ({exc})")
            return None

    def _set(self, steps: list[tuple[str, Any]], select: int) -> bool:
        try:
            text = mi.steps_text(steps)
        except RequestRefused as exc:
            self._say(f"Step not added: {exc}")
            return False
        self._replace(text)
        self._list.setCurrentRow(select)
        return True

    def _replace(self, text: str) -> None:
        self._field.selectAll()
        self._field.insert(text)  # unlike setText, this keeps what Undo needs

    # --- what is on show ------------------------------------------------------------

    def _target_changed(self, *_args: object) -> None:
        self._target = str(self._targets.currentData())
        self._show()
        self._changed()

    def _choice_changed(self, *_args: object) -> None:
        self._values.setVisible(isinstance(self._choice.currentData()[1], str))
        self._values.clear()
        self._values.setPlaceholderText(self._hint())

    def _hint(self) -> str:
        return str(self._choice.currentData()[1])

    def _show(self) -> None:
        """Show the steps of the place on show, and whether the user can change them."""
        fixed = self._fixed.get(self._target)
        self._field.blockSignals(True)
        shown = self._texts[self._target] if fixed is None else fixed
        if self._field.text() != shown:
            self._field.setText(shown)
        self._field.blockSignals(False)
        self._field.setReadOnly(fixed is not None)
        self._add_box.setEnabled(fixed is None)
        self._fill()

    def _text_changed(self, text: str) -> None:
        self._texts[self._target] = text
        self._fill()
        self._changed()

    def _fill(self) -> None:
        self._list.clear()
        try:
            steps = mi.read_steps(self._field.text())
        except RequestRefused:
            return  # the owner gives the reason where it shows the result
        for number, (name, value) in enumerate(steps, start=1):
            self._list.addItem(f"{number}. {step_words(name, value)}")


def value_count(name: str) -> int:
    """Return how many whole numbers the user types for the step ``name``."""
    return 4 if name == "crop" else 2


def _narrow_combo(name: str) -> Any:
    """Return a combo box that a narrow dock can make smaller than its longest entry."""
    from pyqtgraph.Qt import QtWidgets

    combo = QtWidgets.QComboBox()
    combo.setAccessibleName(name)
    combo.setSizeAdjustPolicy(combo.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(12)
    return combo


def _value_field() -> Any:
    """Return a ``QLineEdit`` whose Return key stays in it, and clicks no default button."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    class ValueField(QtWidgets.QLineEdit):
        def keyPressEvent(self, event: Any) -> None:  # noqa: N802
            super().keyPressEvent(event)
            if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
                event.accept()

    return ValueField()


def _FocusRing(control: Any) -> Any:  # noqa: N802 - a widget class
    """Return a frame around ``control`` that shows only while the focus is in it (#2322).

    That includes the field that edits a cell of a table. The frame has the text color of the
    theme. The gap keeps it apart from a highlighted row and from a dark image, and it covers no
    part of ``control``.
    """
    from pyqtgraph.Qt import QtWidgets

    class FocusRing(QtWidgets.QFrame):
        def __init__(self, control: Any) -> None:
            super().__init__()
            self._marked = False
            self.setFrameStyle(self.Shape.Box | self.Shadow.Plain)
            self.setLineWidth(_FOCUS_LINE)
            layout = QtWidgets.QVBoxLayout(self)
            layout.setContentsMargins(*(_FOCUS_GAP,) * 4)
            layout.addWidget(control)
            # The control itself gets no event when the focus leaves the field in a cell of it.
            QtWidgets.QApplication.instance().focusChanged.connect(self._focus_moved)

        def _focus_moved(self) -> None:
            focus = QtWidgets.QApplication.focusWidget()
            marked = focus is not None and self.isAncestorOf(focus)
            if marked != self._marked:
                self._marked = marked
                self.update()

        def paintEvent(self, event: Any) -> None:  # noqa: N802
            if self._marked:
                super().paintEvent(event)

    return FocusRing(control)
