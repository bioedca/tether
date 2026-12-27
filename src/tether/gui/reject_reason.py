# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The reject reason row of the trace dock (#1496, PRD §7.2).

A reject has a reason, one code of the fixed list
[`REJECT_REASONS`][tether.project.labels.REJECT_REASONS]. The reject key stays one key: a
reject with no choice records ``unspecified``. [`RejectReasonPanel`][] is the row under the
plots of the [`TraceDock`][tether.gui.trace_dock.TraceDock] that shows the reason of the
shown molecule's reject and lets the curator choose another:

- the current reason, with its note, or with its value for a ``threshold`` reject;
- a list of the codes a curator may choose (every code but ``threshold``, which a score
  threshold writes with its value);
- a note field (the code ``other`` needs a note);
- **Set reason**, which hands the chosen code and note to the callbacks the shell
  connects. The shell runs the ``label reject`` service command, so the application and
  ``tether label reject`` write the same rows.

The row has two lines: the reason shown, then the list, the note field (wide enough for
its placeholder) and **Set reason** (#1965). The reason shown is cut with ``…`` where it has
too little room, so a long note never makes the window wider; its tooltip has the whole note
(#1920).

The row is presentational: it writes nothing and reads no project. Its controls are
enabled only while the shown molecule is rejected and the project can be written, and
**Set reason** only while a code is chosen. In the application the shell's requirement
gates own that state ([`RejectReasonPanel.gate`][]), so each control says why it is off.
Like the dock, it imports Qt only when it is built.
"""

from __future__ import annotations

import html
import math
import textwrap
from typing import TYPE_CHECKING, Any

from tether.gui.tags import elided_label, fit_text, keep_enter
from tether.services.curation import choosable_reject_reasons, reject_reason_meanings

if TYPE_CHECKING:
    from collections.abc import Callable

    from pyqtgraph.Qt import QtWidgets

__all__ = [
    "CHOOSE_A_REASON_TEXT",
    "NOT_REJECTED_TEXT",
    "NO_MOLECULE_TEXT",
    "NO_REJECT_TEXT",
    "RejectReasonPanel",
    "reason_text",
]

#: What the row shows while the shown molecule is not rejected.
NOT_REJECTED_TEXT = "not rejected"

#: Why the controls are off while no molecule is shown.
NO_MOLECULE_TEXT = "Not available: no molecule is selected."

#: Why the controls are off while the shown molecule is not rejected.
NO_REJECT_TEXT = "Not available: the selected molecule is not rejected. Reject it first."

#: Why **Set reason** is off while the list selects no code (a ``threshold`` reject).
CHOOSE_A_REASON_TEXT = "Not available: choose a reason in the list first."

#: Why the controls are off when the shell gives no reason of its own.
_NOT_WRITABLE_TEXT = "Not available: the project cannot be written now."


def reason_text(reason: str, note: str = "", value: float | None = None) -> str:
    """Return the text that shows a reject's reason: the code, then its note or value."""
    parts = [reason]
    if value is not None and math.isfinite(value):
        parts.append(f"(value {value:g})")
    if note:
        parts.append(f"— {note}")
    return " ".join(parts)


def _tool_tip(meaning: str, note: str) -> str:
    """Give the meaning of a reason and the whole note, in lines that fit on a screen."""
    if not note:
        return meaning
    lines = [*([meaning] if meaning else []), *textwrap.wrap(f"Note: {note}", 80)]
    # Escaped, so that a "<" in the note of a curator is shown and not read as markup.
    return f'<p style="white-space:pre">{"<br>".join(map(html.escape, lines))}</p>'


class RejectReasonPanel:
    """The trace dock's row that shows a reject's reason and chooses another (#1496).

    Construct it with a live ``QApplication``. [`show_reason`][] shows the reject of the
    shown molecule (``None``: not rejected) and [`clear`][] empties the row when no
    molecule is shown. [`connect_apply`][] registers a callback that **Set reason** (or
    ``Enter`` in the note field) calls with the chosen code and note. [`gate`][] hands
    the enabled state of the controls to the shell's requirement gates.
    """

    def __init__(self) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._choices = choosable_reject_reasons()
        self._meanings = reject_reason_meanings()
        self._callbacks: list[Callable[[str, str], object]] = []
        self._reason: str | None = None
        self._shown: tuple[str | None, str, float | None] | None = None
        self._editable = True
        self._off_text = ""
        self._gates: tuple[Any, ...] = ()

        self._widget = QtWidgets.QWidget()
        # Two lines (#1965): the reason shown, then the controls that choose another. On
        # one line the note field was squeezed until its placeholder was cut.
        lines = QtWidgets.QVBoxLayout(self._widget)
        lines.setContentsMargins(0, 0, 0, 0)
        shown = QtWidgets.QHBoxLayout()
        row = QtWidgets.QHBoxLayout()
        lines.addLayout(shown)
        lines.addLayout(row)
        title = QtWidgets.QLabel("Reject reason:")
        self._current = elided_label("threshold…")
        self._current.setAccessibleName("Reason of the reject")
        self._box = QtWidgets.QComboBox()
        self._box.setAccessibleName("Choose a reject reason")
        self._box.setToolTip("The reasons a curator may choose; 'threshold' is a score threshold's")
        for i, code in enumerate(self._choices):
            self._box.addItem(code)
            self._box.setItemData(i, self._meanings.get(code, ""), _tool_tip_role())
        # A focused combo box keeps its own keys (Space opens it, the arrows change the
        # entry), as the molecule filter does, so a key here never curates a molecule.
        self._box.setProperty("tetherTextEntry", True)
        self._box.currentIndexChanged.connect(lambda _index: self._sync_enabled())
        self._note = QtWidgets.QLineEdit()
        self._note.setAccessibleName("Note of the reject reason")
        self._note.setPlaceholderText("Note (the reason 'other' needs one)")
        fit_text(self._note, self._note.placeholderText())
        self._note.returnPressed.connect(self._apply)
        # Enter applies once and stops here: it never presses Set reason or a host's
        # default button as well (#1963).
        self._enter_guard = keep_enter(self._note)
        self._button = QtWidgets.QPushButton("Set reason")
        self._button.setToolTip(
            "Give the reject of this molecule the chosen reason; Edit → Undo takes it back"
        )
        self._button.clicked.connect(self._apply)
        title.setBuddy(self._box)
        shown.addWidget(title)
        shown.addWidget(self._current, 1)
        row.addWidget(self._box)
        row.addWidget(self._note, 1)
        row.addWidget(self._button)
        self.clear()

    # --- accessors -----------------------------------------------------------

    @property
    def widget(self) -> QtWidgets.QWidget:
        """The row's ``QWidget``."""
        return self._widget

    @property
    def current_label(self) -> QtWidgets.QLabel:
        """The label that shows the reason of the shown reject."""
        return self._current

    @property
    def reason_box(self) -> QtWidgets.QComboBox:
        """The list of the codes a curator may choose."""
        return self._box

    @property
    def note_field(self) -> QtWidgets.QLineEdit:
        """The note of the chosen reason."""
        return self._note

    @property
    def apply_button(self) -> QtWidgets.QPushButton:
        """**Set reason**: hands the chosen code and note to the connected callbacks."""
        return self._button

    @property
    def choices(self) -> tuple[str, ...]:
        """The codes the list offers, in its order."""
        return self._choices

    @property
    def controls(self) -> tuple[Any, ...]:
        """The list, the note field and **Set reason**: the controls that can be off."""
        return (self._box, self._note, self._button)

    @property
    def reason(self) -> str | None:
        """The reason the row shows, or ``None`` for a molecule not rejected or none shown."""
        return self._reason

    def unavailable_reason(self, *, choice: bool = False) -> str | None:
        """Why the controls are off, or ``None`` when they are on.

        Off while the project cannot be written (the reason the shell gave to
        [`set_editable`][]), while no molecule is shown and while the shown molecule is not
        rejected. With ``choice``, the reason of **Set reason**: also off while the list
        selects no code.
        """
        if not self._editable:
            return self._off_text or _NOT_WRITABLE_TEXT
        if self._shown is None:
            return NO_MOLECULE_TEXT
        if self._reason is None:
            return NO_REJECT_TEXT
        if choice and self._box.currentIndex() < 0:
            return CHOOSE_A_REASON_TEXT
        return None

    # --- display -------------------------------------------------------------

    def show_reason(self, reason: str | None, note: str = "", value: float | None = None) -> None:
        """Show the reject of the shown molecule; ``reason`` ``None`` means it is not rejected.

        The list selects ``reason`` and the note field takes ``note``. A ``threshold``
        reject selects no code and empties the note, so **Set reason** waits for a choice
        rather than replacing the threshold reject. Shown again with the same reject (a
        refresh of the list), the row keeps what the curator has chosen and typed.
        """
        if value is not None and not math.isfinite(value):
            value = None
        shown = (reason, note, value)
        if shown == self._shown:
            self._sync_enabled()
            return
        self._shown = shown
        self._reason = reason
        if reason is None:
            self._show_current(NOT_REJECTED_TEXT)
            self._note.clear()
        else:
            choosable = reason in self._choices
            # The note of a threshold reject is a record of the model, not words of a
            # curator, so the line leaves it to the tooltip (#1920).
            self._show_current(
                reason_text(reason, note if choosable else "", value),
                tip=_tool_tip(self._meanings.get(reason, ""), note),
                spoken=reason_text(reason, note, value),
            )
            self._box.setCurrentIndex(self._choices.index(reason) if choosable else -1)
            self._note.setText(note if choosable else "")
        self._sync_enabled()

    def clear(self) -> None:
        """Empty the row: no molecule is shown."""
        self._shown = None
        self._reason = None
        self._show_current("")
        self._note.clear()
        self._sync_enabled()

    def _show_current(self, text: str, *, tip: str = "", spoken: str = "") -> None:
        """Show ``text`` as the reason; ``spoken`` is the whole of it, for a screen reader."""
        self._current.setText(text)
        self._current.setToolTip(tip)
        self._current.setAccessibleDescription(spoken or text)

    def set_editable(self, editable: bool, reason: str = "") -> None:
        """Enable the controls only while the project can be written (and a reject is shown).

        ``reason`` says why the project cannot be written; the gates show it.
        """
        self._editable = bool(editable)
        self._off_text = "" if editable else reason
        self._sync_enabled()

    def gate(self, require: Callable[..., Any]) -> None:
        """Hand the enabled state of the controls to the shell's requirement gates (#898).

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require]. Each
        control needs an open project, and its rule is [`unavailable_reason`][] (with
        ``choice`` for **Set reason**). From then on the gates own the enabled state, the
        tooltip and the accessible description of the controls.
        """
        from tether.gui.requirements import PROJECT_OPEN

        self._gates = (
            require(self._box, PROJECT_OPEN, rule=self.unavailable_reason),
            require(self._note, PROJECT_OPEN, rule=self.unavailable_reason),
            require(self._button, PROJECT_OPEN, rule=lambda: self.unavailable_reason(choice=True)),
        )

    def choose(self, reason: str, note: str = "") -> None:
        """Select ``reason`` in the list and write ``note`` in the note field (no write)."""
        self._box.setCurrentIndex(self._choices.index(reason))
        self._note.setText(note)

    def connect_apply(self, callback: Callable[[str, str], object]) -> None:
        """Call ``callback(reason, note)`` each time the curator sets a reason."""
        self._callbacks.append(callback)

    def disconnect_apply(self) -> None:
        """Detach every callback registered by [`connect_apply`][]."""
        self._callbacks.clear()

    def _sync_enabled(self) -> None:
        if self._gates:
            for gate in self._gates:
                gate.recheck()
            return
        on = self.unavailable_reason() is None
        self._box.setEnabled(on)
        self._note.setEnabled(on)
        self._button.setEnabled(self.unavailable_reason(choice=True) is None)

    def _apply(self) -> None:
        if self.unavailable_reason(choice=True) is not None:
            return
        reason = self._choices[self._box.currentIndex()]
        note = self._note.text()
        for callback in list(self._callbacks):
            callback(reason, note)


def _tool_tip_role() -> object:
    from pyqtgraph.Qt import QtCore

    return QtCore.Qt.ItemDataRole.ToolTipRole
