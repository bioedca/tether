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

The row is presentational: it writes nothing and reads no project. Its controls are
enabled only while the shown molecule is rejected and the project can be written. Like
the dock, it imports Qt only when it is built.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from tether.services.curation import choosable_reject_reasons, reject_reason_meanings

if TYPE_CHECKING:
    from collections.abc import Callable

    from pyqtgraph.Qt import QtWidgets

__all__ = ["NOT_REJECTED_TEXT", "RejectReasonPanel", "reason_text"]

#: What the row shows while the shown molecule is not rejected.
NOT_REJECTED_TEXT = "not rejected"


def reason_text(reason: str, note: str = "", value: float | None = None) -> str:
    """Return the text that shows a reject's reason: the code, then its note or value."""
    parts = [reason]
    if value is not None and math.isfinite(value):
        parts.append(f"(value {value:g})")
    if note:
        parts.append(f"— {note}")
    return " ".join(parts)


class RejectReasonPanel:
    """The trace dock's row that shows a reject's reason and chooses another (#1496).

    Construct it with a live ``QApplication``. [`show_reason`][] shows the reject of the
    shown molecule (``None``: not rejected) and [`clear`][] empties the row when no
    molecule is shown. [`connect_apply`][] registers a callback that **Set reason** (or
    ``Enter`` in the note field) calls with the chosen code and note.
    """

    def __init__(self) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._choices = choosable_reject_reasons()
        self._meanings = reject_reason_meanings()
        self._callbacks: list[Callable[[str, str], object]] = []
        self._reason: str | None = None
        self._editable = True

        self._widget = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self._widget)
        row.setContentsMargins(0, 0, 0, 0)
        title = QtWidgets.QLabel("Reject reason:")
        self._current = QtWidgets.QLabel("")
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
        self._note = QtWidgets.QLineEdit()
        self._note.setAccessibleName("Note of the reject reason")
        self._note.setPlaceholderText("Note (the reason 'other' needs one)")
        self._note.returnPressed.connect(self._apply)
        self._button = QtWidgets.QPushButton("Set reason")
        self._button.setToolTip(
            "Give the reject of this molecule the chosen reason; Edit → Undo takes it back"
        )
        self._button.clicked.connect(self._apply)
        title.setBuddy(self._box)
        row.addWidget(title)
        row.addWidget(self._current, 1)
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
    def reason(self) -> str | None:
        """The reason the row shows, or ``None`` for a molecule not rejected or none shown."""
        return self._reason

    # --- display -------------------------------------------------------------

    def show_reason(self, reason: str | None, note: str = "", value: float | None = None) -> None:
        """Show the reject of the shown molecule; ``reason`` ``None`` means it is not rejected.

        The list selects ``reason`` when a curator may choose it, else ``unspecified``, and
        the note field takes ``note``, so **Set reason** with no change writes nothing new.
        """
        self._reason = reason
        if reason is None:
            self._current.setText(NOT_REJECTED_TEXT)
            self._current.setToolTip("")
            self._note.clear()
        else:
            self._current.setText(reason_text(reason, note, value))
            self._current.setToolTip(self._meanings.get(reason, ""))
            code = reason if reason in self._choices else self._choices[0]
            self._box.setCurrentIndex(self._choices.index(code))
            self._note.setText(note if reason in self._choices else "")
        self._sync_enabled()

    def clear(self) -> None:
        """Empty the row: no molecule is shown."""
        self._reason = None
        self._current.setText("")
        self._current.setToolTip("")
        self._note.clear()
        self._sync_enabled()

    def set_editable(self, editable: bool) -> None:
        """Enable the controls only while the project can be written (and a reject is shown)."""
        self._editable = bool(editable)
        self._sync_enabled()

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
        enabled = self._editable and self._reason is not None
        for control in (self._box, self._note, self._button):
            control.setEnabled(enabled)

    def _apply(self) -> None:
        if self._reason is None or not self._editable:
            return
        reason = self._choices[self._box.currentIndex()]
        note = self._note.text()
        for callback in list(self._callbacks):
            callback(reason, note)


def _tool_tip_role() -> object:
    from pyqtgraph.Qt import QtCore

    return QtCore.Qt.ItemDataRole.ToolTipRole
