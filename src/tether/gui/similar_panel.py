# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Similar traces dock: the molecules most like the selected one (#641, PRD §7.5).

PRD §7.5 gives the feature model two uses: the quality ranking and "find traces like these".
This dock of Curate and correct shows the second. **Find similar** (the key ``F``) ranks the
molecules of the selected molecule's movie, or of its condition in the project, by their
distance to it in feature space ([`similar_traces`][tether.services.ranking.similar_traces]),
and the dock lists them, the nearest first, each with its distance, its curation state and
its category.

The list is separate and temporary. It does not reorder the curation list and does not
change the fixed order of the pass. A click on a result shows its trace, and the curation
keys then act on it; **Back to the list** selects the molecule the curator left again. A
category can go to several selected results at once, after a confirmation that states the
count. Bulk accept and bulk reject are not offered here.

The header names the features that the distance reads, so that "similar" has a stated
meaning. A search with no result shows an empty state in its place: why there is none, and,
when molecules have no feature values (#1967), **Compute now**, which computes them as a job
with progress and **Cancel**.
Like the rest of ``tether.gui``, [`SimilarPanel`][] is a composition wrapper, and importing
this module costs no Qt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = [
    "COLUMNS",
    "SCOPE_TEXT",
    "SimilarPanel",
    "distance_text",
    "header_text",
    "no_search_text",
]

#: The text of each scope in the dock's scope box, in the order of
#: [`SIMILAR_SCOPES`][tether.services.ranking.SIMILAR_SCOPES].
SCOPE_TEXT: dict[str, str] = {
    "movie": "This movie",
    "condition": "This condition in this project",
}

_SCOPE_WORDS = {"movie": "its movie", "condition": "its condition in this project"}

#: The columns of the result table.
COLUMNS = ("Molecule", "Distance", "State", "Category")

#: The rows that the result table always has the height for (#2144).
_LEAST_ROWS = 3


def distance_text(distance: float) -> str:
    """Return the text of a standardized distance, for example ``"1.234"``."""
    return f"{distance:.3f}"


def no_search_text(name: str) -> str:
    """Return what happened when no search was possible: ``"No search ran for mol-0"`` (#2142).

    It does not say that there are no similar traces, since nothing was compared.
    """
    return f"No search ran for {name}"


def header_text(
    name: str,
    scope: str,
    *,
    count: int,
    features: Sequence[str],
    constant_features: Sequence[str] = (),
    n_unsearchable: int = 0,
    reason: str | None = None,
) -> str:
    """Return the header of a result: what was searched, and what "similar" means.

    ``reason`` replaces the result with why no search ran.
    """
    if reason is not None:
        return f"{no_search_text(name)}: {reason}."
    where = _SCOPE_WORDS.get(scope, scope)
    noun = "molecule" if count == 1 else "molecules"
    lines = [f"Traces like {name} in {where}, the nearest first: {count} {noun}."]
    if features:
        lines.append(
            "The distance reads these features, each scaled to the same spread: "
            + ", ".join(features)
            + "."
        )
    if constant_features:
        lines.append(
            "These have one value for every molecule, so they add nothing: "
            + ", ".join(constant_features)
            + "."
        )
    if n_unsearchable:
        one = n_unsearchable == 1
        lines.append(
            f"{n_unsearchable} {'molecule has' if one else 'molecules have'} a missing or "
            f"undefined feature value, so no distance, and {'is' if one else 'are'} not listed."
        )
    return "\n".join(lines)


class SimilarPanel:
    """The widget of the Similar traces dock. [`widget`][] is what the shell docks.

    Parameters
    ----------
    open_result:
        Called with the index of the result the curator clicks.
    change_scope:
        Called with the new scope (``"movie"`` or ``"condition"``).
    assign:
        Called with a category name and the indices of the selected results.
    back:
        Called when the curator presses **Back to the list**.
    close:
        Called when the curator presses **Close**.
    compute:
        Called when the curator presses **Compute now** (#1967). ``None`` offers no button.
    """

    def __init__(
        self,
        *,
        open_result: Callable[[int], Any],
        change_scope: Callable[[str], Any],
        assign: Callable[[str, list[int]], Any],
        back: Callable[[], Any],
        close: Callable[[], Any],
        compute: Callable[[], Any] | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui.ranker_panel import COMPUTE_NOW, COMPUTE_TIP, scrolled_panel

        self._open_result = open_result
        self._change_scope = change_scope
        self._assign = assign
        # The panel scrolls where the dock is lower than its text and a few results (#2144).
        self._widget, layout = scrolled_panel()
        self._widget.setAccessibleName("Similar traces")

        scope_row = QtWidgets.QHBoxLayout()
        scope_row.addWidget(QtWidgets.QLabel("Search in"))
        self._scope = QtWidgets.QComboBox()
        self._scope.setAccessibleName("Similar traces scope")
        # The box takes no keyboard focus, so the curation keys still act on the trace.
        self._scope.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        for scope, text in SCOPE_TEXT.items():
            self._scope.addItem(text, scope)
        self._scope.activated.connect(self._on_scope)
        scope_row.addWidget(self._scope, stretch=1)
        layout.addLayout(scope_row)

        self._header = QtWidgets.QLabel("")
        self._header.setAccessibleName("Similar traces header")
        self._header.setWordWrap(True)
        self._header.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self._header)

        # In place of the header when there is no result; Compute now shows with it when
        # molecules lack their feature values (#1967).
        from tether.gui.messages import EmptyState

        self._empty = EmptyState(
            "Similar traces header",
            (COMPUTE_NOW, compute),
            action_name="Compute feature values now",
            action_tip=COMPUTE_TIP,
            takes_focus=False,
        )
        self._empty.button.setVisible(False)
        layout.addWidget(self._empty.widget)

        self._table = QtWidgets.QTableWidget(0, len(COLUMNS))
        self._table.setAccessibleName("Similar traces")
        self._table.setHorizontalHeaderLabels(list(COLUMNS))
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        # Rows are picked with the mouse; the keys stay the curation keys (PRD §7.3).
        self._table.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        columns = self._table.horizontalHeader()
        # As wide as their text, and the category takes the rest, so that a narrow dock needs
        # no sideways scroll (#2144).
        columns.setSectionResizeMode(columns.ResizeMode.ResizeToContents)
        columns.setSectionResizeMode(len(COLUMNS) - 1, columns.ResizeMode.Stretch)
        rows = self._table.verticalHeader().defaultSectionSize() * _LEAST_ROWS
        self._table.setMinimumHeight(
            columns.sizeHint().height() + rows + 2 * self._table.frameWidth()
        )
        self._table.cellClicked.connect(lambda row, _column: self._open_result(row))
        layout.addWidget(self._table, stretch=1)

        assign_row = QtWidgets.QHBoxLayout()
        self._category = QtWidgets.QComboBox()
        self._category.setAccessibleName("Category for the selected results")
        self._category.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        assign_row.addWidget(self._category, stretch=1)
        self._assign_button = QtWidgets.QPushButton("Assign to selected…")
        self._assign_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._assign_button.clicked.connect(self._on_assign)
        assign_row.addWidget(self._assign_button)
        layout.addLayout(assign_row)

        buttons = QtWidgets.QHBoxLayout()
        self._back_button = QtWidgets.QPushButton("Back to the list")
        self._back_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._back_button.clicked.connect(lambda: back())
        buttons.addWidget(self._back_button)
        self._close_button = QtWidgets.QPushButton("Close")
        self._close_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._close_button.clicked.connect(lambda: close())
        buttons.addWidget(self._close_button)
        layout.addLayout(buttons)
        self._sync_assign()
        self._table.itemSelectionChanged.connect(self._sync_assign)

    # --- what the shell and the tests read ---------------------------------------------

    @property
    def widget(self) -> Any:
        """The ``QWidget`` the shell puts in the Similar traces dock."""
        return self._widget

    @property
    def header(self) -> str:
        """The header, as shown: what was searched, or why there is no result."""
        return self._header.text() if self._empty.text is None else self._empty.text

    @property
    def scope(self) -> str:
        """The scope the box shows: ``"movie"`` or ``"condition"``."""
        return str(self._scope.currentData())

    @property
    def scope_box(self) -> Any:
        """The scope ``QComboBox``."""
        return self._scope

    @property
    def category_box(self) -> Any:
        """The ``QComboBox`` of the category for the selected results."""
        return self._category

    @property
    def assign_button(self) -> Any:
        """The **Assign to selected…** button."""
        return self._assign_button

    @property
    def back_button(self) -> Any:
        """The **Back to the list** button."""
        return self._back_button

    @property
    def close_button(self) -> Any:
        """The **Close** button."""
        return self._close_button

    @property
    def compute_button(self) -> Any:
        """The **Compute now** button, shown when molecules lack feature values (#1967)."""
        return self._empty.button

    @property
    def table(self) -> Any:
        """The result ``QTableWidget``."""
        return self._table

    def set_compute_unavailable(self, reason: str | None) -> None:
        """Turn **Compute now** on (``None``), or off with ``reason`` as its tooltip (#2651)."""
        from tether.gui.ranker_panel import COMPUTE_TIP

        button = self._empty.button
        button.setEnabled(reason is None)
        button.setToolTip(COMPUTE_TIP if reason is None else f"Not available: {reason}")

    def rows(self) -> list[tuple[str, ...]]:
        """Return the cells of each result row, in the order of [`COLUMNS`][]."""
        table = self._table
        return [
            tuple(table.item(r, c).text() for c in range(len(COLUMNS)))
            for r in range(table.rowCount())
        ]

    def selected(self) -> list[int]:
        """Return the indices of the selected results, in result order."""
        return sorted({index.row() for index in self._table.selectionModel().selectedRows()})

    # --- what the shell writes ---------------------------------------------------------

    def show_result(
        self,
        header: str,
        scope: str,
        rows: Sequence[tuple[str, str, str, str]],
        categories: Sequence[str],
        *,
        empty: bool = False,
        offer_compute: bool = False,
    ) -> None:
        """Show a new result: its header, its scope, its rows and the categories offered.

        ``empty`` says that there is no result and ``header`` says why; ``offer_compute``
        then shows **Compute now** under it (#1967).
        """
        from pyqtgraph.Qt import QtWidgets

        self._header.setText("" if empty else header)
        self._header.setVisible(not empty)
        if empty:
            self._empty.show(header, offer=offer_compute)
        else:
            self._empty.hide()
        self.show_scope(scope)
        table = self._table
        table.clearSelection()
        table.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
        self._category.clear()
        self._category.addItems(list(categories))
        self._sync_assign()

    def show_scope(self, scope: str) -> None:
        """Name ``scope`` in the scope box, with no new search (#1898)."""
        index = self._scope.findData(scope)
        if index >= 0:
            self._scope.setCurrentIndex(index)

    def update_row(self, index: int, state: str, category: str) -> None:
        """Show result ``index``'s new curation state and category."""
        table = self._table
        if 0 <= index < table.rowCount():
            table.item(index, 2).setText(state)
            table.item(index, 3).setText(category)

    def update_categories(self, categories: Sequence[str]) -> None:
        """Offer ``categories`` after an edit of the list; the selected results stay (#1893).

        The chosen category stays chosen. A rename keeps a name's place in the list, so a
        chosen name that is gone from a list of the same length gives way to the one in its
        place.
        """
        box = self._category
        names = list(categories)
        chosen, place, count = box.currentText(), box.currentIndex(), box.count()
        box.clear()
        box.addItems(names)
        if chosen in names:
            box.setCurrentIndex(names.index(chosen))
        elif place >= 0 and count == len(names):
            box.setCurrentIndex(place)
        self._sync_assign()

    def select(self, indices: Sequence[int]) -> None:
        """Select the results ``indices`` (the test and keyboard-free route of a drag)."""
        from pyqtgraph.Qt import QtCore

        table = self._table
        model = table.selectionModel()
        table.clearSelection()
        flags = (
            QtCore.QItemSelectionModel.SelectionFlag.Select
            | QtCore.QItemSelectionModel.SelectionFlag.Rows
        )
        for index in indices:
            if 0 <= index < table.rowCount():
                model.select(table.model().index(index, 0), flags)

    def close(self) -> None:
        """Close the widget; the shell builds a new panel for the next project."""
        self._widget.close()

    # --- internals --------------------------------------------------------------------

    def _on_scope(self, _index: int) -> None:
        self._change_scope(self.scope)

    def _on_assign(self) -> None:
        name = self._category.currentText()
        if name:
            self._assign(name, self.selected())

    def _sync_assign(self) -> None:
        self._assign_button.setEnabled(bool(self._category.count()) and bool(self.selected()))
