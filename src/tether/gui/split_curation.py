# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The texts and the preview dialog of the personal copy and the label merge (#637).

PRD §7.10 and §7.5. A curator who meets the read-only banner of a locked project chooses
**Curate into my own copy…** and curates into a split file; the project's owner chooses
**File → Merge labels from…** and merges the human labels of one or more split files back.
The shell runs both through [`tether.services.merge_curation`][]. This module holds what
the person reads on the way:

- [`MergePreviewDialog`][] shows, before anything is written, the labels each file adds,
  the labels the project holds already and each molecule where two curators disagree.
  The person merges or cancels.
- [`preview_text`][], [`disagreement_lines`][] and [`outcome_text`][] are the words of
  the dialog and of the status line after the merge, without Qt, so a test reads them
  directly.

Like the other ``tether.gui`` pages, the dialog imports Qt in ``__init__``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tether.project.merge import MergePreview
    from tether.services.merge_curation import MergeOutcome

__all__ = [
    "MergePreviewDialog",
    "disagreement_lines",
    "outcome_text",
    "personal_copy_text",
    "preview_text",
]

#: The words of a signed curation label (``tether.project.labels.CurationLabel``).
_DECISION = {1: "accepted", -1: "rejected", 0: "undecided"}


def _decision(label: int) -> str:
    return _DECISION.get(int(label), f"label {int(label)}")


def personal_copy_text(copy_name: str, source_name: str) -> str:
    """Return the status text of a session that writes to a personal copy of ``source_name``."""
    return f"Personal copy of {source_name}: labels are written to {copy_name}"


def preview_text(previews: Sequence[MergePreview]) -> str:
    """Say what a merge of the previewed files writes, before it writes.

    One line for the totals, then one line for each file. A file whose molecules the
    project lacks, or whose molecules name two conditions, says how many; their labels
    are not merged.
    """
    added = sum(p.appended for p in previews)
    present = sum(p.skipped_duplicate for p in previews)
    disagree = len({c.molecule_key for p in previews for c in p.conflicts})
    lines = [
        f"{added} label(s) to add, {present} already in the project, "
        f"{disagree} molecule(s) where two curators disagree."
    ]
    for p in previews:
        line = (
            f"{p.source.name}: {p.appended} to add, {p.skipped_duplicate} already present, "
            f"{len(p.adopted)} decision(s) the project does not have yet, "
            f"{len(p.conflicts)} disagreement(s)"
        )
        if p.unmatched:
            line += f", {len(p.unmatched)} molecule(s) not in this project (not merged)"
        if p.ambiguous:
            line += f", {len(p.ambiguous)} molecule(s) in two conditions (not merged)"
        lines.append(line + ".")
    return "\n".join(lines)


def disagreement_lines(previews: Sequence[MergePreview]) -> list[str]:
    """One line for each disagreement: the molecule, the project's decision and the other.

    The project's decision stays; the owner decides each one after the merge (PRD §7.5).
    """
    return [
        f"{c.molecule_key}: this project {_decision(c.owner_label)}, "
        f"{c.contributor_labeler} {_decision(c.contributor_label)} "
        f"in {Path(c.contributor_source_file).name or p.source.name}"
        for p in previews
        for c in p.conflicts
    ]


def outcome_text(outcome: MergeOutcome, n_files: int) -> str:
    """Return the status line after a merge: what it added and what is left to do."""
    text = (
        f"Merged labels from {n_files} file(s): {outcome.appended} label(s) added, "
        f"{outcome.skipped_duplicate} already present"
    )
    disagree = len(outcome.conflict_keys)
    if disagree:
        text += (
            f"; {disagree} molecule(s) where two curators disagree keep this project's "
            "decision until you decide them"
        )
    retrain = outcome.retrain_conditions
    if retrain is None:
        text += "; the ranker models could not be read, so check which need a retrain"
    elif retrain:
        text += (
            f"; the ranker model of {', '.join(retrain)} needs a retrain (the merge did not "
            "retrain it)"
        )
    return text


class MergePreviewDialog:
    """Show what a merge writes before it writes, with **Merge** and **Cancel** (#637).

    ``previews`` are the [`MergePreview`][tether.project.merge.MergePreview] of each file, in
    the order the merge takes them.
    """

    def __init__(self, previews: Sequence[MergePreview], parent: Any = None) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._dialog = QtWidgets.QDialog(parent)
        self._dialog.setWindowTitle("Merge labels")
        layout = QtWidgets.QVBoxLayout(self._dialog)
        self._summary = QtWidgets.QLabel(preview_text(previews))
        self._summary.setWordWrap(True)
        # A file or curator name is shown as written, never read as markup.
        self._summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self._summary)
        lines = disagreement_lines(previews)
        self._note = QtWidgets.QLabel(
            "These molecules keep this project's decision. After the merge, the filter "
            "Curators disagree lists them, so that you decide each one."
        )
        self._note.setWordWrap(True)
        self._disagreements = QtWidgets.QListWidget()
        self._disagreements.setAccessibleName("Molecules where two curators disagree")
        self._disagreements.addItems(lines)
        layout.addWidget(self._note)
        layout.addWidget(self._disagreements)
        self._note.setVisible(bool(lines))
        self._disagreements.setVisible(bool(lines))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self._merge = buttons.addButton("&Merge", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self._merge.setEnabled(any(p.appended or p.adopted for p in previews))
        if not self._merge.isEnabled():
            self._merge.setToolTip("Nothing to merge: the project holds every label already.")
        buttons.accepted.connect(self._dialog.accept)
        buttons.rejected.connect(self._dialog.reject)
        layout.addWidget(buttons)

    @property
    def dialog(self) -> Any:
        """The wrapped ``QDialog``."""
        return self._dialog

    @property
    def summary(self) -> Any:
        """The label with [`preview_text`][]."""
        return self._summary

    @property
    def disagreements(self) -> Any:
        """The list of [`disagreement_lines`][]."""
        return self._disagreements

    @property
    def merge_button(self) -> Any:
        """**Merge**: off when the files add no label."""
        return self._merge

    def exec(self) -> bool:
        """Show modally; return whether the person chose **Merge**."""
        from pyqtgraph.Qt import QtWidgets

        return self._dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
