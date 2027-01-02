# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Ranker dock: the score and the feature values of the selected trace (#639).

PRD §7.5 says that feature values "shall be shown next to each trace". This dock of Curate and
correct shows, for the molecule the list selects:

- the state of the ranker for the open project: whether a model is loaded, and if not, why;
- the molecule's score, the model's ``P(good)`` for it;
- each feature value from the project's feature cache, with its name and its unit
  ([`FEATURE_DISPLAY`][tether.services.ranking.FEATURE_DISPLAY]);
- the two flags the PRD names. The second-molecule-in-aperture flag is the
  ``aperture_overlap`` feature. The acceptor-then-donor bleach detector is not computed by this
  version, and the dock says so rather than show a value;
- the "Ranker model" area (#640): for the condition of the selected molecule, whether a model
  is loaded, its file, when it was last trained and on how many human labels, and the
  **Load model…**, **Finish movie** and **Retrain model** actions. An action that cannot run
  is off, and its tooltip and the area say why. **Seed from another condition…** (#644) seeds
  a condition that has no model from the model of another condition, after the drift
  advisory ([`SeedDialog`][tether.gui.seed_dialog.SeedDialog]); the area then marks the model
  "seeded from <condition>" and states the seed labels' current weight;
- when molecules have no feature values (#1967), a line that says so in plain words and a
  **Compute now** button, which computes them with the ``compute-feature-values`` service
  command ([`tether.services.feature_values`][]) as a job with progress and **Cancel**.

The values are read once, when the project opens ([`read_presort`][tether.services.ranking.
read_presort]), so a selection only looks them up: it reads no file. Like the rest of
``tether.gui``, [`RankerPanel`][] is a composition wrapper, and importing this module costs
no Qt.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any

from tether.gui.messages import EmptyState, RefusalMessage
from tether.services.ranking import (
    BLEACH_DETECTOR_TEXT,
    SECOND_MOLECULE_FEATURE,
    FeatureValue,
    format_value,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "COMPUTE_NOW",
    "RankerPanel",
    "compute_unavailable",
    "flag_text",
    "path_label",
    "score_text",
    "scrolled_panel",
    "table_rows",
    "values_refusal",
]

#: The text of the button that computes the feature values (#1967).
COMPUTE_NOW = "Compute now"

#: The tooltip of **Compute now**.
COMPUTE_TIP = (
    "Compute the feature values of every molecule of this project. The ranker and Find "
    "similar traces read them."
)

#: The tooltip of each action while it can run.
_ACTION_TIPS = {
    "load": "Use another model file for this condition, from the next movie on.",
    "finish": "Say that this movie is done, so that the ranker offers to retrain.",
    "retrain": (
        "Retrain the condition's model on the labels so far and save it. The next movies are "
        "sorted by the new model; the movie that is open keeps its order."
    ),
    "seed": (
        "Seed this condition's model from the model of another condition. The drift advisory "
        "comes first."
    ),
    "compute": COMPUTE_TIP,
}


def compute_unavailable(read_only_reason: str | None) -> str | None:
    """Return why **Compute now** is off in a read-only project, else ``None`` (#2651)."""
    return None if read_only_reason is None else f"the project is read-only: {read_only_reason}"


def values_refusal(
    what: str, why: str, detail: str | None = None, *, read_only: bool = False
) -> RefusalMessage:
    """Return the refusal of an action that needs feature values some molecules lack (#1924).

    What to do is the action the Ranker and the Similar traces docks offer, **Compute now**.
    It is off in a ``read_only`` project, which must be writable first (#2651). ``detail`` is
    the technical cause, for the log.
    """
    todo = f"press {COMPUTE_NOW} to compute them"
    if read_only:
        todo = f"open the project when Tether can write it, then press {COMPUTE_NOW}"
    return RefusalMessage(what, why, todo, () if detail is None else (detail,))


def score_text(score: float | None) -> str:
    """Return the score line: ``"Score 0.870 (P(good) …)"``, or that there is no score."""
    if score is None or math.isnan(score):
        return "Score: none for this molecule"
    return f"Score {score:.3f} (P(good) from the ranker)"


def flag_text(values: Sequence[FeatureValue]) -> str:
    """Return the flags line: which of the PRD's two flags is set for the molecule."""
    overlap = next((v for v in values if v.name == SECOND_MOLECULE_FEATURE), None)
    if overlap is None or not math.isfinite(overlap.value):
        second = "second molecule in the aperture: undefined"
    elif overlap.value >= 0.5:
        second = "SET: second molecule in the aperture"
    else:
        second = "second molecule in the aperture: not set"
    return f"Flags: {second}; acceptor-then-donor bleach: {BLEACH_DETECTOR_TEXT}"


#: The mark after which Qt may break a line. It draws nothing.
_BREAK = "\u200b"


#: Where a path, a file name or the name of a computer may break: Qt never breaks there itself.
_BREAK_AFTER = re.compile(r"[\\@_]|\.(?=[A-Za-z])")


def _breakable(text: str) -> str:
    """Return ``text`` with a break allowed inside its paths and names (#1954, #2144).

    Qt never breaks a line at a backslash, so a Windows path is one long word, and the dock
    could not be narrower than the path of the model file. The user and computer that hold a
    project's lock are one long word in the same way. A number keeps its decimal point.
    """
    return _BREAK_AFTER.sub(rf"\g<0>{_BREAK}", text)


def path_label() -> Any:
    """Return a ``QLabel`` that wraps its text inside paths and names too (#2144).

    Its ``text()`` is the text it was given, without the marks that allow a break.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    class PathLabel(QtWidgets.QLabel):
        def setText(self, text: str) -> None:  # noqa: N802 - the Qt name
            super().setText(_breakable(text))

        def text(self) -> str:
            return super().text().replace(_BREAK, "")

    label = PathLabel()
    label.setWordWrap(True)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    return label


def table_rows(values: Sequence[FeatureValue]) -> list[tuple[str, str, str]]:
    """``(feature, value, unit)`` for each feature, in the order of the cache."""
    return [(v.label, format_value(v.value, v.unit), v.unit) for v in values]


#: The least height of a dock that scrolls, in lines of its text (#2144).
_LEAST_LINES = 8


def scrolled_panel() -> tuple[Any, Any]:
    """Return a scroll area and the layout in it, for a dock lower than its wrapped text (#1954).

    The caller fills the layout, a ``QVBoxLayout``. Qt asks for it before ``setWidget``, so it is
    made here. The area is never narrower than the content asks for before its text wraps, and it
    keeps the width of the scroll bar free, so nothing scrolls sideways. It can be lower than the
    content, down to a few lines (#2144).
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    class Content(QtWidgets.QWidget):
        def heightForWidth(self, width: int) -> int:  # noqa: N802 - the Qt name
            # A table shrinks before the panel scrolls, and the text never does.
            return self.layout().minimumHeightForWidth(width)

        def event(self, event: QtCore.QEvent) -> bool:
            if event.type() == QtCore.QEvent.Type.LayoutRequest and self.parentWidget():
                # Qt does not tell the dock that what is inside a scroll area grew.
                self.parentWidget().parentWidget().updateGeometry()
            return super().event(event)

    class Area(QtWidgets.QScrollArea):
        def sizeHint(self) -> QtCore.QSize:  # noqa: N802 - the Qt name
            return self._beside_bar(self.widget().sizeHint())

        def minimumSizeHint(self) -> QtCore.QSize:  # noqa: N802 - the Qt name
            least = self._beside_bar(self.widget().minimumSizeHint())
            lines = _LEAST_LINES * self.fontMetrics().lineSpacing()
            return QtCore.QSize(least.width(), min(least.height(), lines))

        def _beside_bar(self, size: QtCore.QSize) -> QtCore.QSize:
            return size + QtCore.QSize(self.verticalScrollBar().sizeHint().width(), 0)

    area = Area()
    content = Content()
    layout = QtWidgets.QVBoxLayout(content)
    area.setWidgetResizable(True)
    area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    # The keyboard reaches the area to scroll it; a click on its text leaves the focus alone.
    area.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
    area.setWidget(content)
    return area, layout


class RankerPanel:
    """The widget of the Ranker dock. [`widget`][] is what the shell docks."""

    def __init__(self) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._widget, layout = scrolled_panel()
        self._model = QtWidgets.QLabel("No project is open.")
        self._model.setAccessibleName("Ranker model")
        self._score = QtWidgets.QLabel("")
        self._score.setAccessibleName("Ranker score")
        self._flags = QtWidgets.QLabel("")
        self._flags.setAccessibleName("Ranker flags")
        self._condition_model = QtWidgets.QLabel("")
        self._condition_model.setAccessibleName("Ranker model file")
        self._offer = QtWidgets.QLabel("")
        self._offer.setAccessibleName("Ranker retrain")
        self._outcome = ""
        self._standing: str | None = None
        self._gap: str | None = None
        for label in (self._model, self._condition_model, self._offer, self._score, self._flags):
            label.setWordWrap(True)
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            layout.addWidget(label)
        buttons = QtWidgets.QHBoxLayout()
        self._buttons: dict[str, Any] = {}
        for key, text in (
            ("load", "Load model…"),
            ("finish", "Finish movie"),
            ("retrain", "Retrain model"),
        ):
            button = QtWidgets.QPushButton(text)
            button.setAccessibleName(text.rstrip("…"))
            button.setEnabled(False)
            buttons.addWidget(button)
            self._buttons[key] = button
        layout.insertLayout(3, buttons)
        seed = QtWidgets.QPushButton("Seed from another condition…")
        seed.setAccessibleName("Seed from another condition")
        seed.setEnabled(False)
        self._buttons["seed"] = seed
        layout.insertWidget(4, seed)
        # The feature values (#1967): a line that says which molecules lack them, and the
        # button that computes them. Hidden while every molecule has its values.
        self._missing = EmptyState(
            "Ranker feature values",
            (COMPUTE_NOW, None),
            action_name="Compute feature values now",
            action_tip=COMPUTE_TIP,
        )
        self._buttons["compute"] = self._missing.button
        layout.insertWidget(1, self._missing.widget)
        self._table = QtWidgets.QTableWidget(0, 3)
        self._table.setAccessibleName("Feature values")
        self._table.setHorizontalHeaderLabels(["Feature", "Value", "Unit"])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        # The names take the width that the values and the units leave, and a row grows with its
        # wrapped name, so each name shows whole and the dock gets no wider (#2345).
        modes = QtWidgets.QHeaderView.ResizeMode
        columns = self._table.horizontalHeader()
        columns.setSectionResizeMode(modes.ResizeToContents)
        columns.setSectionResizeMode(0, modes.Stretch)
        self._table.verticalHeader().setSectionResizeMode(modes.ResizeToContents)
        # In a low dock a row can be higher than the table: every line of it can be scrolled to.
        self._table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        layout.addWidget(self._table, stretch=1)
        self._widget.setAccessibleName("Ranker")

    @property
    def widget(self) -> Any:
        """The ``QWidget`` the shell puts in the Ranker dock: a scroll area around its content."""
        return self._widget

    @property
    def model_text(self) -> str:
        """The model line, as shown."""
        return self._model.text().replace(_BREAK, "")

    @property
    def score_text(self) -> str:
        """The score line, as shown."""
        return self._score.text()

    @property
    def flag_text(self) -> str:
        """The flags line, as shown."""
        return self._flags.text()

    @property
    def condition_model_text(self) -> str:
        """The "Ranker model" area for the current condition, as shown (#640)."""
        return self._condition_model.text().replace(_BREAK, "")

    @property
    def offer_text(self) -> str:
        """The retrain line: the offer at a movie's end, a retrain's progress or outcome."""
        return self._offer.text().replace(_BREAK, "")

    @property
    def missing_text(self) -> str | None:
        """The line on the molecules that lack feature values, or ``None`` when it is hidden."""
        return self._missing.text

    def set_missing(self, gap: str | None) -> None:
        """Show that ``gap`` keeps values away and **Compute now**, or hide both (``None``), #1967.

        ``gap`` is a clause such as "2 of 20 molecules have no feature values". The line leaves
        it out while the model line above gives it as its reason (#2571).
        """
        self._gap = gap
        self._show_missing()

    def _show_missing(self) -> None:
        """Show the line on the missing values as the model line above it needs it now."""
        gap = self._gap
        if gap is None:
            self._missing.hide()
        elif f"Why: {gap}." in self.model_text:  # as values_refusal() gives it
            self._missing.show("The ranker and Find similar traces read the feature values.")
        else:
            said = f"{gap[0].upper()}{gap[1:]}"
            self._missing.show(f"{said}. The ranker and Find similar traces read them.")

    def button(self, key: str) -> Any:
        """Return the ``QPushButton`` of an action.

        ``key`` is ``"load"``, ``"finish"``, ``"retrain"``, ``"seed"`` or ``"compute"``
        (**Compute now**, #1967).
        """
        return self._buttons[key]

    def set_condition_model(self, text: str) -> None:
        """Show ``text`` in the "Ranker model" area."""
        self._condition_model.setText(_breakable(text))

    @property
    def standing_offer(self) -> str | None:
        """The offer to retrain that the retrain line shows, or ``None`` when it shows none."""
        return self._standing

    def set_offer(self, text: str, *, standing: str | None = None) -> None:
        """Show ``text`` on the retrain line, with the offer ``standing`` below it (#1897)."""
        self._outcome, self._standing = text, standing
        self._offer.setText(_breakable("\n".join(filter(None, (text, standing)))))

    def renew_offer(self, standing: str) -> None:
        """Show ``standing`` in place of the offer; the text above it stays."""
        self.set_offer(self._outcome, standing=standing)

    def set_actions(
        self, unavailable: dict[str, str | None], tips: dict[str, str] | None = None
    ) -> None:
        """Turn each action on (``None``) or off with the reason as its tooltip.

        ``tips`` replaces the tooltip of an action that is on.
        """
        on = {**_ACTION_TIPS, **(tips or {})}
        for key, reason in unavailable.items():
            button = self._buttons[key]
            button.setEnabled(reason is None)
            button.setToolTip(on[key] if reason is None else f"Not available: {reason}")

    def rows(self) -> list[tuple[str, str, str]]:
        """Return the ``(feature, value, unit)`` rows the table shows."""
        table = self._table
        return [
            tuple(table.item(r, c).text() for c in range(3))  # type: ignore[misc]
            for r in range(table.rowCount())
        ]

    def set_model(self, text: str) -> None:
        """Show ``text`` as the state of the ranker."""
        self._model.setText(_breakable(text))
        self._show_missing()

    def show_molecule(self, score: float | None, values: Sequence[FeatureValue] | None) -> None:
        """Show one molecule: its score, its flags and its feature values.

        ``values`` is ``None`` for a molecule with no feature row in the cache.
        """
        from pyqtgraph.Qt import QtWidgets

        self._score.setText(score_text(score))
        if values is None:
            self._flags.setText("No feature values for this molecule.")
            self._table.setRowCount(0)
            return
        self._flags.setText(flag_text(values))
        rows = table_rows(values)
        table = self._table
        table.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                item = table.item(r, c)
                if item is None:
                    table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
                else:
                    item.setText(text)
            table.item(r, 0).setToolTip(cells[0])

    def show_problem(self, text: str) -> None:
        """Show ``text`` in place of a molecule that the panel could not show (#1885)."""
        self.clear()
        self._score.setText(text)

    def clear(self) -> None:
        """Show no molecule."""
        self._score.setText("")
        self._flags.setText("")
        self._table.setRowCount(0)

    def close(self) -> None:
        """Close the widget; the shell builds a new panel for the next project."""
        self._widget.close()
