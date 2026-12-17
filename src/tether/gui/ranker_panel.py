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

from tether.services.ranking import (
    BLEACH_DETECTOR_TEXT,
    SECOND_MOLECULE_FEATURE,
    FeatureValue,
    format_value,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["COMPUTE_NOW", "RankerPanel", "flag_text", "plain_reason", "score_text", "table_rows"]

#: The text of the button that computes the feature values (#1967).
COMPUTE_NOW = "Compute now"

#: The tooltip of **Compute now**.
COMPUTE_TIP = (
    "Compute the feature values of every molecule of this project. The ranker and Find "
    "similar traces read them."
)

#: The developer hint some ranking reasons end with, which names a Python function.
_DEVELOPER_HINT = re.compile(r"\s*\(?\b[Rr]un compute_features\b[^)]*\)?\.?")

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
}


def plain_reason(reason: str) -> str:
    """Return ``reason`` with its developer hint replaced by the dock's action (#1967).

    A ranking reason can end with "(run compute_features on it)"; the application names no
    Python function, so the hint becomes "(press Compute now)".
    """
    if _DEVELOPER_HINT.search(reason) is None:
        return reason
    return _DEVELOPER_HINT.sub("", reason).rstrip(" .") + f" (press {COMPUTE_NOW})"


def score_text(score: float | None) -> str:
    """Return the score line: ``"Score 0.870 (P(good) …)"``, or that there is no score."""
    if score is None or math.isnan(score):
        return "Score: none for this molecule"
    return f"Score {score:.3f} (P(good) from the ranker)"


def flag_text(values: Sequence[FeatureValue]) -> str:
    """Return the flags line: which of the PRD's two flags is set for the molecule."""
    overlap = next((v for v in values if v.name == SECOND_MOLECULE_FEATURE), None)
    if overlap is None or math.isnan(overlap.value):
        second = "second molecule in the aperture: undefined"
    elif overlap.value >= 0.5:
        second = "SET: second molecule in the aperture"
    else:
        second = "second molecule in the aperture: not set"
    return f"Flags: {second}; acceptor-then-donor bleach: {BLEACH_DETECTOR_TEXT}"


def table_rows(values: Sequence[FeatureValue]) -> list[tuple[str, str, str]]:
    """``(feature, value, unit)`` for each feature, in the order of the cache."""
    return [(v.label, format_value(v.value, v.unit), v.unit) for v in values]


class RankerPanel:
    """The widget of the Ranker dock. [`widget`][] is what the shell docks."""

    def __init__(self) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._widget = QtWidgets.QWidget()
        self._widget.setAccessibleName("Ranker")
        layout = QtWidgets.QVBoxLayout(self._widget)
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
        self._missing = QtWidgets.QWidget()
        missing_layout = QtWidgets.QHBoxLayout(self._missing)
        missing_layout.setContentsMargins(0, 0, 0, 0)
        self._missing_label = QtWidgets.QLabel("")
        self._missing_label.setAccessibleName("Ranker feature values")
        self._missing_label.setWordWrap(True)
        self._missing_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        missing_layout.addWidget(self._missing_label, stretch=1)
        compute = QtWidgets.QPushButton(COMPUTE_NOW)
        compute.setAccessibleName("Compute feature values now")
        compute.setToolTip(COMPUTE_TIP)
        missing_layout.addWidget(compute)
        self._buttons["compute"] = compute
        self._missing.setVisible(False)
        layout.insertWidget(1, self._missing)
        self._table = QtWidgets.QTableWidget(0, 3)
        self._table.setAccessibleName("Feature values")
        self._table.setHorizontalHeaderLabels(["Feature", "Value", "Unit"])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table, stretch=1)

    @property
    def widget(self) -> Any:
        """The ``QWidget`` the shell puts in the Ranker dock."""
        return self._widget

    @property
    def model_text(self) -> str:
        """The model line, as shown."""
        return self._model.text()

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
        return self._condition_model.text()

    @property
    def offer_text(self) -> str:
        """The retrain line: the offer at a movie's end, a retrain's progress or outcome."""
        return self._offer.text()

    @property
    def missing_text(self) -> str | None:
        """The line on the molecules that lack feature values, or ``None`` when it is hidden."""
        return None if self._missing.isHidden() else self._missing_label.text()

    def set_missing(self, text: str | None) -> None:
        """Show ``text`` and **Compute now**, or hide both (``None``), #1967."""
        self._missing_label.setText(text or "")
        self._missing.setVisible(text is not None)

    def button(self, key: str) -> Any:
        """Return the ``QPushButton`` of an action.

        ``key`` is ``"load"``, ``"finish"``, ``"retrain"``, ``"seed"`` or ``"compute"``
        (**Compute now**, #1967).
        """
        return self._buttons[key]

    def set_condition_model(self, text: str) -> None:
        """Show ``text`` in the "Ranker model" area."""
        self._condition_model.setText(text)

    def set_offer(self, text: str) -> None:
        """Show ``text`` on the retrain line."""
        self._offer.setText(text)

    def set_actions(self, unavailable: dict[str, str | None]) -> None:
        """Turn each action on (``None``) or off with the reason as its tooltip."""
        for key, reason in unavailable.items():
            button = self._buttons[key]
            button.setEnabled(reason is None)
            button.setToolTip(_ACTION_TIPS[key] if reason is None else f"Not available: {reason}")

    def rows(self) -> list[tuple[str, str, str]]:
        """Return the ``(feature, value, unit)`` rows the table shows."""
        table = self._table
        return [
            tuple(table.item(r, c).text() for c in range(3))  # type: ignore[misc]
            for r in range(table.rowCount())
        ]

    def set_model(self, text: str) -> None:
        """Show ``text`` as the state of the ranker."""
        self._model.setText(text)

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

    def clear(self) -> None:
        """Show no molecule."""
        self._score.setText("")
        self._flags.setText("")
        self._table.setRowCount(0)

    def close(self) -> None:
        """Close the widget; the shell builds a new panel for the next project."""
        self._widget.close()
