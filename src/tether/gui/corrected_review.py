# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrected review page of Curate and correct: **Apply version**, **Finish review** (§7.2).

In CALIBRATION_APPROVED the user applies the approved correction version (#929, #1796). In
CORRECTED_REVIEW the user reviews the bleach boundaries, the analysis windows and the
traces in corrected E (the trace dock, #362), then finishes the review (#931). This module
holds the page that says where the review stands and holds the two controls:

* [`review_text`][] — the words of the page for a
  [`ReviewStatus`][tether.services.review.ReviewStatus]: the correction state, what to do
  in it, and the review snapshot in force or the last one stored;
* [`stale_warning`][] — the warning beside **Apply version** while the approved version has stale
  marks ([`approved_version_stale_marks`][
  tether.services.correction_versions.approved_version_stale_marks]): the apply is allowed,
  *finish review* will refuse the version, and the warning names the way back (#1796);
* [`CorrectedReviewPage`][] — the page: that text, **Apply version** with its
  warning, and **Finish review**. The window gates each button with its requirement and
  the rule of [`apply_refusal`][tether.services.correction_versions.apply_refusal] or
  [`finish_review_refusal`][tether.services.review.finish_review_refusal] (#898), so a
  disabled button says what is missing, and a click runs the window's apply or finish.

The text needs no Qt; the page *holds* a ``QWidget`` and imports Qt in ``__init__``, like the
other ``tether.gui`` pages.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pyqtgraph.Qt import QtWidgets

    from tether.project.jobs import StaleMark
    from tether.services.review import ReviewStatus

__all__ = [
    "APPLY_TEXT",
    "FINISH_TEXT",
    "TITLE",
    "CorrectedReviewPage",
    "review_text",
    "stale_warning",
]

#: The title of the page's dock.
TITLE = "Corrected review"
#: The text of the control that applies the approved correction version.
APPLY_TEXT = "Apply version"
#: The text of the control.
FINISH_TEXT = "Finish review"

_IN_REVIEW = (
    "Review the bleach boundaries, the analysis windows and the traces in corrected E, then "
    "finish the review. Finishing stores a review snapshot."
)
_BEFORE = "The review starts once a correction version is applied (CORRECTED_REVIEW)."
_APPROVED = "Apply the approved correction version to start the review."
#: The way back from a stale approved version, in the events of G03 (#1796).
_WAY_BACK = (
    "The way back: apply it, then send calibration evidence changes and calculate again, "
    "then approve a new version and apply that."
)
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
    elif status.state == "CALIBRATION_APPROVED":
        what = _APPROVED
    else:
        what = _BEFORE
    return f"Correction state: {status.state}.\n{what}\n{_snapshot_line(status)}"


def stale_warning(marks: Sequence[StaleMark]) -> str | None:
    """Return the warning for the stale marks of the approved version, or ``None`` for none.

    It names the version and why it is stale, says that *finish review* will refuse it, and
    names the way back (#1796). The apply stays allowed: G03 has no other way out of
    CALIBRATION_APPROVED.
    """
    if not marks:
        return None
    reasons = list(dict.fromkeys(f"{m.event} ({m.edited_node} {m.edited_instance})" for m in marks))
    return (
        f"Correction version {marks[0].instance} has stale evidence: {'; '.join(reasons)}. "
        f"It can be applied, but Finish review will refuse it. {_WAY_BACK}"
    )


class CorrectedReviewPage:
    """The page: where the review stands, **Apply version** and **Finish review**.

    ``apply`` and ``finish`` run when their buttons are clicked; the window passes its
    [`apply_correction_version`][tether.gui.shell.TetherShell.apply_correction_version] and
    [`finish_review`][tether.gui.shell.TetherShell.finish_review].
    """

    def __init__(self, *, apply: Callable[[], object], finish: Callable[[], object]) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._widget = QtWidgets.QWidget()
        self._widget.setObjectName("corrected-review")
        layout = QtWidgets.QVBoxLayout(self._widget)
        self._label = QtWidgets.QLabel(review_text(None))
        self._label.setWordWrap(True)
        self._label.setObjectName("corrected-review-status")
        layout.addWidget(self._label)
        # One button a row: side by side they widened the smallest window (#931).
        apply_row = QtWidgets.QHBoxLayout()
        self._apply = QtWidgets.QPushButton(APPLY_TEXT)
        self._apply.setObjectName("apply-correction-version")
        self._apply.setToolTip("Give each molecule the α and γ of the approved version")
        self._apply.clicked.connect(lambda _checked=False: apply())
        apply_row.addWidget(self._apply)
        apply_row.addStretch(1)
        layout.addLayout(apply_row)
        self._warning = QtWidgets.QLabel("")
        self._warning.setWordWrap(True)
        self._warning.setObjectName("apply-stale-warning")
        self._warning.setVisible(False)
        layout.addWidget(self._warning)
        row = QtWidgets.QHBoxLayout()
        self._finish = QtWidgets.QPushButton(FINISH_TEXT)
        self._finish.setObjectName("finish-review")
        self._finish.setToolTip("Store a review snapshot and allow corrected analysis")
        self._finish.clicked.connect(lambda _checked=False: finish())
        row.addWidget(self._finish)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)

    @property
    def widget(self) -> QtWidgets.QWidget:
        """The page's widget."""
        return self._widget

    @property
    def apply_button(self) -> QtWidgets.QPushButton:
        """**Apply version**; the window's requirement gate owns its enabled state."""
        return self._apply

    @property
    def stale_label(self) -> QtWidgets.QLabel:
        """The label that holds [`stale_warning`][], hidden while there is none."""
        return self._warning

    @property
    def finish_button(self) -> QtWidgets.QPushButton:
        """**Finish review**; the window's requirement gate owns its enabled state."""
        return self._finish

    @property
    def status_label(self) -> QtWidgets.QLabel:
        """The label that holds [`review_text`][]."""
        return self._label

    def show_status(self, status: ReviewStatus | None) -> None:
        """Show [`review_text`][] for ``status``."""
        self._label.setText(review_text(status))

    def show_stale(self, warning: str | None) -> None:
        """Show ``warning`` beside **Apply version**, or hide it for ``None``."""
        self._warning.setText(warning or "")
        self._warning.setVisible(warning is not None)
