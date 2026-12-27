# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The apparent/corrected E toggle across the shell (#362), headless, on a real store.

The **Corrected E** checkbox of the trace dock and of the Analyze page is off with no project
open and until the correction state allows the corrected view (from CALIBRATION_APPROVED on,
while the approval holds). One choice drives both views, and the traces carry the stored
α and γ of their molecules, read again after a correction pass.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

N_FRAMES = 40
ALPHA = [0.1, 0.1, 0.1, float("nan")]
GAMMA = [1.2, 0.9, float("nan"), 1.1]


def _store(tmp_path, *, methods=None):
    """Four molecules with the applied α and γ above, in GAMMA_REVIEW (ADR-0131 §6).

    ``methods`` stamps ``correction_method`` as a pass would; without it the molecules keep
    the extraction default ``""``, so no correction applies until a pass runs.
    """
    import h5py

    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(7)
    donor = rng.normal(600.0, 15.0, size=(4, N_FRAMES))
    acceptor = rng.normal(400.0, 15.0, size=(4, N_FRAMES))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name="view.tether")
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"] = ALPHA
        table["gamma"] = GAMMA
        if methods is not None:
            table["correction_method"] = methods
        f["molecules"]["table"][:] = table
        f["settings"].create_group("leakage").attrs["alpha"] = 0.1
        f["settings"].create_group("gamma").attrs["gamma"] = 1.1
    return project


@pytest.fixture
def shell(qapp, qtbot, tmp_path):
    from tether.gui.shell import TetherShell

    s = TetherShell(preferences_file=tmp_path / "user" / "preferences.json")
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _approve(shell) -> None:
    from tether.project import correction_states as cs

    cs.send_event(
        shell.curation_project,
        "approve",
        cs.Actor.person("curator"),
        gamma=1.1,
        factor_version="f1",
    )
    shell.refresh_readiness()


def _stamped():
    from tether.project.correct import METHOD_APPARENT_UNAVAILABLE, METHOD_CORRECTED

    return [METHOD_CORRECTED, METHOD_CORRECTED] + [METHOD_APPARENT_UNAVAILABLE] * 2


def test_with_no_project_both_checkboxes_are_off(shell) -> None:
    for box in (shell.trace_dock.efficiency_checkbox, shell.analysis_section.efficiency_box):
        assert not box.isEnabled()
        assert not box.isChecked()


def test_before_the_approval_both_checkboxes_name_the_state(shell, tmp_path) -> None:
    from tether.gui.corrected_review import state_words

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None

    for box in (shell.trace_dock.efficiency_checkbox, shell.analysis_section.efficiency_box):
        assert not box.isEnabled()
        why = box.accessibleDescription()
        assert f"the correction state is “{state_words('GAMMA_REVIEW')}”; apparent E" in why
        assert "GAMMA_REVIEW" not in why  # no name of a state (#2374)
        reason = box.toolTip().replace("\n", " ")  # a long reason takes several lines (#2320)
        assert reason == box.statusTip() == box.accessibleDescription()
        assert reason.startswith("Not available: ")
    assert shell.trace_dock.fret_plot.getAxis("left").labelText == "apparent E"


def _assert_says_nothing(box) -> None:
    """An enabled box keeps no "Not available" text, for the eye or a screen reader (#1771)."""
    from pyqtgraph.Qt import QtGui

    assert box.isEnabled()
    assert box.toolTip() == box.statusTip() == box.accessibleDescription() == ""
    accessible = QtGui.QAccessible.queryAccessibleInterface(box)
    assert accessible.text(QtGui.QAccessible.Text.Description) == ""


def test_once_allowed_both_checkboxes_drop_the_not_available_text(shell, tmp_path) -> None:
    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)

    for box in (shell.trace_dock.efficiency_checkbox, shell.analysis_section.efficiency_box):
        _assert_says_nothing(box)


def test_reopening_an_approved_project_keeps_the_checkboxes_silent(shell, tmp_path) -> None:
    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    assert shell.close_project()

    assert shell.load_project(project.path) is not None
    for box in (shell.trace_dock.efficiency_checkbox, shell.analysis_section.efficiency_box):
        _assert_says_nothing(box)


def test_the_approval_allows_corrected_e_and_one_choice_drives_both_views(shell, tmp_path) -> None:
    from tether.fret.efficiency import corrected_fret

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)

    dock, page = shell.trace_dock, shell.analysis_section
    assert dock.efficiency_checkbox.isEnabled()
    assert page.efficiency_box.isEnabled()
    trace = dock.trace
    assert trace.correction == (ALPHA[0], GAMMA[0])

    dock.efficiency_checkbox.click()
    assert dock.efficiency == "corrected"
    assert page.efficiency_preference == "corrected"
    assert page.efficiency_box.isChecked()
    assert dock.fret_plot.getAxis("left").labelText == "corrected E"
    _, y = dock.fret_curve.getData()
    np.testing.assert_array_equal(
        y, corrected_fret(trace.donor, trace.acceptor, alpha=ALPHA[0], gamma=GAMMA[0])
    )

    page.efficiency_box.click()
    assert page.efficiency_preference == "apparent"
    assert dock.efficiency == "apparent"
    assert not dock.efficiency_checkbox.isChecked()


def test_the_analyze_page_draws_the_corrected_histogram_once_allowed(shell, tmp_path) -> None:
    from tether.services.plots import ALL_MOLECULES, PlotSeries

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    page = shell.analysis_section
    page.add_series(PlotSeries(ALL_MOLECULES, None))
    assert page.figure.axes[0].get_xlabel() == "Apparent FRET efficiency $E$"

    _approve(shell)
    page.efficiency_box.click()
    assert page.efficiency == "corrected"
    ax = page.figure.axes[0]
    assert ax.get_xlabel() == "Corrected FRET efficiency $E$"
    assert "2 molecules without a valid correction left out" in [t.get_text() for t in ax.texts]


def test_a_molecule_without_a_valid_correction_says_so_in_the_shell(shell, tmp_path) -> None:
    from tether.gui.trace_dock import NO_CORRECTION_TEXT

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    shell.trace_dock.efficiency_checkbox.click()

    shell.molecule_list.setCurrentRow(2)  # a withheld γ: no valid correction
    assert shell.trace_dock.trace.correction is None
    assert shell.trace_dock.efficiency == "apparent"
    assert shell.trace_dock.fret_note == NO_CORRECTION_TEXT


def test_closing_the_project_turns_corrected_e_off_and_keeps_the_choice(shell, tmp_path) -> None:
    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    shell.trace_dock.efficiency_checkbox.click()

    assert shell.close_project()

    dock, page = shell.trace_dock, shell.analysis_section
    for box in (dock.efficiency_checkbox, page.efficiency_box):
        assert not box.isEnabled()
        assert not box.isChecked()
    assert dock.efficiency == "apparent"
    assert dock.efficiency_preference == "corrected"


def test_an_unread_correction_state_keeps_corrected_e_off(shell, tmp_path, monkeypatch) -> None:
    import tether.services.status as status

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    assert shell.trace_dock.efficiency_checkbox.isEnabled()

    def unreadable(path):
        raise OSError("the store could not be read")

    monkeypatch.setattr(status, "project_status", unreadable)
    assert shell.refresh_readiness() is None

    box = shell.trace_dock.efficiency_checkbox
    assert not box.isEnabled()
    assert "correction state could not be read" in box.toolTip()


def test_the_traces_take_the_factors_a_correction_pass_stored(shell, qtbot, tmp_path) -> None:
    project = _store(tmp_path)  # never corrected: no factor applies yet
    assert shell.load_project(project.path) is not None
    assert shell.trace_dock.trace.correction is None

    assert shell.run_correction_pass(), shell.messages.latest.text
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)

    assert shell.trace_dock.trace.correction == (ALPHA[0], GAMMA[0])
    shell.molecule_list.setCurrentRow(1)
    assert shell.trace_dock.trace.correction == (ALPHA[1], GAMMA[1])
    shell.molecule_list.setCurrentRow(2)
    assert shell.trace_dock.trace.correction is None


def test_a_plot_that_pools_apparent_e_only_hides_the_choice_and_draws_apparent_e(
    shell, tmp_path
) -> None:
    from tether.services.plots import ALL_MOLECULES, PlotSeries

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    page = shell.analysis_section
    page.add_series(PlotSeries(ALL_MOLECULES, None))
    page.efficiency_box.click()
    assert page.efficiency == "corrected"

    page.set_plot("per_condition_apparent_e_histograms")
    assert page.efficiency_box.isHidden()
    assert page.efficiency_preference == "corrected"
    assert page.efficiency == "apparent"
    assert page.outcome.missing is None, page.outcome.missing

    page.set_plot("population_apparent_e_histogram")
    assert not page.efficiency_box.isHidden()
    assert page.efficiency == "corrected"
    assert page.figure.axes[0].get_xlabel() == "Corrected FRET efficiency $E$"


def test_a_raw_layer_open_keeps_the_trace_panel_in_apparent_e(shell, tmp_path) -> None:
    # Corrected E is defined on background-subtracted intensities, never on the raw layer.
    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    # Reopen the approved project on the raw layer, with no readiness read after the open.
    assert shell.load_project(project.path, intensity_quantity="raw") is not None

    dock, page = shell.trace_dock, shell.analysis_section
    assert dock.trace.correction is None
    assert not dock.efficiency_checkbox.isEnabled()
    assert "raw layer" in dock.efficiency_checkbox.toolTip()
    assert page.efficiency_box.isEnabled()  # Analyze reads the background-subtracted layer
    page.efficiency_box.click()
    assert dock.efficiency == "apparent"
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"
    _, y = dock.fret_curve.getData()
    np.testing.assert_array_equal(y, dock.trace.apparent_e)


def test_a_correction_pass_gives_raw_layer_traces_no_factor(shell, qtbot, tmp_path) -> None:
    project = _store(tmp_path)
    assert shell.load_project(project.path, intensity_quantity="raw") is not None

    assert shell.run_correction_pass(), shell.messages.latest.text
    qtbot.waitUntil(lambda: not shell.is_idealizing, timeout=10_000)

    assert shell.trace_dock.trace.correction is None


def test_the_trace_panel_reads_the_factors_again_once_corrected_e_is_allowed(
    shell, tmp_path
) -> None:
    import h5py

    from tether.project.correct import METHOD_APPARENT_UNAVAILABLE

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    assert shell.trace_dock.trace.correction == (ALPHA[0], GAMMA[0])
    # Another writer withdraws the first molecule's correction before the approval.
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["correction_method"][0] = METHOD_APPARENT_UNAVAILABLE
        f["molecules"]["table"][:] = table
    _approve(shell)

    dock = shell.trace_dock
    dock.efficiency_checkbox.click()
    assert dock.trace.correction is None
    assert dock.efficiency == "apparent"
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"


def test_unread_factors_keep_the_trace_panel_in_apparent_e(shell, tmp_path, monkeypatch) -> None:
    import tether.gui.shell as shell_module

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None

    def unreadable(path):
        raise OSError("the store could not be read")

    monkeypatch.setattr(shell_module, "correction_factors", unreadable)
    _approve(shell)

    box = shell.trace_dock.efficiency_checkbox
    assert not box.isEnabled()
    assert "correction factors" in box.toolTip()
    assert shell.analysis_section.efficiency_box.isEnabled()

    monkeypatch.undo()
    shell.refresh_readiness()
    assert box.isEnabled()
    assert shell.trace_dock.trace.correction == (ALPHA[0], GAMMA[0])


def test_the_dock_box_takes_no_focus_so_space_still_accepts(
    shell, qtbot, tmp_path, monkeypatch
) -> None:
    # A focused box would still take Space as accept, not as a toggle (PRD §7.3); the box
    # takes no focus, so a click or Tab never leaves it looking as if Space toggled it.
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.curation import CurationAction, CurationController

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    dispatched: list[object] = []
    monkeypatch.setattr(
        CurationController, "dispatch", lambda self, command: dispatched.append(command)
    )
    shell.window.show()
    qtbot.waitExposed(shell.window)
    shell.window.activateWindow()
    shell.molecule_list.setFocus()
    qtbot.waitUntil(lambda: QtWidgets.QApplication.focusWidget() is shell.molecule_list)
    box = shell.trace_dock.efficiency_checkbox
    assert box.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus

    qtbot.mouseClick(box, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(8, box.height() // 2))
    assert box.isChecked()
    assert QtWidgets.QApplication.focusWidget() is shell.molecule_list

    qtbot.keyClick(QtWidgets.QApplication.focusWidget(), QtCore.Qt.Key.Key_Space)
    assert box.isChecked()
    assert [c.action for c in dispatched] == [CurationAction.ACCEPT]
    for _ in range(30):
        qtbot.keyClick(QtWidgets.QApplication.focusWidget(), QtCore.Qt.Key.Key_Tab)
        assert QtWidgets.QApplication.focusWidget() is not box


def test_raw_views_handed_to_set_molecules_never_take_factors(shell, tmp_path) -> None:
    from tether.gui.shell import traces_from_store

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    shell.trace_dock.set_efficiency("corrected")
    shell.set_molecules(traces_from_store(project, intensity_quantity="raw"))

    dock = shell.trace_dock
    assert dock.trace.correction is None
    assert not dock.efficiency_checkbox.isEnabled()
    assert "not opened from the project" in dock.efficiency_checkbox.toolTip()
    dock.set_efficiency("corrected")
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"


def test_views_handed_to_set_molecules_after_a_raw_open_are_not_called_raw(shell, tmp_path) -> None:
    from tether.gui.shell import traces_from_store

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    assert shell.load_project(project.path, intensity_quantity="raw") is not None
    shell.set_molecules(traces_from_store(project))

    tooltip = shell.trace_dock.efficiency_checkbox.toolTip().replace("\n", " ")
    assert "not opened from the project" in tooltip
    assert "raw layer" not in tooltip


def test_views_handed_to_set_molecules_draw_apparent_e_at_once(shell, tmp_path) -> None:
    # Views that carry factors still draw apparent E: the shell cannot know their layer.
    from tether.gui.shell import traces_from_store

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    shell.trace_dock.set_efficiency("corrected")
    shell.set_molecules(traces_from_store(project))

    dock = shell.trace_dock
    assert dock.trace.correction == (ALPHA[0], GAMMA[0])
    assert not dock.efficiency_checkbox.isEnabled()
    assert dock.efficiency == "apparent"
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"
    assert shell.analysis_section.efficiency_box.isEnabled()


def _unread_warnings(shell) -> list[str]:
    return [m.text for m in shell.messages.history if "could not be read" in m.text]


def test_a_failing_factor_read_is_reported_once(shell, tmp_path, monkeypatch) -> None:
    import tether.gui.shell as shell_module

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)

    def unreadable(path):
        raise OSError("the store could not be read")

    monkeypatch.setattr(shell_module, "correction_factors", unreadable)
    before = len(_unread_warnings(shell))
    for _ in range(3):
        shell.refresh_readiness()
    assert len(_unread_warnings(shell)) - before == 1
    assert not shell.trace_dock.efficiency_checkbox.isEnabled()


def test_a_reopen_with_unread_factors_reports_it_once(shell, tmp_path, monkeypatch) -> None:
    # The readiness read inside load_project runs before the new traces are set (#362).
    import tether.gui.shell as shell_module

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)

    def unreadable(path):
        raise OSError("the store could not be read")

    monkeypatch.setattr(shell_module, "correction_factors", unreadable)
    before = len(_unread_warnings(shell))
    assert shell.load_project(project.path) is not None
    assert len(_unread_warnings(shell)) - before == 1
    assert not shell.trace_dock.efficiency_checkbox.isEnabled()
    # A further reopen while the read still fails reports it again, once.
    assert shell.load_project(project.path) is not None
    assert len(_unread_warnings(shell)) - before == 2


def test_a_trace_whose_stored_row_is_not_its_own_takes_no_factor(
    shell, tmp_path, monkeypatch
) -> None:
    import tether.gui.shell as shell_module
    from tether.services.curation import correction_factors

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    _approve(shell)
    dock = shell.trace_dock
    assert dock.trace.correction == (ALPHA[0], GAMMA[0])

    def reordered(path):
        rows = correction_factors(path)
        return (("another-molecule", rows[0][1]), *rows[1:])

    monkeypatch.setattr(shell_module, "correction_factors", reordered)
    shell.refresh_readiness()
    dock.efficiency_checkbox.click()

    assert dock.trace.correction is None
    assert dock.efficiency == "apparent"
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"


def test_an_open_reads_no_factors_for_the_previous_projects_traces(
    shell, tmp_path, monkeypatch
) -> None:
    import tether.gui.shell as shell_module
    from tether.project import correction_states as cs
    from tether.project.core import Project
    from tether.services.curation import correction_factors

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = _store(tmp_path / "a", methods=_stamped())
    assert shell.load_project(first.path) is not None
    _approve(shell)
    second = _store(tmp_path / "b", methods=_stamped())
    other = Project.open(second.path)
    other.acquire_lock()
    try:
        cs.send_event(other, "approve", cs.Actor.person("curator"), gamma=1.1, factor_version="f1")
    finally:
        other.release_lock()
    shown_before = shell.trace_dock.trace
    reads: list[bool] = []

    def recording(path):
        # True when the read happens while the first project's trace is still shown.
        reads.append(shell.trace_dock.trace is shown_before)
        return correction_factors(path)

    monkeypatch.setattr(shell_module, "correction_factors", recording)
    assert shell.load_project(second.path) is not None
    assert shell.trace_dock.efficiency_checkbox.isEnabled()
    assert reads and not any(reads), reads


def _apparent_warning_shows(page) -> bool:
    from pyqtgraph.Qt import QtWidgets

    box = page.widget.findChild(QtWidgets.QWidget, "analysis-apparent-e-warning")
    assert box is not None
    return box.isVisibleTo(page.widget)


def test_a_histogram_drawn_in_corrected_e_shows_no_apparent_e_warning(shell, tmp_path) -> None:
    from tether.services.plots import ALL_MOLECULES, APPARENT_E_PLOTS, EFFICIENCY_PLOTS, PlotSeries

    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None
    page = shell.analysis_section
    page.add_series(PlotSeries(ALL_MOLECULES, None))
    page.set_efficiency("corrected")  # chosen, but not allowed before the approval
    assert page.efficiency == "apparent"
    assert page.apparent_e_warning_text is not None and _apparent_warning_shows(page)

    _approve(shell)
    assert page.efficiency == "corrected"
    assert page.figure.axes[0].get_xlabel() == "Corrected FRET efficiency $E$"
    assert page.apparent_e_warning_text is None
    assert not _apparent_warning_shows(page)

    page.efficiency_box.click()  # back on apparent E
    assert page.efficiency == "apparent"
    assert page.apparent_e_warning_text is not None and _apparent_warning_shows(page)

    page.efficiency_box.click()
    for plot_id in sorted(APPARENT_E_PLOTS):
        page.set_plot(plot_id)
        corrected = plot_id in EFFICIENCY_PLOTS
        assert page.efficiency == ("corrected" if corrected else "apparent"), plot_id
        assert _apparent_warning_shows(page) is not corrected, plot_id
        assert (page.apparent_e_warning_text is None) is corrected, plot_id
