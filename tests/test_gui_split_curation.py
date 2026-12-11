# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The words of the label-merge preview and its dialog (#637, PRD §7.5).

The texts come without Qt and are read directly; the dialog is built headless
(``QT_QPA_PLATFORM=offscreen``) and never shown modally.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from tether.gui.split_curation import (
    disagreement_lines,
    outcome_text,
    personal_copy_text,
    preview_text,
)
from tether.project.merge import MergeConflict, MergePreview, MergeReport
from tether.services.merge_curation import MergeOutcome

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))


def _preview(name: str, *, appended=2, present=1, conflicts=(), unmatched=(), adopted=("k2",)):
    return MergePreview(
        source=Path(name),
        appended=appended,
        skipped_duplicate=present,
        adopted=adopted,
        agreements=(),
        conflicts=conflicts,
        unmatched=unmatched,
        ambiguous=(),
        skipped_non_human=0,
    )


_CONFLICT = MergeConflict(
    molecule_key="k1",
    owner_label=1,
    contributor_label=-1,
    contributor_labeler="ana",
    contributor_source_file="/lab/rt.ana.tether",
)


def test_the_preview_says_what_the_merge_writes() -> None:
    previews = [
        _preview("rt.ana.tether", conflicts=(_CONFLICT,)),
        _preview("rt.ben.tether", appended=1, present=0, unmatched=("x",)),
    ]
    text = preview_text(previews)
    first, ana, ben = text.splitlines()
    assert first == (
        "3 label(s) to add, 1 already in the project, 1 molecule(s) where two curators disagree."
    )
    assert ana.startswith("rt.ana.tether: 2 to add, 1 already present")
    assert ben.endswith("1 molecule(s) not in this project (not merged).")
    assert disagreement_lines(previews) == [
        "k1: this project accepted, ana rejected in rt.ana.tether"
    ]


def test_the_status_line_names_the_models_to_retrain() -> None:
    report = MergeReport(
        appended=3,
        adopted=("k2",),
        agreements=(),
        conflicts=(_CONFLICT,),
        unmatched=(),
        ambiguous=(),
        skipped_non_human=0,
        skipped_duplicate=1,
        weights_recomputed=3,
        reject_log_appended=0,
    )
    text = outcome_text(MergeOutcome(reports=(report,), retrain_conditions=("c1",)), 1)
    assert text.startswith("Merged labels from 1 file(s): 3 label(s) added, 1 already present")
    assert "1 molecule(s) where two curators disagree keep this project's decision" in text
    assert text.endswith("the ranker model of c1 needs a retrain (the merge did not retrain it)")
    quiet = outcome_text(MergeOutcome(reports=(report,), retrain_conditions=()), 1)
    assert "retrain" not in quiet
    unknown = outcome_text(MergeOutcome(reports=(report,), retrain_conditions=None), 1)
    assert "could not be read" in unknown
    assert personal_copy_text("rt.ana.tether", "rt.tether") == (
        "Personal copy of rt.tether: labels are written to rt.ana.tether"
    )


@pytest.mark.gui
@pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
def test_the_dialog_lists_each_disagreement_and_merges_only_new_labels(qapp) -> None:
    from tether.gui.split_curation import MergePreviewDialog

    dialog = MergePreviewDialog([_preview("rt.ana.tether", conflicts=(_CONFLICT,))])
    assert dialog.summary.text().startswith("2 label(s) to add")
    assert dialog.disagreements.count() == 1
    assert not dialog.disagreements.isHidden()
    assert dialog.merge_button.isEnabled()
    dialog.dialog.deleteLater()

    nothing = MergePreviewDialog([_preview("rt.ana.tether", appended=0, adopted=())])
    assert not nothing.merge_button.isEnabled()
    assert "Nothing to merge" in nothing.merge_button.toolTip()
    assert nothing.disagreements.isHidden()
    nothing.dialog.deleteLater()
