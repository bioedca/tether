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
    project = _store(tmp_path, methods=_stamped())
    assert shell.load_project(project.path) is not None

    for box in (shell.trace_dock.efficiency_checkbox, shell.analysis_section.efficiency_box):
        assert not box.isEnabled()
        assert "GAMMA_REVIEW" in box.toolTip()
    assert shell.trace_dock.fret_plot.getAxis("left").labelText == "apparent E"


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
