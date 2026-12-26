# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A disabled control says which step is missing (#898, FR-WORKFLOW-4).

The acceptance criteria of #898, one test or more each: one helper sets the disabled state,
the tooltip, the accessible description and **Go to this step** from a requirement; the text
of each requirement is in one table that the documentation cites; each registered
requirement is checked for its text and its action; a ratchet lists the section controls
that are disabled with no declared requirement; and the helper works with the keyboard and a
screen reader. The Qt-free core tests run without a display; the rest are headless
``pytest-qt``. The readiness records are made here; nothing here is a scientific oracle.

#1505 gates the three controls that needed only an open project and named no reason: the
movie switcher, and the Analyze page's *Add selection* and *Remove*. #1966 gives
**Run correction pass…** and the Corrected review buttons, which the correction state turns
on, a reason that says what is missing and what to do next. #2288 puts the reason of a grey
menu entry in the menu itself, as text that no user can choose. #2320 breaks a long reason into
several lines in the tooltip.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from tether.gui.requirements import (
    GO_TO_STEP_TEXT,
    NO_PROJECT_TEXT,
    PROJECT_OPEN,
    REASON_LINE_PROPERTY,
    REQUIREMENT_PROPERTY,
    REQUIREMENTS,
    STATE_REQUIREMENTS,
    RequirementGate,
    requirement_status,
    set_menu_reason,
    state_requirement_reason,
)
from tether.project.readiness import (
    STAGES,
    NextStep,
    ProjectReadiness,
    StageReadiness,
    StageState,
)

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

_DOC = Path(__file__).resolve().parents[1] / "docs" / "how-to" / "curate-traces.md"
_SECTION_OF = {key: section for key, _name, section, _issue in STAGES}
_TITLES = {
    "prepare": "Prepare",
    "curate": "Curate and correct",
    "analyze": "Analyze",
    "deposit": "Deposit",
}

#: The ratchet (#898): the section controls that are disabled with no declared requirement,
#: as ``(state, section, control)``. A section issue that declares a requirement for one
#: removes its line. The list can get shorter, never longer: a new disabled control fails
#: until it declares its requirement, and a line that no longer applies fails until it goes.
_UNDECLARED: frozenset[tuple[str, str, str]] = frozenset(
    {
        # The seconds axis of the trace dock is on only for a trace with a frame interval (#941).
        ("no project", "curate", "widget:Time axis in seconds"),
        ("project open", "curate", "widget:Time axis in seconds"),
    }
)


def _words(control) -> str:
    """The words of the tooltip of ``control``; a long reason takes several lines (#2320)."""
    return control.toolTip().replace("\n", " ")


def _readiness(**states: StageState) -> ProjectReadiness:
    """A record with every stage ready except those named, for example ``fits=STALE``."""
    stages = tuple(
        StageReadiness(key, name, section, states.get(key, StageState.READY), "", "", issue)
        for key, name, section, issue in STAGES
    )
    return ProjectReadiness("p.tether", stages, "ANALYSIS_READY", (), (), NextStep(None, None, ""))


# --- the Qt-free core ------------------------------------------------------------------------


def test_the_table_has_one_requirement_for_each_stage_in_workflow_order() -> None:
    assert list(REQUIREMENTS) == [key for key, *_ in STAGES]
    for key, name, section, _issue in STAGES:
        requirement = REQUIREMENTS[key]
        assert (requirement.stage, requirement.step) == (key, name)
        # The text says where the step is done.
        assert requirement.how.endswith(f" in {_TITLES[section]}."), key


def test_the_documentation_cites_the_table() -> None:
    page = _DOC.read_text(encoding="utf-8")
    for requirement in REQUIREMENTS.values():
        assert f"- **{requirement.step}**: {requirement.how}" in page
    assert NO_PROJECT_TEXT.split(": ", 1)[0] == "Not available"
    assert f'"{NO_PROJECT_TEXT.rsplit(". ", 1)[1]}"' in " ".join(page.split())
    assert "tether.gui.requirements" in page


@pytest.mark.parametrize("stage", list(REQUIREMENTS))
def test_each_requirement_names_its_missing_step(stage) -> None:
    step = REQUIREMENTS[stage].step
    assert requirement_status(stage, None).reason == NO_PROJECT_TEXT
    assert requirement_status(stage, None).section is None
    for done in (StageState.READY, StageState.NOT_NEEDED):
        status = requirement_status(stage, _readiness(**{stage: done}))
        assert (status.met, status.reason, status.section) == (True, "", None)
    for state in (
        StageState.NOT_STARTED,
        StageState.IN_PROGRESS,
        StageState.STALE,
        StageState.BLOCKED,
        StageState.RUNNING,
    ):
        status = requirement_status(stage, _readiness(**{stage: state}))
        assert not status.met
        assert status.reason == (
            f"Not available: the step “{step}” is {state.text}. {REQUIREMENTS[stage].how}"
        )
        assert status.section == _SECTION_OF[stage]
    # A stage that a later issue adds has no step to go to yet.
    status = requirement_status(stage, _readiness(**{stage: StageState.NOT_AVAILABLE}))
    assert status.reason == f"Not available: the step “{step}” is not available in this version."
    assert (status.met, status.section) == (False, None)


def test_the_open_project_requirement_is_met_by_any_open_project() -> None:
    assert PROJECT_OPEN not in REQUIREMENTS  # it is no stage of the readiness record
    status = requirement_status(PROJECT_OPEN, None)
    assert (status.met, status.reason, status.section) == (False, NO_PROJECT_TEXT, None)
    for state in (StageState.NOT_STARTED, StageState.STALE, StageState.NOT_AVAILABLE):
        record = _readiness(**dict.fromkeys(REQUIREMENTS, state))
        assert requirement_status(PROJECT_OPEN, record) == requirement_status(
            PROJECT_OPEN, _readiness()
        )
        assert requirement_status(PROJECT_OPEN, record).met


def test_an_unknown_requirement_is_refused() -> None:
    with pytest.raises(KeyError):
        requirement_status("nothing", None)


# --- the helper in the shell -----------------------------------------------------------------


def _allowed_states(refusal, monkeypatch) -> set[str]:
    """The correction states in which the service ``refusal`` does not refuse by its state.

    Each state is read from a stub (#1966): a refusal that does not start "the correction
    state is", no refusal, or a read past the state check (the stub path holds no file)
    means the state is allowed.
    """
    from types import SimpleNamespace

    from tether.project import correction_states as cs

    allowed = set()
    for state in cs.CorrectionState:
        status = SimpleNamespace(state=state)
        monkeypatch.setattr(cs, "read_correction_state", lambda _path, s=status: s)
        monkeypatch.setattr(cs, "_snapshot", lambda _path, _scope, s=status: (s, ()))
        monkeypatch.setattr(cs, "_dependencies_current", lambda _path, _rows: (False, "stale"))
        try:
            why = refusal("no-such.tether")
        except Exception:  # noqa: BLE001 - it read past the state check
            why = None
        if why is None or not why.startswith("the correction state is "):
            allowed.add(state.value)
    return allowed


def test_each_state_requirement_has_the_states_of_its_service(monkeypatch) -> None:
    from tether.services.correction_events import (
        calculate_again_refusal,
        calibration_changed_refusal,
    )
    from tether.services.correction_versions import apply_refusal
    from tether.services.corrections import PASS_STATES
    from tether.services.review import finish_review_refusal

    services = {
        "apply-correction-version": apply_refusal,
        "finish-review": finish_review_refusal,
        "calibration-changed": calibration_changed_refusal,
        "calculate-again": calculate_again_refusal,
    }
    assert set(STATE_REQUIREMENTS) == {"correction-pass", *services}
    assert STATE_REQUIREMENTS["correction-pass"].states == PASS_STATES
    for key, refusal in services.items():
        assert set(STATE_REQUIREMENTS[key].states) == _allowed_states(refusal, monkeypatch), key


@pytest.mark.parametrize("control", list(STATE_REQUIREMENTS))
def test_a_state_requirement_says_what_is_missing_and_what_to_do(control) -> None:
    from tether.gui.corrected_review import STATE_WORDS
    from tether.project.correction_states import CorrectionState

    requirement = STATE_REQUIREMENTS[control]
    for state in (s.value for s in CorrectionState):
        reason = state_requirement_reason(control, state)
        if state in requirement.states:
            assert reason is None
            continue
        words, then = STATE_WORDS[state]
        assert reason == (
            f"Not available: {requirement.control} needs {requirement.needs}. "
            f"Corrections: {words} ({state}). {then}"
        )
        # What to do: the next step of the state, or how to leave a finished review.
        assert then.startswith(("Next: ", "An edit ")), state


@pytest.mark.gui
@needs_qt
def test_the_correction_controls_say_why_they_are_off(section_shell) -> None:
    shell = section_shell("curate")
    page = shell.review_page
    controls = {
        "correction-pass": shell.correction_pass_action,
        "apply-correction-version": page.apply_button,
        "finish-review": page.finish_button,
        "calibration-changed": page.changed_button,
        "calculate-again": page.again_button,
    }
    # The fixture's project has extracted traces and no correction factor yet.
    for key, control in controls.items():
        reason = state_requirement_reason(key, "APPARENT_REVIEW")
        assert reason is not None
        assert not control.isEnabled(), key
        assert _words(control) == control.statusTip() == reason, key
        assert control.property(REQUIREMENT_PROPERTY) is not None, key
        if key != "correction-pass":
            assert control.accessibleDescription() == reason, key
    # The menu reads the rule again each time it opens, and says the same.
    shell.corrections_menu.aboutToShow.emit()
    assert _words(shell.correction_pass_action) == state_requirement_reason(
        "correction-pass", "APPARENT_REVIEW"
    )


@pytest.fixture
def readiness_of(monkeypatch):
    """Make ``refresh_readiness`` read the record that the test sets."""
    from tether.services import status as status_mod

    holder: dict[str, object] = {"record": None}
    monkeypatch.setattr(status_mod, "project_status", lambda _path: holder["record"])

    def set_record(shell, record):
        holder["record"] = record
        shell.refresh_readiness()

    return set_record


def _page_button(shell, section: str, text: str):
    from pyqtgraph.Qt import QtWidgets

    box = QtWidgets.QWidget(shell.section_page(section))
    row = QtWidgets.QHBoxLayout(box)
    button = QtWidgets.QPushButton(text, box)
    button.setToolTip("Fit the selected molecules")
    row.addWidget(button)
    return button, row


def _section_action(shell, section: str, text: str):
    menu = shell.section_menus(section)[0]
    action = menu.addAction(text)
    action.setToolTip("before")
    return menu, action


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("stage", list(REQUIREMENTS))
def test_the_helper_applies_each_registered_requirement(section_shell, readiness_of, stage):
    shell = section_shell()
    section = _SECTION_OF[stage]
    visible = section in shell.sections.visible_ids
    # The host needs a section menu: Analyze has none since #374, so Prepare hosts, or
    # Curate for a Prepare step.
    host = "prepare" if section != "prepare" else "curate"
    button, row = _page_button(shell, host, "Fit")
    gate = shell.require(button, stage)
    go_button = gate.make_go_button(button.parentWidget())
    row.addWidget(go_button)
    menu, action = _section_action(shell, host, "Fit all")
    menu_gate = shell.require(action, stage)
    assert button.property(REQUIREMENT_PROPERTY) == stage
    assert action.property(REQUIREMENT_PROPERTY) == stage
    assert shell.requirement_gates[-2:] == (gate, menu_gate)

    readiness_of(shell, _readiness(**{stage: StageState.NOT_STARTED}))
    reason = requirement_status(stage, _readiness(**{stage: StageState.NOT_STARTED})).reason
    assert not button.isEnabled()
    assert not action.isEnabled()
    assert _words(button) == reason == button.accessibleDescription() == button.statusTip()
    assert _words(action) == reason == action.statusTip()
    # Go to this step follows the action directly in its menu, and opens the section.
    actions = menu.actions()
    assert actions[actions.index(action) + 1] is menu_gate.go_action
    # The menu itself says why, above the action (#2288).
    assert (
        " ".join(a.text() for a in actions if a.property(REASON_LINE_PROPERTY)).count(reason) == 1
    )
    for go in (gate.go_action, menu_gate.go_action):
        assert go.isEnabled() is visible
        assert go.isVisible() is visible
        if visible:
            assert go.text() == f"{GO_TO_STEP_TEXT}: {REQUIREMENTS[stage].step}"
            shell.set_section(host)
            go.trigger()
            assert shell.section == section
        else:
            # Deposit is hidden until #956: there is no section to open.
            assert go.text() == GO_TO_STEP_TEXT
            assert menu_gate.go_to_step() is None
    assert go_button.accessibleName() == gate.go_action.text()

    readiness_of(shell, _readiness())
    assert button.isEnabled() and action.isEnabled()
    assert button.toolTip() == "Fit the selected molecules"
    assert button.accessibleDescription() == ""
    assert action.toolTip() == "before"
    assert reason not in " ".join(a.text() for a in menu.actions())
    assert not gate.go_action.isVisible() and not menu_gate.go_action.isVisible()
    assert gate.go_to_step() is None


def _shown(menu) -> list[str]:
    """The items of ``menu`` from the top; a line of a reason starts with ``# ``."""
    return [
        ("# " if a.property(REASON_LINE_PROPERTY) else "") + a.text()
        for a in menu.actions()
        if a.isVisible()
    ]


@pytest.mark.gui
@needs_qt
def test_a_menu_says_once_why_its_entries_are_grey(qtbot) -> None:
    """The reason is above the first entry it is for, and goes with the last one (#2288)."""
    from pyqtgraph.Qt import QtWidgets

    menu = QtWidgets.QMenu()
    qtbot.addWidget(menu)
    cut, copy, paste = (menu.addAction(text) for text in ("Cut", "Copy", "Paste"))
    assert _shown(menu) == ["Cut", "Copy", "Paste"]
    set_menu_reason(copy, "No text.")
    set_menu_reason(paste, "No text.")
    set_menu_reason(cut, "Read-only: A&B")
    assert _shown(menu) == ["# Read-only: A&&B", "Cut", "# No text.", "Copy", "Paste"]
    set_menu_reason(copy, "")
    set_menu_reason(cut, "No text.")
    assert _shown(menu) == ["# No text.", "Cut", "Copy", "Paste"]
    set_menu_reason(cut, "")
    set_menu_reason(paste, "")
    assert _shown(menu) == ["Cut", "Copy", "Paste"]


@pytest.mark.gui
@needs_qt
def test_a_long_reason_takes_more_lines_and_none_can_be_chosen(qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    from tether.gui.corrected_review import STATE_WORDS

    menu = QtWidgets.QMenu()
    qtbot.addWidget(menu)
    fusion = QtWidgets.QStyleFactory.create("Fusion")  # the style of the application
    fusion.setParent(menu)  # a menu does not own its style
    menu.setStyle(fusion)
    entry, other = menu.addAction("Run"), menu.addAction("Other")
    entry.setEnabled(False)
    reasons = [state_requirement_reason("correction-pass", state) for state in STATE_WORDS]
    for reason in filter(None, reasons):
        set_menu_reason(entry, reason)
        lines = [a for a in menu.actions() if a.property(REASON_LINE_PROPERTY)]
        assert " ".join(a.text() for a in lines) == reason
        assert max(len(a.text()) for a in lines) <= 70
        for line in lines:
            assert not line.isEnabled() and line.shortcut().isEmpty()
            assert line.menuRole() == QtGui.QAction.MenuRole.NoRole
    # The keyboard goes past the lines to the first entry that is on.
    menu.popup(QtCore.QPoint(0, 0))
    qtbot.keyClick(menu, QtCore.Qt.Key.Key_Down)
    assert menu.activeAction() is other
    menu.close()


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("kind", ["button", "menu entry"])
def test_a_tooltip_wraps_a_long_reason_and_shows_a_name_as_it_is(qtbot, kind) -> None:
    """A long reason takes several lines, and no name in it is markup (#2320)."""
    from pyqtgraph.Qt import QtGui, QtWidgets

    menu = QtWidgets.QMenu()
    button = QtWidgets.QPushButton("Run")
    qtbot.addWidget(menu)
    qtbot.addWidget(button)
    control = button if kind == "button" else menu.addAction("Run")
    control.setToolTip("Run the fit")
    reason = ""
    gate = RequirementGate(
        control,
        PROJECT_OPEN,
        go_to=lambda _section: None,
        section_title=lambda _section: None,
        rule=lambda: reason,
        project_open=lambda: True,
    )

    def shown() -> list[str]:
        """The lines that Qt draws for the tooltip, read as Qt reads a tooltip."""
        gate.recheck()
        assert control.statusTip() == reason
        if kind == "button":
            assert control.accessibleDescription() == reason
        text = control.toolTip()
        if QtGui.Qt.mightBeRichText(text):
            document = QtGui.QTextDocument()
            document.setHtml(text)
            text = document.toPlainText()
        return text.splitlines()

    reason = "Not available: no series is selected in a & b  2.tether."
    assert shown() == [reason]
    reason = "Not available: <b>x</b> &lt; a & b  2.tether is open."
    assert shown() == [reason]
    for name in ("trace.tether", "a & b.tether", "<b>x</b>.tether"):
        for reason in (
            f"Not available: {name} has no fit. " + "Fit the molecules in Analyze. " * 5 + "End.",
            "Not available. " + "Fit the molecules in Analyze. " * 5 + f"Then open {name}.",
        ):
            lines = shown()
            assert " ".join(lines) == reason
            assert 2 < len(lines) < 5
            assert max(map(len, lines)) <= 70
    reason = ""
    gate.recheck()
    assert control.isEnabled() and control.toolTip() == "Run the fit"


@pytest.mark.gui
@needs_qt
def test_with_no_project_a_gated_control_asks_for_one(section_shell) -> None:
    shell = section_shell(project=False)
    button, _row = _page_button(shell, "analyze", "Fit")
    gate = shell.require(button, "fits")
    assert not button.isEnabled()
    assert button.toolTip() == NO_PROJECT_TEXT == button.accessibleDescription()
    assert not gate.go_action.isEnabled()
    assert gate.status.reason == NO_PROJECT_TEXT


@pytest.mark.gui
@needs_qt
def test_a_real_project_gates_on_its_own_readiness(section_shell, tmp_path) -> None:
    from tether.project import Project

    shell = section_shell(project=False)
    button, _row = _page_button(shell, "analyze", "Fit")
    gate = shell.require(button, "traces")
    path = tmp_path / "new.tether"
    Project.create(path)
    assert shell.load_project(path) is not None
    # A new project has no molecules: ``tether status`` says the trace generation is not
    # started, and the gate says the same.
    assert gate.status.section == "prepare"
    assert "“trace generation” is not started" in button.toolTip()
    assert shell.close_project()
    assert button.toolTip() == NO_PROJECT_TEXT


@pytest.mark.gui
@needs_qt
def test_the_keyboard_and_a_screen_reader_reach_the_missing_step(
    section_shell, readiness_of, qtbot
) -> None:
    from pyqtgraph.Qt import QtCore, QtGui

    shell = section_shell()
    shell.set_section("analyze")
    button, row = _page_button(shell, "analyze", "Fit")
    button.setAccessibleName("Fit the selected molecules")
    gate = shell.require(button, "traces")
    go_button = gate.make_go_button(button.parentWidget())
    row.addWidget(go_button)
    menu, action = _section_action(shell, "curate", "Fit all")
    menu_gate = shell.require(action, "traces")
    readiness_of(shell, _readiness(traces=StageState.NOT_STARTED))
    reason = gate.status.reason
    shell.show()
    qtbot.waitExposed(shell.window)

    # A screen reader: the disabled control keeps its name and reads the reason.
    accessible = QtGui.QAccessible.queryAccessibleInterface(button)
    assert accessible.text(QtGui.QAccessible.Text.Name) == "Fit the selected molecules"
    assert accessible.text(QtGui.QAccessible.Text.Description) == reason
    assert accessible.state().disabled
    go = QtGui.QAccessible.queryAccessibleInterface(go_button)
    assert go.text(QtGui.QAccessible.Text.Name) == "Go to this step: trace generation"
    assert not go.state().disabled
    # In a menu the next item names the step, because a menu item has no description.
    items = QtGui.QAccessible.queryAccessibleInterface(menu)
    names = [items.child(i).text(QtGui.QAccessible.Text.Name) for i in range(items.childCount())]
    assert names[names.index("Fit all") + 1] == "Go to this step: trace generation"

    # The keyboard: the go button takes the focus, and Space opens the section.
    assert go_button.isVisible()
    assert go_button.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus
    go_button.setFocus()
    qtbot.waitUntil(go_button.hasFocus)
    qtbot.keyClick(go_button, QtCore.Qt.Key.Key_Space)
    assert shell.section == "prepare"
    assert not menu_gate.control.isEnabled()


def _gate_of(shell, control):
    (gate,) = [g for g in shell.requirement_gates if g.control is control]
    return gate


@pytest.mark.gui
@needs_qt
def test_movie_add_selection_and_remove_name_what_is_missing(section_shell, tmp_path) -> None:
    from _gui_harness import build_project
    from tether.gui.analysis_section import NO_SERIES_TEXT

    shell = section_shell(project=False)
    analysis = shell.analysis_section
    remove = analysis.remove_button
    controls = (shell.movie_switcher, analysis.add_button, remove)

    def asks_for_a_project() -> None:
        for control in controls:
            assert control.property(REQUIREMENT_PROPERTY) == PROJECT_OPEN
            assert not control.isEnabled()
            assert control.toolTip() == NO_PROJECT_TEXT == control.accessibleDescription()
            # No section has a step to go to while no project is open, as for every gate.
            assert not _gate_of(shell, control).go_action.isVisible()

    asks_for_a_project()

    path = build_project(tmp_path, name="gated.tether").path
    assert shell.load_project(path) is not None
    assert shell.movie_switcher.count() > 0
    assert shell.movie_switcher.isEnabled() and analysis.add_button.isEnabled()
    assert shell.movie_switcher.toolTip() == "" == analysis.add_button.accessibleDescription()
    # A project with molecules opens with its default layer selected (#1973): Remove is on.
    assert analysis.series_labels == ["All molecules"]
    assert remove.isEnabled()
    analysis.layers.setCurrentRow(-1)
    # No series is selected: Remove says what it needs instead.
    assert not remove.isEnabled()
    assert _words(remove) == NO_SERIES_TEXT == remove.accessibleDescription()
    assert not _gate_of(shell, remove).go_action.isVisible()

    analysis.add_menu.aboutToShow.emit()
    analysis.add_menu.actions()[0].trigger()  # All molecules: the default layer, selected
    assert analysis.series_labels == ["All molecules"]
    assert remove.isEnabled()
    assert remove.toolTip() == "" == remove.accessibleDescription()
    analysis.layers.setCurrentRow(-1)
    assert not remove.isEnabled()
    assert _words(remove) == NO_SERIES_TEXT
    analysis.layers.setCurrentRow(0)
    remove.click()
    assert analysis.series == ()
    assert not remove.isEnabled()
    assert remove.accessibleDescription() == NO_SERIES_TEXT

    assert shell.close_project()
    asks_for_a_project()


@pytest.mark.gui
@needs_qt
def test_the_movie_switcher_says_a_project_with_no_movie_has_none(section_shell, tmp_path):
    from tether.gui import shell as shell_mod
    from tether.project import Project

    shell = section_shell(project=False)
    path = tmp_path / "no-movie.tether"
    Project.create(path)
    assert shell.load_project(path) is not None
    switcher = shell.movie_switcher
    assert switcher.count() == 0
    assert not switcher.isEnabled()
    assert switcher.toolTip() == shell_mod._NO_MOVIE_TEXT == switcher.accessibleDescription()
    # Add selection needs only the open project.
    assert shell.analysis_section.add_button.isEnabled()
    assert shell.close_project()
    assert switcher.toolTip() == NO_PROJECT_TEXT


@pytest.mark.gui
@needs_qt
def test_an_unread_readiness_does_not_close_the_project_for_its_gates(
    section_shell, tmp_path, monkeypatch
):
    """A project whose readiness cannot be read is still open (Codex on PR #1724)."""
    from _gui_harness import build_project
    from tether.gui.analysis_section import NO_SERIES_TEXT
    from tether.services import status as status_mod

    shell = section_shell(project=False)
    path = build_project(tmp_path, name="unread.tether").path
    assert shell.load_project(path) is not None

    def unreadable(_path):
        raise OSError("the readiness cannot be read")

    monkeypatch.setattr(status_mod, "project_status", unreadable)
    assert shell.refresh_readiness() is None
    analysis = shell.analysis_section
    assert shell.movie_switcher.isEnabled() and analysis.add_button.isEnabled()
    assert shell.movie_switcher.toolTip() == "" == analysis.add_button.toolTip()
    analysis.layers.setCurrentRow(-1)  # the default layer opened selected (#1973)
    assert _words(analysis.remove_button) == NO_SERIES_TEXT
    assert shell.close_project()
    assert analysis.add_button.toolTip() == NO_PROJECT_TEXT


# --- the ratchet -----------------------------------------------------------------------------


def _label(obj) -> str:
    for text in (obj.objectName(), obj.accessibleName() if hasattr(obj, "accessibleName") else ""):
        if text:
            return text
    text = obj.text().replace("&", "") if hasattr(obj, "text") else ""
    return text or type(obj).__name__


def _menu_actions(menu):
    for action in menu.actions():
        if action.isSeparator():
            continue
        if action.menu() is not None:
            yield from _menu_actions(action.menu())
        else:
            yield action


def _declared(widget) -> bool:
    """Whether ``widget`` or a widget that holds it declares a requirement.

    A child of a gated control (the scroll bars of a combo box's list) is disabled
    because the control is, and the control names the missing step (#630).
    """
    while widget is not None:
        if widget.property(REQUIREMENT_PROPERTY) is not None:
            return True
        widget = widget.parentWidget()
    return False


def _disabled_undeclared(shell, state: str) -> set[tuple[str, str, str]]:
    from pyqtgraph.Qt import QtWidgets

    kinds = (
        QtWidgets.QAbstractButton,
        QtWidgets.QComboBox,
        QtWidgets.QLineEdit,
        QtWidgets.QAbstractSpinBox,
        QtWidgets.QAbstractSlider,
    )
    found: set[tuple[str, str, str]] = set()
    for section in shell.sections.visible_ids:
        roots = [shell.section_page(section), *shell.section_docks(section)]
        for root in roots:
            for widget in root.findChildren(QtWidgets.QWidget):
                if not isinstance(widget, kinds) or widget.isEnabled():
                    continue
                if not _declared(widget):
                    found.add((state, section, f"widget:{_label(widget)}"))
        for menu in shell.section_menus(section):
            # A menu that sets its actions as it opens (Corrections, #1966) is read open.
            menu.aboutToShow.emit()
            for action in _menu_actions(menu):
                if action.isEnabled() or action.property(REQUIREMENT_PROPERTY) is not None:
                    continue
                # A hidden item is no disabled control the user sees: the gate hides its
                # own "Go to this step" item while that cannot help (#630).
                if not action.isVisible():
                    continue
                # Nor is a line that says why the entries below it are grey (#2288).
                if action.property(REASON_LINE_PROPERTY):
                    continue
                found.add((state, section, f"menu:{_label(action)}"))
    return found


@pytest.mark.gui
@needs_qt
def test_the_ratchet_of_disabled_controls_with_no_requirement(section_shell) -> None:
    found = _disabled_undeclared(section_shell(project=False), "no project")
    found |= _disabled_undeclared(section_shell(), "project open")
    new = sorted(found - _UNDECLARED)
    gone = sorted(_UNDECLARED - found)
    assert not new, f"declare a requirement (TetherShell.require) for: {new}"
    assert not gone, f"remove from _UNDECLARED, they no longer apply: {gone}"
