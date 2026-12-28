# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The free-tag row of the trace dock and of the Conditions dialog (#634, PRD §7.6).

A curator marks a molecule or a condition with free tags such as ``revisit``,
``figure 2 candidate`` or ``odd baseline``. [`TagPanel`][] shows the tags of the shown
molecule (or of the selected condition) and edits them:

- each tag is a button next to the row's label; a click removes the tag;
- a text field, wide enough for a tag of [`TAG_FIELD_CHARS`][] characters, adds a tag on
  ``Enter``, and completes from the tags the project already uses
  ([`TagPanel.set_completions`][]);
- the two tags the pipeline writes ([`pipeline_tags`][tether.services.curation.pipeline_tags])
  are shown, but their buttons are off: a curator cannot remove them.

The row is presentational: it writes nothing and reads no project. It hands the tag to
add or remove to the callbacks the owner connects, and the owner writes it through the
tag service functions of [`tether.services.curation`][], which refuse a tag with a comma
and say why. The shell also puts each change of a molecule's tags on the undo list, so
**Edit → Undo** takes back a tag typed or clicked by mistake (#1939). A tag is
independent of accept, reject and category, and is not a training label for the ranker.
The field is a text-entry widget, so the bare curation keys do not act while it has the
focus (PRD §7.3). Like the dock, the row imports Qt only when it is built.

``Enter`` in the field adds the tag and stops there (#1963): [`keep_enter`][] keeps it from
reaching the default button of a dialog that hosts the row, such as **Close** of the
Conditions dialog. The other editors with a text field use the same function.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tether.services.curation import pipeline_tags

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from pyqtgraph.Qt import QtWidgets

__all__ = [
    "NOTHING_SHOWN_TEXT",
    "NO_TAGS_TEXT",
    "PIPELINE_TAG_TIP",
    "TAG_FIELD_CHARS",
    "TagPanel",
    "elided_label",
    "fit_text",
    "keep_enter",
]

#: What the row shows while the shown molecule or condition has no tag.
NO_TAGS_TEXT = "no tags"

#: Why the controls are off while nothing is shown.
NOTHING_SHOWN_TEXT = "Not available: no molecule is selected."

#: The tooltip of a pipeline tag, whose button is off.
PIPELINE_TAG_TIP = "Written by the pipeline: it records how the molecule was made and stays."

#: Why the controls are off when the owner gives no reason of its own.
_NOT_WRITABLE_TEXT = "Not available: the project cannot be written now."

#: How many characters the tag field shows whole (#1965): a tag such as
#: ``low-confidence-registration`` fits with room to spare.
TAG_FIELD_CHARS = 30


def fit_text(field: QtWidgets.QLineEdit, *texts: str) -> int:
    """Make ``field`` at least wide enough to show each of ``texts`` whole (#1965).

    A ``QLineEdit`` in a row with a stretch is squeezed to a few characters, which cuts its
    placeholder at the edge. The width is measured as ``QLineEdit`` paints: the text's
    advance in the field's font, plus what the style takes around the contents rectangle
    (``SE_LineEditContents``), the field's text margins, the 2-pixel margin on each side,
    and one pixel for the cursor after the last character. Return the minimum width set.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    option = QtWidgets.QStyleOptionFrame()
    field.initStyleOption(option)
    probe = 1000
    option.rect = QtCore.QRect(0, 0, probe, field.sizeHint().height())
    contents = field.style().subElementRect(
        QtWidgets.QStyle.SubElement.SE_LineEditContents, option, field
    )
    margins = field.textMargins()
    chrome = probe - contents.width() + margins.left() + margins.right() + 4
    metrics = field.fontMetrics()
    width = max(metrics.horizontalAdvance(text) for text in texts) + chrome + 1
    field.setMinimumWidth(width)
    return width


def elided_label(shortest: str) -> Any:
    """Make a one-line label that cuts its text with ``…`` where it has too little room (#1935).

    ``text()`` stays whole, for the tooltip and a screen reader; ``shown_text()`` is the text
    as drawn. The label can shrink to the width of ``shortest``, so no text of it, however
    long, pushes the item after it out of a bar or makes a window wider (#1920).
    """
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    class _ElidedLabel(QtWidgets.QLabel):
        def minimumSizeHint(self) -> QtCore.QSize:  # noqa: N802 - Qt override
            width = self.fontMetrics().horizontalAdvance(shortest)
            return QtCore.QSize(width, super().minimumSizeHint().height())

        def shown_text(self) -> str:
            return self.fontMetrics().elidedText(
                self.text(), QtCore.Qt.TextElideMode.ElideRight, self.contentsRect().width()
            )

        def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
            painter = QtGui.QPainter(self)
            self.style().drawItemText(
                painter,
                self.contentsRect(),
                self.alignment(),
                self.palette(),
                self.isEnabled(),
                self.shown_text(),
                self.foregroundRole(),
            )
            painter.end()

    label = _ElidedLabel()
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    return label


def keep_enter(field: QtWidgets.QLineEdit) -> Any:
    """Let ``Enter`` in ``field`` do what the field does, and nothing else (#1963).

    A ``QLineEdit`` emits ``returnPressed`` and then passes the key on, so in a dialog the
    key also presses the default button: **Close** shut an editor before its name was added.
    This filter gives the key to the field and then consumes it. Return the filter; it is a
    child of ``field``, and the caller keeps the reference so the filter lives as long.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    # ``QKeyEvent.key()`` is an ``int`` and a ``Qt.Key`` member does not hash equal to one.
    enter = {QtCore.Qt.Key.Key_Return.value, QtCore.Qt.Key.Key_Enter.value}

    class _KeepEnter(QtCore.QObject):
        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 (Qt override)
            if event.type() == QtCore.QEvent.Type.KeyPress and int(event.key()) in enter:
                QtWidgets.QLineEdit.keyPressEvent(watched, event)
                event.accept()
                return True
            return False

    guard = _KeepEnter(field)
    field.installEventFilter(guard)
    return guard


class TagPanel:
    """A row that shows free tags, removes one on a click and adds one on ``Enter`` (#634).

    Construct it with a live ``QApplication``. [`show_tags`][] shows the tags of the shown
    item and [`clear`][] empties the row when none is shown. [`connect_add`][] and
    [`connect_remove`][] register the callbacks that receive the tag to write. ``title``
    is the row's label and ``nothing_text`` says why the row is off while nothing is shown.
    """

    def __init__(self, *, title: str = "Tags:", nothing_text: str = NOTHING_SHOWN_TEXT) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._pipeline = pipeline_tags()
        self._nothing_text = nothing_text
        self._add_callbacks: list[Callable[[str], object]] = []
        self._remove_callbacks: list[Callable[[str], object]] = []
        self._tags: tuple[str, ...] | None = None
        self._buttons: dict[str, Any] = {}
        self._editable = True
        self._off_text = ""
        self._gates: tuple[Any, ...] = ()

        self._widget = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self._widget)
        row.setContentsMargins(0, 0, 0, 0)
        self._title = QtWidgets.QLabel(title)
        self._chips = QtWidgets.QWidget()
        self._chip_row = QtWidgets.QHBoxLayout(self._chips)
        self._chip_row.setContentsMargins(0, 0, 0, 0)
        self._empty = QtWidgets.QLabel(NO_TAGS_TEXT)
        self._empty.setAccessibleName("No tags")
        self._chip_row.addWidget(self._empty)
        # The tags keep their own width and sit next to the label (#1965); the stretch
        # after them takes the rest of the row.
        self._chip_row.addStretch(1)
        self._field = QtWidgets.QLineEdit()
        self._field.setAccessibleName("Add a tag")
        self._field.setPlaceholderText("Add a tag (Enter)")
        self._field.setToolTip(
            "Type a tag and press Enter to add it. A tag cannot contain a comma. "
            "Tags do not change accept, reject, the category or the ranker."
        )
        # A child of the row: with no parent, the garbage collector would destroy it (#2489).
        self._model = QtCore.QStringListModel([], self._widget)
        self._completer = QtWidgets.QCompleter(self._model, self._field)
        self._completer.setCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)
        self._field.setCompleter(self._completer)
        fit_text(self._field, "x" * TAG_FIELD_CHARS, self._field.placeholderText())
        self._field.returnPressed.connect(self._add)
        self._enter_guard = keep_enter(self._field)
        self._title.setBuddy(self._field)
        row.addWidget(self._title)
        row.addWidget(self._chips, 1)
        row.addWidget(self._field)
        self.clear()

    # --- accessors -----------------------------------------------------------

    @property
    def widget(self) -> QtWidgets.QWidget:
        """The row's ``QWidget``."""
        return self._widget

    @property
    def field(self) -> QtWidgets.QLineEdit:
        """The text field that adds a tag on ``Enter``."""
        return self._field

    @property
    def tags(self) -> tuple[str, ...]:
        """The tags the row shows, in stored order; ``()`` when none or nothing is shown."""
        return self._tags or ()

    def tag_button(self, tag: str) -> QtWidgets.QPushButton:
        """Return the button of the shown tag ``tag`` (``KeyError`` when it is not shown)."""
        return self._buttons[tag]

    def completions(self) -> list[str]:
        """Return the tags the field completes from."""
        return list(self._model.stringList())

    def unavailable_reason(self) -> str | None:
        """Why the controls are off, or ``None`` when they are on.

        Off while the project cannot be written (the reason given to
        [`set_editable`][]) and while nothing is shown.
        """
        if not self._editable:
            return self._off_text or _NOT_WRITABLE_TEXT
        if self._tags is None:
            return self._nothing_text
        return None

    # --- display -------------------------------------------------------------

    def show_tags(self, tags: Iterable[str]) -> None:
        """Show ``tags``, in their order. A tag of the pipeline gets a button that is off."""
        shown = tuple(tags)
        if shown == self._tags:
            self._sync_enabled()
            return
        self._tags = shown
        self._render()

    def clear(self) -> None:
        """Empty the row: nothing is shown, and the field is cleared."""
        self._tags = None
        self._field.clear()
        self._render()

    def set_completions(self, tags: Iterable[str]) -> None:
        """Complete the field from ``tags`` (the tags the project uses)."""
        self._model.setStringList([t for t in tags if t not in self._pipeline])

    def set_editable(self, editable: bool, reason: str = "") -> None:
        """Enable the controls only while the project can be written (and an item is shown)."""
        self._editable = bool(editable)
        self._off_text = "" if editable else reason
        self._sync_enabled()

    def gate(self, require: Callable[..., Any]) -> None:
        """Hand the enabled state of the field to the shell's requirement gates (#898).

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require]. The
        field needs an open project and its rule is [`unavailable_reason`][]. The tag
        buttons come and go with the shown tags, so the row sets their state itself, by
        the same rule.
        """
        from tether.gui.requirements import PROJECT_OPEN

        self._gates = (require(self._field, PROJECT_OPEN, rule=self.unavailable_reason),)
        self._sync_enabled()

    # --- actions -------------------------------------------------------------

    def add(self, text: str) -> None:
        """Put ``text`` in the field and add it, as ``Enter`` does."""
        self._field.setText(text)
        self._add()

    def remove(self, tag: str) -> None:
        """Remove the shown tag ``tag``, as a click on its button does."""
        self._remove(tag)

    def connect_add(self, callback: Callable[[str], object]) -> None:
        """Call ``callback(tag)`` each time the curator adds a tag."""
        self._add_callbacks.append(callback)

    def connect_remove(self, callback: Callable[[str], object]) -> None:
        """Call ``callback(tag)`` each time the curator removes a tag."""
        self._remove_callbacks.append(callback)

    def disconnect(self) -> None:
        """Detach every callback registered by [`connect_add`][] and [`connect_remove`][]."""
        self._add_callbacks.clear()
        self._remove_callbacks.clear()

    # --- internals -----------------------------------------------------------

    def _render(self) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        for button in self._buttons.values():
            self._chip_row.removeWidget(button)
            button.deleteLater()
        self._buttons = {}
        for tag in self.tags:
            text = tag.replace("&", "&&")  # a button reads a lone "&" as a mnemonic (#1870)
            button = QtWidgets.QPushButton(text if tag in self._pipeline else f"{text} ×")
            button.setFlat(True)
            button.setAccessibleName(f"Tag {tag}")
            # A focused button keeps Space and Enter (#832): it never takes the focus, so the
            # curation keys still reach the molecule list after a click.
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            # In a dialog, Enter in the field must never press a tag button and remove it.
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, t=tag: self._remove(t))
            self._chip_row.insertWidget(self._chip_row.count() - 1, button)
            self._buttons[tag] = button
        self._empty.setVisible(self._tags is not None and not self._tags)
        self._sync_enabled()

    def _sync_enabled(self) -> None:
        reason = self.unavailable_reason()
        for tag, button in self._buttons.items():
            if tag in self._pipeline:
                button.setEnabled(False)
                button.setToolTip(PIPELINE_TAG_TIP)
            else:
                button.setEnabled(reason is None)
                button.setToolTip(reason or f"Remove the tag {tag!r}")
        if self._gates:
            for gate in self._gates:
                gate.recheck()
            return
        self._field.setEnabled(reason is None)

    def _add(self) -> None:
        if self.unavailable_reason() is not None:
            return
        text = self._field.text().strip()
        if not text:
            return
        for callback in list(self._add_callbacks):
            callback(text)
        if text in self.tags:  # written: the owner showed the new tags
            self._field.clear()

    def _remove(self, tag: str) -> None:
        if self.unavailable_reason() is not None or tag in self._pipeline or tag not in self.tags:
            return
        for callback in list(self._remove_callbacks):
            callback(tag)
