# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The **Threshold-reject…** dialog: reject the low-score tail of one movie (#643, PRD §7.5).

PRD §7.5 makes a threshold reject "an opt-in, logged, manual action": the ranker never drops
a trace. [`ThresholdRejectDialog`][] shows a histogram of the ranker's scores of one movie
and a threshold on it. It states how many **undecided** molecules score below the threshold
and lists them; an accepted or rejected molecule is never on the list. The threshold starts
at 0, so nothing is below it until the curator moves it.

**Reject…** closes the dialog, and the shell asks for a confirmation that states the count
before it writes anything ([`confirm_text`][]). Each reject is a human reject with the reason
``threshold``, the threshold and the identity of the model, so the reject log tells it apart
from a manual reject (ADR-0104). **Edit → Undo** takes the whole action back in one step.

Like the other ``tether.gui`` dialogs, the dialog holds a ``QDialog`` and imports Qt in
``__init__``, so the text functions here need no Qt.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from tether.gui import theme
from tether.services.ranking_reject import ThresholdCandidate, threshold_candidates

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from tether.services.curation import MoleculeState

__all__ = [
    "N_BINS",
    "ThresholdRejectDialog",
    "candidate_text",
    "confirm_text",
    "count_text",
    "score_histogram",
]

#: The number of bins of the score histogram over ``[0, 1]``: a display choice only.
N_BINS = 20
#: How opaque a bar's fill is (of 255), so that the threshold line shows where it crosses one.
_BAR_ALPHA = 90


def score_histogram(scores: Sequence[float], n_bins: int = N_BINS) -> tuple[list[int], list[float]]:
    """Count ``scores`` in ``n_bins`` equal bins over ``[0, 1]``; return the counts and edges.

    A score of exactly 1 is in the last bin. A score that is not finite is not counted.
    """
    edges = [i / n_bins for i in range(n_bins + 1)]
    counts = [0] * n_bins
    for score in scores:
        if not math.isfinite(score):
            continue
        index = min(max(int(score * n_bins), 0), n_bins - 1)
        counts[index] += 1
    return counts, edges


def count_text(n: int, threshold: float, movie: str) -> str:
    """``"3 undecided molecules of movie m1 score below 0.25."`` (the dialog's count line)."""
    noun = "molecule" if n == 1 else "molecules"
    return f"{n} undecided {noun} of movie {movie} score below {threshold:.2f}."


def candidate_text(name: str, candidate: ThresholdCandidate) -> str:
    """One row of the candidate list: ``"mol-3 · score 0.12"``."""
    return f"{name} · score {candidate.score:.3f}"


def confirm_text(n: int, threshold: float, movie: str) -> str:
    """Return the question the shell asks before it writes; it states the count (#643)."""
    noun = "molecule" if n == 1 else "molecules"
    return (
        f"Reject {n} undecided {noun} of movie {movie} whose ranker score is below "
        f"{threshold:.2f}?\n\n"
        "Each one is written to the label log as a reject with the reason 'threshold', the "
        "threshold and the model. Accepted and rejected molecules do not change. "
        "Edit > Undo takes back all of them in one step."
    )


class ThresholdRejectDialog:
    """The threshold-reject dialog of one movie (non-modal; the shell opens it).

    ``states`` are the list states of the movie's rows, ``names`` the name of each row by its
    ``/molecules`` row, and ``score_by_row`` the ranker's score of each ``/molecules`` row.
    [`threshold`][] is the chosen threshold and [`candidates`][] the molecules below it.
    """

    def __init__(
        self,
        movie: str,
        states: Sequence[MoleculeState],
        names: Mapping[int, str],
        score_by_row: Mapping[int, float],
        *,
        parent: Any = None,
    ) -> None:
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._movie = movie
        self._states = tuple(states)
        self._names = dict(names)
        self._scores = dict(score_by_row)
        self._candidates: tuple[ThresholdCandidate, ...] = ()

        dialog = QtWidgets.QDialog(parent)
        dialog.setWindowTitle(f"Threshold-reject: movie {movie}")
        dialog.setObjectName("threshold-reject-dialog")
        self._dialog = dialog
        column = QtWidgets.QVBoxLayout(dialog)

        intro = QtWidgets.QLabel(
            "Reject the undecided molecules of this movie whose ranker score is below the "
            "threshold. Accepted and rejected molecules never change. You confirm the count "
            "before anything is written, and Edit > Undo takes it back in one step."
        )
        intro.setWordWrap(True)
        column.addWidget(intro)

        scored = [s for s in (self._scores.get(st.row) for st in self._states) if s is not None]
        counts, edges = score_histogram(scored)
        self._plot = pg.PlotWidget()
        self._plot.setAccessibleName("Scores of the movie's molecules")
        self._plot.setMinimumHeight(160)
        item = self._plot.getPlotItem()
        item.setLabel("bottom", "Ranker score, P(good)")
        item.setLabel("left", "Molecules")
        item.setXRange(0.0, 1.0, padding=0.02)
        width = edges[1] - edges[0]
        self._bars = pg.BarGraphItem(
            x=[e + width / 2 for e in edges[:-1]], height=counts, width=width * 0.9
        )
        item.addItem(self._bars)
        self._line = pg.InfiniteLine(pos=0.0, angle=90, movable=True, bounds=(0.0, 1.0))
        item.addItem(self._line)
        column.addWidget(self._plot)
        self.apply_theme(theme.current())
        theme.subscribe(self.apply_theme)
        dialog.finished.connect(self._on_finished)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Threshold:"))
        self._spin = QtWidgets.QDoubleSpinBox()
        self._spin.setAccessibleName("Score threshold")
        self._spin.setRange(0.0, 1.0)
        self._spin.setDecimals(2)
        self._spin.setSingleStep(0.01)
        self._spin.setValue(0.0)
        row.addWidget(self._spin)
        row.addStretch(1)
        column.addLayout(row)

        self._count = QtWidgets.QLabel()
        self._count.setAccessibleName("Molecules below the threshold")
        self._count.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        column.addWidget(self._count)
        self._list = QtWidgets.QListWidget()
        self._list.setAccessibleName("Undecided molecules below the threshold")
        column.addWidget(self._list, stretch=1)

        buttons = QtWidgets.QDialogButtonBox()
        self._reject_button = buttons.addButton(
            "Reject…", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole
        )
        buttons.addButton(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        column.addWidget(buttons)

        self._spin.valueChanged.connect(self._on_spin)
        self._line.sigPositionChanged.connect(self._on_line)
        self._update()

    def apply_theme(self, active: theme.Theme) -> None:
        """Colour the histogram and the threshold line from ``active`` (a theme change)."""
        import pyqtgraph as pg

        theme.style_graphics(self._plot, active)
        axis = active.color("plot-axis")
        self._bars.setOpts(pen=pg.mkPen(axis), brush=pg.mkBrush(theme.rgba(axis, _BAR_ALPHA)))
        # The ink of the integration-window lines of the trace dock.
        ink = active.trace("idealized")
        self._line.setPen(pg.mkPen(ink, width=2.0))
        self._line.setHoverPen(pg.mkPen(ink, width=4.0))

    def _on_finished(self, _result: int) -> None:
        theme.unsubscribe(self.apply_theme)

    # --- the parts ------------------------------------------------------------

    @property
    def dialog(self) -> Any:
        """The ``QDialog``."""
        return self._dialog

    @property
    def movie(self) -> str:
        """The name of the movie the dialog acts on."""
        return self._movie

    @property
    def threshold_box(self) -> Any:
        """The ``QDoubleSpinBox`` of the threshold."""
        return self._spin

    @property
    def threshold_line(self) -> Any:
        """The movable line on the histogram that shows the threshold."""
        return self._line

    @property
    def plot(self) -> Any:
        """The ``PlotWidget`` that shows the histogram and the threshold line."""
        return self._plot

    @property
    def histogram(self) -> Any:
        """The ``BarGraphItem`` of the score histogram."""
        return self._bars

    @property
    def count_label(self) -> Any:
        """The line that states how many undecided molecules are below the threshold."""
        return self._count

    @property
    def candidate_list(self) -> Any:
        """The ``QListWidget`` that lists the molecules below the threshold."""
        return self._list

    @property
    def reject_button(self) -> Any:
        """**Reject…**: off while no molecule is below the threshold."""
        return self._reject_button

    @property
    def threshold(self) -> float:
        """The chosen threshold."""
        return float(self._spin.value())

    def set_threshold(self, value: float) -> None:
        """Set the threshold, as the box or the line does."""
        self._spin.setValue(value)

    def candidates(self) -> tuple[ThresholdCandidate, ...]:
        """Return the undecided molecules below the threshold, the lowest score first."""
        return self._candidates

    # --- updates --------------------------------------------------------------

    def _on_spin(self, value: float) -> None:
        if abs(self._line.value() - value) > 1e-9:
            self._line.setValue(value)
        self._update()

    def _on_line(self) -> None:
        value = round(float(self._line.value()), self._spin.decimals())
        if abs(self._spin.value() - value) > 1e-9:
            self._spin.setValue(value)

    def _update(self) -> None:
        self._candidates = threshold_candidates(self._states, self._scores, self.threshold)
        n = len(self._candidates)
        self._count.setText(count_text(n, self.threshold, self._movie))
        self._list.clear()
        for candidate in self._candidates:
            name = self._names.get(candidate.row, candidate.molecule_key)
            self._list.addItem(candidate_text(name, candidate))
        self._reject_button.setEnabled(n > 0)
        self._reject_button.setText(f"Reject {n}…" if n else "Reject…")
