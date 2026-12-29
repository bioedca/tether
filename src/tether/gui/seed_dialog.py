# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The **Seed from another condition…** dialog: the drift advisory before a seed (#644).

PRD §7.5: a condition's model may be seeded from another condition, and cross-condition use
raises an advisory, overridable flag. Before a seed is used, [`SeedDialog`][] shows:

- the source model (its file and condition) and the condition to seed;
- each part of the drift signal that the PRD names (the feature distribution, the FRET range,
  the SNR) and whether it passes;
- each feature's two-sample Kolmogorov-Smirnov statistic and p-value, as
  [`condition_drift`][tether.ml.drift.condition_drift] returns them, the Bonferroni threshold
  ``α / n`` (PRD §11.2) and the verdict ([`drift_rows`][]);
- the advisory in three parts: what happened, why, and what to do
  ([`advisory_text`][tether.services.ranking_seed.advisory_text]).

The advisory is never a block. When the check flags the seed, or cannot run, **Seed** stays off
until the curator selects **Use this seed anyway**; the model then records the override. When
the check finds no drift, **Seed** is on and there is no warning. With no feature values in the
open project there is nothing to seed from, so the override does not show (#2559).

Like the other ``tether.gui`` dialogs, the dialog holds a ``QDialog`` and imports Qt in
``__init__``, so the text functions here need no Qt.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from tether.services.ranking_seed import DRIFT_AXES, advisory_text

if TYPE_CHECKING:
    from tether.services.ranking_seed import SeedAdvisory, SeedSource

__all__ = ["OVERRIDE_TEXT", "SeedDialog", "axis_lines", "drift_rows", "format_number"]

#: The text of the override box.
OVERRIDE_TEXT = "Use this seed anyway (the model records the override)"


def format_number(value: float) -> str:
    """Return a statistic or a p-value as the table shows it: 4 significant digits, or ``—``."""
    if math.isnan(value):
        return "—"
    return f"{value:.4g}"


def _axis_of(name: str) -> str:
    for axis, members in DRIFT_AXES:
        if members is not None and name in members:
            return axis
    return DRIFT_AXES[0][0]


def drift_rows(advisory: SeedAdvisory) -> list[tuple[str, str, str, str, str, str]]:
    """``(part, feature, statistic, p-value, threshold, verdict)`` for each feature.

    The values are those of the advisory's report, which
    [`condition_drift`][tether.ml.drift.condition_drift] returned; no row with no report.
    """
    report = advisory.report
    if report is None:
        return []
    threshold = format_number(report.corrected_alpha)
    rows = []
    for f in report.features:
        if not f.tested:
            verdict = f"not tested ({f.n_source} and {f.n_target} values)"
        else:
            verdict = "drifted" if f.drifted else "passes"
        rows.append(
            (
                _axis_of(f.name),
                f.name,
                format_number(f.statistic),
                format_number(f.pvalue),
                threshold,
                verdict,
            )
        )
    return rows


def axis_lines(advisory: SeedAdvisory) -> list[str]:
    """One line for each part of the drift signal: passes, drifted or not tested.

    The parts are [`DRIFT_AXES`][tether.services.ranking_seed.DRIFT_AXES].
    """
    out = []
    for axis in advisory.axes:
        if axis.drifted is None:
            verdict = "not tested"
        elif axis.drifted:
            names = ", ".join(f.name for f in axis.features if f.drifted)
            verdict = f"DRIFTED ({names})"
        else:
            verdict = "passes"
        out.append(f"{axis.name}: {verdict}")
    return out


class SeedDialog:
    """The dialog that shows a seed's drift advisory and asks before the seed is used."""

    def __init__(
        self,
        source: SeedSource,
        advisory: SeedAdvisory,
        *,
        parent: Any = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._source = source
        self._advisory = advisory
        dialog = QtWidgets.QDialog(parent)
        dialog.setWindowTitle("Seed from another condition")
        dialog.setAccessibleName("Seed from another condition")
        self._dialog = dialog
        column = QtWidgets.QVBoxLayout(dialog)

        def label(text: str, name: str) -> Any:
            widget = QtWidgets.QLabel(text)
            widget.setAccessibleName(name)
            widget.setWordWrap(True)
            widget.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            column.addWidget(widget)
            return widget

        model = source.model
        self._intro = label(
            f"Seed condition {advisory.target_condition} from the model of condition "
            f"{advisory.source_condition}: {source.path} (trained on {model.n_train} labels, "
            f"{model.n_good} accepted). The model scores each undecided molecule of condition "
            f"{advisory.target_condition}; its verdicts enter as provisional labels, and the "
            "condition's model is fitted on them.",
            "Seed source",
        )
        self._axes = label("\n".join(axis_lines(advisory)), "Drift signal")
        rows = drift_rows(advisory)
        self._table = QtWidgets.QTableWidget(len(rows), 6)
        self._table.setAccessibleName("Drift of each feature")
        self._table.setHorizontalHeaderLabels(
            ["Part", "Feature", "KS statistic", "p-value", "Threshold α / n", "Verdict"]
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setTabKeyNavigation(False)  # Tab leaves the table (#2141)
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                self._table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
        # In the layout first: a widget with no parent would show as a window (#2190).
        column.addWidget(self._table, stretch=1)
        self._table.setVisible(bool(rows))
        self._advice = label(advisory_text(advisory), "Drift advisory")

        self._override = QtWidgets.QCheckBox(OVERRIDE_TEXT)
        self._override.setAccessibleName("Use this seed anyway")
        # With no feature values in the open project the seed is refused with the override too.
        usable = advisory.flagged and not advisory.needs_values
        self._override.setEnabled(usable)
        column.addWidget(self._override)
        self._override.setVisible(usable)

        buttons = QtWidgets.QDialogButtonBox()
        self._seed_button = buttons.addButton(
            "Seed", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole
        )
        buttons.addButton(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        column.addWidget(buttons)
        self._override.toggled.connect(self._update)
        self._update()

    # --- the parts ------------------------------------------------------------

    @property
    def dialog(self) -> Any:
        """The ``QDialog``."""
        return self._dialog

    @property
    def source(self) -> SeedSource:
        """The source model of the seed."""
        return self._source

    @property
    def advisory(self) -> SeedAdvisory:
        """The drift advisory the dialog shows."""
        return self._advisory

    @property
    def override_box(self) -> Any:
        """**Use this seed anyway**: shown only when the advisory flags a seed that can go ahead."""
        return self._override

    @property
    def seed_button(self) -> Any:
        """**Seed**: off while a flagged seed has no override."""
        return self._seed_button

    @property
    def advisory_label(self) -> Any:
        """The advisory text, in three parts."""
        return self._advice

    @property
    def axes_label(self) -> Any:
        """The line of each part of the drift signal."""
        return self._axes

    @property
    def override(self) -> bool:
        """Whether the curator chose the override (always ``False`` when nothing is flagged)."""
        return self._advisory.flagged and self._override.isChecked()

    def rows(self) -> list[tuple[str, ...]]:
        """Return the table's rows as shown."""
        table = self._table
        return [
            tuple(table.item(r, c).text() for c in range(table.columnCount()))
            for r in range(table.rowCount())
        ]

    def _update(self) -> None:
        self._seed_button.setEnabled(not self._advisory.flagged or self._override.isChecked())
