# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A disabled control says which step is missing (#898, PRD §7.13 FR-WORKFLOW-4).

A control declares its *requirement*: one stage of the readiness record of ``tether status``
([`read_project_readiness`][tether.project.readiness.read_project_readiness], #896). One
helper, [`RequirementGate`][], then does the same four things for every section:

* it disables the control while the stage is not done (ready, or not needed);
* it sets the tooltip, and for a widget the accessible description, to the text of
  [`requirement_status`][], which names the missing step and what to do; a long text takes
  several lines in the tooltip ([`reason_tooltip`][], #2320);
* it offers the action **Go to this step**, which opens the section of that stage;
* it gives the control its earlier tooltip and description again once the stage is done.

A control that needs an open project and no step of it (the movie switcher, and the Analyze
page's *Add selection* and *Remove*, #1505) declares [`PROJECT_OPEN`][] instead of a stage. A
control may also have a rule of its own, read once its requirement is met: *Remove* needs a
selected series. Its reason names what is missing where the control is, so it offers no
**Go to this step**.

A control that the correction state turns on (**Run correction pass…** and the buttons of
the Corrected review dock, #1966) has its rule in a second table, [`STATE_REQUIREMENTS`][]:
the correction states in which it is on and what it needs. Outside them,
[`state_requirement_reason`][] says, in the words of the Corrected review page, what the
control needs, where the corrections stand and what to do next.

The words of each requirement are in one table, [`REQUIREMENTS`][], so every section says
the same thing and the documentation cites this table. [`requirement_status`][] is Qt-free;
the gate imports Qt only when it is made, as the rest of ``tether.gui`` does.

A screen reader reads a disabled widget's accessible description. A menu item has no
accessible description in Qt, so for a menu action the gate puts **Go to this step** in the
same menu, directly after the action: its name names the step. The entries of the curation
keys would repeat it, so the shell takes it out after most of them (#1932): each group of the
**Curation** menu has it after another entry, and the submenus **Assign category** and
**Move analysis window** have it once, as their last item (#2130).

The menu itself says why its entries are grey (#2288), because the macOS menu bar shows no
tooltip and the status bar never shows the text of a disabled entry. [`set_menu_reason`][]
puts the reason above the first entry it is for, as disabled text, once for all the entries
of that menu with the same reason. The gate calls it for a menu action.

A widget gets **Go to this step** on a tool button from
[`RequirementGate.make_go_button`][], which the section puts next to the control.
Both take the keyboard focus, because they are enabled while the control is not.
"""

from __future__ import annotations

import html
import textwrap
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "GO_TO_STEP_TEXT",
    "NO_PROJECT_TEXT",
    "PROJECT_OPEN",
    "REASON_LINE_PROPERTY",
    "REQUIREMENTS",
    "REQUIREMENT_PROPERTY",
    "Requirement",
    "RequirementGate",
    "RequirementStatus",
    "STATE_REQUIREMENTS",
    "StateRequirement",
    "reason_tooltip",
    "requirement_status",
    "set_menu_reason",
    "state_requirement_reason",
]

#: The text of the action that opens the section of the missing step.
GO_TO_STEP_TEXT = "Go to this step"

#: The reason of every requirement while no project is open.
NO_PROJECT_TEXT = "Not available: no project is open. Open or import a project first."

#: The requirement of a control that needs an open project and no stage of it (#1505). It
#: names no stage of the readiness record, so it is not in [`REQUIREMENTS`][]: it is met
#: while a project is open, and otherwise its reason is [`NO_PROJECT_TEXT`][].
PROJECT_OPEN = "project"

#: The Qt dynamic property that a gated control carries: the stage key of its requirement.
#: The ratchet test of #898 reads it to find the disabled controls with no requirement.
REQUIREMENT_PROPERTY = "tetherRequirement"

#: The Qt dynamic property of a menu item that is a line of a reason, and no command (#2288).
REASON_LINE_PROPERTY = "tetherReasonLine"

#: The Qt dynamic property of a menu entry that holds why it is grey, or ``""`` (#2288).
_REASON_PROPERTY = "tetherReason"

#: The most characters in one line of a reason, in a menu and in a tooltip. Each is as wide as
#: its longest line.
_REASON_LINE_CHARS = 70


@dataclass(frozen=True)
class Requirement:
    """One requirement: a stage of the readiness record, its name, and what to do for it."""

    #: The stage key of the readiness record, for example ``"traces"``.
    stage: str
    #: The name of the step, as ``tether status`` prints it.
    step: str
    #: What the user does to complete the step, in the section that has it.
    how: str


#: The one table of requirement texts (#898): one entry for each stage of the readiness
#: record, in workflow order, by stage key. The keys and step names are those of
#: ``tether.project.readiness.STAGES``; a test keeps the two equal, because the window does
#: not import the core (ADR-0100).
REQUIREMENTS: dict[str, Requirement] = {
    req.stage: req
    for req in (
        Requirement("sources", "sources and geometry", "Add a movie to the project in Prepare."),
        Requirement("map", "map", "Make or choose a map for each movie in Prepare."),
        Requirement("traces", "trace generation", "Extract the traces of a movie in Prepare."),
        Requirement(
            "curation", "curation", "Accept or reject the molecules in Curate and correct."
        ),
        Requirement(
            "corrections", "corrections", "Complete the corrections in Curate and correct."
        ),
        Requirement("analysis_sets", "analysis sets", "Make an analysis set in Analyze."),
        Requirement("fits", "fits", "Fit the molecules in Analyze."),
        Requirement("results", "results", "Save a result snapshot in Analyze."),
        Requirement("deposit", "deposit", "Make the deposit package in Deposit."),
    )
}


#: The requirement [`PROJECT_OPEN`][]; it has no section, so it never offers a step to go to.
_PROJECT_OPEN_REQUIREMENT = Requirement(PROJECT_OPEN, "open project", "Open or import a project.")


def _requirement(stage: str) -> Requirement:
    """Return the [`Requirement`][] of ``stage``; raise `KeyError` for an undeclared one."""
    return _PROJECT_OPEN_REQUIREMENT if stage == PROJECT_OPEN else REQUIREMENTS[stage]


@dataclass(frozen=True)
class RequirementStatus:
    """Whether a requirement is met now, and if not, why and where to go."""

    met: bool
    #: The text of the tooltip and the accessible description; ``""`` when met.
    reason: str
    #: The section that **Go to this step** opens, or ``None`` when no section helps.
    section: str | None


def requirement_status(stage: str, readiness: object) -> RequirementStatus:
    """Return the [`RequirementStatus`][] of the requirement ``stage`` in ``readiness``.

    ``readiness`` is the record of ``tether status``, or ``None`` when no project is open.
    ``stage`` [`PROJECT_OPEN`][] is met by any open project. Raise `KeyError` for a ``stage``
    that is neither that nor in [`REQUIREMENTS`][].
    """
    requirement = _requirement(stage)
    if readiness is None:
        return RequirementStatus(False, NO_PROJECT_TEXT, None)
    if stage == PROJECT_OPEN:
        return RequirementStatus(True, "", None)
    record = readiness.stage(stage)  # type: ignore[attr-defined]
    if record.state.done:
        return RequirementStatus(True, "", None)
    if record.state.value == "not_available":
        reason = f"Not available: the step “{requirement.step}” is {record.state.text}."
        return RequirementStatus(False, reason, None)
    reason = (
        f"Not available: the step “{requirement.step}” is {record.state.text}. {requirement.how}"
    )
    return RequirementStatus(False, reason, record.section)


@dataclass(frozen=True)
class StateRequirement:
    """A control that is on only in some correction states (#1966)."""

    #: The control's text, as the user sees it.
    control: str
    #: The correction states (G03) in which the service allows the control's command.
    states: frozenset[str]
    #: What the control needs, completing "<control> needs …".
    needs: str


#: The second table of requirement texts (#1966), by the object name of the control. The
#: states are those of the services' refusals; a test keeps the two equal.
STATE_REQUIREMENTS: dict[str, StateRequirement] = {
    "correction-pass": StateRequirement(
        "Run correction pass…",
        frozenset(
            {"BLEEDTHROUGH_REQUIRED", "GAMMA_REVIEW", "CALIBRATION_BLOCKED", "CALIBRATION_STALE"}
        ),
        "stored correction factors that are not approved yet",
    ),
    "apply-correction-version": StateRequirement(
        "Apply version", frozenset({"CALIBRATION_APPROVED"}), "approved factors to apply"
    ),
    "finish-review": StateRequirement(
        "Finish review", frozenset({"CORRECTED_REVIEW"}), "an applied version under review"
    ),
    "calibration-changed": StateRequirement(
        "Mark stale",
        frozenset({"CORRECTED_REVIEW"}),
        "a review whose calibration evidence changed",
    ),
    "calculate-again": StateRequirement(
        "Calculate again",
        frozenset({"CALIBRATION_STALE"}),
        "calibration evidence that is out of date",
    ),
}


def state_requirement_reason(control: str, state: str) -> str | None:
    """Return why ``control`` is off in the correction state ``state``, or ``None`` if it is not.

    ``control`` is a key of [`STATE_REQUIREMENTS`][]. The reason says what the control
    needs, then [`state_line`][tether.gui.corrected_review.state_line]: where the
    corrections stand, the name of the state as ``tether status`` prints it, and what to do
    next. ``None`` leaves the rest to the control's own rule.
    """
    from tether.gui.corrected_review import state_line  # noqa: PLC0415

    requirement = STATE_REQUIREMENTS[control]
    if state in requirement.states:
        return None
    return f"Not available: {requirement.control} needs {requirement.needs}. {state_line(state)}"


def _reason_lines(reason: str) -> list[str]:
    """Return ``reason`` in lines of at most `_REASON_LINE_CHARS` characters."""
    return textwrap.wrap(reason, _REASON_LINE_CHARS, break_on_hyphens=False)


def reason_tooltip(reason: str) -> str:
    """Return the tooltip that shows ``reason`` as it is, a long one in several lines (#2320).

    Qt wraps a plain tooltip only at the width of the screen, so the line breaks are in the
    text. Qt reads a tooltip as markup when it looks like it, for example for a file named
    ``<b>x</b>``. Only such a reason is escaped, and shown as preformatted rich text.
    """
    from pyqtgraph.Qt import QtGui

    text = "\n".join(_reason_lines(reason))
    if not QtGui.Qt.mightBeRichText(text):
        return text
    return f"<div style='white-space:pre'>{html.escape(text)}</div>"


def set_menu_reason(entry: Any, reason: str) -> None:
    """Show in each menu of ``entry`` why it is grey, or nothing more for ``""`` (#2288).

    The reason is text above the first entry of the menu that has it, so it shows once for
    all the entries with the same reason. It is disabled items of the menu, one for each
    line, because the native menu bar of macOS shows no widget and no line break.
    """
    from pyqtgraph.Qt import QtWidgets

    if (entry.property(_REASON_PROPERTY) or "") == reason:
        return
    entry.setProperty(_REASON_PROPERTY, reason)
    for menu in entry.associatedObjects():
        if isinstance(menu, QtWidgets.QMenu):
            _sync_reason_lines(menu)


def _sync_reason_lines(menu: Any) -> None:
    """Make the lines of ``menu`` again from the reasons its entries hold now."""
    from pyqtgraph.Qt import QtGui

    first: dict[str, Any] = {}
    for action in menu.actions():
        if action.property(REASON_LINE_PROPERTY):
            menu.removeAction(action)
            action.deleteLater()
        elif reason := action.property(_REASON_PROPERTY):
            first.setdefault(reason, action)
    for reason, entry in first.items():
        for text in _reason_lines(reason):
            line = QtGui.QAction(text.replace("&", "&&"), menu)  # a lone & marks a mnemonic
            # On macOS Qt moves an item to the application menu for a word such as "Settings".
            line.setMenuRole(QtGui.QAction.MenuRole.NoRole)
            line.setProperty(REASON_LINE_PROPERTY, True)
            line.setEnabled(False)
            menu.insertAction(entry, line)


class RequirementGate:
    """The one helper that disables a control until its requirement is met (#898).

    Parameters
    ----------
    control
        A ``QWidget`` or a ``QAction``. The gate owns its enabled state from now on.
    stage
        The requirement: a key of [`REQUIREMENTS`][], or [`PROJECT_OPEN`][].
    go_to
        Opens a section by id; the shell passes its ``set_section``.
    section_title
        The title of a section the shell shows, or ``None`` for a hidden section.
    rule
        The control's own rule, or ``None``: it returns the reason the control is off while
        the requirement is met (*Remove*: no series is selected), or ``None`` when nothing
        else is missing. Call [`recheck`][] when what it reads changes.
    project_open
        Whether a project is open, or ``None`` to read that from the readiness alone. A
        project whose readiness could not be read (``readiness`` is ``None``) still meets
        [`PROJECT_OPEN`][] when this says one is open.
    """

    def __init__(
        self,
        control: Any,
        stage: str,
        *,
        go_to: Callable[[str], object],
        section_title: Callable[[str], str | None],
        rule: Callable[[], str | None] | None = None,
        project_open: Callable[[], bool] | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtGui, QtWidgets

        self._requirement = _requirement(stage)
        self._rule = rule
        self._project_open = project_open
        self._readiness: object = None
        self._control = control
        self._go_to = go_to
        self._section_title = section_title
        self._is_widget = isinstance(control, QtWidgets.QWidget)
        control.setProperty(REQUIREMENT_PROPERTY, stage)
        self._tooltip = control.toolTip()
        self._status_tip = control.statusTip()
        self._description = control.accessibleDescription() if self._is_widget else ""
        self._target: str | None = None
        self._status = RequirementStatus(False, NO_PROJECT_TEXT, None)
        self._go = QtGui.QAction(GO_TO_STEP_TEXT, control)
        self._go.setObjectName(f"go-to-{stage}")
        self._go.triggered.connect(self.go_to_step)
        self._buttons: list[Any] = []
        if not self._is_widget:
            for menu in control.associatedObjects():
                if isinstance(menu, QtWidgets.QMenu):
                    menu.setToolTipsVisible(True)
                    actions = menu.actions()
                    after = actions.index(control) + 1
                    menu.insertAction(actions[after] if after < len(actions) else None, self._go)

    @property
    def requirement(self) -> Requirement:
        """The [`Requirement`][] of the control."""
        return self._requirement

    @property
    def control(self) -> Any:
        """The gated ``QWidget`` or ``QAction``."""
        return self._control

    @property
    def status(self) -> RequirementStatus:
        """The status of the last [`update`][]."""
        return self._status

    @property
    def go_action(self) -> Any:
        """The ``QAction`` **Go to this step**; enabled and shown only while it can help."""
        return self._go

    def make_go_button(self, parent: Any) -> Any:
        """Make a ``QToolButton`` of [`go_action`][] in ``parent``, shown while it can help.

        A section puts it next to a widget control; a menu action needs none.
        """
        from pyqtgraph.Qt import QtWidgets

        button = QtWidgets.QToolButton(parent)
        button.setDefaultAction(self._go)
        button.setAutoRaise(True)
        self._buttons.append(button)
        self._sync_buttons()
        return button

    def _sync_buttons(self) -> None:
        for button in self._buttons:
            button.setAccessibleName(self._go.text())
            button.setVisible(self._go.isVisible())

    def update(self, readiness: object) -> RequirementStatus:
        """Apply the requirement to the control for ``readiness`` and return its status.

        Once the requirement is met, the control's own rule is read: a reason from it keeps
        the control off and is its text, with no **Go to this step**.
        """
        self._readiness = readiness
        stage = self._requirement.stage
        if (
            stage == PROJECT_OPEN
            and readiness is None
            and self._project_open is not None
            and self._project_open()
        ):
            # The project is open; only its readiness could not be read.
            status = RequirementStatus(True, "", None)
        else:
            status = requirement_status(stage, readiness)
        if status.met and self._rule is not None:
            reason = self._rule()
            if reason:
                status = RequirementStatus(False, reason, None)
        self._status = status
        control = self._control
        control.setEnabled(status.met)
        control.setToolTip(reason_tooltip(status.reason) if status.reason else self._tooltip)
        control.setStatusTip(status.reason or self._status_tip)
        if self._is_widget:
            control.setAccessibleDescription(status.reason or self._description)
        else:
            set_menu_reason(control, status.reason)
        title = None if status.section is None else self._section_title(status.section)
        self._target = status.section if title is not None else None
        offered = self._target is not None
        step = self._requirement.step
        self._go.setText(f"{GO_TO_STEP_TEXT}: {step}" if offered else GO_TO_STEP_TEXT)
        self._go.setToolTip(f"Open {title} to complete the step “{step}”" if offered else "")
        self._go.setEnabled(offered)
        self._go.setVisible(offered)
        self._sync_buttons()
        return status

    def recheck(self) -> RequirementStatus:
        """Apply the requirement and the control's own rule again, for the last readiness.

        A section calls it when what the rule reads changes (*Remove*: the selected series).
        """
        return self.update(self._readiness)

    def go_to_step(self) -> str | None:
        """Open the section of the missing step; return its id, or ``None`` if none helps."""
        if self._target is None:
            return None
        self._go_to(self._target)
        return self._target
