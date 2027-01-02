# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrected review page of Curate and correct: **Apply version**, **Finish review** (§7.2).

In CALIBRATION_APPROVED the user applies the approved correction version (#929, #1796). In
CORRECTED_REVIEW the user reviews the bleach boundaries, the analysis windows and the
traces in corrected E (the trace dock, #362), then finishes the review (#931). When the
applied version's evidence is stale, **Mark stale** and **Calculate again** lead back
to a new approval (#1840). This module holds the page that says where the review stands and
holds its controls:

* [`state_line`][] — the correction state in plain words and what to do next in it, which
  the Factor review dock shows too (#1969);
* [`refusal_words`][] — a refusal of a command, with each name of a correction state in
  those plain words (#2374);
* [`review_text`][] — the words of the page for a
  [`ReviewStatus`][tether.services.review.ReviewStatus]: that state line, and the review
  snapshot in force or the last one stored;
* [`stale_warning`][] — the warning beside **Apply version** while the approved version has stale
  marks ([`approved_version_stale_marks`][
  tether.services.correction_versions.approved_version_stale_marks]): the apply is allowed,
  *finish review* will refuse the version, and the warning names the way back (#1796);
* [`review_stale_warning`][] — the same label's text in CORRECTED_REVIEW while a version the
  review depends on is stale: what to click next (#1840);
* [`CorrectedReviewPage`][] — the page: that text, **Apply version** with its
  warning, **Finish review**, **Mark stale** and **Calculate again**, each with a line beside
  it that says what it does. The window gates
  each button with its requirement and the rule of
  [`apply_refusal`][tether.services.correction_versions.apply_refusal],
  [`finish_review_refusal`][tether.services.review.finish_review_refusal],
  [`calibration_changed_refusal`][
  tether.services.correction_events.calibration_changed_refusal] or
  [`calculate_again_refusal`][tether.services.correction_events.calculate_again_refusal]
  (#898), so a disabled button says what is missing, and a click runs the window's command.

The text needs no Qt; the page *holds* a ``QWidget`` and imports Qt in ``__init__``, like the
other ``tether.gui`` pages.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, overload

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pyqtgraph.Qt import QtWidgets

    from tether.project.jobs import StaleMark
    from tether.services.review import ReviewStatus

__all__ = [
    "AGAIN_HELP",
    "AGAIN_TEXT",
    "APPLY_HELP",
    "APPLY_TEXT",
    "CHANGED_HELP",
    "CHANGED_TEXT",
    "FINISH_HELP",
    "FINISH_TEXT",
    "INITIAL_TEXT",
    "STATE_WORDS",
    "TITLE",
    "CorrectedReviewPage",
    "refusal_words",
    "review_stale_warning",
    "review_text",
    "stale_warning",
    "state_line",
    "state_words",
]

#: The title of the page's dock.
TITLE = "Corrected review"
#: The text of the control that applies the approved correction version.
APPLY_TEXT = "Apply version"
#: The text of the control.
FINISH_TEXT = "Finish review"
#: The text of the control that sends *calibration evidence changes* (#1840).
CHANGED_TEXT = "Mark stale"
#: The text of the control that sends *calculate again* (#1840).
AGAIN_TEXT = "Calculate again"

#: The text of the control of Factor review that sends *finish initial curation* (#2760).
INITIAL_TEXT = "Finish initial curation"

#: What each button does, in a short line beside it (#1969). Short, so that at the width the
#: dock opens at each line takes no more height than its button.
APPLY_HELP = "Applies the approved α and γ."
FINISH_HELP = "Stores a review snapshot."
CHANGED_HELP = "Records changed calibration evidence."
AGAIN_HELP = "Returns to Factor review for a new approval."

#: Each correction state of G03 in plain words, and what to do next in it (#1969).
STATE_WORDS: dict[str, tuple[str, str]] = {
    "APPARENT_REVIEW": (
        "no correction factors yet, so E is apparent",
        f"Next: click {INITIAL_TEXT} on the Bleedthrough page of Factor review. The guide Apply "
        "corrections says how to get α and γ.",
    ),
    "BLEEDTHROUGH_REQUIRED": (
        "the leakage factor α waits for your confirmation",
        "Next: confirm α for each condition on the Bleedthrough page of Factor review.",
    ),
    "GAMMA_REVIEW": (
        "the γ evidence waits for your review",
        "Next: exclude each bleach step that is not evidence, then click Approve on the Gamma "
        "page of Factor review.",
    ),
    "CALIBRATION_BLOCKED": (
        "blocked, because no usable bleach step or no valid factor is known",
        "Next: load a donor-only sample, or enter α and γ, on the Blocked page of Factor review.",
    ),
    "CALIBRATION_APPROVED": (
        "the factors are approved but not applied",
        f"Next: click {APPLY_TEXT} on Corrected review to start the review.",
    ),
    "CORRECTED_REVIEW": (
        "the traces in corrected E wait for your review",
        "Next: check the bleach boundaries, the analysis windows and the traces in corrected "
        f"E, then click {FINISH_TEXT}. Finishing stores a review snapshot.",
    ),
    "ANALYSIS_READY": (
        "ready, so corrected analysis is allowed",
        "An edit of a label, a category or an analysis window returns the project to the review.",
    ),
    "CALIBRATION_STALE": (
        "out of date, because the calibration evidence changed",
        f"Next: click {AGAIN_TEXT} on Corrected review, then approve a new version on Factor "
        "review and apply it.",
    ),
}
_STATE_NAME = "|".join(STATE_WORDS)
#: One name of a state, or a list of them, in a sentence, with the preposition before it. A name
#: inside quotation marks or a path is a value of the user, so it is not one of these.
_STATES_IN_TEXT = re.compile(
    rf"(?:\b(?P<before>in|to|from) )?(?<![\w/\\.'\"“-])"
    rf"(?P<names>(?:{_STATE_NAME})(?:, (?:{_STATE_NAME}))*)(?![\w/\\'\"”-]|\.\w)"
)
#: The number of an issue in brackets, such as " (#929)", at the end of a word of a sentence.
_ISSUE_NUMBER = re.compile(r" \(#\d+\)(?=[,;:.]?(?:\s|$))")
#: The way back from a stale approved version: the events of G03 and their buttons (#1840).
_WAY_BACK = (
    f"The way back: apply it, then click {CHANGED_TEXT} and {AGAIN_TEXT} on this page, then "
    "approve a new version on Factor review and apply that."
)


def state_words(state: str) -> str:
    """Return the correction state ``state`` in plain words, for a line of the window (#2142).

    The window shows no name of a state. ``tether status`` prints it, and the guide Apply
    corrections has a table of the names and these words.
    """
    return STATE_WORDS.get(state, (state, ""))[0]


def _quoted_states(match: re.Match[str]) -> str:
    """Return the states of one match of ``_STATES_IN_TEXT`` in words, in quotation marks."""
    states = [f"“{state_words(name)}”" for name in match["names"].split(", ")]
    text = states[0] if len(states) == 1 else f"{', '.join(states[:-1])} or {states[-1]}"
    if match["before"] is None:
        return text
    return f"{match['before']} the {'state' if len(states) == 1 else 'states'} {text}"


@overload
def refusal_words(refusal: str) -> str: ...
@overload
def refusal_words(refusal: None) -> None: ...
@overload
def refusal_words(refusal: str | None) -> str | None: ...
def refusal_words(refusal: str | None) -> str | None:
    """Return the text of a refusal as the window shows it (#2374); ``None`` stays ``None``.

    The services name a correction state as the commands print it. Here each name becomes its
    [`state_words`][] in quotation marks, so "in GAMMA_REVIEW" reads "in the state “the γ
    evidence waits for your review”". An issue number in brackets goes.
    """
    if refusal is None:
        return None
    return _STATES_IN_TEXT.sub(_quoted_states, _ISSUE_NUMBER.sub("", refusal))


def state_line(state: str | None) -> str:
    """Return the correction state ``state`` in plain words, with what to do next (#1969).

    ``None`` is a state that could not be read.
    """
    if state is None:
        return "Corrections: the correction state could not be read."
    then = STATE_WORDS.get(state, (state, ""))[1]
    return f"Corrections: {state_words(state)}. {then}".rstrip()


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
    return f"{state_line(status.state)}\n{_snapshot_line(status)}"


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


def review_stale_warning(reason: str | None) -> str | None:
    """Return the warning for a stale dependency of the review, or ``None`` for none.

    ``reason`` is why *finish review* refuses ("factor_version '1' is stale (…)"). The
    warning says what to click next, the way back of [`stale_warning`][] from its second
    step (#1840).
    """
    if reason is None:
        return None
    return (
        f"A version the review depends on is stale: {reason}. Finish review will refuse it. "
        f"Click {CHANGED_TEXT}, then {AGAIN_TEXT}, then approve a new version on Factor review "
        "and apply that."
    )


class CorrectedReviewPage:
    """The page: where the review stands, and its controls.

    ``apply``, ``finish``, ``changed`` and ``again`` run when their buttons are clicked; the
    window passes its
    [`apply_correction_version`][tether.gui.shell.TetherShell.apply_correction_version],
    [`finish_review`][tether.gui.shell.TetherShell.finish_review],
    [`calibration_changed`][tether.gui.shell.TetherShell.calibration_changed] and
    [`calculate_again`][tether.gui.shell.TetherShell.calculate_again].
    """

    def __init__(
        self,
        *,
        apply: Callable[[], object],
        finish: Callable[[], object],
        changed: Callable[[], object],
        again: Callable[[], object],
    ) -> None:
        from pyqtgraph.Qt import QtWidgets

        content = QtWidgets.QWidget()
        content.setObjectName("corrected-review")
        layout = QtWidgets.QVBoxLayout(content)
        self._label = QtWidgets.QLabel(review_text(None))
        self._label.setWordWrap(True)
        self._label.setObjectName("corrected-review-status")
        layout.addWidget(self._label)
        # One button a row: side by side they widened the smallest window (#931). The line
        # beside each says what it does (#1969); where the dock is too narrow for it, the line
        # goes under its button.
        rows = QtWidgets.QFormLayout()
        rows.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        rows.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(rows)
        self._apply = self._button(rows, APPLY_TEXT, "apply-correction-version", APPLY_HELP, apply)
        self._warning = QtWidgets.QLabel("")
        self._warning.setWordWrap(True)
        self._warning.setObjectName("apply-stale-warning")
        self._warning.setVisible(False)
        rows.addRow(self._warning)
        self._finish = self._button(rows, FINISH_TEXT, "finish-review", FINISH_HELP, finish)
        self._changed = self._button(
            rows, CHANGED_TEXT, "calibration-changed", CHANGED_HELP, changed
        )
        self._again = self._button(rows, AGAIN_TEXT, "calculate-again", AGAIN_HELP, again)
        layout.addStretch(1)
        # The page scrolls rather than raise the height the smallest window needs when a line
        # wraps (#1969); it asks for no less height than before those lines.
        self._widget = QtWidgets.QScrollArea()
        self._widget.setObjectName("corrected-review-scroll")
        self._widget.setWidgetResizable(True)
        self._widget.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._widget.setWidget(content)
        self._widget.setMinimumHeight(content.minimumSizeHint().height())

    @staticmethod
    def _button(
        rows: QtWidgets.QFormLayout,
        text: str,
        name: str,
        tip: str,
        run: Callable[[], object],
    ) -> QtWidgets.QPushButton:
        """Add ``text`` on a row of its own, running ``run`` when clicked, with ``tip`` beside it.

        ``tip`` is also the tooltip and the accessible description: the window's requirement
        gate shows its reason there while the button is off, and ``tip`` again once it is on.
        """
        from pyqtgraph.Qt import QtWidgets

        button = QtWidgets.QPushButton(text)
        button.setObjectName(name)
        button.setToolTip(tip)
        button.setAccessibleDescription(tip)
        button.clicked.connect(lambda _checked=False: run())
        line = QtWidgets.QLabel(tip)
        line.setObjectName(f"{name}-help")
        line.setWordWrap(True)
        # It asks for no width of its own, so it never widens the dock; below the width of
        # ten average characters it goes under the button.
        policy = QtWidgets.QSizePolicy.Policy
        line.setSizePolicy(policy.Ignored, policy.Preferred)
        line.setMinimumWidth(10 * line.fontMetrics().averageCharWidth())
        rows.addRow(button, line)
        return button

    @property
    def widget(self) -> QtWidgets.QWidget:
        """The page's widget: a scroll area around its content."""
        return self._widget

    @property
    def apply_button(self) -> QtWidgets.QPushButton:
        """**Apply version**; the window's requirement gate owns its enabled state."""
        return self._apply

    @property
    def stale_label(self) -> QtWidgets.QLabel:
        """The label that holds the stale warning of `show_stale`, hidden while there is none."""
        return self._warning

    @property
    def finish_button(self) -> QtWidgets.QPushButton:
        """**Finish review**; the window's requirement gate owns its enabled state."""
        return self._finish

    @property
    def changed_button(self) -> QtWidgets.QPushButton:
        """**Mark stale**; the window's requirement gate owns its enabled state."""
        return self._changed

    @property
    def again_button(self) -> QtWidgets.QPushButton:
        """**Calculate again**; the window's requirement gate owns its enabled state."""
        return self._again

    @property
    def status_label(self) -> QtWidgets.QLabel:
        """The label that holds [`review_text`][]."""
        return self._label

    def show_status(self, status: ReviewStatus | None) -> None:
        """Show [`review_text`][] for ``status``."""
        self._label.setText(review_text(status))

    def show_stale(self, warning: str | None) -> None:
        """Show ``warning`` below **Apply version**, or hide it for ``None``.

        It is [`stale_warning`][] in CALIBRATION_APPROVED and [`review_stale_warning`][] in
        CORRECTED_REVIEW.
        """
        self._warning.setText(warning or "")
        self._warning.setVisible(warning is not None)
