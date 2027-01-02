# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Factor review dock: the bleedthrough, γ and blocked pages (#930, PRD §7.2).

The correction states BLEEDTHROUGH_REQUIRED, GAMMA_REVIEW and CALIBRATION_BLOCKED of G03 each
need a page on which a person sees the evidence and decides. This dock of Curate and correct
holds one page for each, so the correction can be made as soon as a set of curated traces is
open. It is a tab beside the Browser, and **Process → Review factors** brings it to the
front:

* **Bleedthrough** — the factor α of each condition with its source and version (#926), and
  the α its leakage pass estimated. **Confirm factor** is enabled only for a value that the
  confirm rule admits with a source and a reference text, and says what is missing otherwise.
  In APPARENT_REVIEW, the start state of a project with no stored factor, **Finish initial
  curation** is at the top of this page (#2760). It sends *finish initial curation* for the
  whole project, and the other pages and controls then take over. It has no way back, so while
  molecules are undecided the page asks first ([`undecided_curation_question`][]).
* **Gamma** — the γ evidence table (#927): each contributor with its step window, and its trace
  with the two level windows drawn on it. **Exclude** needs a reason; **Include** takes an
  exclusion back. The estimate of each condition updates after each decision. **Approve** is
  enabled only while the estimate is valid, and otherwise says what is missing (#898).
* **Blocked** — the reason, and the two ways out of G03: new evidence (a donor-only sample),
  or an override that is valid and has a source (the manual α and γ of #361, whose banner is
  the same view in the Browser).

Each action is a service command and an event of the correction states (#925):
[`finish_initial_curation`][tether.services.correction_events.finish_initial_curation],
[`set_bleedthrough_factor_held`][tether.services.correction_factors.set_bleedthrough_factor_held],
[`set_gamma_contributor_held`][tether.services.correction_evidence.set_gamma_contributor_held]
and [`approve_corrections`][tether.services.correction_versions.approve_corrections], run by
the window on the project handle that holds the session lock. A confirmation and an approval
first write the page's report with
[`write_report`][tether.services.correction_evidence.write_report], beside the project, and
record it as their evidence; **Save report…** writes the same report where the person chooses.
A confirmation of the values that are confirmed already stores nothing, so it writes no report.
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
    from tether.services.correction_events import UndecidedCount
    from tether.services.correction_evidence import (
        BleedthroughEvidence,
        BlockedEvidence,
        DecidedFactor,
        GammaEvidence,
    )

    #: ``run_write(label, work, done, background=...)``: run ``work(project, guard)`` on the
    #: held project and call ``done(result)`` after it; return whether it started.
    RunWrite = Callable[..., bool]

__all__ = ["FactorReviewDock", "STATE_TABS", "format_value", "undecided_curation_question"]

#: The page shown for each correction state that has one.
STATE_TABS: dict[str, str] = {
    "APPARENT_REVIEW": "bleedthrough",
    "BLEEDTHROUGH_REQUIRED": "bleedthrough",
    "GAMMA_REVIEW": "gamma",
    "CALIBRATION_BLOCKED": "blocked",
}

_NO_PROJECT = "Open a project to review its correction factors."
#: What **Finish initial curation** does, in the line below it and its tooltip (#2760).
_INITIAL_HELP = "Ends the initial curation of the whole project, so the corrections can start."
#: The widest a column grows for its cells, in pixels; a longer cell is cut short with "…",
#: and its tooltip holds the whole text. A column is never narrower than its title (#1969).
_MAX_COLUMN = 120

#: The least height of a part of a page that grows with the dock, in pixels (#2188): a table (its
#: titles and about three rows) and the trace. A page asks for no more, and scrolls in a dock that
#: has less.
_LEAST_TABLE = 120
_LEAST_TRACE = 140

#: The columns of the Bleedthrough table: a short title that fits a narrow dock, and its
#: tooltip (#1969).
_BT_COLUMNS = (
    ("Condition", "The condition"),
    ("N", "The number of molecules of the condition"),
    ("Est. α", "The α that the leakage pass estimated"),
    ("α", "The stored factor α, with its version"),
    ("Source", "Where the stored factor α comes from"),
    ("Ref.", "The reference text of the stored factor α"),
    ("Status", "Whether the stored factor α is confirmed"),
)
#: The columns of the Gamma table, as [`_BT_COLUMNS`][] (#1969).
_GM_COLUMNS = (
    ("Molecule", "The molecule key of the contributor"),
    ("Condition", "The condition of the molecule"),
    ("Step", "The frame of the bleach step"),
    ("Before", "The frames of the level window before the step"),
    ("After", "The frames of the level window after the step"),
    ("ΔA/ΔD", "The change of the acceptor intensity over that of the donor at the step"),
    ("γ", "The γ of this trace"),
    ("Used", "Whether the step is in the estimate, and who excluded it"),
    ("Reason", "Why the step is excluded"),
)


def format_value(value: float | None, digits: int = 3) -> str:
    """Return ``value`` for a cell: ``—`` when it is missing or not finite."""
    if value is None or not math.isfinite(value):
        return "—"
    return f"{value:.{digits}g}"


def _table(columns: tuple[tuple[str, str], ...]) -> Any:
    """Return a read-only table with the titles and the title tooltips of ``columns``."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.curation import ROW_KEYS_PROPERTY

    table = QtWidgets.QTableWidget(0, len(columns))
    for c, (title, tip) in enumerate(columns):
        item = QtWidgets.QTableWidgetItem(title)
        item.setToolTip(tip)
        table.setHorizontalHeaderItem(c, item)
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    # Tab leaves the table for the next control, and Up and Down choose the row (#2140).
    table.setTabKeyNavigation(False)
    table.setProperty(ROW_KEYS_PROPERTY, True)
    _fit_columns(table)
    return table


def _fit_columns(table: Any) -> None:
    """Size each column to its cells, up to [`_MAX_COLUMN`][], and never below its title."""
    table.resizeColumnsToContents()
    header = table.horizontalHeader()
    for c in range(table.columnCount()):
        width = min(table.columnWidth(c), _MAX_COLUMN)
        table.setColumnWidth(c, max(width, header.sectionSizeHint(c)))


def _fill(table: Any, rows: list[tuple[str, ...]]) -> None:
    from pyqtgraph.Qt import QtWidgets

    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            item = QtWidgets.QTableWidgetItem(text)
            item.setToolTip(text)
            table.setItem(r, c, item)
    _fit_columns(table)


def _ask(parent: Any, title: str, text: str) -> bool:  # pragma: no cover - modal dialog
    """Ask a yes/no question in a modal message box; ``True`` for Yes."""
    from pyqtgraph.Qt import QtWidgets

    buttons = QtWidgets.QMessageBox.StandardButton
    answer = QtWidgets.QMessageBox.question(
        parent, title, text, buttons.Yes | buttons.No, buttons.No
    )
    return answer == buttons.Yes


def undecided_curation_question(parent: Any, undecided: UndecidedCount) -> tuple[Any, Any]:
    """Return the question of **Finish initial curation**, and its button that says yes.

    The box names the ``undecided`` molecules and movies, and says that the step cannot be
    undone (#2760). **Cancel** is the default, and Escape presses it.
    """
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.corrected_review import INITIAL_TEXT

    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle(INITIAL_TEXT)
    box.setIcon(QtWidgets.QMessageBox.Icon.Question)
    box.setText("Finish the initial curation of the whole project?")
    they = "It stays" if undecided.molecules == 1 else "They stay"
    box.setInformativeText(
        f"{undecided.text}. {they} undecided. This step covers every movie, and it cannot be "
        "undone."
    )
    yes = box.addButton(INITIAL_TEXT, QtWidgets.QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    return box, yes


class FactorReviewDock:
    """The Factor review dock of Curate and correct: three pages, one shown at a time.

    ``project_path`` returns the open project, ``write_unavailable`` why no correction write
    can start now (``None`` when one can), and ``run_write`` runs a write on the held project.
    ``load_donor_only`` and ``enter_override`` are the two recovery actions of #361, and
    ``override_unavailable`` why the second is off. ``confirm`` asks a yes/no question
    (title, text) before a γ decision that also applies to other contributors with the same
    molecule key; the default is a message box, and a test passes its own. ``curator`` returns
    the name that *finish initial curation* records (``None``: the default labeler). Nothing is
    read until [`refresh`][].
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
        confirm: Callable[[str, str], bool] | None = None,
        curator: Callable[[], str | None] = lambda: None,
    ) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._project_path = project_path
        self._write_unavailable = write_unavailable
        self._run_write = run_write
        self._status = status
        self._load_donor_only = load_donor_only
        self._enter_override = enter_override
        self._override_unavailable = override_unavailable
        self._confirm = confirm or (lambda title, text: _ask(self.widget, title, text))
        self._curator = curator
        self._form_path: Path | None = None
        self._state: str | None = None
        self._bleedthrough: BleedthroughEvidence | None = None
        self._gamma: GammaEvidence | None = None
        self._blocked: BlockedEvidence | None = None
        self._initial_refusal: str | None = None
        # A page list over a stack, rather than a tab widget: its scroll buttons would be
        # disabled controls that name no missing step (#898), and it keeps the dock narrow.
        self.widget = QtWidgets.QWidget()
        self.widget.setObjectName("factor-review")
        outer = QtWidgets.QVBoxLayout(self.widget)
        outer.setContentsMargins(0, 0, 0, 0)
        self._switch = QtWidgets.QComboBox()
        self._switch.setAccessibleName("Factor review page")
        # The curation keys leave the list alone, as they do the "Show molecules" list: Up and
        # Down choose the page and Space opens the list, and no label is written (#2272).
        self._switch.setProperty("tetherTextEntry", True)
        outer.addWidget(self._switch)
        self._stack = QtWidgets.QStackedWidget()
        outer.addWidget(self._stack, 1)
        self._tabs: dict[str, Any] = {}
        self._gates: dict[int, Any] = {}
        # What each button does: its tooltip while it is enabled (#1969).
        self._tips: dict[int, str] = {}
        self._build_bleedthrough()
        self._build_gamma()
        self._build_blocked()
        self._switch.currentIndexChanged.connect(
            lambda index: self.show_page(self._switch.itemData(index))
        )
        self.show_page("bleedthrough")

    # --- the pages ----------------------------------------------------------------------------

    def _page(self, kind: str, title: str, foot: Any | None = None) -> tuple[Any, Any, Any]:
        """Add a page with a state line and a **Save report…** button; return the layout.

        ``foot`` is a layout that stays in sight below the rest of the page, which scrolls
        above it: the buttons of the page, each with the reason that it is off (#2188).
        """
        from pyqtgraph.Qt import QtCore, QtWidgets

        page = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(page)
        state = QtWidgets.QLabel()
        state.setWordWrap(True)
        column.addWidget(state)
        save = QtWidgets.QPushButton("Save report…")
        save.setAccessibleName(f"Save the {title.lower()} report")
        self._tip(
            save, "Save the report of this page, a JSON file and a PNG image, where you choose."
        )
        save.clicked.connect(lambda: self._ask_save_report(kind))
        if foot is not None:
            column.setContentsMargins(0, 0, 0, 0)  # the page around it has them
            evidence = self._scroll(page)
            page = QtWidgets.QWidget()
            whole = QtWidgets.QVBoxLayout(page)
            # Room for the whole trace, also with a horizontal scroll bar below it (#2265).
            least = _LEAST_TRACE + evidence.horizontalScrollBar().sizeHint().height()
            whole.addLayout(self._growing(evidence, least), 1)
            whole.addLayout(foot)
        page.setObjectName(f"factor-review-{kind}")
        # Each page scrolls, so the dock asks for little room beside the trace view.
        scroll = self._scroll(page)
        if foot is not None:  # the evidence takes the keyboard focus, so Tab stops once
            scroll.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._tabs[kind] = scroll
        self._stack.addWidget(scroll)
        self._switch.addItem(title, kind)
        return column, state, save

    @staticmethod
    def _scroll(content: Any) -> Any:
        """Return a scroll area around ``content`` that asks for no room of its own."""
        from pyqtgraph.Qt import QtWidgets

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        ignored = QtWidgets.QSizePolicy.Policy.Ignored
        scroll.setSizePolicy(ignored, ignored)
        return scroll

    @staticmethod
    def _growing(widget: Any, least: int) -> Any:
        """Return a layout of ``widget`` that asks for ``least`` px of height and takes more.

        The height a table or a plot asks for by itself is more than the dock has (#2188). The
        strut holds ``least``: a scroll area sizes its page from the heights that are asked for,
        and a minimum height of an ignored size is not one of them.
        """
        from pyqtgraph.Qt import QtWidgets

        ignored = QtWidgets.QSizePolicy.Policy.Ignored
        widget.setSizePolicy(ignored, ignored)
        row = QtWidgets.QHBoxLayout()
        row.addStrut(least)
        row.addWidget(widget)
        return row

    def _build_bleedthrough(self) -> None:
        from pyqtgraph.Qt import QtWidgets

        from tether.services.correction_evidence import factor_sources

        foot = QtWidgets.QVBoxLayout()
        column, self._bt_state, self._bt_save = self._page("bleedthrough", "Bleedthrough", foot)
        self._build_initial_curation(column)
        self._bt_table = _table(_BT_COLUMNS)
        self._bt_table.itemSelectionChanged.connect(self._bt_selected)
        column.addLayout(self._growing(self._bt_table, _LEAST_TABLE), 1)
        # Each label above its field, so a narrow dock gives the field its whole width.
        form = QtWidgets.QFormLayout()
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapAllRows)
        self._bt_condition = QtWidgets.QComboBox()
        self._bt_alpha = self._field("for example 0.08", "The leakage factor α, for example 0.08")
        self._bt_source = QtWidgets.QComboBox()
        self._bt_source.addItems(list(factor_sources()))
        self._bt_reference = self._field(
            "a file or a paper", "Where the value comes from, for example a file or a paper"
        )
        form.addRow("Condition", self._bt_condition)
        form.addRow("α", self._bt_alpha)
        form.addRow("Source", self._bt_source)
        form.addRow("Reference", self._bt_reference)
        column.addLayout(form)
        self._bt_confirm = QtWidgets.QPushButton("Confirm factor")
        self._bt_confirm.setAccessibleName("Confirm the bleedthrough factor")
        self._tip(
            self._bt_confirm,
            "Confirm the α of the form for the chosen condition, with its source and reference.",
        )
        self._bt_confirm.clicked.connect(lambda: self.confirm_factor())
        self._bt_hint = QtWidgets.QLabel()
        self._bt_hint.setWordWrap(True)
        for field in (self._bt_alpha, self._bt_reference):
            field.textChanged.connect(lambda _text: self._sync_bleedthrough_controls())
        for box in (self._bt_condition, self._bt_source):
            # As the page list: the lists keep Up, Down and Space, and no label is written (#2364).
            box.setProperty("tetherTextEntry", True)
            box.currentIndexChanged.connect(lambda _index: self._sync_bleedthrough_controls())
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self._bt_confirm)
        actions.addWidget(self._bt_save)
        actions.addStretch(1)
        foot.addLayout(actions)
        foot.addWidget(self._bt_hint)

    def _build_initial_curation(self, column: Any) -> None:
        """Add **Finish initial curation** and its line, in sight only in APPARENT_REVIEW."""
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.corrected_review import INITIAL_TEXT

        self._in_row = QtWidgets.QWidget()
        rows = QtWidgets.QVBoxLayout(self._in_row)
        rows.setContentsMargins(0, 0, 0, 0)
        self._in_finish = QtWidgets.QPushButton(INITIAL_TEXT)
        self._in_finish.setObjectName("finish-initial-curation")
        self._in_finish.setAccessibleName("Finish the initial curation of the project")
        self._tip(self._in_finish, _INITIAL_HELP)
        self._in_finish.clicked.connect(lambda: self.finish_initial_curation())
        self._in_hint = QtWidgets.QLabel()
        self._in_hint.setWordWrap(True)
        line = QtWidgets.QHBoxLayout()
        line.addWidget(self._in_finish)
        line.addStretch(1)
        rows.addLayout(line)
        rows.addWidget(self._in_hint)
        self._in_row.hide()
        column.addWidget(self._in_row)

    def _build_gamma(self) -> None:
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtWidgets

        foot = QtWidgets.QVBoxLayout()
        column, self._gm_state, self._gm_save = self._page("gamma", "Gamma", foot)
        self._gm_estimate = QtWidgets.QLabel()
        self._gm_estimate.setWordWrap(True)
        column.addWidget(self._gm_estimate)
        self._gm_table = _table(_GM_COLUMNS)
        self._gm_table.itemSelectionChanged.connect(self._gm_selected)
        column.addLayout(self._growing(self._gm_table, _LEAST_TABLE), 1)
        self._gm_graphics = pg.GraphicsLayoutWidget()
        self._gm_graphics.setObjectName("factor-review-gamma-trace")
        self._gm_plot = self._gm_graphics.addPlot()
        self._gm_plot.setLabel("bottom", "frame")
        self._gm_plot.setLabel("left", "intensity")
        self._gm_donor = self._gm_plot.plot(name="donor")
        self._gm_acceptor = self._gm_plot.plot(name="acceptor")
        self._gm_windows = (
            pg.LinearRegionItem(movable=False),
            pg.LinearRegionItem(movable=False),
        )
        self._gm_step = pg.InfiniteLine(angle=90, movable=False)
        self._apply_theme()
        for item in (*self._gm_windows, self._gm_step):
            item.hide()
            self._gm_plot.addItem(item)
        column.addLayout(self._growing(self._gm_graphics, _LEAST_TRACE), 1)
        self._gm_reason = self._field(
            "for example: blinks", "Why this step is not evidence, for example: blinks"
        )
        self._gm_reason.setAccessibleName("Reason for the exclusion")
        self._gm_reason.textChanged.connect(lambda _text: self._sync_gamma_controls())
        self._gm_exclude = QtWidgets.QPushButton("Exclude")
        self._gm_exclude.setAccessibleName("Exclude the contributor, with the reason")
        self._tip(
            self._gm_exclude, "Leave the selected step out of γ, with the reason typed above."
        )
        self._gm_exclude.clicked.connect(lambda: self.set_contributor(include=False))
        self._gm_include = QtWidgets.QPushButton("Include")
        self._gm_include.setAccessibleName("Include the contributor again")
        self._tip(self._gm_include, "Put the selected step back into the estimate of γ.")
        self._gm_include.clicked.connect(lambda: self.set_contributor(include=True))
        # The reason has a line of its own, so its field is as wide as the dock.
        foot.addWidget(self._gm_reason)
        decide = QtWidgets.QHBoxLayout()
        decide.addWidget(self._gm_exclude)
        decide.addWidget(self._gm_include)
        decide.addStretch(1)
        foot.addLayout(decide)
        self._gm_decide_hint = QtWidgets.QLabel()
        self._gm_decide_hint.setWordWrap(True)
        foot.addWidget(self._gm_decide_hint)
        self._gm_approve = QtWidgets.QPushButton("Approve")
        self._gm_approve.setAccessibleName("Approve the correction factors")
        self._tip(
            self._gm_approve, "Freeze the confirmed α and the γ estimate as a correction version."
        )
        self._gm_approve.clicked.connect(lambda: self.approve())
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self._gm_approve)
        actions.addWidget(self._gm_save)
        actions.addStretch(1)
        foot.addLayout(actions)
        self._gm_hint = QtWidgets.QLabel()
        self._gm_hint.setWordWrap(True)
        foot.addWidget(self._gm_hint)

    def _tip(self, button: Any, text: str) -> None:
        """Give ``button`` the one sentence ``text`` on what it does, as its tooltip (#1969).

        While the button is off, its rule's reason takes the tooltip's place.
        """
        self._tips[id(button)] = text
        button.setToolTip(text)
        button.setAccessibleDescription(text)

    @staticmethod
    def _field(placeholder: str, tip: str) -> Any:
        """Return a line edit whose short ``placeholder`` fits a narrow dock, ``tip`` in full."""
        from pyqtgraph.Qt import QtWidgets

        field = QtWidgets.QLineEdit()
        field.setPlaceholderText(placeholder)
        field.setToolTip(tip)
        field.setAccessibleDescription(tip)
        return field

    def _apply_theme(self) -> None:
        """Colour the trace plot from the active theme (its trace tokens, no fixed colour)."""
        import pyqtgraph as pg

        from tether.gui import theme

        active = theme.current()
        theme.style_graphics(self._gm_graphics, active)
        self._gm_donor.setPen(pg.mkPen(active.trace("donor"), width=1.0))
        self._gm_acceptor.setPen(pg.mkPen(active.trace("acceptor"), width=1.0))
        for item, token in zip(self._gm_windows, ("donor", "acceptor"), strict=True):
            band = pg.mkColor(active.trace(token))
            band.setAlpha(40)
            item.setBrush(pg.mkBrush(band))
        self._gm_step.setPen(pg.mkPen(active.trace("idealized"), width=1.0))

    def _build_blocked(self) -> None:
        from pyqtgraph.Qt import QtWidgets

        column, self._bl_state, self._bl_save = self._page("blocked", "Blocked")
        self._bl_reason = QtWidgets.QLabel()
        self._bl_reason.setWordWrap(True)
        self._bl_reason.setProperty("tetherRole", "caution")
        column.addWidget(self._bl_reason)
        self._bl_donor_only = QtWidgets.QPushButton("Load a donor-only sample…")
        self._bl_donor_only.setAccessibleName("New evidence: load a donor-only sample")
        self._tip(
            self._bl_donor_only,
            "Add the movies of a donor-only sample to the Import list of Prepare.",
        )
        self._bl_donor_only.clicked.connect(lambda: self._load_donor_only())
        self._bl_override = QtWidgets.QPushButton("Enter α and γ…")
        self._bl_override.setAccessibleName("Override: enter a manual α and γ with their source")
        self._tip(
            self._bl_override,
            "Enter your own α and γ, with their source, for a condition whose correction failed.",
        )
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
        from tether.services.correction_events import finish_initial_curation_refusal

        self._apply_theme()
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
        refusal = None if path is None else read(finish_initial_curation_refusal)
        self._initial_refusal = refusal
        state = None if self._blocked is None else self._blocked.state
        if path is None:
            line = _NO_PROJECT
        else:
            from tether.gui.corrected_review import state_line

            line = state_line(state)
            if errors:
                line += f" Some evidence could not be read: {'; '.join(errors)}"
        for label in (self._bt_state, self._gm_state, self._bl_state):
            label.setText(line)
        if path != self._form_path:  # another project: no value of the last one stays
            self._clear_factor_form()
            self._form_path = path
        self._in_row.setVisible(state == "APPARENT_REVIEW")
        self._show_bleedthrough()
        self._show_gamma()
        self._show_blocked()
        if state is not None and state != self._state and state in STATE_TABS:
            self.show_page(STATE_TABS[state])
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
        # The table can keep its selection through a refresh: redraw that contributor.
        self._draw_trace(self._selected_index())
        self._sync_gamma_controls()

    def _show_blocked(self) -> None:
        from tether.gui.corrected_review import state_words
        from tether.gui.corrections import failure_banner_text

        evidence = self._blocked
        if evidence is None:
            self._bl_reason.setText("")
        elif not evidence.blocked:
            self._bl_reason.setText(
                f"The project is not blocked. Corrections: {state_words(evidence.state)}."
            )
        else:
            text = (
                failure_banner_text(evidence.failure)
                if evidence.failure is not None
                else "The corrections are blocked, so corrected analysis waits."
            )
            if evidence.reason:
                text += f" Last step: {evidence.reason}."
            ways = " ".join(f"({i}) {w}." for i, w in enumerate(evidence.ways_out, start=1))
            self._bl_reason.setText(f"{text} The two ways out: {ways}")
        self._sync_blocked_controls()

    # --- controls -----------------------------------------------------------------------------
    #
    # Each control has a rule: the reason it is off, or ``None``. Once the window hands the
    # controls to its requirement gates (gate_controls), a gate owns the enabled state, the
    # tooltip and the accessible description (#898); until then the rule sets them here.

    def _rules(self) -> tuple[tuple[Any, Callable[[], str | None]], ...]:
        return (
            (self._in_finish, self._initial_rule),
            (self._bt_confirm, self._confirm_rule),
            (self._bt_save, lambda: self._save_rule(self._bleedthrough)),
            (self._gm_exclude, self._exclude_rule),
            (self._gm_include, self._include_rule),
            (self._gm_approve, self._approve_rule),
            (self._gm_save, lambda: self._save_rule(self._gamma)),
            (self._bl_donor_only, self._donor_only_rule),
            (self._bl_override, self._override_rule),
            (self._bl_save, lambda: self._save_rule(self._blocked)),
        )

    def gate_controls(self, require: Callable[..., Any]) -> None:
        """Hand every control of the dock to the window's requirement gates (#898).

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require]. Each
        control needs an open project, then its own rule. From then on the gates own the
        enabled state, the tooltip and the accessible description of each.
        """
        from tether.gui.requirements import PROJECT_OPEN

        for control, rule in self._rules():
            self._gates[id(control)] = require(control, PROJECT_OPEN, rule=rule)

    def _apply(self, control: Any, rule: Callable[[], str | None]) -> str | None:
        """Apply ``rule`` to ``control`` through its gate, or directly; return the reason."""
        reason = rule()
        gate = self._gates.get(id(control))
        if gate is not None:
            gate.recheck()
        else:
            control.setEnabled(reason is None)
            tip = self._tips.get(id(control), "")
            control.setToolTip(tip if reason is None else f"Unavailable: {reason}")
        return reason

    @staticmethod
    def _say(label: Any, reason: str | None) -> None:
        # A zero-width space after each backslash lets the path of a Windows lock wrap (#2188).
        text = "" if reason is None else f"Unavailable: {reason}".replace("\\", "\\\u200b")
        label.setText(text)

    def _save_rule(self, evidence: object | None) -> str | None:
        return _NO_PROJECT if evidence is None else None

    def _initial_rule(self) -> str | None:
        from tether.gui.corrected_review import refusal_words

        if self._blocked is None:
            return _NO_PROJECT
        return self._write_unavailable() or refusal_words(self._initial_refusal)

    def _confirm_rule(self) -> str | None:
        from tether.gui.corrected_review import refusal_words
        from tether.services.correction_evidence import confirm_refusal, frozen_refusal

        if self._bleedthrough is None:
            return _NO_PROJECT
        reason = self._write_unavailable()
        if reason is None and self._bt_condition.currentIndex() < 0:
            reason = "the project has no condition"
        if reason is None:
            values = (
                self._bt_alpha.text(),
                self._bt_source.currentText(),
                self._bt_reference.text(),
            )
            reason = confirm_refusal(*values) or refusal_words(
                frozen_refusal(self._bleedthrough, self._bt_condition.currentData(), *values)
            )
        return reason

    def _decide_rule(self, *, include: bool) -> str | None:
        """Return why the selected contributor cannot be included or excluded, else ``None``.

        The rule is the one of ``tether correct contributor``, for the row that is selected.
        """
        from tether.services.correction_commands import _contributor_refusal

        path = self._project_path()
        if self._gamma is None or path is None:
            return _NO_PROJECT
        chosen = self._selected_contributor()
        reason = self._write_unavailable()
        if reason is None and chosen is None:
            reason = "choose a contributor"
        if reason is not None or chosen is None:
            return reason
        key, text = chosen.molecule_key, self._gm_reason.text()
        try:
            return _contributor_refusal(path, (chosen,), key, include=include, reason=text)
        except (KeyError, OSError, ValueError) as exc:  # it can read the project (#2187)
            return f"the project could not be read: {exc}"

    def _exclude_rule(self) -> str | None:
        return self._decide_rule(include=False)

    def _include_rule(self) -> str | None:
        return self._decide_rule(include=True)

    def _approve_rule(self) -> str | None:
        from tether.gui.corrected_review import refusal_words

        if self._gamma is None:
            return _NO_PROJECT
        return self._write_unavailable() or refusal_words(self._gamma.refusal)

    def _donor_only_rule(self) -> str | None:
        if self._blocked is None:
            return _NO_PROJECT
        if not self._blocked.blocked:
            return "the project is not blocked"
        return self._write_unavailable()

    def _override_rule(self) -> str | None:
        if self._blocked is None:
            return _NO_PROJECT
        if not self._blocked.blocked:
            return "the project is not blocked"
        return self._override_unavailable()

    def _sync_bleedthrough_controls(self) -> None:
        initial = self._apply(self._in_finish, self._initial_rule)
        if initial is None:
            self._in_hint.setText(_INITIAL_HELP)
        else:
            self._say(self._in_hint, initial)
        self._apply(self._bt_save, lambda: self._save_rule(self._bleedthrough))
        self._say(self._bt_hint, self._apply(self._bt_confirm, self._confirm_rule))

    def _selected_index(self) -> int | None:
        """Return the row of the selected contributor in the γ evidence table, or ``None``."""
        rows = self._gm_table.selectionModel().selectedRows() if self._gamma else []
        if not rows or self._gamma is None or rows[0].row() >= len(self._gamma.contributors):
            return None
        return rows[0].row()

    def _selected_contributor(self) -> Any | None:
        index = self._selected_index()
        return None if index is None or self._gamma is None else self._gamma.contributors[index]

    def _sync_gamma_controls(self) -> None:
        self._apply(self._gm_save, lambda: self._save_rule(self._gamma))
        exclude = self._apply(self._gm_exclude, self._exclude_rule)
        include = self._apply(self._gm_include, self._include_rule)
        chosen = self._selected_contributor()
        rule = exclude if chosen is None or chosen.included else include
        shared = self._sharing_key(chosen)
        if rule is None and len(shared) > 1:
            self._gm_decide_hint.setText(
                f"This decision applies to all {len(shared)} contributors with the molecule "
                f"key {chosen.molecule_key} (rows {', '.join(str(i + 1) for i in shared)})."
            )
        elif chosen is not None and chosen.included and include is None:
            self._gm_decide_hint.setText(
                "The inclusion is stored, but its event was not sent. Include sends it now."
            )
        else:
            self._say(self._gm_decide_hint, rule)
        self._say(self._gm_hint, self._apply(self._gm_approve, self._approve_rule))

    def _sync_blocked_controls(self) -> None:
        self._apply(self._bl_save, lambda: self._save_rule(self._blocked))
        donor = self._apply(self._bl_donor_only, self._donor_only_rule)
        override = self._apply(self._bl_override, self._override_rule)
        self._say(self._bl_hint, override or donor)

    def _bt_selected(self) -> None:
        """Fill the form with the selected condition's latest version, or its estimate."""
        rows = self._bt_table.selectionModel().selectedRows()
        if not rows or self._bleedthrough is None:
            return
        chosen = self._bleedthrough.conditions[rows[0].row()]
        self._bt_condition.setCurrentIndex(self._bt_condition.findData(chosen.condition_id))
        # No value of the condition chosen before stays: a field this one has no value for
        # is left empty, so Confirm factor waits for it.
        self._clear_factor_form()
        if chosen.factor is not None:
            self._bt_alpha.setText(repr(chosen.factor.alpha))
            self._bt_source.setCurrentIndex(self._bt_source.findText(chosen.factor.source))
            self._bt_reference.setText(chosen.factor.reference)
        elif chosen.estimate is not None:
            self._bt_alpha.setText(repr(chosen.estimate))
            self._bt_source.setCurrentIndex(self._bt_source.findText("estimated"))
        self._sync_bleedthrough_controls()

    def _clear_factor_form(self) -> None:
        """Empty the α, source and reference of the bleedthrough form."""
        self._bt_alpha.clear()
        self._bt_source.setCurrentIndex(-1)
        self._bt_reference.clear()

    def _sharing_key(self, chosen: Any | None) -> list[int]:
        """Return the table rows of every contributor with ``chosen``'s molecule key."""
        if chosen is None or self._gamma is None:
            return []
        return [
            i
            for i, c in enumerate(self._gamma.contributors)
            if c.molecule_key == chosen.molecule_key
        ]

    def _gm_selected(self) -> None:
        self._draw_trace(self._selected_index())
        self._sync_gamma_controls()

    def _draw_trace(self, index: int | None) -> None:
        """Draw the trace of contributor ``index`` with its two level windows, or clear it."""
        from tether.services.correction_evidence import contributor_trace

        path = self._project_path()
        trace = None
        if index is not None and path is not None and self._gamma is not None:
            try:
                trace = contributor_trace(path, index)
            except (KeyError, OSError, ValueError) as exc:
                key = self._gamma.contributors[index].molecule_key
                self._status(f"The trace of {key} could not be read: {exc}")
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

    def show_page(self, kind: str) -> None:
        """Show the page ``kind``: ``"bleedthrough"``, ``"gamma"`` or ``"blocked"``."""
        self._stack.setCurrentWidget(self._tabs[kind])
        index = self._switch.findData(kind)
        if self._switch.currentIndex() != index:
            self._switch.setCurrentIndex(index)

    def focus_page_list(self) -> None:
        """Put the keyboard focus on the list of the pages, the first control here (#2272).

        A command moves the focus here, and the reason says so: with it, Qt draws the focus
        mark of the list, which it leaves out after the mouse chose the command.
        """
        from pyqtgraph.Qt import QtCore

        self._switch.setFocus(QtCore.Qt.FocusReason.ShortcutFocusReason)

    @property
    def current_page(self) -> Any:
        """The page that shows."""
        return self._stack.currentWidget()

    @property
    def page_titles(self) -> tuple[str, ...]:
        """The title of each page, in order."""
        return tuple(self._switch.itemText(i) for i in range(self._switch.count()))

    @property
    def bleedthrough_page(self) -> Any:
        """The Bleedthrough page."""
        return self._tabs["bleedthrough"]

    @property
    def gamma_page(self) -> Any:
        """The Gamma page."""
        return self._tabs["gamma"]

    @property
    def blocked_page(self) -> Any:
        """The Blocked page."""
        return self._tabs["blocked"]

    def _new_report(self, kind: str, factor: DecidedFactor | None = None) -> Path | None:
        """Write a new report of ``kind`` beside the project; return its JSON, or ``None``."""
        from tether.services.correction_evidence import report_path, write_report

        path = self._project_path()
        if path is None:
            return None
        target = report_path(path, kind)
        try:
            write_report(path, kind, target, factor=factor)
        except (OSError, ValueError) as exc:
            self._status(f"The {kind} report could not be written: {exc}")
            return None
        return target

    def save_report(self, kind: str, target: str | Path) -> list[Path]:
        """Write the report of the page ``kind`` to ``target`` (JSON) and its PNG beside it.

        It is [`write_report`][tether.services.correction_evidence.write_report] for the open
        project. A file that is the evidence of a stored approval is never replaced, as in
        ``tether correct report`` (#2207). Returns the paths written, or ``[]`` with the
        reason in the status bar.
        """
        from tether.services.correction_commands import is_recorded_evidence
        from tether.services.correction_evidence import write_report

        path = self._project_path()
        if path is None:
            self._status(f"Save report unavailable: {_NO_PROJECT}")
            return []
        for file in (Path(target), Path(target).with_suffix(".png")):
            try:
                recorded = is_recorded_evidence(file, path)
            except (KeyError, OSError, ValueError) as exc:
                self._status(
                    f"The {kind} report was not saved: cannot check {file} against the "
                    f"approvals: {exc}"
                )
                return []
            if recorded:
                self._status(
                    f"The {kind} report was not saved: {file} is the evidence of a stored "
                    "approval. Choose another file name."
                )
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

    def _ask_undecided(self, undecided: UndecidedCount) -> bool:
        """Ask [`undecided_curation_question`][]; ``True`` only for its button that says yes."""
        box, yes = undecided_curation_question(self.widget, undecided)
        box.exec()
        return box.clickedButton() is yes

    def finish_initial_curation(self) -> bool:
        """Send *finish initial curation* for the project; return whether it was sent (#2760).

        It is [`finish_initial_curation`][
        tether.services.correction_events.finish_initial_curation] by the curator: the project
        goes from APPARENT_REVIEW to BLEEDTHROUGH_REQUIRED, and has no way back. While
        molecules are undecided it asks first, and **Cancel** writes nothing.
        """
        from tether.gui.corrected_review import INITIAL_TEXT, refusal_words, state_words
        from tether.services.correction_events import (
            finish_initial_curation,
            finish_initial_curation_refusal,
            initial_curation_undecided,
        )

        path = self._project_path()
        refusal = _NO_PROJECT if path is None else self._write_unavailable()
        undecided = None
        if refusal is None and path is not None:
            try:  # what the project holds now decides, not what the page shows
                refusal = refusal_words(finish_initial_curation_refusal(path))
                undecided = initial_curation_undecided(path)
            except (KeyError, OSError, ValueError) as exc:
                refusal = f"the project could not be read: {exc}"
        if refusal is not None or undecided is None:
            self._status(f"{INITIAL_TEXT} unavailable: {refusal}")
            return False
        allowed = undecided.molecules > 0
        if allowed and not self._ask_undecided(undecided):
            self._status(f"{INITIAL_TEXT} cancelled: nothing was written")
            return False

        def work(project: Project, guard: Callable[[], None]) -> object:
            return finish_initial_curation(
                project, allow_undecided=allowed, by=self._curator(), write_guard=guard
            )

        def done(result: Any) -> None:
            left = f" ({result.undecided.text})" if result.undecided.molecules else ""
            self._status(
                f"Initial curation finished by {result.by}{left}. Corrections: "
                f"{state_words(result.state)}"
            )

        # One row in place, as the confirmation below: it runs now.
        return self._run_write(INITIAL_TEXT, work, done, background=False)

    def confirm_factor(self) -> bool:
        """Confirm the factor the form holds, with its report; return whether it is confirmed.

        The report of the page is written beside the project first and recorded as the
        confirmation's evidence. The values that are confirmed already store nothing, so no
        report is written for them; the *confirm bleedthrough factor* event is still sent when
        an earlier send of it failed.
        """
        from tether.gui.corrected_review import state_words
        from tether.gui.corrections import condition_label
        from tether.services.correction_commands import _confirmed_before
        from tether.services.correction_evidence import (
            BLEEDTHROUGH,
            DecidedFactor,
            bleedthrough_evidence,
            stored_confirmation,
        )
        from tether.services.correction_factors import set_bleedthrough_factor_held

        self._sync_bleedthrough_controls()
        refusal = self._confirm_rule()
        path = self._project_path()
        if refusal is None and path is not None:
            try:  # what the project holds now decides, as in the command, not what the page shows
                self._bleedthrough = bleedthrough_evidence(path)
                refusal = self._confirm_rule()
            except (KeyError, OSError, ValueError) as exc:
                refusal = f"the project could not be read: {exc}"
        evidence = self._bleedthrough
        if refusal is not None or evidence is None:
            self._status(f"Confirm factor unavailable: {refusal}")
            return False
        condition = self._bt_condition.currentData()
        alpha = float(self._bt_alpha.text())
        source = self._bt_source.currentText()
        reference = self._bt_reference.text()

        def labels(missing: tuple[str, ...]) -> str:
            return ", ".join(condition_label(c) for c in missing) or "none"

        stored = stored_confirmation(evidence, condition, alpha, source, reference)
        if stored is not None:

            def again(project: Project, _guard: Callable[[], None]) -> object:
                return _confirmed_before(project, stored, None)

            def said(result: Any) -> None:
                sent = result.state != evidence.state
                event = "; its pending event is sent now" if sent else ""
                self._status(
                    f"Nothing stored: the bleedthrough factor of {condition_label(condition)} is "
                    f"confirmed with these values already, version {result.factor.version}{event} "
                    f"(still missing: {labels(result.missing)}). Corrections: "
                    f"{state_words(result.state)}"
                )

            return self._run_write("Confirm factor", again, said, background=False)
        factor = DecidedFactor(condition, alpha, source, reference)
        report = self._new_report(BLEEDTHROUGH, factor)
        if report is None:
            return False

        def work(project: Project, _guard: Callable[[], None]) -> object:
            return set_bleedthrough_factor_held(
                project, condition, alpha=alpha, source=source, reference=reference, report=report
            )

        def done(result: Any) -> None:
            self._status(
                f"Confirmed the bleedthrough factor of {condition_label(condition)}, version "
                f"{result.factor.version} (still missing: {labels(result.missing)}). "
                f"Corrections: {state_words(result.state)}"
            )

        # A small write in place: it runs now, so no read meets the file open for writing.
        return self._run_write("Confirm factor", work, done, background=False)

    def set_contributor(self, *, include: bool) -> bool:
        """Exclude the selected contributor with the reason, or include it; return if started."""
        from tether.services.correction_evidence import set_gamma_contributor_held

        self._sync_gamma_controls()
        chosen = self._selected_contributor()
        refusal = self._decide_rule(include=include)
        if refusal is not None or chosen is None:
            verb = "Include" if include else "Exclude"
            self._status(f"{verb} unavailable: {refusal}")
            return False
        key, reason = chosen.molecule_key, self._gm_reason.text()
        verb = "Include" if include else "Exclude"
        shared = self._sharing_key(chosen)
        # A decision is stored by molecule key (#927), so it holds for every contributor
        # with this key: name them, and write only once the person agrees.
        if len(shared) > 1 and not self._confirm(
            f"{verb} {len(shared)} contributors",
            f"{len(shared)} contributors share the molecule key {key} (rows "
            f"{', '.join(str(i + 1) for i in shared)}). A decision is stored by molecule key, "
            f"so it applies to all of them. {verb} all {len(shared)}?",
        ):
            self._status(f"{verb} cancelled: nothing was written")
            return False

        def work(project: Project, _guard: Callable[[], None]) -> object:
            return set_gamma_contributor_held(project, key, include=include, reason=reason)

        def done(result: object) -> None:
            from tether.gui.corrected_review import state_words

            self._gm_reason.clear()
            if result is None:  # nothing to store: the choice was stored before (#2187)
                self._status(
                    f"The pending event is sent now; the inclusion of the γ contributor {key} was "
                    f"stored already. Corrections: {state_words(str(self._state))}"
                )
                return
            word = "Included" if include else "Excluded"
            self._status(f"{word} the γ contributor {key}; the estimate is computed again")

        label = "Include contributor" if include else "Exclude contributor"
        return self._run_write(label, work, done)

    def approve(self) -> bool:
        """Approve the factors with the page's report as the evidence; return if started."""
        from tether.services.correction_evidence import GAMMA
        from tether.services.correction_versions import approve_corrections

        self._sync_gamma_controls()
        refusal = self._approve_rule()
        if refusal is not None:
            self._status(f"Approve unavailable: {refusal}")
            return False
        report = self._new_report(GAMMA)
        if report is None:
            return False

        def work(project: Project, guard: Callable[[], None]) -> object:
            return approve_corrections(project, report=report, write_guard=guard)

        def done(result: Any) -> None:
            self._status(
                f"Approved the correction factors as version {result.version}; they are not "
                "applied yet"
            )

        return self._run_write("Approve", work, done)
