# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrected review page of Curate and correct, and its **Finish review** (#931, PRD §7.2).

In CORRECTED_REVIEW the user reviews the bleach boundaries, the analysis windows and the
traces in corrected E (the trace dock, #362), then finishes the review. This module holds
the page that says where the review stands and holds the control:

* [`review_text`][] — the words of the page for a
  [`ReviewStatus`][tether.services.review.ReviewStatus]: the correction state, what to do
  in it, and the review snapshot in force or the last one stored;
* [`CorrectedReviewPage`][] — the page: that text and **Finish review**. The window gates
  the button with its requirement and the rule of
  [`finish_review_refusal`][tether.services.review.finish_review_refusal] (#898), so a
  disabled button says what is missing, and its click runs the window's finish.

The text needs no Qt; the page *holds* a ``QWidget`` and imports Qt in ``__init__``, like the
other ``tether.gui`` pages.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from pyqtgraph.Qt import QtWidgets

    from tether.services.review import ReviewStatus

__all__ = ["FINISH_TEXT", "TITLE", "CorrectedReviewPage", "review_text"]

#: The title of the page's dock.
TITLE = "Corrected review"
#: The text of the control.
FINISH_TEXT = "Finish review"

_IN_REVIEW = (
    "Review the bleach boundaries, the analysis windows and the traces in corrected E, then "
    "finish the review. Finishing stores a review snapshot."
)
_BEFORE = "The review starts once a correction version is applied (CORRECTED_REVIEW)."
_READY = (
    "The review is finished: corrected analysis is allowed. An edit of a label, a category or "
    "an analysis window returns the project to the review."
)
_STALE = "The calibration evidence changed. Calculate the factors again before the review."


def _snapshot_line(status: ReviewStatus) -> str:
    snapshot = status.in_force or status.latest
    if snapshot is None:
        return "No review snapshot yet."
    who = snapshot.finished_by
    by = who.name if who.by == "person" else f"the policy “{who.name}”"
    head = "Review snapshot" if status.in_force is not None else "Last review snapshot"
    return (
        f"{head} {snapshot.snapshot}: correction version {snapshot.correction_version}, "
        f"{snapshot.n_molecules} molecules, finished by {by} at {snapshot.finished_at}."
    )


def review_text(status: ReviewStatus | None) -> str:
    """Return the words of the page for ``status``, or for no open project (``None``)."""
    if status is None:
        return "No project is open."
    if status.state == "CORRECTED_REVIEW":
        what = _IN_REVIEW
    elif status.state == "ANALYSIS_READY":
        what = _READY
    elif status.state == "CALIBRATION_STALE":
        what = _STALE
    else:
        what = _BEFORE
    return f"Correction state: {status.state}.\n{what}\n{_snapshot_line(status)}"


class CorrectedReviewPage:
    """The page: where the review stands, and **Finish review**.

    ``finish`` runs when the button is clicked; the window passes its
    [`finish_review`][tether.gui.shell.TetherShell.finish_review].
    """

    def __init__(self, *, finish: Callable[[], object]) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._widget = QtWidgets.QWidget()
        self._widget.setObjectName("corrected-review")
        layout = QtWidgets.QVBoxLayout(self._widget)
        self._label = QtWidgets.QLabel(review_text(None))
        self._label.setWordWrap(True)
        self._label.setObjectName("corrected-review-status")
        layout.addWidget(self._label)
        row = QtWidgets.QHBoxLayout()
        self._finish = QtWidgets.QPushButton(FINISH_TEXT)
        self._finish.setObjectName("finish-review")
        self._finish.setToolTip("Store a review snapshot and allow corrected analysis")
        self._finish.clicked.connect(lambda _checked=False: finish())
        row.addWidget(self._finish)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        self._row = row

    @property
    def widget(self) -> QtWidgets.QWidget:
        """The page's widget."""
        return self._widget

    @property
    def finish_button(self) -> QtWidgets.QPushButton:
        """**Finish review**; the window's requirement gate owns its enabled state."""
        return self._finish

    @property
    def status_label(self) -> QtWidgets.QLabel:
        """The label that holds [`review_text`][]."""
        return self._label

    def add_beside_button(self, widget: QtWidgets.QWidget) -> None:
        """Put ``widget`` (the gate's **Go to this step** button) after **Finish review**."""
        self._row.insertWidget(1, widget)

    def show_status(self, status: ReviewStatus | None) -> None:
        """Show [`review_text`][] for ``status``."""
        self._label.setText(review_text(status))
