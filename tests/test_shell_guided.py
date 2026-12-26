# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Four sections, a guided mode and direct navigation in the shell (#897).

The acceptance criteria of #897, one test or more each: the registry lists Prepare, Curate
and correct, Analyze and Deposit in that order; the guided mode shows the next step that
``tether status`` gives for the same project (a new project, a stale fit and an import of
traces); a project made from imported traces starts in Curate and correct; each visible
section opens at each time with the mouse and with the keyboard; and one registry flag keeps
Deposit hidden. From #933: with curated traces and no approved correction, the guided mode
proposes the correction step. The Qt-free core tests run without a display; the rest are headless
``pytest-qt``. The stores come from ``tests/_analysis_store.py``; nothing here is a
scientific oracle.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("h5py")

from tether.gui.sections import (  # noqa: E402
    GuidedStep,
    SectionRegistry,
    SectionSpec,
    entry_section,
    guided_step,
)

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

_FIXTURES = Path(__file__).parent / "fixtures"
_ORDER = ("prepare", "curate", "analyze", "deposit")
_VISIBLE = ("prepare", "curate", "analyze")


# --- the Qt-free core ------------------------------------------------------------------------


def _spec(section_id: str, order: int, *, visible: bool = True) -> SectionSpec:
    return SectionSpec(
        id=section_id,
        title=section_id.title(),
        order=order,
        central=lambda _host: None,
        writes_project=False,
        visible=visible,
    )


def _readiness(section: str | None, action: str = "do it", sources: str | None = None):
    stages = (
        ()
        if sources is None
        else (
            SimpleNamespace(key="sources", state=SimpleNamespace(value=sources)),
            SimpleNamespace(key="traces", state=SimpleNamespace(value="ready")),
        )
    )
    return SimpleNamespace(next_step=SimpleNamespace(section=section, action=action), stages=stages)


def test_one_flag_hides_a_section_and_keeps_it_in_the_registry() -> None:
    registry = SectionRegistry([_spec("prepare", 1), _spec("deposit", 2, visible=False)])
    assert registry.ids == ("prepare", "deposit")
    assert registry.visible_ids == ("prepare",)
    with pytest.raises(ValueError, match="visible must be a bool"):
        SectionSpec(id="x", title="X", order=1, central=len, writes_project=False, visible=1)  # type: ignore[arg-type]


def test_the_guided_step_names_the_visible_section_of_the_next_step() -> None:
    registry = SectionRegistry([_spec("curate", 1), _spec("deposit", 2, visible=False)])
    assert guided_step(None, registry) is None
    assert guided_step(_readiness("curate", "curate"), registry) == GuidedStep(
        "curate", "curate", "Curate"
    )
    # A step in a hidden section, or with no section, has nothing to open.
    assert guided_step(_readiness("deposit"), registry) == GuidedStep("do it", None, None)
    assert guided_step(_readiness(None), registry) == GuidedStep("do it", None, None)


def test_only_a_project_of_imported_traces_enters_at_curation() -> None:
    assert entry_section(None) is None
    assert entry_section(_readiness("curate", sources="not_needed")) == "curate"
    assert entry_section(_readiness("prepare", sources="not_started")) is None
    assert entry_section(_readiness("prepare", sources="ready")) is None


# --- the shell -------------------------------------------------------------------------------


@pytest.fixture
def shell(section_shell):
    return section_shell(project=False)


def _new_project(tmp_path: Path) -> Path:
    from tether.project import Project

    path = tmp_path / "new.tether"
    Project.create(path)
    return path


def _stale_fit(tmp_path: Path) -> Path:
    from _analysis_store import MEANS, build_store_with_model

    states = np.array([[0, 0, 1, 1, 2], [1, 1, 2, 2, 0], [0, 1, 1, 0, 0], [2, 2, 2, 1, 1]])
    project, _keys = build_store_with_model(
        tmp_path, states, MEANS, stale=[False, False, False, True]
    )
    return project.path


def _stale_tmaven_fit(tmp_path: Path) -> Path:
    import h5py

    path = _stale_fit(tmp_path)
    with h5py.File(path, "r+") as f:
        f["idealization/vbconhmm"].attrs["nstates_selected_by"] = "imported"
    return path


def _imported(tmp_path: Path) -> Path:
    from tether.idealize import read_smd
    from tether.project.analysis_import import import_analysis_only_project

    out = tmp_path / "ao.tether"
    smd = read_smd(_FIXTURES / "smd_4mol.hdf5")
    import_analysis_only_project(out, source=smd, source_name="smd_4mol.hdf5")
    return out


def _status_next_step(path: Path, capsys) -> dict:
    from tether.cli import main

    capsys.readouterr()
    assert main(["status", "--json", str(path)]) == 0
    return json.loads(capsys.readouterr().out)["next_step"]


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize(
    ("make", "section"),
    [(_new_project, "prepare"), (_stale_fit, "analyze"), (_imported, "curate")],
    ids=["new-project", "stale-fit", "imported-traces"],
)
def test_the_guided_mode_shows_the_next_step_of_tether_status(
    shell, tmp_path, capsys, make, section
) -> None:
    path = make(tmp_path)
    expected = _status_next_step(path, capsys)
    assert expected["section"] == section
    assert shell.load_project(path) is not None
    other = next(s for s in _VISIBLE if s != section)
    shell.set_section(other)
    assert shell.next_step_text == f"Next step: {expected['action']}"
    action = shell.next_step_action
    assert action.isEnabled()
    assert action.text() == f"Go to {shell.sections.get(section).title}"
    action.trigger()
    assert shell.section == section
    assert shell.section_stack.currentWidget() is shell.section_page(section)
    assert shell.section_actions[section].isChecked()


def _strip_button(shell):
    return shell.section_bar.widgetForAction(shell.next_step_action)


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize(
    ("make", "section", "control"),
    [
        (_new_project, "prepare", "click Extract…"),
        (_stale_fit, "analyze", "Process → Idealize project… in Curate and correct"),
        (_imported, "curate", " to accept, "),
    ],
    ids=["prepare", "analyze", "curate"],
)
def test_the_strip_offers_go_to_only_from_another_section(
    shell, tmp_path, qtbot, make, section, control
) -> None:
    # #1935: in the section of the step, the strip names the control and has no button.
    assert shell.load_project(make(tmp_path)) is not None
    shell.show()
    qtbot.waitExposed(shell.window)
    step = shell.readiness.next_step
    assert step.section == section
    for shown in (*_VISIBLE, *reversed(_VISIBLE)):
        shell.set_section(shown)
        here = shown == section
        assert shell.next_step_action.isVisible() is not here, shown
        # The toolbar shows or hides the button when it next lays itself out.
        qtbot.waitUntil(lambda here=here: _strip_button(shell).isVisible() is not here)
        assert shell.next_step_text.startswith(f"Next step: {step.action}")
        assert (control in shell.next_step_text) is here, shown


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize(
    ("make", "control"),
    [
        (_stale_fit, "choose Process → Idealize project… in Curate and correct"),
        (_stale_tmaven_fit, "choose Process → Hand to tMAVEN… in Curate and correct"),
    ],
    ids=["of-tether", "from-tmaven"],
)
def test_the_step_for_a_stale_model_names_its_menu_command(shell, tmp_path, make, control) -> None:
    from tether.project.readiness import read_project_readiness

    path = make(tmp_path)
    step = read_project_readiness(path).next_step
    assert step.stage == "fits"
    assert shell.load_project(path) is not None
    shell.set_section("analyze")
    assert shell.next_step_text == f"Next step: {step.action} — {control}"


@pytest.mark.gui
@needs_qt
def test_the_step_for_stale_scan_candidates_names_no_control(shell, tmp_path, monkeypatch) -> None:
    # #2399: Idealize project… makes a model; it never scans an analysis set again.
    import test_scan as scans
    from tether.project import analysis_sets
    from tether.project.labels import reject
    from tether.project.readiness import read_project_readiness

    monkeypatch.setattr(scans.service, "_runner", scans._Sidecar())
    ready = scans.ProbeResult(True, "a stand-in")
    monkeypatch.setattr(scans.service, "_probe", lambda supervision: ready)
    project, keys = scans._store(tmp_path, "one")
    path = project.path
    scans._without_model(path)
    with scans._locked(project):
        version = scans._frozen(project, scans._definition(keys))
    scans.service.run(scans._request(path, nstates=(2,)))
    with scans._locked(project):
        reject(path, keys[0])
        analysis_sets.freeze_analysis_set(project, version.set_id, scans._person())
    # The step comes from the project, so a new text of the step fails this test.
    readiness = read_project_readiness(path)
    assert readiness.stage("fits").state.value == "stale"
    step = readiness.next_step
    assert (step.stage, step.section) == ("fits", "analyze")
    assert shell.load_project(path) is not None
    shell.set_section("analyze")
    assert shell.next_step_text == f"Next step: {step.action}"


@pytest.mark.gui
@needs_qt
def test_with_no_project_the_strip_has_no_go_to_button(shell, qtbot) -> None:
    shell.show()
    qtbot.waitExposed(shell.window)
    for shown in _VISIBLE:
        shell.set_section(shown)
        assert not shell.next_step_action.isVisible()
        qtbot.waitUntil(lambda: not _strip_button(shell).isVisible())


@pytest.mark.gui
@needs_qt
def test_the_strip_names_the_keys_in_force(shell, tmp_path) -> None:
    from tether.gui.curation import Command, CurationAction, Keymap
    from tether.gui.keymap_editor import chord_label

    assert shell.load_project(_imported(tmp_path)) is not None
    keymap = Keymap(dict(shell.keymap.bindings))
    (accept, *_), (reject, *_) = (
        sorted(keymap.chords_for(Command(action)), key=lambda c: (c[1], c[0]))
        for action in (CurationAction.ACCEPT, CurationAction.REJECT)
    )
    accepts = f"press {chord_label(*accept)} to accept"  # macOS shows its own key names
    assert shell.next_step_text.endswith(f"{accepts}, {chord_label(*reject)} to reject")
    for chord in keymap.chords_for(Command(CurationAction.REJECT)):
        del keymap.bindings[chord]
    shell.apply_keymap(keymap)
    assert shell.next_step_text.endswith(accepts)


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize(
    ("state", "control"),
    [
        ("APPARENT_REVIEW", "Process → Review factors"),
        ("GAMMA_REVIEW", "Process → Review factors"),
        ("CALIBRATION_APPROVED", "click Apply version on Corrected review"),
        ("CORRECTED_REVIEW", "click Finish review on Corrected review"),
        ("CALIBRATION_STALE", "click Calculate again on Corrected review"),
    ],
)
def test_the_correction_step_names_the_control_of_its_state(state, control) -> None:
    from tether.gui.curation import Keymap
    from tether.gui.shell import _step_control

    stage = SimpleNamespace(action="do it", state=SimpleNamespace(value="in_progress"))
    readiness = SimpleNamespace(
        next_step=SimpleNamespace(stage="corrections", action="do it"),
        correction_state=state,
        stage=lambda _key: stage,
    )
    assert control in _step_control(readiness, Keymap.default())
    # A job to wait for or to retry has no control of the stage to use.
    stage.state.value = "running"
    assert _step_control(readiness, Keymap.default()) == ""
    stage.state.value = "in_progress"
    readiness.next_step.action = "retry the failed idealize job"
    assert _step_control(readiness, Keymap.default()) == ""


@pytest.mark.gui
@needs_qt
def test_a_long_step_is_elided_at_900_px_and_the_button_stays(shell, qtbot, monkeypatch) -> None:
    # #1935: a long step text must not push the button off a narrow window.
    action = "hand the molecules of a, b to tMAVEN again and import the result " * 3
    monkeypatch.setattr(shell, "_readiness", _readiness("analyze", action))
    shell.show()
    qtbot.waitExposed(shell.window)
    shell.window.resize(900, 700)
    shell.set_section("prepare")
    label, button = shell._next_step_label, _strip_button(shell)
    qtbot.waitUntil(lambda: button.isVisible() and label.shown_text().endswith("…"))
    assert shell.window.width() == 900
    assert label.geometry().right() < button.geometry().left()
    assert button.geometry().right() < shell.section_bar.width()
    # What it draws fits its room; the tooltip and the text a screen reader gets stay whole.
    assert label.fontMetrics().horizontalAdvance(label.shown_text()) <= label.contentsRect().width()
    assert label.toolTip() == label.text() == shell.next_step_text == f"Next step: {action}"
    narrow = label.shown_text()
    shell.window.resize(1300, 700)
    qtbot.waitUntil(lambda: len(label.shown_text()) > len(narrow))


@pytest.mark.gui
@needs_qt
def test_the_registry_lists_four_sections_in_the_order_of_page_1(shell) -> None:
    assert shell.sections.ids == _ORDER
    assert [s.title for s in shell.sections] == [
        "Prepare",
        "Curate and correct",
        "Analyze",
        "Deposit",
    ]
    assert [s.order for s in shell.sections] == sorted(s.order for s in shell.sections)


@pytest.mark.gui
@needs_qt
def test_deposit_is_hidden_until_its_content_exists(shell) -> None:
    assert shell.sections.get("deposit").visible is False
    assert "deposit" not in shell.section_actions
    assert shell.section_stack.count() == len(_VISIBLE)
    titles = [a.text() for a in shell.section_bar.actions()]
    assert "Deposit" not in titles
    with pytest.raises(KeyError, match="not shown"):
        shell.set_section("deposit")


@pytest.mark.gui
@needs_qt
def test_the_one_flag_shows_deposit(section_shell, monkeypatch) -> None:
    from tether.gui import shell as shell_mod

    monkeypatch.setattr(shell_mod, "DEPOSIT_VISIBLE", True)
    shell = section_shell(project=False)
    assert shell.sections.visible_ids == _ORDER
    shell.section_actions["deposit"].trigger()
    assert shell.section == "deposit"


@pytest.mark.gui
@needs_qt
def test_an_imported_project_starts_in_curate_and_correct(shell, tmp_path) -> None:
    shell.set_section("prepare")
    assert shell.load_project(_imported(tmp_path)) is not None
    assert shell.section == "curate"
    # A project with a movie keeps the section that shows.
    shell.set_section("prepare")
    (tmp_path / "fit").mkdir()
    assert shell.load_project(_stale_fit(tmp_path / "fit")) is not None
    assert shell.section == "prepare"


@pytest.mark.gui
@needs_qt
def test_with_no_project_the_guided_mode_has_nothing_to_open(shell, tmp_path) -> None:
    assert not shell.next_step_action.isEnabled()
    assert shell.go_to_next_step() is None
    assert shell.load_project(_new_project(tmp_path)) is not None
    assert shell.next_step_action.isEnabled()
    assert shell.close_project()
    assert not shell.next_step_action.isEnabled()
    assert shell.next_step_text == "Next step: open or import a project"


@pytest.mark.gui
@needs_qt
def test_each_section_opens_from_each_section_with_the_mouse(shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    shell.show()
    qtbot.waitExposed(shell.window)
    for start in _VISIBLE:
        for target in _VISIBLE:
            shell.set_section(start)
            button = shell.section_bar.widgetForAction(shell.section_actions[target])
            assert button is not None and button.isVisible()
            qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
            assert shell.section == target
            assert shell.section_stack.currentWidget() is shell.section_page(target)


@pytest.mark.gui
@needs_qt
def test_each_section_opens_from_each_section_with_the_keyboard(section_shell, qtbot) -> None:
    from test_shell_basics import _activate

    # A project is open, so in Curate and correct the curation keys act: the section keys
    # still reach the window there, with focus in the molecule list.
    shell = section_shell()
    _activate(shell, qtbot)
    for number, target in enumerate(_VISIBLE, start=1):
        assert shell.section_actions[target].shortcut().toString() == f"Ctrl+{number}"
    for start in _VISIBLE:
        for target in _VISIBLE:
            shell.set_section(start)
            focus = shell.molecule_list if start == "curate" else shell.window
            focus.setFocus()
            combo = shell.section_actions[target].shortcut()[0]
            qtbot.keyClick(focus, combo.key(), combo.keyboardModifiers())
            assert shell.section == target, (start, target)
    assert shell.curation_project is not None  # a switch changes no write state (ADR-0055)


@pytest.mark.gui
@needs_qt
def test_the_next_step_follows_a_curation_decision(shell, tmp_path, qtbot) -> None:
    # Codex review of #1330: the bar must not keep a step the last write finished.
    from tether.gui.curation import Command, CurationAction
    from tether.project import readiness as rd

    path = _imported(tmp_path)
    assert shell.load_project(path) is not None
    before = rd.read_project_readiness(path).next_step
    assert before.stage == "curation"
    shell.set_section("prepare")  # outside its section, the strip is the step alone (#1935)
    assert shell.next_step_text == f"Next step: {before.action}"
    for row in range(shell.molecule_list.count()):
        shell.molecule_list.setCurrentRow(row)
        shell.controller.dispatch(Command(CurationAction.ACCEPT))
    after = rd.read_project_readiness(path).next_step
    assert after.stage != "curation"
    qtbot.waitUntil(lambda: shell.next_step_text == f"Next step: {after.action}", timeout=3000)


def _accept_all(shell) -> None:
    from tether.gui.curation import Command, CurationAction

    for row in range(shell.molecule_list.count()):
        shell.molecule_list.setCurrentRow(row)
        shell.controller.dispatch(Command(CurationAction.ACCEPT))


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("make", ["mapped-movie", "imported-traces"])
def test_curated_traces_with_no_approved_correction_lead_to_the_corrections(
    shell, tmp_path, qtbot, make
) -> None:
    # #933: once the traces are curated and no correction is approved, the guided mode
    # proposes the correction step, and Go to opens Curate and correct from any section.
    from test_cli_status import _store
    from tether.project import readiness as rd

    path = _store(tmp_path) if make == "mapped-movie" else _imported(tmp_path)
    assert shell.load_project(path) is not None
    _accept_all(shell)
    after = rd.read_project_readiness(path)
    assert after.correction_state in {"APPARENT_REVIEW", "GAMMA_REVIEW"}
    assert (after.next_step.stage, after.next_step.section) == ("corrections", "curate")
    assert after.next_step.action == after.stage("corrections").action != ""
    shell.set_section("prepare")  # outside its section, the strip offers Go to (#1935)
    qtbot.waitUntil(
        lambda: shell.next_step_text == f"Next step: {after.next_step.action}", timeout=3000
    )
    assert shell.next_step_action.text() == "Go to Curate and correct"
    for other in ("prepare", "analyze"):
        shell.set_section(other)
        shell.next_step_action.trigger()
        assert shell.section == "curate"


@pytest.mark.gui
@needs_qt
def test_the_read_after_a_write_runs_between_writes_on_the_main_thread(
    shell, tmp_path, qtbot, monkeypatch
) -> None:
    # Codex review of #1330: a read-only handle held by a worker thread makes HDF5 refuse
    # the next curation write's r+ open, so the read stays on the main thread.
    import threading

    from tether.services import status

    threads: list[str] = []
    real = status.project_status

    def spy(path):
        threads.append(threading.current_thread().name)
        return real(path)

    monkeypatch.setattr(status, "project_status", spy)
    assert shell.load_project(_imported(tmp_path)) is not None
    _accept_all(shell)
    qtbot.waitUntil(lambda: len(threads) > 1, timeout=3000)
    assert set(threads) == {threading.main_thread().name}
    assert len(threads) == 2  # one read for the open, one for the whole burst of writes
