# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The molecule list shows each molecule's state, the progress counts and a filter (#630).

PRD §7.3 and §7.5. Each row of the list in the browser panel shows, after the molecule's
name, its curation state (accepted, rejected or undecided) as a mark and as words, its
category when it has one, and whether an idealization exists and is stale. The mark of
each state has its own shape as well as its own colour, so a state is never shown by
colour alone: in a greyscale picture of the list the shape and the words still differ.

A header above the list counts the accepted, rejected and undecided molecules, for the
movie of the selected molecule and for the project. A filter selects which molecules the
list shows: all, undecided, accepted, rejected, the molecules of one category, the
molecules that carry one tag (#634), or, after a label merge, the molecules where two
curators disagree (#637). The filter only hides rows; it never changes the stored order,
which PRD §7.5 fixes. The rejected filter is the **rejected bin** of PRD §7.5 (#643): its
entry names the count of rejected molecules, ``"Rejected bin (3)"``, and a molecule in it
is un-rejected with one click (**Un-reject selected**).

When the ranker has scored the molecules (#639), each row also shows its score, and the
shell gives the rows in the ranker's order for the pass: [`MoleculeListView.populate`][]
takes the rows in the order to show.

The active-learning loop's "recommended next" badge (#642, PRD §7.5) marks the rows that the
shell names with [`MoleculeListView.set_recommended`][]: a star on the row's mark, the words
``recommended next`` in the row, a tooltip that says what the badge means, and a line of the
header that counts the badges of the movie. A badged row keeps its badge after it is labelled,
shown as done (``recommended next, done`` and a hollow star), so the list never shifts. The
badge never reorders the list and never moves the selection.

The list is the shell's ``QListWidget``: Qt keeps its rows in one item model and paints
them through the view, so no row is a widget of its own and a list of thousands of rows
stays responsive. [`MoleculeListView`][] is a composition wrapper round it, as the rest of
``tether.gui`` is, so importing this module costs no Qt. The states come from
[`molecule_states`][tether.services.curation.molecule_states], read once when a project
opens; after that the shell updates only the rows that an action changes.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from tether.gui import theme
from tether.services.curation import (
    ACCEPTED,
    CURATION_STATES,
    REJECTED,
    UNDECIDED,
    MoleculeState,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

__all__ = [
    "CATEGORY_FILTER_PREFIX",
    "FILTER_ALL",
    "FILTER_DISAGREE",
    "STATE_SHAPES",
    "STATE_TEXT",
    "STATE_TOKENS",
    "RECOMMENDED_TIP",
    "TAG_FILTER_PREFIX",
    "MoleculeListView",
    "StateCounts",
    "count_states",
    "matches_filter",
    "recommended_text",
    "rejected_bin_text",
    "row_text",
    "state_icon",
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
    "most. A hollow star is a recommended trace you have labelled. Go to recommended (key N) "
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
    "recommended next" badge (#642) says so, and says ``done`` once it is labelled.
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


def state_icon(
    curation: str, active: theme.Theme | None = None, *, recommended: bool = False
) -> Any:
    """Draw the mark of the curation state ``curation`` in the theme ``active`` (a ``QIcon``).

    Accepted is a filled disc, rejected a filled square and undecided a ring, each in the
    colour of its state token ([`STATE_TOKENS`][]). ``recommended`` adds the star of the
    "recommended next" badge (#642) at the top right, in the text colour: filled while the
    molecule is undecided, hollow once it is labelled.
    """
    from pyqtgraph.Qt import QtCore, QtGui

    active = active or theme.current()
    size = 2 * _MARK_PX
    colour = QtGui.QColor(active.state(STATE_TOKENS[curation]))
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
    if recommended:
        _draw_star(painter, QtGui.QColor(active.color("text")), filled=curation == UNDECIDED)
    painter.end()
    return QtGui.QIcon(pixmap)


def _draw_star(painter: Any, colour: Any, *, filled: bool) -> None:
    """Draw a five-pointed star at the top right of a state mark: the badge of #642."""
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
    painter.setPen(QtGui.QPen(colour, 1.5))
    painter.setBrush(colour if filled else QtCore.Qt.BrushStyle.NoBrush)
    painter.drawPolygon(QtGui.QPolygonF(points))


class MoleculeListView:
    """The state marks, the progress header and the filter of the shell's molecule list.

    ``list_widget`` is the shell's ``QListWidget``. [`header`][] and [`filter_box`][] are
    made here; the shell puts them above the list. ``movie_name`` maps a ``movie_id`` to
    the name the header shows. ``on_filter_changed`` is called after the user picks a
    filter, so the shell can move the selection off a row the filter hid.
    """

    def __init__(
        self,
        list_widget: Any,
        *,
        movie_name: Callable[[str], str] = str,
        on_filter_changed: Callable[[], None] | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._list = list_widget
        # One row height for all rows: the view then lays out thousands of rows without
        # measuring each one.
        list_widget.setUniformItemSizes(True)
        self._movie_name = movie_name
        self._on_filter_changed = on_filter_changed
        self._names: list[str] = []
        self._states: list[MoleculeState | None] = []
        self._scores: list[float | None] = []
        self._recommended: list[bool] = []
        self._recommended_movie: str | None = None
        self._filter = FILTER_ALL
        self._icons: dict[tuple[str, bool], Any] = {}
        self._header = QtWidgets.QLabel()
        self._header.setAccessibleName("Curation progress")
        self._header.setWordWrap(True)
        self._header.setTextFormat(QtCore.Qt.TextFormat.PlainText)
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
        self._sync_filter_options()
        theme.subscribe(self._on_theme)

    def close(self) -> None:
        """Stop following the theme."""
        theme.unsubscribe(self._on_theme)

    @property
    def header(self) -> Any:
        """The ``QLabel`` with the counts for the current movie and for the project."""
        return self._header

    @property
    def filter_box(self) -> Any:
        """The ``QComboBox`` that selects which molecules the list shows."""
        return self._filter_box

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
    ) -> None:
        """Fill the list with one row for each of ``names``, marked with ``states``.

        ``states`` and ``scores`` (the ranker's score of each row, #639) are in the same
        order as ``names``; a shorter sequence leaves the remaining rows without one.
        """
        from pyqtgraph.Qt import QtWidgets

        self._names = list(names)
        self._states = [states[i] if i < len(states) else None for i in range(len(names))]
        self._scores = [scores[i] if i < len(scores) else None for i in range(len(names))]
        self._recommended = [False] * len(names)
        self._recommended_movie = None
        self._list.clear()
        for name, state, score in zip(self._names, self._states, self._scores, strict=True):
            item = QtWidgets.QListWidgetItem(row_text(name, state, score))
            self._mark(item, state)
            self._list.addItem(item)
        self._sync_filter_options()
        self._apply_filter()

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
        item = self._list.item(row)
        state = self._states[row]
        badge = self._recommended[row]
        item.setText(row_text(self._names[row], state, self._scores[row], recommended=badge))
        item.setToolTip(RECOMMENDED_TIP if badge else "")
        self._mark(item, state, badge)
        self._list.setRowHidden(row, not matches_filter(state, self._filter))

    def _mark(self, item: Any, state: MoleculeState | None, recommended: bool = False) -> None:
        from pyqtgraph.Qt import QtGui

        if state is None:
            item.setIcon(QtGui.QIcon())
            return
        key = (state.curation, recommended)
        icon = self._icons.get(key)
        if icon is None:
            icon = self._icons[key] = state_icon(state.curation, recommended=recommended)
        item.setIcon(icon)

    def _on_theme(self, active: theme.Theme) -> None:
        self._icons = {
            (curation, badge): state_icon(curation, active, recommended=badge)
            for curation in CURATION_STATES
            for badge in (False, True)
        }
        for row, state in enumerate(self._states):
            if state is not None:
                self._list.item(row).setIcon(self._icons[(state.curation, self._recommended[row])])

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

    # --- navigation ----------------------------------------------------------

    def shown(self, row: int) -> bool:
        """Whether list row ``row`` exists and the filter shows it."""
        return 0 <= row < len(self._states) and not self._list.isRowHidden(row)

    def shown_from(self, row: int, step: int) -> int | None:
        """Return the first shown row from ``row + step`` on, by ``step``; ``None`` if none."""
        nxt = row + step
        while 0 <= nxt < len(self._states):
            if not self._list.isRowHidden(nxt):
                return nxt
            nxt += step
        return None

    def next_undecided(self, row: int) -> tuple[int | None, bool]:
        """Find the next shown undecided row after ``row`` in list order, and if it wrapped.

        The search goes to the end of the list, then from the top up to ``row``. It
        returns ``(None, False)`` when no shown row is undecided.
        """
        count = len(self._states)
        for offset in range(1, count + 1):
            candidate = (row + offset) % count if row >= 0 else offset - 1
            state = self._states[candidate]
            if (
                state is not None
                and state.curation == UNDECIDED
                and not self._list.isRowHidden(candidate)
            ):
                return candidate, row >= 0 and candidate <= row
        return None, False

    def next_recommended(self, row: int) -> tuple[int | None, bool]:
        """Find the next shown, badged, undecided row after ``row``, and if it wrapped (#642).

        The search of [`next_undecided`][] over the rows with the "recommended next" badge.
        """
        count = len(self._states)
        for offset in range(1, count + 1):
            candidate = (row + offset) % count if row >= 0 else offset - 1
            state = self._states[candidate]
            if (
                self._recommended[candidate]
                and state is not None
                and state.curation == UNDECIDED
                and not self._list.isRowHidden(candidate)
            ):
                return candidate, row >= 0 and candidate <= row
        return None, False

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
