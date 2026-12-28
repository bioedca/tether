# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The condition-validation / confirm-correct / merge dialog (PRD §5.1, §7.6; FR-ANNOTATE).

The GUI surface for the M4 annotation step (PRD §7 FR-ANNOTATE). Its headless core landed
earlier: [`tether.project.conditions.validate_conditions`][] (referential-integrity
report), [`sync_conditions`][tether.project.conditions.sync_conditions] (materialize provisional
rows), and the transactional re-key + human-confirmed merge
([`preview_rekey`][tether.project.conditions.preview_rekey] /
[`rekey_condition`][tether.project.conditions.rekey_condition]). This module renders that as a
per-condition **confirm / correct** prompt:

* **Confirm the provisional ids** — [`ConditionValidationDialog.materialize`][]
  runs ``sync_conditions`` so every provisional ``condition_id`` a *faithful witness*
  supports becomes a real ``/conditions`` row (a *dangling* reference → *ok*). This is
  the "the filename parse was right" path (PRD §7.6).
* **Correct a mis-parsed id** — [`ConditionValidationDialog.apply_correction`][]
  takes the corrected [`ConditionKey`][tether.io.filename.ConditionKey] (built in the
  [`ConditionKeyEditor`][]) and **transactionally re-keys every affected molecule**
  via ``rekey_condition``, which stamps an audit entry.
* **Free tags** — the selected condition's free tags (#634, PRD §7.6) are shown and
  edited in a [`TagPanel`][tether.gui.tags.TagPanel] under the table: a click removes a
  tag, ``Enter`` in the field adds one. The writes go through
  [`add_condition_tag`][tether.services.curation.add_condition_tag] and
  [`remove_condition_tag`][tether.services.curation.remove_condition_tag], each with a
  ``/settings/tag_audit`` row; a refused tag (one with a comma) is reported in the dialog.
* **Human-confirmed merge** — when the correction lands on a condition that already has
  members, the re-key would *merge* two conditions; the dialog first previews it
  ([`preview_rekey`][tether.project.conditions.preview_rekey]) and only proceeds if the injected
  [`confirm_merge`][tether.gui.conditions.ConditionValidationDialog.confirm_merge] callback returns
  ``True`` (a
  ``Yes/No`` prompt by default) — never silent on a ~100-video condition (§5.1).

**Plain words (#1968).** The window says *named*, *not named yet* and *needs checking* for
``ok``, ``dangling`` and ``inconsistent``, and its buttons read **Use the names from the file
names** (materialize) and **Name this condition…** (re-key). The technical terms show only at
the Expert detail level (``TECHNICAL_TERMS``). A condition with no name has a hint of its
members in the **Files** column (#2038). Each
field of the editor is an editable list of the values the project already uses, with its unit
beside it. The records written and the validation rules are unchanged.

Design notes (mirroring the other [`tether.gui`][] dialogs, e.g.
[`tether.gui.reconcile.ReconcileDialog`][]):

* **Composition wrapper.** It *holds* a ``QDialog`` rather than subclassing one, and
  imports Qt lazily inside ``__init__`` (via `pyqtgraph.Qt`), so importing this
  module costs no Qt. A live ``QApplication`` (the shell / ``qtbot``) must exist to
  construct it.
* **Writes go through the [`Project`][tether.project.core.Project]** handle, so the §5.4
  single-writer lock is honored (a foreign lock refuses the re-key/sync). A shell-owned
  retained session also injects an exact-nonce guard at each persistence boundary;
  standalone dialog construction keeps the ordinary Project behavior.
* **The merge confirmation is an injected callback**, not a hard-wired modal, so the
  never-silent-merge contract is driven deterministically in headless tests.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from pyqtgraph.Qt import QtWidgets

    from tether.gui.tags import TagPanel
    from tether.io.filename import ConditionKey
    from tether.project.conditions import RekeyPreview, RekeyResult
    from tether.project.core import Project

__all__ = ["ConditionKeyEditor", "ConditionValidationDialog"]

#: The eight identity fields of a `ConditionKey`, in the
#: order the editor shows them: ``(attribute, label, is_numeric)``. The numeric fields
#: are optional (empty text ↔ ``None``; the canonical key hashes an absent numeric as
#: JSON ``null``), so a blank cell round-trips to the same id.
_KEY_FIELDS: tuple[tuple[str, str, bool], ...] = (
    ("construct_variant", "Construct / variant", False),
    ("dye", "Dye", False),
    ("ligand", "Ligand", False),
    ("ligand_concentration", "Ligand concentration", True),
    ("ligand_concentration_unit", "Concentration unit", False),
    ("buffer", "Buffer", False),
    ("temperature_c", "Temperature", True),
    ("laser_power", "Laser power", True),
)

#: The unit shown beside a numeric field (#1968). The concentration has no fixed unit:
#: its own unit field sits beside it instead. The store keeps no unit for the laser
#: power; mW is the unit the table summary has always shown (``_key_summary``).
_FIXED_UNITS: dict[str, str] = {"temperature_c": "°C", "laser_power": "mW"}

_STATUS_OK = "ok"
_STATUS_DANGLING = "dangling"
_STATUS_INCONSISTENT = "inconsistent"

#: What the dialog shows for each status, in plain words (#1968). The technical term
#: is added at the Expert detail level only.
_STATUS_TEXT: dict[str, str] = {
    _STATUS_OK: "named",
    _STATUS_DANGLING: "not named yet",
    _STATUS_INCONSISTENT: "needs checking",
}

#: The buttons of the dialog (#1968).
NAME_FROM_FILES_TEXT = "Use the names from the file names"
NAME_THIS_TEXT = "Name this condition…"

#: The plain words and the technical terms they stand for, shown at the Expert level
#: (#1968); ``docs/how-to/curate-traces.md`` keeps the same table.
TECHNICAL_TERMS: tuple[tuple[str, str], ...] = (
    ("named", "ok: the molecules' condition id has its /conditions row"),
    ("not named yet", "dangling: no /conditions row for the condition id"),
    ("needs checking", "inconsistent: the row's fields no longer hash to its id"),
    (NAME_FROM_FILES_TEXT, "materialize: sync_conditions writes the provisional rows"),
    (NAME_THIS_TEXT, "re-key: rekey_condition moves every molecule to the new id"),
)


def _fmt_num(value: float | None) -> str:
    """A numeric key field as editable text (``None`` → ``""``; ``600.0`` → ``"600"``).

    Uses ``repr`` (the shortest string that round-trips a float **exactly**) — not
    ``%g`` — so prefilling the editor from a stored key and pressing OK unchanged
    rebuilds the *same* ``condition_id``; a high-precision numeric (e.g. ``1234567.0``)
    is not silently truncated into a different id. An integral value drops the ``.0``.
    """
    if value is None:
        return ""
    if math.isfinite(value) and value == int(value):
        return str(int(value))
    return repr(value)


def _parse_num(text: str) -> float | None:
    """Parse an editor numeric cell back to ``float | None`` (blank → ``None``).

    Raises `ValueError` on a non-empty, non-numeric value so a typo cannot be
    silently coerced into the id (the never-silent contract).
    """
    stripped = text.strip()
    if not stripped:
        return None
    return float(stripped)


#: The editor's technical note, shown at the Expert level only (#1968).
_EDITOR_TECHNICAL_NOTE = (
    "Technical: saving re-keys every molecule of this condition (rekey_condition) to the "
    "condition_id of the new key and writes a /settings/condition_audit entry."
)


def _technical_terms_text() -> str:
    """The plain words and their technical terms, one per line, for the Expert level."""
    lines = [f"{plain}: {term}" for plain, term in TECHNICAL_TERMS]
    return "Technical terms\n" + "\n".join(lines)


def _completion_values(keys: Iterable[ConditionKey]) -> dict[str, list[str]]:
    """The values each key field already has in the project, as the editor shows them (#1968).

    Numerics are formatted as the editor formats them (``_fmt_num``), so a picked value
    rebuilds the same number. Blank values are left out; the list is sorted, ignoring case.
    """
    values: dict[str, set[str]] = {attr: set() for attr, _label, _num in _KEY_FIELDS}
    for key in keys:
        for attr, _label, is_numeric in _KEY_FIELDS:
            raw = getattr(key, attr)
            text = _fmt_num(raw) if is_numeric else str(raw)
            if text:
                values[attr].add(text)
    return {attr: sorted(found, key=str.casefold) for attr, found in values.items()}


def _key_summary(key: ConditionKey) -> str:
    """A one-line human summary of a condition key for the table (identity fields only)."""
    parts = [key.construct_variant or "—"]
    if key.dye:
        parts.append(key.dye)
    if key.ligand:
        conc = ""
        if key.ligand_concentration is not None:
            conc = f"@{key.ligand_concentration:g}{key.ligand_concentration_unit}"
        parts.append(f"{key.ligand}{conc}")
    if key.buffer:
        parts.append(key.buffer)
    if key.temperature_c is not None:
        parts.append(f"{key.temperature_c:g}°C")
    if key.laser_power is not None:
        parts.append(f"{key.laser_power:g}mW")
    return " · ".join(parts)


def _file_hint(names: Sequence[str]) -> str:
    """The hint of a condition's source files: one file name and the number of others (#2038).

    ``names`` has one name for each movie of the condition
    ([`condition_files`][tether.services.curation.condition_files]), so naming another
    condition does not change the hint.
    """
    if not names:
        return ""
    first = next((name for name in names if name), "file name not recorded")
    others = len(names) - 1
    return f"{first} and {others} more" if others else first


class ConditionKeyEditor:
    """A form for a corrected [`ConditionKey`][tether.io.filename.ConditionKey] (PRD §7.6).

    The eight identity fields (numerics blank-for-absent), each an editable pick-list of the
    values the project already uses (``completions``, #1968) with its unit beside it.
    Prefilled from the current key when correcting a materialized condition; blank for a
    dangling one. [`key`][] builds the edited key, raising `ValueError` on a bad numeric.
    """

    def __init__(
        self,
        initial_key: ConditionKey | None = None,
        *,
        completions: Mapping[str, Sequence[str]] | None = None,
        expert: bool = False,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._dialog = QtWidgets.QDialog(parent)
        self._dialog.setWindowTitle("Name this condition")
        layout = QtWidgets.QVBoxLayout(self._dialog)
        intro = QtWidgets.QLabel(
            "Describe the condition. Leave a number blank if it does not apply. Every "
            "molecule of the selected condition takes the new name. Each field offers the "
            "values this project already uses."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        #: The technical note, shown at the Expert detail level only (#1968).
        self._expert_note = QtWidgets.QLabel(_EDITOR_TECHNICAL_NOTE if expert else "")
        self._expert_note.setWordWrap(True)
        # In the layout first: a widget with no parent would show as a window (#2190).
        layout.addWidget(self._expert_note)
        self._expert_note.setVisible(expert)

        completions = completions or {}
        self._combos: dict[str, QtWidgets.QComboBox] = {}
        self._edits: dict[str, QtWidgets.QLineEdit] = {}
        for attr, label, _is_numeric in _KEY_FIELDS:
            combo = self._pick_list(label, completions.get(attr, ()))
            self._combos[attr] = combo
            self._edits[attr] = combo.lineEdit()

        form = QtWidgets.QFormLayout()
        for attr, label, _is_numeric in _KEY_FIELDS:
            if attr == "ligand_concentration_unit":
                continue  # it sits beside the concentration, as that field's unit
            combo = self._combos[attr]
            if attr == "ligand_concentration":
                row = QtWidgets.QHBoxLayout()
                row.addWidget(combo, 1)
                unit_label = QtWidgets.QLabel("unit")
                unit_combo = self._combos["ligand_concentration_unit"]
                unit_label.setBuddy(unit_combo)
                row.addWidget(unit_label)
                row.addWidget(unit_combo)
                form.addRow(label, row)
                caption = form.labelForField(row)
                if isinstance(caption, QtWidgets.QLabel):
                    caption.setBuddy(combo)
            elif attr in _FIXED_UNITS:
                row = QtWidgets.QHBoxLayout()
                row.addWidget(combo, 1)
                unit = QtWidgets.QLabel(_FIXED_UNITS[attr])
                unit.setAccessibleName(f"{label} unit")
                row.addWidget(unit)
                form.addRow(label, row)
                caption = form.labelForField(row)
                if isinstance(caption, QtWidgets.QLabel):
                    caption.setBuddy(combo)
            else:
                form.addRow(label, combo)
        layout.addLayout(form)

        self._error = QtWidgets.QLabel("")
        # The theme's style sheet colours it with the "reject" state token.
        self._error.setProperty("tetherRole", "error")
        self._error.setVisible(False)
        layout.addWidget(self._error)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self._dialog.reject)
        layout.addWidget(buttons)

        if initial_key is not None:
            self.set_key(initial_key)

    @staticmethod
    def _pick_list(label: str, values: Sequence[str]) -> QtWidgets.QComboBox:
        """An editable list of the values already used, which starts blank (#1968).

        It completes in a popup only: an inline completion would select the rest of a
        longer value (``10`` → ``100``) and that text would be read as typed.
        """
        from pyqtgraph.Qt import QtWidgets

        combo = QtWidgets.QComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        combo.addItems(list(values))
        combo.setCurrentIndex(-1)
        combo.setEditText("")
        combo.setAccessibleName(label)
        completer = combo.completer()
        if completer is not None:
            completer.setCompletionMode(QtWidgets.QCompleter.CompletionMode.PopupCompletion)
        return combo

    @property
    def dialog(self) -> QtWidgets.QDialog:
        """The wrapped "Name this condition" ``QDialog`` holding the eight-field form."""
        return self._dialog

    def field(self, attr: str) -> QtWidgets.QLineEdit:
        """The text field for a key attribute (raises ``KeyError`` if unknown)."""
        return self._edits[attr]

    def pick_list(self, attr: str) -> QtWidgets.QComboBox:
        """The editable list of a key attribute's existing values (raises ``KeyError``)."""
        return self._combos[attr]

    def unit_text(self, attr: str) -> str:
        """The unit shown beside a key attribute: ``""`` for a field that has none (#1968).

        The concentration's unit is the text of its own unit field.
        """
        if attr == "ligand_concentration":
            return self._edits["ligand_concentration_unit"].text()
        if attr not in self._edits:
            raise KeyError(attr)
        return _FIXED_UNITS.get(attr, "")

    @property
    def expert_note(self) -> QtWidgets.QLabel:
        """The technical note, visible at the Expert detail level only (#1968)."""
        return self._expert_note

    def set_key(self, key: ConditionKey) -> None:
        """Prefill the form from ``key`` (numerics rendered blank-for-``None``)."""
        for attr, _label, is_numeric in _KEY_FIELDS:
            value = getattr(key, attr)
            self._edits[attr].setText(_fmt_num(value) if is_numeric else str(value))

    def key(self) -> ConditionKey:
        """Build the edited [`ConditionKey`][] (raises ``ValueError`` on a bad numeric)."""
        from tether.io.filename import ConditionKey

        values: dict[str, object] = {}
        for attr, label, is_numeric in _KEY_FIELDS:
            text = self._edits[attr].text()
            if is_numeric:
                try:
                    values[attr] = _parse_num(text)
                except ValueError:
                    raise ValueError(f"{label!r} must be a number or blank, got {text!r}") from None
            else:
                values[attr] = text.strip()
        return ConditionKey(**values)  # type: ignore[arg-type]

    def _on_accept(self) -> None:
        """Validate the numerics before accepting; keep the dialog open on a bad value."""
        try:
            self.key()
        except ValueError as exc:
            self._error.setText(str(exc))
            self._error.setVisible(True)
            return
        self._dialog.accept()

    def exec(self) -> ConditionKey | None:
        """Show modally; return the edited key on OK, ``None`` on Cancel."""
        from pyqtgraph.Qt import QtWidgets

        if self._dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            return self.key()
        return None


class ConditionValidationDialog:
    """A per-condition confirm/correct prompt over `validate_conditions` (PRD §5.1)."""

    _COLUMNS = ("Condition", "Molecules", "Status", "Tags", "Files")

    def __init__(
        self,
        project: Project,
        *,
        confirm_merge: Callable[[RekeyPreview], bool] | None = None,
        writer_guard: Callable[[], object] | None = None,
        labeler: str | None = None,
        expert: bool = False,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._project = project
        #: Whether the technical terms show beside the plain words: the Expert detail
        #: level (#1968). Simple, the default, shows plain words only.
        self._expert = bool(expert)
        #: The human-confirmed-merge gate (§5.1). Injected in tests; a ``Yes/No`` modal
        #: by default. Returning ``False`` aborts the re-key with nothing written.
        self.confirm_merge: Callable[[RekeyPreview], bool] = (
            confirm_merge if confirm_merge is not None else self._default_confirm_merge
        )
        #: Optional retained-session assertion supplied by TetherShell. Standalone
        #: dialogs keep the Project mutators' normal identity-only guard.
        self._writer_guard = writer_guard
        #: The curator name a re-key's audit entry carries (#628); ``None`` lets the
        #: project default it to the operating-system user, as before.
        self._labeler = labeler
        #: ``condition_id`` per table row, in row order (the table shows summaries).
        self._row_ids: list[str] = []
        #: The tags of each ``/conditions`` row, by ``condition_id`` (#634).
        self._condition_tags: dict[str, tuple[str, ...]] = {}

        self._dialog = QtWidgets.QDialog(parent)
        self._dialog.setWindowTitle("Conditions")
        layout = QtWidgets.QVBoxLayout(self._dialog)

        self._header = QtWidgets.QLabel("")
        layout.addWidget(self._header)
        #: The plain words and their technical terms, shown at the Expert level (#1968).
        self._details = QtWidgets.QLabel("")
        self._details.setWordWrap(True)
        self._details.setAccessibleName("Technical terms of the Conditions window")
        layout.addWidget(self._details)

        self._table = QtWidgets.QTableWidget(0, len(self._COLUMNS))
        self._table.setHorizontalHeaderLabels(list(self._COLUMNS))
        # Files shows beside the condition; the other columns keep their numbers (#2038).
        self._table.horizontalHeader().moveSection(self._COLUMNS.index("Files"), 1)
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setTabKeyNavigation(False)  # Tab leaves the table (#2141)
        self._table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self._table)

        # The free tags of the selected condition (#634).
        from tether.gui.tags import TagPanel

        self._tags = TagPanel(
            title="Tags of the selected condition:",
            nothing_text="Not available: name the selected condition first.",
        )
        self._tags.connect_add(lambda tag: self._on_tag(tag, add=True))
        self._tags.connect_remove(lambda tag: self._on_tag(tag, add=False))
        self._tag_note = QtWidgets.QLabel("")
        self._tag_note.setWordWrap(True)
        self._tag_note.setAccessibleName("Result of the last tag edit")
        layout.addWidget(self._tags.widget)
        layout.addWidget(self._tag_note)
        self._table.itemSelectionChanged.connect(self._show_selected_tags)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        self._materialize_button = buttons.addButton(
            NAME_FROM_FILES_TEXT, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole
        )
        self._materialize_button.setToolTip(
            "Name each condition that is not named yet from the names of its movie files."
        )
        self._materialize_button.clicked.connect(self._on_materialize)
        self._correct_button = buttons.addButton(
            NAME_THIS_TEXT, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole
        )
        self._correct_button.setToolTip(
            "Type or pick the details of the selected condition. Every molecule of the "
            "condition takes the new name."
        )
        self._correct_button.clicked.connect(self._prompt_correction)
        buttons.rejected.connect(self._dialog.reject)
        # No button is the default: Enter in the tag field pressed the naming button
        # before, and Enter elsewhere could close the dialog (#1963).
        for button in buttons.buttons():
            button.setAutoDefault(False)
        layout.addWidget(buttons)
        # Enter on the button that has the focus still presses it (#2020).
        from tether.gui.category_editor import press_focused_button_on_enter

        self._button_guard = press_focused_button_on_enter(self._dialog)

        self._apply_detail_level()
        self.refresh()
        self._fit_to_table()

    # --- accessors (test seams) -------------------------------------------- #

    @property
    def dialog(self) -> QtWidgets.QDialog:
        """The wrapped "Conditions" ``QDialog`` holding the header, table and buttons."""
        return self._dialog

    @property
    def header(self) -> QtWidgets.QLabel:
        """The line that counts the conditions by status."""
        return self._header

    @property
    def details(self) -> QtWidgets.QLabel:
        """The table of technical terms, visible at the Expert level only (#1968)."""
        return self._details

    @property
    def name_from_files_button(self) -> QtWidgets.QPushButton:
        """**Use the names from the file names**: writes the provisional rows (#1968)."""
        return self._materialize_button

    @property
    def name_this_button(self) -> QtWidgets.QPushButton:
        """**Name this condition…**: opens the editor for the selected condition (#1968)."""
        return self._correct_button

    @property
    def expert(self) -> bool:
        """Whether the dialog shows the technical terms (the Expert detail level)."""
        return self._expert

    def set_expert(self, expert: bool) -> None:
        """Show (Expert) or hide (Simple) the technical terms, and redraw the table."""
        self._expert = bool(expert)
        self._apply_detail_level()
        self.refresh()

    def _apply_detail_level(self) -> None:
        # The text is empty at Simple, not only hidden, so nothing technical is read out.
        self._details.setText(_technical_terms_text() if self._expert else "")
        self._details.setVisible(self._expert)

    @property
    def table(self) -> QtWidgets.QTableWidget:
        """The single-row-selection ``QTableWidget`` of conditions, one per row.

        The **Files** column shows only while a condition has no name (#2038).
        """
        return self._table

    @property
    def tags(self) -> TagPanel:
        """The row that shows and edits the free tags of the selected condition (#634)."""
        return self._tags

    @property
    def tag_note(self) -> QtWidgets.QLabel:
        """The line that says what the last tag edit did, or why it was refused."""
        return self._tag_note

    def row_condition_ids(self) -> list[str]:
        """The ``condition_id`` shown on each table row, in row order."""
        return list(self._row_ids)

    def status_of(self, condition_id: str) -> str:
        """A referenced condition's status: ``ok`` / ``dangling`` / ``inconsistent``."""
        report = self._project.validate_conditions()
        if condition_id in report.dangling:
            return _STATUS_DANGLING
        if condition_id in report.inconsistent:
            return _STATUS_INCONSISTENT
        return _STATUS_OK

    def select_condition(self, condition_id: str) -> None:
        """Select the table row for ``condition_id`` (raises ``KeyError`` if not shown)."""
        try:
            row = self._row_ids.index(condition_id)
        except ValueError:
            raise KeyError(condition_id) from None
        self._table.selectRow(row)

    def selected_condition_id(self) -> str | None:
        """The ``condition_id`` of the selected row, or ``None`` if nothing is selected."""
        row = self._table.currentRow()
        if row < 0 or row >= len(self._row_ids):
            return None
        return self._row_ids[row]

    # --- behaviour --------------------------------------------------------- #

    def _fit_to_table(self) -> None:
        """Open wide enough for every column shown, as far as the screen allows (#2271).

        This sets the first size only, so a width that the user drags to is kept.
        """
        from pyqtgraph.Qt import QtGui

        self._dialog.ensurePolished()
        table = self._table
        margins = self._dialog.layout().contentsMargins()
        # Room for the vertical bar too: a later edit can add the row that brings it.
        bar = table.verticalScrollBar().sizeHint().width()
        columns = table.horizontalHeader().length() + 2 * table.frameWidth()
        size = self._dialog.sizeHint()
        size.setWidth(max(size.width(), columns + bar + margins.left() + margins.right()))
        # The dialog opens on the screen of its parent. Never ask the dialog for its screen:
        # PySide ties the screen object to it, and a later call crashes once it is deleted.
        parent = self._dialog.parentWidget()
        screen = QtGui.QGuiApplication.primaryScreen() if parent is None else parent.screen()
        self._dialog.resize(size.boundedTo(screen.availableSize()))

    def _on_materialize(self) -> None:
        """Materialize button slot — guarded so a refused/failed write reports, not escapes.

        A foreign single-writer lock (§5.4) makes ``sync_conditions`` raise
        [`LockedError`][tether.project.lock.LockedError]; catching it here surfaces the cause to
        the curator instead of letting the exception escape the Qt slot (which would crash
        or silently swallow it), matching the shell's write-action convention.
        """
        try:
            self.materialize()
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._report_error(exc)

    def materialize(self) -> None:
        """Confirm the provisional ids: materialize every faithful-witness ``/conditions`` row."""
        if self._writer_guard is not None:
            self._writer_guard()
        self._project.sync_conditions()
        self.refresh()

    def apply_correction(self, from_condition_id: str, to_key: ConditionKey) -> RekeyResult | None:
        """Re-key ``from_condition_id`` → ``to_key``, human-confirming a merge (§5.1).

        Previews first; a no-op correction (``to_key`` already equal) does nothing. A
        *merge* (destination already populated) proceeds only if [`confirm_merge`][]
        returns ``True`` — otherwise nothing is written and ``None`` is returned. On a
        committed re-key the table is refreshed and the [`RekeyResult`][] returned.
        """
        preview = self._project.preview_rekey(from_condition_id, to_key)
        if preview.to_condition_id == from_condition_id:
            return None  # the edited key equals the current one — nothing to re-key
        if preview.is_merge and not self.confirm_merge(preview):
            return None  # human declined the merge — never silent, never forced
        if self._writer_guard is not None:
            self._writer_guard()
        result = self._project.rekey_condition(
            from_condition_id,
            to_key,
            confirm=preview.is_merge,
            labeler=self._labeler,
            reason="GUI condition validation",
        )
        self.refresh()
        return result

    def refresh(self) -> None:
        """Rebuild the table from the current referential-validation state."""
        from pyqtgraph.Qt import QtWidgets

        from tether.services.curation import condition_files, condition_tags

        report = self._project.validate_conditions()
        members = self._project.molecules_by_condition()
        keys = self._project.read_condition_keys()
        self._condition_tags = condition_tags(self._project.path)
        selected = self.selected_condition_id()

        self._row_ids = sorted(members)
        # Only a condition with no name needs the hint, and only then is the column shown.
        any_unnamed = any(cid not in keys for cid in self._row_ids)
        files = condition_files(self._project.path) if any_unnamed else {}
        self._table.setColumnHidden(self._COLUMNS.index("Files"), not any_unnamed)
        self._table.setRowCount(len(self._row_ids))
        unnamed = 0
        for row, cid in enumerate(self._row_ids):
            if cid in report.dangling:
                status = _STATUS_DANGLING
            elif cid in report.inconsistent:
                status = _STATUS_INCONSISTENT
            else:
                status = _STATUS_OK
            key = keys.get(cid)
            if key is not None:
                label = _key_summary(key)
            else:
                unnamed += 1
                label = f"Unnamed condition {unnamed}"
            status_text = _STATUS_TEXT[status]
            if self._expert:
                label = f"{label} · {cid}"
                status_text = f"{status_text} ({status})"
            self._table.setItem(row, 0, QtWidgets.QTableWidgetItem(label))
            self._table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(len(members[cid]))))
            self._table.setItem(row, 2, QtWidgets.QTableWidgetItem(status_text))
            tags = ", ".join(self._condition_tags.get(cid, ()))
            self._table.setItem(row, 3, QtWidgets.QTableWidgetItem(tags))
            hint = _file_hint(files.get(cid, ())) if key is None else ""
            self._table.setItem(row, 4, QtWidgets.QTableWidgetItem(hint))
        self._table.resizeColumnsToContents()
        if selected in self._row_ids:
            self._table.selectRow(self._row_ids.index(selected))
        self._tags.set_completions(
            sorted({t for tags in self._condition_tags.values() for t in tags}, key=str.casefold)
        )
        self._show_selected_tags()
        self._header.setText(
            f"{len(self._row_ids)} condition(s) · {len(report.dangling)} not named yet · "
            f"{len(report.inconsistent)} need(s) checking"
        )

    def add_tag(self, condition_id: str, tag: str) -> bool:
        """Add the free tag ``tag`` to ``condition_id``; return whether it was written (#634).

        Writes through [`add_condition_tag`][tether.services.curation.add_condition_tag]
        after the shell's writer guard. A refused tag raises
        [`RequestRefused`][tether.services.RequestRefused] with nothing written; a
        condition that carries the tag already writes nothing.
        """
        return self._write_tag(condition_id, tag, add=True)

    def remove_tag(self, condition_id: str, tag: str) -> bool:
        """Remove the free tag ``tag`` from ``condition_id``; as [`add_tag`][]."""
        return self._write_tag(condition_id, tag, add=False)

    def _write_tag(self, condition_id: str, tag: str, *, add: bool) -> bool:
        from tether.services.curation import add_condition_tag, remove_condition_tag

        if self._writer_guard is not None:
            self._writer_guard()
        write = add_condition_tag if add else remove_condition_tag
        written = write(self._project, condition_id, tag, labeler=self._labeler)
        self.refresh()
        return written

    def _on_tag(self, tag: str, *, add: bool) -> None:
        """The tag row's slot: write the tag and say what happened, never let it escape."""
        from tether.services import RequestRefused

        condition_id = self.selected_condition_id()
        if condition_id is None:
            return
        name = tag.strip()
        try:
            written = self._write_tag(condition_id, name, add=add)
        except RequestRefused as exc:
            self._tag_note.setText(f"Tag refused: {exc}")
            return
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._report_error(exc)
            return
        if not written:
            have = "carries" if add else "does not carry"
            self._tag_note.setText(f"The condition {have} the tag {name!r} already.")
        elif add:
            self._tag_note.setText(f"Tag {name!r} added; click it to remove it.")
        else:
            self._tag_note.setText(f"Tag {name!r} removed.")

    def _show_selected_tags(self) -> None:
        """Show the tags of the selected condition; off for a condition with no row."""
        condition_id = self.selected_condition_id()
        tags = self._condition_tags.get(condition_id) if condition_id is not None else None
        if tags is None:
            self._tags.clear()
        else:
            self._tags.show_tags(tags)

    def _prompt_correction(self) -> RekeyResult | None:
        """Open the key editor for the selected row, then apply the correction."""
        from pyqtgraph.Qt import QtWidgets

        from_id = self.selected_condition_id()
        if from_id is None:
            QtWidgets.QMessageBox.information(
                self._dialog, "Name this condition", "Select a condition in the table first."
            )
            return None
        keys = self._project.read_condition_keys()
        editor = ConditionKeyEditor(
            keys.get(from_id),
            completions=_completion_values(keys.values()),
            expert=self._expert,
            parent=self._dialog,
        )
        to_key = editor.exec()
        if to_key is None:
            return None
        try:
            return self.apply_correction(from_id, to_key)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            # A foreign lock (§5.4) or any headless error is surfaced, not left to
            # escape the Qt slot (mirrors `_on_materialize`).
            self._report_error(exc)
            return None

    def _report_error(self, exc: Exception) -> None:
        """Surface a failed write to the curator as a modal warning (never a silent crash).

        The store names a correction state as the commands print it; the message gives it in
        words (#2471).
        """
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.corrected_review import refusal_words

        why = refusal_words(str(exc))
        QtWidgets.QMessageBox.warning(self._dialog, "Conditions", f"Operation failed: {why}")

    def _default_confirm_merge(self, preview: RekeyPreview) -> bool:
        """Default merge gate: a modal ``Yes/No`` warning naming the collateral count."""
        from pyqtgraph.Qt import QtWidgets

        technical = (
            f"\n\nTechnical: a merging re-key into {preview.to_condition_id}."
            if self._expert
            else ""
        )
        answer = QtWidgets.QMessageBox.warning(
            self._dialog,
            "Join two conditions?",
            f"These details are the details of another condition, which has "
            f"{len(preview.destination_molecule_keys)} molecule(s). Saving them joins the "
            f"{preview.n_molecules} molecule(s) of this condition to it, and the two "
            f"conditions become one. Join them?{technical}",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        return answer == QtWidgets.QMessageBox.StandardButton.Yes

    def exec(self) -> None:
        """Show the dialog modally."""
        self._dialog.exec()
