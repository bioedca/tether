# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The molecule list: a sortable table of each molecule's state and values (#630, #1928).

PRD §7.3 and §7.5. Each row of the table in the browser panel is one molecule. Its columns
([`COLUMNS`][]) are the name, the decision (accepted, rejected or undecided, with the marks
of the row: an idealization and whether it is stale, curators who disagree, the "recommended
next" badge), the category, the tags, the mean apparent E and the total intensity over the
analysis window, the length of that window, the first bleach frame, the number of states of
the idealized path, and the ranker's score. The user picks the columns that show
(**Columns**, or a right click on the header); the choice and the widths are kept in the
per-user preferences file (``preferences.json``, through ``tether.gui.preferences``),
never in a project. The name column always shows.

The decision has a mark beside the name, and the mark of each state has its own shape as
well as its own colour, so a state is never shown by colour alone: in a greyscale picture of
the list the shape and the words still differ.

**The values.** The state, the category and the tags come from
[`molecule_states`][tether.services.curation.molecule_states], read once when a project
opens; after that the shell updates only the rows that an action changes. The score is the
ranker's, which the shell already holds. The trace values come from the traces the shell
already holds, through one Qt-free function, [`trace_values`][], called for a row only when
the row is drawn or a sort needs it; it opens no file. The number of states is shown once the
shell gives it ([`MoleculeListView.set_state_counts`][]): after a fit, the number of distinct
states of each fitted molecule's stored path ([`state_counts`][], #1972). When the shell
reorders the rows it gives each molecule's number back with them, so the column keeps it
(#2061). A value that does not exist is an empty cell, never a zero.

**Sorting changes the view only (#1928).** A click on a column header sorts the table by that
column; a second click reverses it. With the table focused, Shift+Left and Shift+Right sort by
the column before or after, and Shift+Up and Shift+Down sort up or down (#2141). An empty cell
sorts last either way, and rows with the same value keep their stored order. The rows the
shell gives ([`MoleculeListView.populate`][]) are in the stored order, the ranker's for the
pass, and a sort never changes it: a list row is still a stored row, the shell's row numbers
mean what they meant, and nothing is written. **Ranker order** shows the stored order again. The
sort is taken when it is asked for: a decision made afterwards does not move its row, so the
table never shifts under the cursor. Next, Previous, the advance after a decision, "Next
undecided" and "Go to recommended" walk the rows in the order the table shows, and
[`MoleculeListView.order_text`][] says which order that is.

**Go to molecule** takes a number or a name ([`MoleculeListView.find_row`][]), or an id of
the exported table, which the window finds, and selects that molecule.

A header above the table counts the accepted, rejected and undecided molecules, for the
movie of the selected molecule and for the project. A filter selects which molecules the
table shows: all, undecided, accepted, rejected, the molecules of one category, the
molecules that carry one tag (#634), or, after a label merge, the molecules where two
curators disagree (#637). The filter only hides rows; it never changes the stored order,
which PRD §7.5 fixes. The rejected filter is the **rejected bin** of PRD §7.5 (#643): its
entry names the count of rejected molecules, ``"Rejected bin (3)"``, and a molecule in it
is un-rejected with one click (**Un-reject selected**).

The active-learning loop's "recommended next" badge (#642, PRD §7.5) marks the rows that the
shell names with [`MoleculeListView.set_recommended`][]: a star on the row's mark, the words
``recommended next`` in its decision, a tooltip that says what the badge means, and a line of
the header that counts the badges of the movie. A badged row keeps its badge after it is
labeled, shown as done (``recommended next, done`` and a hollow star), so the list never
shifts. The badge never reorders the list and never moves the selection.

The table is a ``QTableView`` over one item model that asks for a cell only when it is drawn,
so a table of thousands of rows stays responsive. [`MoleculeTable`][] keeps the calls of the
list it replaced (``currentRow``, ``setCurrentRow``, ``currentRowChanged``, ``count``,
``item``, ``setRowHidden``, ``isRowHidden``), each in stored rows, whatever order the table
shows. [`MoleculeListView`][] is a composition wrapper round it, as the rest of
``tether.gui`` is, and the Qt classes are made on first use, so importing this module costs
no Qt.
"""

from __future__ import annotations

import functools
import math
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from tether.gui import theme
from tether.services.curation import (
    ACCEPTED,
    CURATION_STATES,
    REJECTED,
    UNDECIDED,
    MoleculeState,
    apparent_fret,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

__all__ = [
    "CATEGORY_FILTER_PREFIX",
    "COLUMNS",
    "DEFAULT_COLUMNS",
    "FILTER_ALL",
    "FILTER_DISAGREE",
    "STATE_SHAPES",
    "STATE_TEXT",
    "STATE_TOKENS",
    "RECOMMENDED_TIP",
    "TAG_FILTER_PREFIX",
    "Column",
    "MoleculeListView",
    "MoleculeTable",
    "StateCounts",
    "TraceValues",
    "count_states",
    "decision_text",
    "matches_filter",
    "recommended_text",
    "rejected_bin_text",
    "row_text",
    "state_counts",
    "state_icon",
    "trace_values",
]

#: The filter that shows every molecule.
FILTER_ALL = "all"
#: The prefix of a category filter's key: ``"category:<name>"``.
CATEGORY_FILTER_PREFIX = "category:"
#: The prefix of a tag filter's key: ``"tag:<tag>"`` shows the molecules that carry the tag.
TAG_FILTER_PREFIX = "tag:"
#: The filter that shows the molecules where a merged curator's decision differs from the
#: project's and waits for the owner (#637, PRD §7.5). It is offered while one row has one.
FILTER_DISAGREE = "disagree"

#: The words of each curation state, as the row and the header show them.
STATE_TEXT = {ACCEPTED: "Accepted", REJECTED: "Rejected", UNDECIDED: "Undecided"}
#: The theme state token that colours the mark of each curation state.
STATE_TOKENS = {ACCEPTED: "accept", REJECTED: "reject", UNDECIDED: "info"}
#: The shape of the mark of each state, so that colour is never the only sign.
STATE_SHAPES = {ACCEPTED: "disc", REJECTED: "square", UNDECIDED: "ring"}

#: The edge of a state mark in pixels; the icon is drawn at twice this for high-DPI screens.
_MARK_PX = 16

#: The tooltip of a row with the "recommended next" badge (#642): what the star means.
RECOMMENDED_TIP = (
    "Recommended next: the ranker is least sure of this trace, so your label here teaches it "
    "most. A hollow star is a recommended trace you have labeled. Go to recommended (key N) "
    "selects the next one."
)


@dataclass(frozen=True)
class StateCounts:
    """How many molecules are in each curation state."""

    accepted: int = 0
    rejected: int = 0
    undecided: int = 0

    @property
    def total(self) -> int:
        """All the molecules counted."""
        return self.accepted + self.rejected + self.undecided

    def text(self) -> str:
        """``"2 accepted, 1 rejected, 7 undecided of 10"``."""
        return (
            f"{self.accepted} accepted, {self.rejected} rejected, "
            f"{self.undecided} undecided of {self.total}"
        )


def count_states(states: Iterable[MoleculeState | None]) -> StateCounts:
    """Count the curation states of ``states``; a row with no state is not counted."""
    found = dict.fromkeys(CURATION_STATES, 0)
    for state in states:
        if state is not None:
            found[state.curation] += 1
    return StateCounts(found[ACCEPTED], found[REJECTED], found[UNDECIDED])


def state_counts(
    keys: Sequence[str | None], model_keys: Sequence[str], state_paths: Any
) -> dict[int, int]:
    """Count the states of each list row's stored path, for the **States** column (#1972).

    ``keys`` is the ``molecule_key`` of each list row, in list order. ``model_keys`` and
    ``state_paths`` are a stored model's (`StoredIdealization.molecule_keys` and
    ``.state_paths``): row ``i`` of ``state_paths`` is the per-frame state index of the
    molecule ``model_keys[i]``, negative ([`NO_STATE`][tether.idealize.NO_STATE]) where it has
    none. A row's count is the number of distinct state indices in its path. A row whose key
    the model does not hold, whose key the model or the list holds more than once (a
    ``molecule_key`` is not unique, §7.10, so the path would be a guess), or whose path has no
    state, is left out. Qt-free; it reads no file and imports nothing from the core.
    """
    import numpy as np

    paths = np.asarray(state_paths)
    if paths.ndim != 2 or paths.shape[0] != len(model_keys):
        raise ValueError(
            f"state_paths must hold one row per model key ({len(model_keys)}), "
            f"got shape {paths.shape}"
        )
    seen: dict[str, int] = {}
    for index, key in enumerate(model_keys):
        seen[key] = -1 if key in seen else index
    # A key two list rows share is as ambiguous: the fit may hold only one of them (a rejected
    # twin is left out), and the key cannot say which.
    in_list: dict[str, int] = {}
    for key in keys:
        if key is not None:
            in_list[key] = in_list.get(key, 0) + 1
    counts: dict[int, int] = {}
    for row, key in enumerate(keys):
        index = seen.get(key, -1) if key is not None and in_list[key] == 1 else -1
        if index >= 0:
            path = paths[index]
            # A state index is 0 or more; NO_STATE (-1) marks a frame with none.
            n = int(np.unique(path[path >= 0]).size)
            if n:  # a path with no state shows an empty cell, never a zero
                counts[row] = n
    return counts


def rejected_bin_text(count: int) -> str:
    """Return the filter entry of the rejected bin with its count: ``"Rejected bin (3)"``."""
    return f"Rejected bin ({count})"


def matches_filter(state: MoleculeState | None, key: str) -> bool:
    """Whether a row with ``state`` is shown under the filter ``key``.

    [`FILTER_ALL`][] shows every row. A row with no state (a trace with no project
    store behind it) is shown only by [`FILTER_ALL`][].
    """
    if key == FILTER_ALL:
        return True
    if state is None:
        return False
    if key.startswith(CATEGORY_FILTER_PREFIX):
        return state.category == key[len(CATEGORY_FILTER_PREFIX) :]
    if key.startswith(TAG_FILTER_PREFIX):
        return key[len(TAG_FILTER_PREFIX) :] in state.tags
    if key == FILTER_DISAGREE:
        return state.disagree
    return state.curation == key


def recommended_text(count: int, done: int) -> str:
    """Return the header line of the "recommended next" badges of a movie (#642)."""
    if count == 0:
        return "Recommended next in this movie: none (no undecided trace has a score)"
    left = count - done
    return f"Recommended next in this movie: {count} (★), {done} done, " + (
        f"{left} left" if left else "none left"
    )


def row_text(
    name: str,
    state: MoleculeState | None,
    score: float | None = None,
    *,
    recommended: bool = False,
) -> str:
    """Return the text of one row: the name, the state, the category, the marks, the score.

    For example ``"mol-3 · Accepted · category bound · idealized, stale · score 0.87"``.
    A row with no state shows its name, and its score when it has one (#639). A row with the
    "recommended next" badge (#642) says so, and says ``done`` once it is labeled.
    """
    parts = [name]
    if state is not None:
        parts.append(STATE_TEXT[state.curation])
        if state.category:
            parts.append(f"category {state.category}")
        if state.idealized:
            parts.append("idealized, stale" if state.stale else "idealized")
        if state.disagree:
            parts.append("curators disagree")
        if recommended:
            parts.append(
                "recommended next" if state.curation == UNDECIDED else "recommended next, done"
            )
    if score is not None:
        parts.append(f"score {score:.2f}")
    return " · ".join(parts)


# --- the columns and their values (#1928) ------------------------------------------------


@dataclass(frozen=True)
class Column:
    """One column of the molecule table.

    ``key`` is the name the preferences file stores; ``title`` the header's words; ``tip``
    the header's tooltip, which says where the value comes from; ``numeric`` whether the
    column sorts by number (low to high first) rather than by text (A to Z first).
    """

    key: str
    title: str
    tip: str
    numeric: bool = False


#: The columns of the molecule table, in table order.
COLUMNS: tuple[Column, ...] = (
    Column("name", "Name", "The molecule's name. This column always shows."),
    Column(
        "decision",
        "Decision",
        "Accepted, rejected or undecided, and the marks of the molecule: an idealization "
        "(stale when its inputs changed), curators who disagree, recommended next.",
    ),
    Column("category", "Category", "The molecule's category; empty when it has none."),
    Column("tags", "Tags", "The molecule's tags, in stored order; empty when it has none."),
    Column(
        "mean_e",
        "Mean E",
        "Mean apparent E, A / (D + A), over the analysis window of the trace.",
        numeric=True,
    ),
    Column(
        "total_intensity",
        "Total intensity",
        "Mean of D + A over the analysis window of the trace, in the trace's intensity units.",
        numeric=True,
    ),
    Column(
        "window",
        "Window",
        "The length of the analysis window, in frames (the whole trace when none is stored).",
        numeric=True,
    ),
    Column(
        "bleach",
        "Bleach frame",
        "The first frame, in the trace, at which the donor or the acceptor bleaches, as the "
        "photobleach pass stored it. Empty before that pass, or when neither dye bleaches.",
        numeric=True,
    ),
    Column(
        "states",
        "States",
        "The number of states of the molecule's idealized path. Empty when it has none.",
        numeric=True,
    ),
    Column(
        "score",
        "Score",
        "The ranker's score, P(good). Empty until the ranker has scored the molecule.",
        numeric=True,
    ),
)

#: The columns a new user sees.
DEFAULT_COLUMNS: tuple[str, ...] = ("name", "decision", "category", "tags", "mean_e", "score")

_COLUMN_INDEX = {column.key: i for i, column in enumerate(COLUMNS)}

#: The width of a column before the user sets one, in pixels; a column not named is 64.
_DEFAULT_WIDTHS = {"name": 72, "decision": 110, "category": 80, "tags": 90, "total_intensity": 90}


@dataclass(frozen=True)
class TraceValues:
    """The values of one trace that the table shows; ``None`` where a value does not exist.

    Attributes
    ----------
    mean_e
        The mean apparent E, ``A / (D + A)``, over the analysis window; the frames where
        ``D + A`` is zero are left out. ``None`` when no frame has a defined E.
    total_intensity
        The mean of ``D + A`` over the analysis window.
    window
        The number of frames in the analysis window.
    bleach
        The first frame, into the trace, at which either dye bleaches; ``None`` when no
        photobleach pass has run, or when neither dye bleaches within the trace.
    """

    mean_e: float | None = None
    total_intensity: float | None = None
    window: int | None = None
    bleach: int | None = None


def trace_values(trace: Any) -> TraceValues:
    """Return the [`TraceValues`][] of ``trace``, a [`TraceView`][tether.gui.trace_dock.TraceView].

    Qt-free, and it opens no file: it reads only the arrays and the stored windows that the
    trace carries. The analysis window is the trace's ``analysis_window``, or the whole
    trace when it has none, as the trace panel reads it. The bleach frame is the first of the
    trace's ``bleach_frames``; a frame at the end of the trace means the dye does not bleach.
    """
    import numpy as np  # noqa: PLC0415

    donor = np.asarray(trace.donor, dtype=np.float64)
    acceptor = np.asarray(trace.acceptor, dtype=np.float64)
    n_frames = int(donor.size)
    start, stop = trace.analysis_window or (0, n_frames)
    donor, acceptor = donor[start:stop], acceptor[start:stop]
    window = int(donor.size)
    mean_e = total = None
    if window:
        e = apparent_fret(donor, acceptor)
        defined = e[np.isfinite(e)]
        mean_e = float(defined.mean()) if defined.size else None
        summed = float((donor + acceptor).mean())
        total = summed if math.isfinite(summed) else None
    bleach = None
    if trace.bleach_frames is not None:
        first = min(int(frame) for frame in trace.bleach_frames)
        bleach = first if first < n_frames else None
    return TraceValues(mean_e, total, window, bleach)


def decision_text(state: MoleculeState, *, recommended: bool = False) -> str:
    """Return the decision cell of a row: the state and the marks of the row.

    For example ``"Undecided · idealized, stale · recommended next"``.
    """
    parts = [STATE_TEXT[state.curation]]
    if state.idealized:
        parts.append("idealized, stale" if state.stale else "idealized")
    if state.disagree:
        parts.append("curators disagree")
    if recommended:
        parts.append(
            "recommended next" if state.curation == UNDECIDED else "recommended next, done"
        )
    return " · ".join(parts)


def _natural_key(text: str) -> tuple[Any, ...]:
    """Sort ``mol-2`` before ``mol-10``: the runs of digits compare as numbers."""
    return tuple(
        int(part) if i % 2 else part.casefold() for i, part in enumerate(re.split(r"(\d+)", text))
    )


def _format(key: str, value: float | None) -> str:
    if value is None:
        return ""
    if key in {"window", "bleach", "states"}:
        return str(int(value))
    if key in {"mean_e", "score"}:
        return f"{value:.3f}" if key == "mean_e" else f"{value:.2f}"
    return f"{value:.4g}"


def state_icon(
    curation: str, active: theme.Theme | None = None, *, recommended: bool = False
) -> Any:
    """Draw the mark of the curation state ``curation`` in the theme ``active`` (a ``QIcon``).

    Accepted is a filled disc, rejected a filled square and undecided a ring, each in the
    colour of its state token ([`STATE_TOKENS`][]). ``recommended`` adds the star of the
    "recommended next" badge (#642) at the top right, in the text colour: filled while the
    molecule is undecided, hollow once it is labeled.

    In a selected row the mark and the star take the colour of the row's text, because no
    state colour is clear of the selection colour in every theme (#2147). The shape still
    says the state, and a gap keeps the star apart from the mark.
    """
    from pyqtgraph.Qt import QtGui

    active = active or theme.current()
    icon = QtGui.QIcon(
        _mark_pixmap(
            curation,
            active.state(STATE_TOKENS[curation]),
            star=active.color("text") if recommended else None,
        )
    )
    # Without a pixmap of its own for a selected row, Qt tints the one above with the
    # selection colour, which fades the mark into the row.
    selected = active.color("selection-text")
    icon.addPixmap(
        _mark_pixmap(curation, selected, star=selected if recommended else None, gap=True),
        QtGui.QIcon.Mode.Selected,
    )
    return icon


def _mark_pixmap(curation: str, mark: str, *, star: str | None, gap: bool = False) -> Any:
    """Draw one state mark in the colour ``mark``, with the badge's star in ``star`` if given."""
    from pyqtgraph.Qt import QtCore, QtGui

    size = 2 * _MARK_PX
    colour = QtGui.QColor(mark)
    clear = QtGui.QColor(colour)
    clear.setAlpha(0)  # the background round the mark: the state colour, fully transparent
    pixmap = QtGui.QPixmap(size, size)
    pixmap.fill(clear)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    box = QtCore.QRectF(6, 6, size - 12, size - 12)
    shape = STATE_SHAPES[curation]
    if shape == "ring":
        painter.setPen(QtGui.QPen(colour, 4))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.drawEllipse(box)
    else:
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        if shape == "disc":
            painter.drawEllipse(box)
        else:
            painter.drawRect(box)
    if star is not None:
        _draw_star(painter, QtGui.QColor(star), filled=curation == UNDECIDED, gap=gap)
    painter.end()
    return pixmap


def _draw_star(painter: Any, colour: Any, *, filled: bool, gap: bool = False) -> None:
    """Draw a five-pointed star at the top right of a state mark: the badge of #642.

    ``gap`` first clears the mark under and just round the star, for a star that has the
    colour of the mark.
    """
    import math

    from pyqtgraph.Qt import QtCore, QtGui

    centre_x, centre_y, outer, inner = 2 * _MARK_PX - 8, 8, 7.5, 3.2
    points = [
        QtCore.QPointF(
            centre_x + radius * math.sin(k * math.pi / 5),
            centre_y - radius * math.cos(k * math.pi / 5),
        )
        for k, radius in enumerate([outer, inner] * 5)
    ]
    star = QtGui.QPolygonF(points)
    if gap:
        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Clear)
        painter.setPen(QtGui.QPen(colour, 6))
        painter.setBrush(colour)
        painter.drawPolygon(star)
        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_SourceOver)
    painter.setPen(QtGui.QPen(colour, 1.5))
    painter.setBrush(colour if filled else QtCore.Qt.BrushStyle.NoBrush)
    painter.drawPolygon(star)


@functools.cache
def _qt_classes() -> tuple[type, type]:
    """Make the item model and the table view on first use (importing costs no Qt)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    roles = QtCore.Qt.ItemDataRole

    class _MoleculeModel(QtCore.QAbstractTableModel):
        """The rows in the order the table shows; each cell is asked of ``cell`` when drawn."""

        def __init__(self, cell: Callable[[int, int, Any], Any]) -> None:
            super().__init__()
            self._cell = cell
            self.order: list[int] = []  # table row -> stored row
            self.pos: list[int] = []  # stored row -> table row

        def rowCount(self, parent: Any = None) -> int:  # noqa: N802 - Qt's name
            return 0 if parent is not None and parent.isValid() else len(self.order)

        def columnCount(self, parent: Any = None) -> int:  # noqa: N802 - Qt's name
            return 0 if parent is not None and parent.isValid() else len(COLUMNS)

        def data(self, index: Any, role: Any = roles.DisplayRole) -> Any:
            if not index.isValid():
                return None
            return self._cell(self.order[index.row()], index.column(), role)

        def headerData(  # noqa: N802 - Qt's name
            self, section: int, orientation: Any, role: Any = roles.DisplayRole
        ) -> Any:
            if orientation != QtCore.Qt.Orientation.Horizontal or not 0 <= section < len(COLUMNS):
                return None
            if role == roles.DisplayRole:
                return COLUMNS[section].title
            if role == roles.ToolTipRole:
                return COLUMNS[section].tip
            return None

        def flags(self, index: Any) -> Any:
            if not index.isValid():
                return QtCore.Qt.ItemFlag.NoItemFlags
            return QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable

        def reset(self, count: int) -> None:
            self.beginResetModel()
            self.order = list(range(count))
            self.pos = list(range(count))
            self.endResetModel()

        def set_order(self, order: Sequence[int]) -> None:
            """Show the stored rows in ``order``; the current row and selection follow them."""
            self.layoutAboutToBeChanged.emit()
            old = self.order
            self.order = list(order)
            self.pos = [0] * len(self.order)
            for table_row, row in enumerate(self.order):
                self.pos[row] = table_row
            before = self.persistentIndexList()
            after = [self.index(self.pos[old[i.row()]], i.column()) for i in before]
            self.changePersistentIndexList(before, after)
            self.layoutChanged.emit()

        def row_changed(self, row: int) -> None:
            table_row = self.pos[row]
            self.dataChanged.emit(self.index(table_row, 0), self.index(table_row, len(COLUMNS) - 1))

        def all_changed(self) -> None:
            if self.order:
                self.dataChanged.emit(
                    self.index(0, 0), self.index(len(self.order) - 1, len(COLUMNS) - 1)
                )

    class _Item:
        """One row as the list it replaced gave it: its text, tooltip and icon."""

        def __init__(self, cell: Callable[[int, int, Any], Any], row: int) -> None:
            self._cell, self._row = cell, row

        def text(self) -> str:
            return self._cell(self._row, 0, roles.AccessibleTextRole) or ""

        def toolTip(self) -> str:  # noqa: N802 - Qt's name
            return self._cell(self._row, 0, roles.ToolTipRole) or ""

        def icon(self) -> Any:
            return self._cell(self._row, 0, roles.DecorationRole)

    class MoleculeTable(QtWidgets.QTableView):
        """The molecule table, with the calls of the list it replaced, in stored rows (#1928).

        ``currentRow``, ``setCurrentRow``, ``currentRowChanged``, ``count``, ``item``,
        ``setRowHidden`` and ``isRowHidden`` take and give stored rows, whatever order the
        table shows; the arrow keys move in the order shown.

        The arrow keys with Shift ask for a sort (#2141): ``sortStepped`` gives ``-1`` or ``1``,
        the column to the left or right, and ``sortTurned`` whether the order is descending.
        """

        currentRowChanged = QtCore.Signal(int)  # noqa: N815 - the list's signal name
        sortStepped = QtCore.Signal(int)  # noqa: N815 - as the signal above
        sortTurned = QtCore.Signal(bool)  # noqa: N815 - as the signal above

        def __init__(self, cell: Callable[[int, int, Any], Any]) -> None:
            super().__init__()
            self._cell_of = cell
            self._model = _MoleculeModel(cell)
            self._hidden: set[int] = set()
            self._emitted = -1
            self.setModel(self._model)
            self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
            self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
            self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            # Tab leaves the table for the filter box, as it left the list.
            self.setTabKeyNavigation(False)
            self.setWordWrap(False)
            self.setShowGrid(False)
            self.setAlternatingRowColors(True)
            self.setAccessibleName("Molecules")
            self.setAccessibleDescription(
                "Shift+Left and Shift+Right choose the column that sorts the list. Shift+Up and "
                "Shift+Down choose the direction."
            )
            rows = self.verticalHeader()
            rows.hide()
            # One row height for all rows: the view then lays out thousands of rows without
            # measuring each one.
            rows.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Fixed)
            rows.setDefaultSectionSize(self.fontMetrics().height() + 8)
            header = self.horizontalHeader()
            header.setSectionsClickable(True)
            header.setSortIndicatorShown(True)
            header.setSortIndicator(-1, QtCore.Qt.SortOrder.AscendingOrder)
            header.setHighlightSections(False)
            header.setStretchLastSection(False)
            header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
            self.selectionModel().currentRowChanged.connect(self._on_current)

        @property
        def table_model(self) -> Any:
            """The item model, its rows in the order the table shows."""
            return self._model

        def keyPressEvent(self, event: Any) -> None:  # noqa: N802 - Qt's name
            keys, held = QtCore.Qt.Key, QtCore.Qt.KeyboardModifier
            # macOS marks each arrow key as a keypad key, so only these modifiers count.
            chord = held.ShiftModifier | held.ControlModifier | held.AltModifier | held.MetaModifier
            if event.modifiers() & chord == held.ShiftModifier:
                if event.key() in (keys.Key_Left, keys.Key_Right):
                    self.sortStepped.emit(1 if event.key() == keys.Key_Right else -1)
                    return
                if event.key() in (keys.Key_Up, keys.Key_Down):
                    self.sortTurned.emit(event.key() == keys.Key_Down)
                    return
            super().keyPressEvent(event)

        def _on_current(self, current: Any, _previous: Any) -> None:
            row = self._model.order[current.row()] if current.isValid() else -1
            if row != self._emitted:
                self._emitted = row
                self.currentRowChanged.emit(row)

        # --- the calls of the list, in stored rows ---------------------------------------

        def count(self) -> int:
            """Return the number of rows, shown or hidden."""
            return len(self._model.order)

        def currentRow(self) -> int:  # noqa: N802 - the list's name
            """Return the stored row of the current row; ``-1`` when none is current."""
            index = self.currentIndex()
            return self._model.order[index.row()] if index.isValid() else -1

        def setCurrentRow(self, row: int) -> None:  # noqa: N802 - the list's name
            """Make stored row ``row`` current and selected; ``-1`` clears the selection."""
            model = self._model
            if not 0 <= row < len(model.order):
                self.selectionModel().clear()
                return
            flags = QtCore.QItemSelectionModel.SelectionFlag
            index = model.index(model.pos[row], max(self.currentIndex().column(), 0))
            self.selectionModel().setCurrentIndex(index, flags.ClearAndSelect | flags.Rows)
            self.scrollTo(index)

        def item(self, row: int) -> Any:
            """Return stored row ``row`` as an item with ``text()``, ``toolTip()``, ``icon()``."""
            return _Item(self._cell_of, row) if 0 <= row < self.count() else None

        def setRowHidden(self, row: int, hide: bool) -> None:  # noqa: N802 - the list's name
            """Hide or show stored row ``row``."""
            if not 0 <= row < self.count():
                return
            if hide:
                self._hidden.add(row)
            else:
                self._hidden.discard(row)
            super().setRowHidden(self._model.pos[row], bool(hide))

        def isRowHidden(self, row: int) -> bool:  # noqa: N802 - the list's name
            """Whether stored row ``row`` is hidden."""
            return row in self._hidden

        # --- the table's own calls -------------------------------------------------------

        def reset_rows(self, count: int) -> None:
            """Take ``count`` new rows in stored order; nothing is current or hidden after."""
            self.selectionModel().clear()
            self._hidden.clear()
            self._emitted = -1
            self._model.reset(count)

        def show_order(self, order: Sequence[int]) -> None:
            """Show the stored rows in ``order``; hidden rows stay hidden, the current stays."""
            self._model.set_order(order)
            for table_row, row in enumerate(self._model.order):
                super().setRowHidden(table_row, row in self._hidden)
            index = self.currentIndex()
            if index.isValid():
                self.scrollTo(index)

        def table_row(self, row: int) -> int:
            """Return the place of stored row ``row`` in the order shown."""
            return self._model.pos[row]

        def stored_row(self, table_row: int) -> int:
            """Return the stored row shown at place ``table_row``."""
            return self._model.order[table_row]

    return _MoleculeModel, MoleculeTable


@functools.cache
def _go_to_field_class() -> type:
    """Make the class of the **Go to molecule** field on first use (importing costs no Qt)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    class _GoToField(QtWidgets.QLineEdit):
        """A field that keeps its Enter.

        A plain ``QLineEdit`` passes Enter on to its parent after ``returnPressed``. By then the
        molecule list has the focus, so the curation keys took it as **Jump to movie spot**
        (#2141).
        """

        def keyPressEvent(self, event: Any) -> None:  # noqa: N802 - Qt's name
            super().keyPressEvent(event)
            if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
                event.accept()

    return _GoToField


def MoleculeTable(cell: Callable[[int, int, Any], Any]) -> Any:  # noqa: N802 - a lazy class
    """Make the molecule table (a ``QTableView``) whose cells ``cell(row, column, role)`` gives.

    See the class this returns an instance of: it keeps the calls of the list it replaced,
    in stored rows.
    """
    return _qt_classes()[1](cell)


class MoleculeListView:
    """The molecule table, its columns, its sort, its progress header and its filter.

    [`table`][], [`header`][], [`filter_box`][], [`toolbar`][] and [`order_label`][] are made
    here; the shell puts them in the browser panel. ``movie_name`` maps a ``movie_id`` to the
    name the header shows. ``on_filter_changed`` is called after the user picks a filter, so
    the shell can move the selection off a row the filter hid; ``on_order_changed`` after the
    order shown changes; ``on_go_to`` with the text of **Go to molecule**.
    ``stored_columns`` are the columns the preferences file keeps, and ``on_columns_changed``
    is called with the shown columns and their widths when the user changes them.
    ``on_finish`` is called by a press of **Finish curation** ([`finish_button`][]), which
    shows beside the counts while they show ([`progress_row`][]).
    """

    def __init__(
        self,
        *,
        movie_name: Callable[[str], str] = str,
        on_filter_changed: Callable[[], None] | None = None,
        on_order_changed: Callable[[], None] | None = None,
        on_go_to: Callable[[str], None] | None = None,
        stored_columns: Any = None,
        on_columns_changed: Callable[[tuple[str, ...], dict[str, int]], None] | None = None,
        on_finish: Callable[[], None] | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._movie_name = movie_name
        self._on_filter_changed = on_filter_changed
        self._on_order_changed = on_order_changed
        self._on_go_to = on_go_to
        self._on_columns_changed = on_columns_changed
        self._names: list[str] = []
        self._states: list[MoleculeState | None] = []
        self._scores: list[float | None] = []
        self._recommended: list[bool] = []
        self._traces: list[Any] = []
        self._values: list[TraceValues | None] = []
        self._n_states: list[int | None] = []
        self._recommended_movie: str | None = None
        self._filter = FILTER_ALL
        self._sort: tuple[str, bool] | None = None  # (column key, descending)
        self._stored_order_name = "stored order"
        self._icons: dict[tuple[str, bool], Any] = {}
        self._roles = QtCore.Qt.ItemDataRole
        self._table = MoleculeTable(self._cell)
        self._list = self._table
        self._header = QtWidgets.QLabel()
        self._header.setAccessibleName("Curation progress")
        self._header.setWordWrap(True)
        self._header.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        # **Finish curation** sits beside the counts (#1927): a push button, so Space and
        # Enter on it press it and never accept a molecule (#832). It shows with the counts.
        self._finish_button = QtWidgets.QPushButton("Finish curation…")
        self._finish_button.setAccessibleName("Finish curation")
        self._finish_button.setToolTip(
            "Finish the curation of the open movie, and say what happens to its undecided molecules"
        )
        if on_finish is not None:
            self._finish_button.clicked.connect(lambda: on_finish())
        self._progress_row = QtWidgets.QWidget()
        progress = QtWidgets.QHBoxLayout(self._progress_row)
        progress.setContentsMargins(0, 0, 0, 0)
        progress.addWidget(self._header, stretch=1)
        progress.addWidget(self._finish_button, alignment=QtCore.Qt.AlignmentFlag.AlignTop)
        self._finish_button.setVisible(False)
        self._filter_box = QtWidgets.QComboBox()
        self._filter_box.setAccessibleName("Show molecules")
        self._filter_box.setToolTip(
            "Show only the molecules in one state or one category, or that carry one tag"
        )
        # A focused combo box keeps its own keys (Space opens it, the arrows change the
        # entry): the curation key filter exempts a widget with this property, as it
        # does the category field, so Space here never accepts a molecule.
        self._filter_box.setProperty("tetherTextEntry", True)
        self._filter_box.currentIndexChanged.connect(self._on_filter_index)
        self._build_toolbar()
        self._sync_order_controls()
        header = self._table.horizontalHeader()
        header.sectionClicked.connect(self._on_header_clicked)
        self._table.sortStepped.connect(self._on_sort_stepped)
        self._table.sortTurned.connect(self._on_sort_turned)
        header.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(
            lambda pos: self._columns_menu.popup(header.mapToGlobal(pos))
        )
        # A drag of a column edge stores the widths once the drag has rested.
        self._save_timer = QtCore.QTimer()
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._store_columns)
        self._restoring = True
        self._apply_columns(stored_columns)
        self._restoring = False
        header.sectionResized.connect(self._on_section_resized)
        self._sync_filter_options()
        theme.subscribe(self._on_theme)

    def _build_toolbar(self) -> None:
        from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

        bar = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        self._go_to = _go_to_field_class()()
        self._go_to.setAccessibleName("Go to molecule")
        self._go_to.setPlaceholderText("Go to molecule: number, name or id")
        self._go_to.setToolTip(
            "Type a molecule's number (12 selects mol-12), its name, or its molecule_id or "
            "molecule_key from an exported table, then press Enter"
        )
        self._go_to.setClearButtonEnabled(True)
        self._go_to.returnPressed.connect(self._on_go_to_entered)
        # The field takes the width the button leaves and asks for no more, so the browser
        # panel is hardly wider than it was before the table.
        self._go_to.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed
        )
        self._go_to.setMinimumWidth(60)
        row.addWidget(self._go_to, stretch=1)
        # A child of the bar, so its actions and their slots go with the window (#2095).
        self._columns_menu = QtWidgets.QMenu(bar)
        self._column_actions: dict[str, Any] = {}
        for column in COLUMNS:
            action = QtGui.QAction(column.title, self._columns_menu)
            action.setCheckable(True)
            action.setToolTip(column.tip)
            action.setEnabled(column.key != "name")
            action.toggled.connect(lambda on, key=column.key: self._on_column_toggled(key, on))
            self._columns_menu.addAction(action)
            self._column_actions[column.key] = action
        # Push buttons, not tool buttons: the curation keymap leaves Space and Enter to a
        # focused QPushButton (#832), so a press of either opens the menu or shows the
        # stored order and never accepts a molecule or jumps to the movie.
        self._columns_button = QtWidgets.QPushButton("Columns")
        self._columns_button.setAccessibleName("Columns")
        self._columns_button.setToolTip("Choose the columns the molecule table shows")
        self._columns_button.setMenu(self._columns_menu)
        row.addWidget(self._columns_button)
        self._toolbar = bar
        # The order bar shows only while a column sorts the table: it names the order and
        # holds **Ranker order**, which shows the stored order again. In the stored order
        # the table reads as it always did, and the bar takes no room.
        order_bar = QtWidgets.QWidget()
        order_row = QtWidgets.QHBoxLayout(order_bar)
        order_row.setContentsMargins(0, 0, 0, 0)
        self._order_label = QtWidgets.QLabel()
        self._order_label.setAccessibleName("Molecule order")
        self._order_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._order_label.setWordWrap(True)
        order_row.addWidget(self._order_label, stretch=1)
        self._ranker_button = QtWidgets.QPushButton("Ranker order")
        self._ranker_button.setAccessibleName("Ranker order")
        self._ranker_button.setToolTip(
            "Show the molecules in their stored order again: the ranker's order, or file "
            "order while File order is on. Sorting by a column never changes it."
        )
        self._ranker_button.clicked.connect(self.reset_order)
        order_row.addWidget(self._ranker_button)
        self._order_bar = order_bar

    def close(self) -> None:
        """Stop following the theme, and store a column change that is still waiting."""
        theme.unsubscribe(self._on_theme)
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._store_columns()

    @property
    def table(self) -> Any:
        """The [`MoleculeTable`][]: the ``QTableView`` of the molecules."""
        return self._table

    @property
    def header(self) -> Any:
        """The ``QLabel`` with the counts for the current movie and for the project."""
        return self._header

    @property
    def progress_row(self) -> Any:
        """The [`header`][] and the **Finish curation** button in one row (#1927)."""
        return self._progress_row

    @property
    def finish_button(self) -> Any:
        """The **Finish curation** ``QPushButton``, beside the counts; it calls ``on_finish``."""
        return self._finish_button

    @property
    def filter_box(self) -> Any:
        """The ``QComboBox`` that selects which molecules the list shows."""
        return self._filter_box

    @property
    def toolbar(self) -> Any:
        """The row above the table: **Go to molecule** and **Columns**."""
        return self._toolbar

    @property
    def order_bar(self) -> Any:
        """The row that names the order and holds **Ranker order**; shown while a column sorts."""
        return self._order_bar

    @property
    def go_to_field(self) -> Any:
        """The **Go to molecule** ``QLineEdit``."""
        return self._go_to

    @property
    def columns_button(self) -> Any:
        """The **Columns** ``QPushButton``, whose menu shows and hides the columns."""
        return self._columns_button

    @property
    def ranker_order_button(self) -> Any:
        """The **Ranker order** ``QPushButton``; the shell turns it on while a column sorts."""
        return self._ranker_button

    @property
    def order_label(self) -> Any:
        """The ``QLabel`` of the [`order_bar`][] that says which order the table shows."""
        return self._order_label

    @property
    def filter_key(self) -> str:
        """The key of the current filter: [`FILTER_ALL`][], a state, a category or a tag filter."""
        return self._filter

    def filter_keys(self) -> list[str]:
        """Return the keys the filter box offers, in its order."""
        return [self._filter_box.itemData(i) for i in range(self._filter_box.count())]

    def state(self, row: int) -> MoleculeState | None:
        """Return the state of list row ``row``; ``None`` for a row with no project store."""
        return self._states[row] if 0 <= row < len(self._states) else None

    @property
    def states(self) -> tuple[MoleculeState | None, ...]:
        """The state of every row, in list order."""
        return tuple(self._states)

    @property
    def scores(self) -> tuple[float | None, ...]:
        """The ranker's score of every row, in list order; ``None`` for a row with none."""
        return tuple(self._scores)

    @property
    def state_counts(self) -> tuple[int | None, ...]:
        """The number of states of every row's idealized path, in list order; ``None`` for none."""
        return tuple(self._n_states)

    @property
    def recommended_rows(self) -> tuple[int, ...]:
        """The list rows with the "recommended next" badge (#642), in list order."""
        return tuple(row for row, on in enumerate(self._recommended) if on)

    def set_recommended(self, rows: Iterable[int], movie_id: str | None) -> None:
        """Badge the list rows ``rows`` "recommended next", the badges of ``movie_id`` (#642).

        Every other row loses its badge. ``movie_id`` is the movie that the badges are for,
        so that the header counts them; ``None`` shows no badge line.
        """
        wanted = set(rows)
        self._recommended_movie = movie_id
        for row in range(len(self._states)):
            on = row in wanted and self._states[row] is not None
            if on != self._recommended[row]:
                self._recommended[row] = on
                self._show_row(row)

    # --- filling and updating ------------------------------------------------

    def populate(
        self,
        names: Sequence[str],
        states: Sequence[MoleculeState | None],
        scores: Sequence[float | None] = (),
        traces: Sequence[Any] = (),
        n_states: Sequence[int | None] = (),
    ) -> None:
        """Fill the table with one row for each of ``names``, marked with ``states``.

        ``names`` are in the stored order. ``states``, ``scores`` (the ranker's score of each
        row, #639), ``traces`` (the [`TraceView`][tether.gui.trace_dock.TraceView] of each
        row, whose values [`trace_values`][] gives when a row is drawn, #1928) and
        ``n_states`` (the number of states of each row's idealized path, as
        [`set_state_counts`][] shows it, #2061) are in the same order; a shorter sequence
        leaves the remaining rows without one. A column sort that is on sorts the new rows
        too.
        """
        count = len(names)
        self._names = list(names)
        self._states = [states[i] if i < len(states) else None for i in range(count)]
        self._scores = [scores[i] if i < len(scores) else None for i in range(count)]
        self._traces = [traces[i] if i < len(traces) else None for i in range(count)]
        self._values = [None] * count
        self._n_states = [n_states[i] if i < len(n_states) else None for i in range(count)]
        self._recommended = [False] * count
        self._recommended_movie = None
        self._table.reset_rows(count)
        if self._sort is not None:
            self._table.show_order(self._sorted_rows(*self._sort))
        self._sync_filter_options()
        self._apply_filter()

    def set_state_counts(self, counts: Mapping[int, int | None]) -> None:
        """Show the number of states of the idealized path of each list row in ``counts``."""
        for row, value in counts.items():
            if 0 <= row < len(self._n_states):
                self._n_states[row] = None if value is None else int(value)
                self._table.table_model.row_changed(row)

    def set_trace(self, row: int, trace: Any) -> None:
        """Give list row ``row`` a new trace, for example with a new analysis window.

        Its values are computed again when the row is next drawn or sorted. The row does not
        move: a sort is taken when it is asked for.
        """
        if 0 <= row < len(self._traces):
            self._traces[row] = trace
            self._values[row] = None
            self._table.table_model.row_changed(row)

    def values(self, row: int) -> TraceValues:
        """Return the [`TraceValues`][] of list row ``row``, computed when first asked for."""
        found = self._values[row]
        if found is None:
            trace = self._traces[row]
            found = TraceValues() if trace is None else trace_values(trace)
            self._values[row] = found
        return found

    def update_rows(self, rows: Iterable[int], **changes: Any) -> None:
        """Change the fields ``changes`` of the states of ``rows`` and show them.

        A row with no state is left as it is. Only those rows are written, and the
        filter is applied to them again.
        """
        changed = False
        for row in rows:
            state = self.state(row)
            if state is None:
                continue
            self._states[row] = replace(state, **changes)
            self._show_row(row)
            changed = True
        if changed and ("category" in changes or "tags" in changes or "disagree" in changes):
            self._sync_filter_options()
        elif changed and "curation" in changes:
            self._sync_bin_count()

    def replace_states(self, states: Sequence[MoleculeState | None]) -> None:
        """Take a fresh read of every row's state; only rows that changed are written."""
        changed_category = False
        for row in range(len(self._states)):
            new = states[row] if row < len(states) else None
            old = self._states[row]
            if new == old:
                continue
            changed_category |= (old and old.category) != (new and new.category)
            changed_category |= (old.tags if old else ()) != (new.tags if new else ())
            changed_category |= bool(old and old.disagree) != bool(new and new.disagree)
            self._states[row] = new
            self._show_row(row)
        if changed_category:
            self._sync_filter_options()
        else:
            self._sync_bin_count()

    def rows_of_key(self, molecule_key: str) -> list[int]:
        """Every list row whose state carries ``molecule_key`` (a key can name several rows)."""
        return [
            row
            for row, state in enumerate(self._states)
            if state is not None and state.molecule_key == molecule_key
        ]

    def _show_row(self, row: int) -> None:
        self._table.table_model.row_changed(row)
        self._list.setRowHidden(row, not matches_filter(self._states[row], self._filter))

    # --- the cells ---------------------------------------------------------------

    def _cell(self, row: int, column: int, role: Any) -> Any:  # noqa: C901, PLR0911 - one switch
        roles = self._roles
        state = self._states[row]
        key = COLUMNS[column].key
        if role == roles.DisplayRole:
            return self._text(row, key)
        if role == roles.DecorationRole:
            return self._icon(state, self._recommended[row]) if key == "name" else None
        if role == roles.ToolTipRole:
            return RECOMMENDED_TIP if self._recommended[row] else None
        if role == roles.AccessibleTextRole:
            if key == "name":
                return row_text(
                    self._names[row], state, self._scores[row], recommended=self._recommended[row]
                )
            return f"{COLUMNS[column].title}: {self._text(row, key) or 'none'}"
        if role == roles.TextAlignmentRole and COLUMNS[column].numeric:
            from pyqtgraph.Qt import QtCore

            return int(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        return None

    def _text(self, row: int, key: str) -> str:
        state = self._states[row]
        if key == "name":
            return self._names[row]
        if key in {"decision", "category", "tags"}:
            if state is None:
                return ""
            if key == "decision":
                return decision_text(state, recommended=self._recommended[row])
            return state.category if key == "category" else ", ".join(state.tags)
        return _format(key, self._value(row, key))

    def _value(self, row: int, key: str) -> float | None:
        if key == "score":
            return self._scores[row]
        if key == "states":
            return self._n_states[row]
        return getattr(self.values(row), key)

    def _icon(self, state: MoleculeState | None, recommended: bool) -> Any:
        if state is None:
            return None
        icon_key = (state.curation, recommended)
        icon = self._icons.get(icon_key)
        if icon is None:
            icon = self._icons[icon_key] = state_icon(state.curation, recommended=recommended)
        return icon

    def _on_theme(self, active: theme.Theme) -> None:
        self._icons = {
            (curation, badge): state_icon(curation, active, recommended=badge)
            for curation in CURATION_STATES
            for badge in (False, True)
        }
        self._table.table_model.all_changed()

    # --- the columns -------------------------------------------------------------

    def shown_columns(self) -> tuple[str, ...]:
        """Return the keys of the columns the table shows, in table order."""
        return tuple(
            column.key for i, column in enumerate(COLUMNS) if not self._table.isColumnHidden(i)
        )

    def column_widths(self) -> dict[str, int]:
        """Return the width of each column, in pixels: a hidden column keeps its last width."""
        widths = dict(self._hidden_widths)
        for i, column in enumerate(COLUMNS):
            if not self._table.isColumnHidden(i):
                widths[column.key] = self._table.columnWidth(i)
        return widths

    def set_columns_shown(self, keys: Iterable[str]) -> None:
        """Show the columns ``keys`` and hide the others; the name column always shows."""
        wanted = set(keys) | {"name"}
        unknown = wanted - set(_COLUMN_INDEX)
        if unknown:
            raise ValueError(f"unknown molecule table column(s): {sorted(unknown)}")
        for column in COLUMNS:
            self._column_actions[column.key].setChecked(column.key in wanted)

    def _apply_columns(self, stored: Any) -> None:
        shown = set(DEFAULT_COLUMNS)
        widths: Mapping[str, int] = {}
        if stored is not None:
            shown = {key for key in stored.shown if key in _COLUMN_INDEX} | {"name"}
            widths = stored.widths
        # A stored width of a hidden column is kept, so the next store does not drop it.
        self._hidden_widths = {
            key: width for key, width in widths.items() if key in _COLUMN_INDEX and key not in shown
        }
        for column in COLUMNS:
            index = _COLUMN_INDEX[column.key]
            width = widths.get(column.key, _DEFAULT_WIDTHS.get(column.key, 64))
            self._table.setColumnWidth(index, width)
            self._column_actions[column.key].setChecked(column.key in shown)
            self._table.setColumnHidden(index, column.key not in shown)

    def _on_column_toggled(self, key: str, on: bool) -> None:
        index = _COLUMN_INDEX[key]
        if self._table.isColumnHidden(index) == (not on):
            return
        if on:
            self._hidden_widths.pop(key, None)
        elif not self._restoring and self._table.columnWidth(index) > 0:
            self._hidden_widths[key] = self._table.columnWidth(index)
        self._table.setColumnHidden(index, not on)
        if self._table.columnWidth(index) == 0:
            self._table.resizeColumnToContents(index)
        if not self._restoring:
            self._store_columns()

    def _on_section_resized(self, _index: int, _old: int, new: int) -> None:
        if new > 0 and not self._restoring:
            self._save_timer.start()

    def _store_columns(self) -> None:
        if self._on_columns_changed is not None:
            self._on_columns_changed(self.shown_columns(), self.column_widths())

    # --- the order shown (#1928) --------------------------------------------------

    @property
    def sort_key(self) -> tuple[str, bool] | None:
        """The column key and whether it is descending, or ``None`` in the stored order."""
        return self._sort

    def sort_by(self, key: str, *, descending: bool = False) -> None:
        """Sort the table by the column ``key``; the stored order does not change.

        An empty cell sorts last either way, and rows with the same value keep their stored
        order. Nothing is read from a file and nothing is written.
        """
        if key not in _COLUMN_INDEX:
            raise ValueError(f"unknown molecule table column {key!r}")
        self._sort = (key, bool(descending))
        self._table.show_order(self._sorted_rows(key, bool(descending)))
        self._sync_order_controls()
        if self._on_order_changed is not None:
            self._on_order_changed()

    def reset_order(self) -> None:
        """Show the stored order again (**Ranker order**)."""
        if self._sort is None:
            return
        self._sort = None
        self._table.show_order(range(len(self._names)))
        self._sync_order_controls()
        if self._on_order_changed is not None:
            self._on_order_changed()

    def shown_order(self) -> list[int]:
        """Return the list rows in the order the table shows them, hidden rows included."""
        return [self._table.stored_row(i) for i in range(len(self._names))]

    def set_stored_order_name(self, name: str) -> None:
        """Name the stored order in [`order_text`][]: ``"ranker order"`` or ``"file order"``."""
        self._stored_order_name = name
        self._sync_order_controls()

    def order_text(self) -> str:
        """Which order the table shows, in words: ``"sorted by Mean E, high to low"``."""
        if self._sort is None:
            return f"in {self._stored_order_name}"
        key, descending = self._sort
        column = COLUMNS[_COLUMN_INDEX[key]]
        if column.numeric:
            way = "high to low" if descending else "low to high"
        else:
            way = "Z to A" if descending else "A to Z"
        return f"sorted by {column.title}, {way}"

    def position_text(self, row: int, name: str) -> str:
        """Return the navigation status of list row ``row``: its name and its place in the order.

        ``"Molecule mol-3 (4/10)"`` in the stored order; in a column sort the place is the
        row's place in the table and the order is named: ``"Molecule mol-3 (1/10, sorted by
        Score, high to low)"``.
        """
        total = len(self._names)
        if self._sort is None:
            return f"Molecule {name} ({row + 1}/{total})"
        return f"Molecule {name} ({self._table.table_row(row) + 1}/{total}, {self.order_text()})"

    def _sync_order_controls(self) -> None:
        from pyqtgraph.Qt import QtCore

        self._order_label.setText(f"Order: {self.order_text()}")
        self._order_bar.setVisible(self._sort is not None)
        header = self._table.horizontalHeader()
        header.blockSignals(True)
        if self._sort is None:
            header.setSortIndicator(-1, QtCore.Qt.SortOrder.AscendingOrder)
        else:
            order = QtCore.Qt.SortOrder
            header.setSortIndicator(
                _COLUMN_INDEX[self._sort[0]],
                order.DescendingOrder if self._sort[1] else order.AscendingOrder,
            )
        header.blockSignals(False)

    def _on_header_clicked(self, index: int) -> None:
        key = COLUMNS[index].key
        descending = self._sort is not None and self._sort[0] == key and not self._sort[1]
        self.sort_by(key, descending=descending)

    def _on_sort_stepped(self, step: int) -> None:
        """Sort by the shown column ``step`` places on, as a first click on its header does.

        The last column leads to the first. With no sort, the first or the last column sorts.
        """
        shown = self.shown_columns()
        if self._sort is not None and self._sort[0] in shown:
            place = (shown.index(self._sort[0]) + step) % len(shown)
        else:
            place = 0 if step > 0 else -1
        self.sort_by(shown[place])

    def _on_sort_turned(self, descending: bool) -> None:
        """Sort the sorted column, or the first one, in the direction asked for."""
        key = self._sort[0] if self._sort is not None else self.shown_columns()[0]
        self.sort_by(key, descending=descending)

    def _sort_value(self, row: int, key: str) -> Any:
        if key == "name":
            return _natural_key(self._names[row])
        if key in {"decision", "category", "tags"}:
            text = self._text(row, key)
            return text.casefold() if text else None
        value = self._value(row, key)
        return None if value is None or math.isnan(value) else value

    def _sorted_rows(self, key: str, descending: bool) -> list[int]:
        """Return the list rows sorted by ``key``: empties last, ties in the stored order."""
        valued = [(self._sort_value(row, key), row) for row in range(len(self._names))]
        present = [pair for pair in valued if pair[0] is not None]
        present.sort(key=lambda pair: pair[0], reverse=descending)
        return [row for _, row in present] + [row for value, row in valued if value is None]

    # --- go to a molecule (#1928) -------------------------------------------------

    def find_row(self, text: str) -> int | None:
        """Return the list row that **Go to molecule** selects for ``text``; ``None`` when none.

        A name, matched whatever its case, comes first; then a whole number ``N`` names the
        molecule ``mol-N``; then the first row, in the order shown, whose name contains
        ``text``.
        """
        wanted = text.strip().casefold()
        if not wanted:
            return None
        names = [name.casefold() for name in self._names]
        if wanted in names:
            return names.index(wanted)
        if wanted.isdigit() and f"mol-{int(wanted)}" in names:
            return names.index(f"mol-{int(wanted)}")
        for row in self.shown_order():
            if wanted in names[row]:
                return row
        return None

    def _on_go_to_entered(self) -> None:
        if self._on_go_to is not None:
            self._on_go_to(self._go_to.text())

    # --- the filter ----------------------------------------------------------

    def set_filter(self, key: str) -> None:
        """Show only the rows that the filter ``key`` matches (one of [`filter_keys`][])."""
        index = self._filter_box.findData(key)
        if index < 0:
            raise ValueError(f"unknown molecule filter {key!r}; offered: {self.filter_keys()}")
        self._filter_box.setCurrentIndex(index)

    def _sync_filter_options(self) -> None:
        """Offer the state filters, and one filter for each category and each tag of the rows."""
        categories = sorted({s.category for s in self._states if s is not None and s.category})
        tags = sorted(
            {t for s in self._states if s is not None for t in s.tags},
            key=lambda t: (t.casefold(), t),
        )
        options = [(FILTER_ALL, "All molecules")] + [
            (curation, STATE_TEXT[curation]) for curation in (UNDECIDED, ACCEPTED)
        ]
        options.append((REJECTED, rejected_bin_text(self.rejected_count)))
        options += [(f"{CATEGORY_FILTER_PREFIX}{c}", f"Category: {c}") for c in categories]
        options += [(f"{TAG_FILTER_PREFIX}{t}", f"Tag: {t}") for t in tags]
        if any(s is not None and s.disagree for s in self._states):
            options.append((FILTER_DISAGREE, "Curators disagree"))
        box = self._filter_box
        box.blockSignals(True)
        box.clear()
        for key, text in options:
            box.addItem(text, key)
        index = box.findData(self._filter)
        box.setCurrentIndex(max(index, 0))
        box.blockSignals(False)
        if index < 0:
            # The category or tag of the filter is gone (its last molecule changed): show all.
            self._filter = FILTER_ALL
            self._apply_filter()

    @property
    def rejected_count(self) -> int:
        """How many rows of the list are rejected: the count of the rejected bin (#643)."""
        return sum(1 for s in self._states if s is not None and s.curation == REJECTED)

    def _sync_bin_count(self) -> None:
        """Show the current count of the rejected bin in its filter entry."""
        index = self._filter_box.findData(REJECTED)
        if index >= 0:
            self._filter_box.setItemText(index, rejected_bin_text(self.rejected_count))

    def _on_filter_index(self, index: int) -> None:
        self._filter = self._filter_box.itemData(index) or FILTER_ALL
        self._apply_filter()
        if self._on_filter_changed is not None:
            self._on_filter_changed()

    def _apply_filter(self) -> None:
        for row, state in enumerate(self._states):
            self._list.setRowHidden(row, not matches_filter(state, self._filter))

    # --- navigation, in the order shown ---------------------------------------------

    def shown(self, row: int) -> bool:
        """Whether list row ``row`` exists and the filter shows it."""
        return 0 <= row < len(self._states) and not self._list.isRowHidden(row)

    def shown_from(self, row: int, step: int) -> int | None:
        """Return the first shown row after list row ``row`` in the order shown, by ``step``.

        ``step`` is ``1`` for the next row and ``-1`` for the previous one; ``None`` if none.
        From ``row = -1`` the search starts at the top.
        """
        count = len(self._states)
        place = self._table.table_row(row) if 0 <= row < count else row
        nxt = place + step
        while 0 <= nxt < count:
            candidate = self._table.stored_row(nxt)
            if not self._list.isRowHidden(candidate):
                return candidate
            nxt += step
        return None

    def _search_from(self, row: int, wanted: Callable[[int], bool]) -> tuple[int | None, bool]:
        """Return the next shown row after ``row``, in the order shown, that ``wanted``."""
        count = len(self._states)
        place = self._table.table_row(row) if 0 <= row < count else -1
        for offset in range(1, count + 1):
            candidate_place = (place + offset) % count if place >= 0 else offset - 1
            candidate = self._table.stored_row(candidate_place)
            if wanted(candidate) and not self._list.isRowHidden(candidate):
                return candidate, place >= 0 and candidate_place <= place
        return None, False

    def next_undecided(self, row: int) -> tuple[int | None, bool]:
        """Find the next shown undecided row after ``row`` in the order shown, and if it wrapped.

        The search goes to the end of the table, then from the top up to ``row``. It
        returns ``(None, False)`` when no shown row is undecided.
        """

        def undecided(candidate: int) -> bool:
            state = self._states[candidate]
            return state is not None and state.curation == UNDECIDED

        return self._search_from(row, undecided)

    def next_recommended(self, row: int) -> tuple[int | None, bool]:
        """Find the next shown, badged, undecided row after ``row``, and if it wrapped (#642).

        The search of [`next_undecided`][] over the rows with the "recommended next" badge.
        """

        def badged(candidate: int) -> bool:
            state = self._states[candidate]
            return (
                self._recommended[candidate] and state is not None and state.curation == UNDECIDED
            )

        return self._search_from(row, badged)

    # --- the header ----------------------------------------------------------

    def header_text(self, current_row: int) -> str:
        """Return the counts for the movie of ``current_row`` and for the project.

        Empty when no row has a state (no project store is open).
        """
        if all(state is None for state in self._states):
            return ""
        lines = []
        current = self.state(current_row)
        if current is not None:
            movie = count_states(s for s in self._states if s and s.movie_id == current.movie_id)
            lines.append(f"Movie {self._movie_name(current.movie_id)}: {movie.text()}")
            if current.movie_id == self._recommended_movie:
                badged = [s for s, on in zip(self._states, self._recommended, strict=True) if on]
                done = sum(1 for s in badged if s is not None and s.curation != UNDECIDED)
                lines.append(recommended_text(len(badged), done))
        lines.append(f"Project: {count_states(self._states).text()}")
        return "\n".join(lines)

    def sync_header(self, current_row: int) -> None:
        """Show [`header_text`][] for ``current_row`` in the header."""
        text = self.header_text(current_row)
        self._header.setText(text)
        self._header.setVisible(bool(text))
        self._finish_button.setVisible(bool(text))
