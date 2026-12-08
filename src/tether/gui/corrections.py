# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The correction pass and a total correction failure, as the window shows them (PRD §7.2).

**Corrections → Run correction pass…** in the Curate and correct section runs
[`compute_corrected_fret`][tether.project.correct.compute_corrected_fret] over the open
project through [`tether.services.corrections`][], on the window's background-task service
(#343). This module holds what the window shows after the pass:

* [`summary_fields`][] — each field of the
  [`CorrectionSummary`][tether.project.correct.CorrectionSummary], one row each, with the
  correction state after the pass;
* [`summary_banner`][] — the banner, if one is due. ``total_failure`` is ``True`` both when
  no molecule could be corrected and when *Apparent E only* was chosen, so the banner reads
  ``apparent_e_only`` first: the choice gets a note and never the failure banner;
* [`CorrectionSummaryDialog`][] — the non-modal dialog that shows both.

A total correction failure that the project records (#361,
[`correction_failure`][tether.services.corrections.correction_failure]) also shows in the
window itself, in a banner of the Browser that never blocks it, with two recovery actions:
load a donor-only sample, or enter a manual α and γ for one condition with their source:

* [`failure_banner_text`][] — the banner's text for a failure;
* [`ManualFactorDialog`][] — where the manual α and γ are entered, for a condition that
  failed (#1769).

Like the other ``tether.gui`` dialogs, the dialogs *hold* a ``QDialog`` and import Qt in
``__init__``, so the functions above need no Qt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pyqtgraph.Qt import QtWidgets

    from tether.project.correct import CorrectionSummary
    from tether.services.corrections import CorrectionFailure, CorrectionPassResult

__all__ = [
    "BANNER_CHOICE",
    "BANNER_EMPTY",
    "BANNER_FAILURE",
    "CorrectionSummaryDialog",
    "ManualFactorDialog",
    "ManualFactors",
    "NO_CONDITION",
    "condition_label",
    "failure_banner_text",
    "parse_factor",
    "summary_banner",
    "summary_fields",
]

#: The banner kinds of [`summary_banner`][].
BANNER_FAILURE = "failure"
BANNER_CHOICE = "choice"
BANNER_EMPTY = "empty"


def _yes(value: bool) -> str:
    return "yes" if value else "no"


def summary_fields(result: CorrectionPassResult) -> tuple[tuple[str, str], ...]:
    """Return each field of the pass's summary as a ``(label, value)`` row, in order."""
    s = result.summary
    return (
        ("Molecules examined", str(s.n_molecules)),
        ("Corrected (estimated α and γ)", str(s.n_corrected)),
        ("Corrected (manual α or γ)", str(s.n_manual)),
        ("Apparent E", str(s.n_apparent)),
        ("Total correction failure", _yes(s.total_failure)),
        ("Apparent E only (by choice)", _yes(s.apparent_e_only)),
        ("Source", s.source),
        ("Correction state", result.state),
    )


def summary_banner(summary: CorrectionSummary) -> tuple[str, str] | None:
    """Return the ``(kind, text)`` of the banner a pass's summary needs, or ``None``.

    ``apparent_e_only`` is read before ``total_failure``, as the summary's docstring asks:
    a pass that kept apparent E by choice gives a [`BANNER_CHOICE`][] note, never
    [`BANNER_FAILURE`][]. A project with no molecule to examine gives [`BANNER_EMPTY`][].
    """
    if summary.apparent_e_only:
        return (
            BANNER_CHOICE,
            "Apparent E by choice: Apparent E only was on, so every molecule stays in "
            "apparent E. This is not a correction failure.",
        )
    if summary.n_molecules == 0:
        return (BANNER_EMPTY, "No molecule has frames to correct.")
    if summary.total_failure:
        return (
            BANNER_FAILURE,
            "Corrections unavailable: no molecule has a valid leakage factor α and γ, so "
            "every molecule stays in apparent E. No factor was applied.",
        )
    return None


class CorrectionSummaryDialog:
    """A non-modal dialog that shows one correction pass's summary, field by field.

    ``fields`` maps each label of [`summary_fields`][] to the text shown, and
    ``banner_kind`` is the kind of [`summary_banner`][], or ``None`` when no banner shows.
    """

    def __init__(self, result: CorrectionPassResult, parent: QtWidgets.QWidget | None = None):
        from pyqtgraph.Qt import QtWidgets

        self.result = result
        self.dialog = QtWidgets.QDialog(parent)
        self.dialog.setWindowTitle("Correction pass")
        self.dialog.setObjectName("correction-summary")
        layout = QtWidgets.QVBoxLayout(self.dialog)

        banner = summary_banner(result.summary)
        self.banner_kind: str | None = None if banner is None else banner[0]
        self.banner = QtWidgets.QLabel(self.dialog)
        self.banner.setObjectName("correction-banner")
        self.banner.setWordWrap(True)
        if banner is None:
            self.banner.hide()
        else:
            self.banner.setText(banner[1])
            # The accessible name replaces the shown text for a screen reader, so it
            # carries the text too.
            kind = "Correction failure" if banner[0] == BANNER_FAILURE else "Correction note"
            self.banner.setAccessibleName(f"{kind}: {banner[1]}")
        layout.addWidget(self.banner)

        form = QtWidgets.QFormLayout()
        self.fields: dict[str, str] = {}
        for label, value in summary_fields(result):
            shown = QtWidgets.QLabel(value, self.dialog)
            shown.setAccessibleName(f"{label}: {value}")
            form.addRow(label, shown)
            self.fields[label] = value
        layout.addLayout(form)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Close, parent=self.dialog
        )
        buttons.rejected.connect(self.dialog.reject)
        layout.addWidget(buttons)

    def show(self) -> None:
        """Show the dialog without blocking the window."""
        self.dialog.show()

    def close(self) -> None:
        """Close the dialog."""
        self.dialog.close()


# --- a total correction failure (#361) ---------------------------------------------------------

#: How the condition of molecules that carry none (``""``) is named to the user.
NO_CONDITION = "(no condition)"


def condition_label(condition_id: str) -> str:
    """Return the name shown for ``condition_id``; ``""`` is [`NO_CONDITION`][]."""
    return condition_id or NO_CONDITION


def failure_banner_text(failure: CorrectionFailure) -> str:
    """Return the text of the correction-failure banner for ``failure``.

    It says what stays in apparent E, the state when the failure is the view of one, the two
    recovery actions, and that apparent-E analysis stays possible.
    """
    if failure.every_molecule:
        what = (
            "Corrections unavailable: no molecule has both a leakage factor α and a γ, so "
            "every molecule stays in apparent E."
        )
    elif failure.conditions:
        names = ", ".join(condition_label(c) for c in failure.conditions)
        n = len(failure.conditions)
        what = (
            f"Corrections unavailable for {n} condition{'s' if n != 1 else ''} ({names}): "
            f"no molecule there has both a leakage factor α and a γ, so "
            f"{'they stay' if n != 1 else 'it stays'} in apparent E."
        )
    else:
        what = "Corrections unavailable: a factor is missing or not valid."
    state = {
        "CALIBRATION_BLOCKED": (
            " The correction state is CALIBRATION_BLOCKED, so corrected analysis waits."
        ),
        "BLEEDTHROUGH_REQUIRED": (
            " The correction state is BLEEDTHROUGH_REQUIRED: no valid leakage factor α."
        ),
    }.get(failure.state, "")
    return (
        f"{what}{state} Load a donor-only sample, or enter α and γ for a condition with "
        "their source. Apparent-E analysis stays possible."
    )


class ManualFactors(NamedTuple):
    """The values [`ManualFactorDialog`][] read: ``alpha`` is ``None`` when left empty."""

    condition_id: str
    alpha: float | None
    gamma: float | None
    source: str


def parse_factor(text: str, name: str, *, required: bool) -> float | None:
    """Return the number typed for the factor ``name``, or ``None`` for an empty optional one.

    Raises `ValueError`, with a message that names the factor, for text that is not a number
    or a required factor left empty. Its range is the service's to check.
    """
    text = text.strip()
    if not text:
        if required:
            raise ValueError(f"{name}: enter a number")
        return None
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"{name}: {text!r} is not a number") from None


class ManualFactorDialog:
    """Enter a manual α and γ for one condition with their source (#361).

    ``conditions`` are the conditions offered, and ``failed`` those whose molecules all stay
    in apparent E for want of a factor; the first failed one is chosen at the start. The
    shell offers the failed conditions only, and the service refuses any other (#1769).
    ``submit`` takes the [`ManualFactors`][] read on **Apply** and returns why it refused
    them, or ``None`` once it accepted them: the dialog then closes. The shell accepts them
    when their application starts in the background; a failure of that application shows in
    the status bar, and the banner offers the entry again. A reason, or a number that does
    not parse, shows in the dialog and keeps it open. The dialog is modal to its window, so
    the project cannot close under it, and opening it never blocks the caller.
    """

    def __init__(
        self,
        conditions: Sequence[str],
        submit: Callable[[ManualFactors], str | None],
        *,
        failed: Sequence[str] = (),
        state: str = "",
        parent: QtWidgets.QWidget | None = None,
    ):
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._submit = submit
        self._alpha_required = state == "BLEEDTHROUGH_REQUIRED"
        self.dialog = QtWidgets.QDialog(parent)
        self.dialog.setWindowTitle("Enter α and γ")
        self.dialog.setObjectName("manual-factors")
        self.dialog.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        layout = QtWidgets.QVBoxLayout(self.dialog)
        intro = QtWidgets.QLabel(
            "The values apply to the molecules of one condition, which are then marked "
            "manual. The other conditions keep their factors. The source is stored with them.",
            self.dialog,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QtWidgets.QFormLayout()
        self.condition = QtWidgets.QComboBox(self.dialog)
        self.condition.setAccessibleName("Condition")
        for cid in conditions:
            self.condition.addItem(condition_label(cid), cid)
        first = next((c for c in failed if c in conditions), None)
        if first is not None:
            self.condition.setCurrentIndex(list(conditions).index(first))
        form.addRow("&Condition", self.condition)
        self.alpha = QtWidgets.QLineEdit(self.dialog)
        self.alpha.setAccessibleName("Leakage factor α")
        self.alpha.setPlaceholderText(
            "required here" if self._alpha_required else "empty keeps the α the molecules carry"
        )
        form.addRow("Leakage factor &α", self.alpha)
        self.gamma = QtWidgets.QLineEdit(self.dialog)
        self.gamma.setAccessibleName("Gamma factor γ")
        self.gamma.setPlaceholderText("a number above 0")
        form.addRow("Gamma factor &γ", self.gamma)
        self.source = QtWidgets.QLineEdit(self.dialog)
        self.source.setAccessibleName("Source of the values")
        self.source.setPlaceholderText("for example: donor-only sample of 2026-11-02")
        form.addRow("&Source", self.source)
        layout.addLayout(form)

        self.error = QtWidgets.QLabel(self.dialog)
        self.error.setObjectName("manual-factors-error")
        self.error.setWordWrap(True)
        self.error.setProperty("tetherRole", "error")
        self.error.hide()
        layout.addWidget(self.error)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Cancel, parent=self.dialog
        )
        self.apply_button = buttons.addButton(
            "&Apply", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole
        )
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.dialog.reject)
        layout.addWidget(buttons)

    def values(self) -> ManualFactors:
        """Read the fields; raises `ValueError` for a number that does not parse."""
        return ManualFactors(
            condition_id=str(self.condition.currentData() or ""),
            alpha=parse_factor(self.alpha.text(), "α", required=self._alpha_required),
            gamma=parse_factor(self.gamma.text(), "γ", required=True),
            source=self.source.text(),
        )

    def apply(self) -> bool:
        """Submit the fields; close and return ``True`` when ``submit`` accepted them."""
        try:
            reason = self._submit(self.values())
        except ValueError as exc:
            reason = str(exc)
        if reason:
            self.error.setText(reason)
            self.error.setAccessibleName(f"Not applied: {reason}")
            self.error.show()
            return False
        self.error.hide()
        self.dialog.accept()
        return True

    def show(self) -> None:
        """Open the dialog without blocking the caller."""
        self.dialog.open()

    def close(self) -> None:
        """Close the dialog."""
        self.dialog.close()
