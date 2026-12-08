# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Factor review dock: the bleedthrough, γ and blocked pages (#930, PRD §7.2).

The correction states BLEEDTHROUGH_REQUIRED, GAMMA_REVIEW and CALIBRATION_BLOCKED of G03 each
need a page on which a person sees the evidence and decides. This dock of Curate and correct
holds one tab for each, so the correction can be made as soon as a set of curated traces is
open:

* **Bleedthrough** — the factor α of each condition with its source and version (#926), and
  the α its leakage pass estimated. **Confirm factor** is enabled only for a value that the
  confirm rule admits with a source and a reference text, and says what is missing otherwise.
* **Gamma** — the γ evidence table (#927): each contributor with its step window, and its trace
  with the two level windows drawn on it. **Exclude** needs a reason; **Include** takes an
  exclusion back. The estimate of each condition updates after each decision. **Approve** is
  enabled only while the estimate is valid, and otherwise says what is missing (#898).
* **Blocked** — the reason, and the two ways out of G03: new evidence (a donor-only sample),
  or an override that is valid and has a source (the manual α and γ of #361, whose banner is
  the same view in the Browser).

Each action is a service command and an event of the correction states (#925):
[`set_bleedthrough_factor_held`][tether.services.correction_factors.set_bleedthrough_factor_held],
[`set_gamma_contributor_held`][tether.services.correction_evidence.set_gamma_contributor_held]
and [`approve_corrections`][tether.services.correction_versions.approve_corrections], run by
the window on the project handle that holds the session lock. A confirmation and an approval
first write the page's report with
[`write_report`][tether.services.correction_evidence.write_report], beside the project, and
record it as their evidence; **Save report…** writes the same report where the person chooses.
Every read is [`tether.services.correction_evidence`][], so the page shows what ``tether
correct`` (#656) reports.

Like the other ``tether.gui`` pages, the dock imports Qt in ``__init__``.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from tether.project.core import Project
    from tether.services.correction_evidence import (
        BleedthroughEvidence,
        BlockedEvidence,
        GammaEvidence,
    )

    #: ``run_write(label, work, done, background=...)``: run ``work(project, guard)`` on the
    #: held project and call ``done(result)`` after it; return whether it started.
    RunWrite = Callable[..., bool]

__all__ = ["FactorReviewDock", "STATE_TABS", "format_value"]

#: The tab shown for each correction state that has a page.
STATE_TABS: dict[str, str] = {
    "BLEEDTHROUGH_REQUIRED": "bleedthrough",
    "GAMMA_REVIEW": "gamma",
    "CALIBRATION_BLOCKED": "blocked",
}

_NO_PROJECT = "Open a project to review its correction factors."


def format_value(value: float | None, digits: int = 3) -> str:
    """Return ``value`` for a cell: ``—`` when it is missing or not finite."""
    if value is None or not math.isfinite(value):
        return "—"
    return f"{value:.{digits}g}"


def _table(headers: tuple[str, ...]) -> Any:
    from pyqtgraph.Qt import QtWidgets

    table = QtWidgets.QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    return table


def _fill(table: Any, rows: list[tuple[str, ...]]) -> None:
    from pyqtgraph.Qt import QtWidgets

    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
    table.resizeColumnsToContents()


def _hint(label: Any, button: Any, reason: str | None) -> None:
    """Enable ``button`` when ``reason`` is ``None``; otherwise show why not (#898)."""
    button.setEnabled(reason is None)
    tip = "" if reason is None else f"Unavailable: {reason}"
    button.setToolTip(tip)
    label.setText(tip)


class FactorReviewDock:
    """The Factor review dock of Curate and correct: three pages in tabs.

    ``project_path`` returns the open project, ``write_unavailable`` why no correction write
    can start now (``None`` when one can), and ``run_write`` runs a write on the held project.
    ``load_donor_only`` and ``enter_override`` are the two recovery actions of #361, and
    ``override_unavailable`` why the second is off. Nothing is read until [`refresh`][].
    """

    def __init__(
        self,
        *,
        project_path: Callable[[], Path | None],
        write_unavailable: Callable[[], str | None],
        run_write: RunWrite,
        status: Callable[[str], None],
        load_donor_only: Callable[[], object],
        enter_override: Callable[[], object],
        override_unavailable: Callable[[], str | None],
    ) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._project_path = project_path
        self._write_unavailable = write_unavailable
        self._run_write = run_write
        self._status = status
        self._load_donor_only = load_donor_only
        self._enter_override = enter_override
        self._override_unavailable = override_unavailable
        self._state: str | None = None
        self._bleedthrough: BleedthroughEvidence | None = None
        self._gamma: GammaEvidence | None = None
        self._blocked: BlockedEvidence | None = None
        self.widget = QtWidgets.QTabWidget()
        self.widget.setObjectName("factor-review")
        self._tabs: dict[str, Any] = {}
        self._build_bleedthrough()
        self._build_gamma()
        self._build_blocked()

    # --- the pages ----------------------------------------------------------------------------

    def _page(self, kind: str, title: str) -> tuple[Any, Any, Any]:
        """Add a tab with a state line and a **Save report…** button; return the layout."""
        from pyqtgraph.Qt import QtWidgets

        page = QtWidgets.QWidget()
        page.setObjectName(f"factor-review-{kind}")
        column = QtWidgets.QVBoxLayout(page)
        state = QtWidgets.QLabel()
        state.setWordWrap(True)
        column.addWidget(state)
        save = QtWidgets.QPushButton("Save report…")
        save.setAccessibleName(f"Save the {title.lower()} report")
        save.clicked.connect(lambda: self._ask_save_report(kind))
        self._tabs[kind] = page
        self.widget.addTab(page, title)
        return column, state, save

    def _build_bleedthrough(self) -> None:
        from pyqtgraph.Qt import QtWidgets

        from tether.project.leakage_factors import SOURCES

        column, self._bt_state, self._bt_save = self._page("bleedthrough", "Bleedthrough")
        self._bt_table = _table(
            ("Condition", "Molecules", "Estimated α", "Factor α", "Source", "Reference", "Status")
        )
        self._bt_table.itemSelectionChanged.connect(self._bt_selected)
        column.addWidget(self._bt_table)
        form = QtWidgets.QFormLayout()
        self._bt_condition = QtWidgets.QComboBox()
        self._bt_alpha = QtWidgets.QLineEdit()
        self._bt_alpha.setPlaceholderText("leakage factor α, for example 0.08")
        self._bt_source = QtWidgets.QComboBox()
        self._bt_source.addItems(list(SOURCES))
        self._bt_reference = QtWidgets.QLineEdit()
        self._bt_reference.setPlaceholderText("where the value comes from: a file, a paper")
        form.addRow("Condition", self._bt_condition)
        form.addRow("α", self._bt_alpha)
        form.addRow("Source", self._bt_source)
        form.addRow("Reference", self._bt_reference)
        column.addLayout(form)
        self._bt_confirm = QtWidgets.QPushButton("Confirm factor")
        self._bt_confirm.setAccessibleName("Confirm the bleedthrough factor")
        self._bt_confirm.clicked.connect(lambda: self.confirm_factor())
        self._bt_hint = QtWidgets.QLabel()
        self._bt_hint.setWordWrap(True)
        for field in (self._bt_alpha, self._bt_reference):
            field.textChanged.connect(lambda _text: self._sync_bleedthrough_controls())
        for box in (self._bt_condition, self._bt_source):
            box.currentIndexChanged.connect(lambda _index: self._sync_bleedthrough_controls())
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self._bt_confirm)
        actions.addWidget(self._bt_save)
        actions.addStretch(1)
        column.addLayout(actions)
        column.addWidget(self._bt_hint)

    def _build_gamma(self) -> None:
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtWidgets

        column, self._gm_state, self._gm_save = self._page("gamma", "Gamma")
        self._gm_estimate = QtWidgets.QLabel()
        self._gm_estimate.setWordWrap(True)
        column.addWidget(self._gm_estimate)
        self._gm_table = _table(
            (
                "Molecule",
                "Condition",
                "Step",
                "Before",
                "After",
                "ΔI_A/ΔI_D",
                "Trace γ",
                "Included",
                "Reason",
            )
        )
        self._gm_table.itemSelectionChanged.connect(self._gm_selected)
        column.addWidget(self._gm_table)
        self._gm_plot = pg.PlotWidget()
        self._gm_plot.setObjectName("factor-review-gamma-trace")
        self._gm_plot.setMinimumHeight(140)
        self._gm_plot.setLabel("bottom", "frame")
        self._gm_plot.setLabel("left", "intensity")
        self._gm_donor = self._gm_plot.plot(pen=pg.mkPen((60, 180, 75), width=1), name="donor")
        self._gm_acceptor = self._gm_plot.plot(pen=pg.mkPen((220, 50, 50), width=1))
        self._gm_windows = (
            pg.LinearRegionItem(movable=False, brush=(80, 80, 200, 40)),
            pg.LinearRegionItem(movable=False, brush=(200, 160, 40, 40)),
        )
        self._gm_step = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("k", width=1))
        for item in (*self._gm_windows, self._gm_step):
            item.hide()
            self._gm_plot.addItem(item)
        column.addWidget(self._gm_plot)
        self._gm_reason = QtWidgets.QLineEdit()
        self._gm_reason.setPlaceholderText("why this step is not evidence, for example: blinks")
        self._gm_reason.setAccessibleName("Reason for the exclusion")
        self._gm_reason.textChanged.connect(lambda _text: self._sync_gamma_controls())
        self._gm_exclude = QtWidgets.QPushButton("Exclude")
        self._gm_exclude.setAccessibleName("Exclude the contributor, with the reason")
        self._gm_exclude.clicked.connect(lambda: self.set_contributor(include=False))
        self._gm_include = QtWidgets.QPushButton("Include")
        self._gm_include.setAccessibleName("Include the contributor again")
        self._gm_include.clicked.connect(lambda: self.set_contributor(include=True))
        decide = QtWidgets.QHBoxLayout()
        decide.addWidget(self._gm_reason, 1)
        decide.addWidget(self._gm_exclude)
        decide.addWidget(self._gm_include)
        column.addLayout(decide)
        self._gm_decide_hint = QtWidgets.QLabel()
        self._gm_decide_hint.setWordWrap(True)
        column.addWidget(self._gm_decide_hint)
        self._gm_approve = QtWidgets.QPushButton("Approve")
        self._gm_approve.setAccessibleName("Approve the correction factors")
        self._gm_approve.clicked.connect(lambda: self.approve())
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self._gm_approve)
        actions.addWidget(self._gm_save)
        actions.addStretch(1)
        column.addLayout(actions)
        self._gm_hint = QtWidgets.QLabel()
        self._gm_hint.setWordWrap(True)
        column.addWidget(self._gm_hint)

    def _build_blocked(self) -> None:
        from pyqtgraph.Qt import QtWidgets

        column, self._bl_state, self._bl_save = self._page("blocked", "Blocked")
        self._bl_reason = QtWidgets.QLabel()
        self._bl_reason.setWordWrap(True)
        self._bl_reason.setProperty("tetherRole", "caution")
        column.addWidget(self._bl_reason)
        self._bl_donor_only = QtWidgets.QPushButton("Load a donor-only sample…")
        self._bl_donor_only.setAccessibleName("New evidence: load a donor-only sample")
        self._bl_donor_only.clicked.connect(lambda: self._load_donor_only())
        self._bl_override = QtWidgets.QPushButton("Enter α and γ…")
        self._bl_override.setAccessibleName("Override: enter a manual α and γ with their source")
        self._bl_override.clicked.connect(lambda: self._enter_override())
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self._bl_donor_only)
        actions.addWidget(self._bl_override)
        actions.addWidget(self._bl_save)
        actions.addStretch(1)
        column.addLayout(actions)
        self._bl_hint = QtWidgets.QLabel()
        self._bl_hint.setWordWrap(True)
        column.addWidget(self._bl_hint)
        column.addStretch(1)

    # --- reading ------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Read the evidence of the open project again and show it on the three pages.

        A store that cannot be read shows why on each page. The tab of the state's page is
        selected when the state changes.
        """
        from tether.services import correction_evidence as ce

        path = self._project_path()
        errors: list[str] = []

        def read(reader: Callable[[Path], Any]) -> Any:
            try:
                return reader(path)  # type: ignore[arg-type]
            except Exception as exc:  # noqa: BLE001 - a page shows a store it cannot read
                errors.append(str(exc))
                return None

        self._bleedthrough = None if path is None else read(ce.bleedthrough_evidence)
        self._gamma = None if path is None else read(ce.gamma_evidence)
        self._blocked = None if path is None else read(ce.blocked_evidence)
        state = None if self._blocked is None else self._blocked.state
        if path is None:
            line = _NO_PROJECT
        else:
            line = f"Correction state: {state or 'could not be read'}"
            if errors:
                line += f". Some evidence could not be read: {'; '.join(errors)}"
        for label in (self._bt_state, self._gm_state, self._bl_state):
            label.setText(line)
        self._show_bleedthrough()
        self._show_gamma()
        self._show_blocked()
        if state is not None and state != self._state and state in STATE_TABS:
            self.widget.setCurrentWidget(self._tabs[STATE_TABS[state]])
        self._state = state

    def _show_bleedthrough(self) -> None:
        from tether.gui.corrections import condition_label

        evidence = self._bleedthrough
        conditions = () if evidence is None else evidence.conditions
        rows = []
        for c in conditions:
            f = c.factor
            status = "missing" if f is None else ("confirmed" if f.confirmed else "not confirmed")
            rows.append(
                (
                    condition_label(c.condition_id),
                    str(c.n_molecules),
                    format_value(c.estimate),
                    "—" if f is None else f"{format_value(f.alpha)} (v{f.version})",
                    "—" if f is None else f.source,
                    "" if f is None else f.reference,
                    status,
                )
            )
        _fill(self._bt_table, rows)
        current = self._bt_condition.currentData()
        self._bt_condition.blockSignals(True)
        self._bt_condition.clear()
        for c in conditions:
            self._bt_condition.addItem(condition_label(c.condition_id), c.condition_id)
        index = self._bt_condition.findData(current)
        self._bt_condition.setCurrentIndex(max(index, 0) if conditions else -1)
        self._bt_condition.blockSignals(False)
        self._sync_bleedthrough_controls()

    def _show_gamma(self) -> None:
        from tether.gui.corrections import condition_label

        evidence = self._gamma
        contributors = () if evidence is None else evidence.contributors
        _fill(
            self._gm_table,
            [
                (
                    c.molecule_key,
                    condition_label(c.condition_id),
                    str(c.step),
                    f"{c.pre_window[0]}–{c.pre_window[1]}",
                    f"{c.post_window[0]}–{c.post_window[1]}",
                    format_value(c.ratio),
                    format_value(c.gamma),
                    "yes" if c.included else f"no ({c.decided_by})",
                    c.reason,
                )
                for c in contributors
            ],
        )
        if evidence is None:
            self._gm_estimate.setText("")
        elif not evidence.conditions:
            self._gm_estimate.setText("No γ pass yet: no estimate.")
        else:
            parts = []
            for c in evidence.conditions:
                gamma = "withheld" if c.gamma is None else f"γ = {format_value(c.gamma)}"
                extra = ", rests on few clean bleach steps" if c.few_clean_steps else ""
                parts.append(
                    f"{condition_label(c.condition_id)}: {gamma} from {c.n_qualifying} "
                    f"contributors, {c.n_excluded} excluded{extra}"
                )
            need = "" if evidence.minimum is None else f" Each needs {evidence.minimum}."
            self._gm_estimate.setText("Estimate: " + "; ".join(parts) + "." + need)
        self._draw_trace(None)
        self._sync_gamma_controls()

    def _show_blocked(self) -> None:
        from tether.gui.corrections import failure_banner_text

        evidence = self._blocked
        if evidence is None:
            self._bl_reason.setText("")
        elif not evidence.blocked:
            self._bl_reason.setText(
                f"The project is not blocked: the correction state is {evidence.state}."
            )
        else:
            text = (
                failure_banner_text(evidence.failure)
                if evidence.failure is not None
                else f"The correction state is {evidence.state}, so corrected analysis waits."
            )
            if evidence.reason:
                text += f" Last step: {evidence.reason}."
            ways = " ".join(f"({i}) {w}." for i, w in enumerate(evidence.ways_out, start=1))
            self._bl_reason.setText(f"{text} The two ways out: {ways}")
        blocked = evidence is not None and evidence.blocked
        donor_reason = None if blocked else "the project is not blocked"
        if blocked and self._write_unavailable() is not None:
            donor_reason = self._write_unavailable()
        self._bl_donor_only.setEnabled(donor_reason is None)
        override = self._override_unavailable() if blocked else "the project is not blocked"
        self._bl_override.setEnabled(override is None)
        self._bl_override.setToolTip("" if override is None else f"Unavailable: {override}")
        reason = override or donor_reason
        self._bl_hint.setText("" if reason is None else f"Unavailable: {reason}")
        self._bl_save.setEnabled(evidence is not None)

    # --- controls -----------------------------------------------------------------------------

    def _sync_bleedthrough_controls(self) -> None:
        from tether.project.leakage_factors import confirm_problem

        self._bt_save.setEnabled(self._bleedthrough is not None)
        reason = self._write_unavailable() if self._bleedthrough is not None else _NO_PROJECT
        if reason is None and self._bt_condition.currentIndex() < 0:
            reason = "the project has no condition"
        if reason is None:
            try:
                alpha = float(self._bt_alpha.text())
            except ValueError:
                reason = "enter α as a number"
            else:
                reason = confirm_problem(
                    alpha, self._bt_source.currentText(), self._bt_reference.text()
                )
        _hint(self._bt_hint, self._bt_confirm, reason)

    def _selected_contributor(self) -> Any | None:
        rows = self._gm_table.selectionModel().selectedRows() if self._gamma else []
        if not rows or self._gamma is None:
            return None
        return self._gamma.contributors[rows[0].row()]

    def _sync_gamma_controls(self) -> None:
        evidence = self._gamma
        self._gm_save.setEnabled(evidence is not None)
        unavailable = self._write_unavailable() if evidence is not None else _NO_PROJECT
        chosen = self._selected_contributor()
        exclude = unavailable or (None if chosen is not None else "choose a contributor")
        include = exclude
        if exclude is None and chosen is not None:
            if not chosen.included and chosen.decided_by == "estimator":
                exclude = include = f"the estimator's gate excludes it ({chosen.reason})"
            elif chosen.included:
                include = "the contributor is included"
                if not self._gm_reason.text().strip():
                    exclude = "an exclusion needs a reason"
            else:
                exclude = "the contributor is excluded"
        self._gm_exclude.setEnabled(exclude is None)
        self._gm_include.setEnabled(include is None)
        reason = exclude if chosen is None or chosen.included else include
        self._gm_decide_hint.setText("" if reason is None else f"Unavailable: {reason}")
        approve = unavailable
        if approve is None and evidence is not None:
            approve = evidence.refusal
        _hint(self._gm_hint, self._gm_approve, approve)

    def _bt_selected(self) -> None:
        """Fill the form with the selected condition's latest version, or its estimate."""
        rows = self._bt_table.selectionModel().selectedRows()
        if not rows or self._bleedthrough is None:
            return
        chosen = self._bleedthrough.conditions[rows[0].row()]
        self._bt_condition.setCurrentIndex(self._bt_condition.findData(chosen.condition_id))
        if chosen.factor is not None:
            self._bt_alpha.setText(repr(chosen.factor.alpha))
            index = self._bt_source.findText(chosen.factor.source)
            if index >= 0:
                self._bt_source.setCurrentIndex(index)
            self._bt_reference.setText(chosen.factor.reference)
        elif chosen.estimate is not None:
            from tether.project.leakage_factors import SOURCE_ESTIMATED

            self._bt_alpha.setText(repr(chosen.estimate))
            self._bt_source.setCurrentIndex(self._bt_source.findText(SOURCE_ESTIMATED))

    def _gm_selected(self) -> None:
        self._draw_trace(self._selected_contributor())
        self._sync_gamma_controls()

    def _draw_trace(self, chosen: Any | None) -> None:
        """Draw the trace of ``chosen`` with its two level windows, or clear the plot."""
        from tether.services.correction_evidence import contributor_trace

        path = self._project_path()
        trace = None
        if chosen is not None and path is not None:
            try:
                trace = contributor_trace(path, chosen.molecule_key)
            except (KeyError, OSError, ValueError) as exc:
                self._status(f"The trace of {chosen.molecule_key} could not be read: {exc}")
        if trace is None:
            self._gm_donor.setData([], [])
            self._gm_acceptor.setData([], [])
            for item in (*self._gm_windows, self._gm_step):
                item.hide()
            return
        self._gm_donor.setData(trace.donor)
        self._gm_acceptor.setData(trace.acceptor)
        for item, window in zip(
            self._gm_windows, (trace.pre_window, trace.post_window), strict=True
        ):
            item.setRegion(window)
            item.show()
        self._gm_step.setValue(trace.step)
        self._gm_step.show()

    # --- the actions --------------------------------------------------------------------------

    @property
    def bleedthrough_page(self) -> Any:
        """The Bleedthrough tab."""
        return self._tabs["bleedthrough"]

    @property
    def gamma_page(self) -> Any:
        """The Gamma tab."""
        return self._tabs["gamma"]

    @property
    def blocked_page(self) -> Any:
        """The Blocked tab."""
        return self._tabs["blocked"]

    def _new_report(self, kind: str) -> Path | None:
        """Write a new report of ``kind`` beside the project; return its JSON, or ``None``."""
        from tether.services.correction_evidence import report_path, write_report

        path = self._project_path()
        if path is None:
            return None
        target = report_path(path, kind)
        try:
            write_report(path, kind, target)
        except (OSError, ValueError) as exc:
            self._status(f"The {kind} report could not be written: {exc}")
            return None
        return target

    def save_report(self, kind: str, target: str | Path) -> list[Path]:
        """Write the report of the page ``kind`` to ``target`` (JSON) and its PNG beside it.

        It is [`write_report`][tether.services.correction_evidence.write_report] for the open
        project. Returns the paths written, or ``[]`` with the reason in the status bar.
        """
        from tether.services.correction_evidence import write_report

        path = self._project_path()
        if path is None:
            self._status(f"Save report unavailable: {_NO_PROJECT}")
            return []
        try:
            written = write_report(path, kind, target)
        except (OSError, ValueError) as exc:
            self._status(f"The {kind} report could not be written: {exc}")
            return []
        self._status(f"Saved the {kind} report: {written[0]} and {written[1].name}")
        return written

    def _ask_save_report(self, kind: str) -> None:  # pragma: no cover - interactive dialog
        from pyqtgraph.Qt import QtWidgets

        target, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.widget, "Save report", f"{kind}.json", "JSON report (*.json)"
        )
        if target:
            self.save_report(kind, target)

    def confirm_factor(self) -> bool:
        """Confirm the factor the form holds, with its report; return whether it was written.

        The report of the page is written beside the project first and recorded as the
        confirmation's evidence.
        """
        from tether.services.correction_evidence import BLEEDTHROUGH
        from tether.services.correction_factors import set_bleedthrough_factor_held

        self._sync_bleedthrough_controls()
        if not self._bt_confirm.isEnabled():
            self._status(f"Confirm factor {self._bt_hint.text().lower()}")
            return False
        condition = self._bt_condition.currentData()
        alpha = float(self._bt_alpha.text())
        source = self._bt_source.currentText()
        reference = self._bt_reference.text()
        report = self._new_report(BLEEDTHROUGH)
        if report is None:
            return False

        def work(project: Project, _guard: Callable[[], None]) -> object:
            return set_bleedthrough_factor_held(
                project, condition, alpha=alpha, source=source, reference=reference, report=report
            )

        def done(result: Any) -> None:
            from tether.gui.corrections import condition_label

            missing = ", ".join(condition_label(c) for c in result.missing) or "none"
            self._status(
                f"Confirmed the bleedthrough factor of {condition_label(condition)}, version "
                f"{result.factor.version} (state {result.state}; still missing: {missing})"
            )

        # A small write in place: it runs now, so no read meets the file open for writing.
        return self._run_write("Confirm factor", work, done, background=False)

    def set_contributor(self, *, include: bool) -> bool:
        """Exclude the selected contributor with the reason, or include it; return if started."""
        from tether.services.correction_evidence import set_gamma_contributor_held

        self._sync_gamma_controls()
        button = self._gm_include if include else self._gm_exclude
        chosen = self._selected_contributor()
        if not button.isEnabled() or chosen is None:
            verb = "Include" if include else "Exclude"
            self._status(f"{verb} {self._gm_decide_hint.text().lower()}")
            return False
        key, reason = chosen.molecule_key, self._gm_reason.text()

        def work(project: Project, _guard: Callable[[], None]) -> object:
            return set_gamma_contributor_held(project, key, include=include, reason=reason)

        def done(_result: object) -> None:
            self._gm_reason.clear()
            word = "Included" if include else "Excluded"
            self._status(f"{word} the γ contributor {key}; the estimate is computed again")

        label = "Include contributor" if include else "Exclude contributor"
        return self._run_write(label, work, done)

    def approve(self) -> bool:
        """Approve the factors with the page's report as the evidence; return if started."""
        from tether.services.correction_evidence import GAMMA
        from tether.services.correction_versions import approve_corrections

        self._sync_gamma_controls()
        if not self._gm_approve.isEnabled():
            self._status(f"Approve {self._gm_hint.text().lower()}")
            return False
        report = self._new_report(GAMMA)
        if report is None:
            return False

        def work(project: Project, guard: Callable[[], None]) -> object:
            return approve_corrections(project, report=report, write_guard=guard)

        def done(result: Any) -> None:
            self._status(
                f"Approved the correction factors as version {result.version} "
                "(state CALIBRATION_APPROVED)"
            )

        return self._run_write("Approve", work, done)
