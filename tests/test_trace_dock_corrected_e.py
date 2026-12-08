# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The apparent/corrected E toggle of the trace dock (#362), headless.

The FRET panel shows apparent E until the correction state allows the corrected view and the
**Corrected E** side is chosen. Its axis label then reads ``corrected E``, the curve and its
marginal histogram are both corrected E, and a molecule with no valid correction stays in
apparent E with a note on the plot, never a blank or a substituted value.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

from tether.fret.efficiency import apparent_fret, corrected_fret
from tether.gui.trace_dock import TraceView

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

DONOR = np.array([600.0, 580.0, 300.0, 310.0, 590.0, 0.0])
ACCEPTOR = np.array([400.0, 420.0, 700.0, 690.0, 410.0, 0.0])
ALPHA, GAMMA = 0.1, 1.2


def _trace(correction=(ALPHA, GAMMA)) -> TraceView:
    return TraceView(
        donor=DONOR, acceptor=ACCEPTOR, frame_time=0.1, molecule_key="m0", correction=correction
    )


# --- the value object (no Qt) ------------------------------------------------


def test_a_trace_view_computes_corrected_e_from_its_own_factors() -> None:
    trace = _trace()
    expected = corrected_fret(DONOR, ACCEPTOR, alpha=ALPHA, gamma=GAMMA)
    np.testing.assert_array_equal(trace.corrected_e, expected)
    # A frame whose corrected total is zero is NaN, as corrected_fret gives it.
    assert np.isnan(trace.corrected_e[-1])
    assert _trace(correction=None).corrected_e is None


@pytest.mark.parametrize(
    "bad",
    [
        (float("nan"), 1.0),
        (0.1, float("nan")),
        (0.1, 0.0),
        (0.1, -1.0),
        (float("inf"), 1.0),
        (0.1, float("inf")),
        (0.1,),
        "ab",
    ],
)
def test_a_trace_view_refuses_a_correction_that_is_not_valid(bad) -> None:
    # A withheld (NaN) or non-physical factor would draw a blank or a wrong trace.
    with pytest.raises(ValueError, match="correction"):
        _trace(correction=bad)


# --- the dock ----------------------------------------------------------------


@pytest.fixture
def dock(qtbot):
    from tether.gui.trace_dock import TraceDock

    d = TraceDock()
    qtbot.addWidget(d.widget)
    yield d
    d.close()


def _bars(dock):
    """The counts of the FRET marginal: its horizontal bars' widths."""
    return np.asarray(dock._fret_bars.opts["width"], dtype=float)


@pytest.mark.gui
@_needs_qt
def test_the_toggle_is_off_until_a_state_allows_the_corrected_view(dock) -> None:
    from tether.gui.trace_dock import UNREAD_STATE_TEXT

    dock.set_trace(_trace())
    box = dock.efficiency_checkbox
    assert box.text() == "Corrected E"
    assert not box.isEnabled() and not box.isChecked()
    assert UNREAD_STATE_TEXT in box.toolTip()
    # Choosing the corrected side while it is refused keeps apparent E on the plot.
    dock.set_efficiency("corrected")
    assert dock.efficiency_preference == "corrected"
    assert dock.efficiency == "apparent"
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"
    np.testing.assert_array_equal(dock.displayed_e, apparent_fret(DONOR, ACCEPTOR))
    assert dock.fret_note is None


@pytest.mark.gui
@_needs_qt
def test_corrected_e_draws_the_curve_its_marginal_and_its_label(dock) -> None:
    from tether.gui.trace_dock import _FRET_RANGE, _N_HIST_BINS, _marginal_histogram

    dock.set_trace(_trace())
    dock.set_corrected_refusal(None)
    assert dock.efficiency_checkbox.isEnabled()
    dock.set_efficiency("corrected")

    expected = corrected_fret(DONOR, ACCEPTOR, alpha=ALPHA, gamma=GAMMA)
    assert dock.efficiency == "corrected"
    assert dock.efficiency_checkbox.isChecked()
    assert dock.fret_label == "corrected E"
    assert dock.fret_plot.getAxis("left").labelText == "corrected E"
    _, y = dock.fret_curve.getData()
    np.testing.assert_array_equal(y, expected)
    counts, _, _ = _marginal_histogram(expected, _FRET_RANGE[0], _FRET_RANGE[1], _N_HIST_BINS)
    np.testing.assert_array_equal(_bars(dock), counts)
    assert dock.fret_note is None

    dock.set_efficiency("apparent")
    _, y = dock.fret_curve.getData()
    np.testing.assert_array_equal(y, apparent_fret(DONOR, ACCEPTOR))
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"


@pytest.mark.gui
@_needs_qt
def test_a_molecule_without_a_valid_correction_shows_apparent_e_and_says_so(dock) -> None:
    from tether.gui.trace_dock import NO_CORRECTION_TEXT

    dock.set_corrected_refusal(None)
    dock.set_efficiency("corrected")
    dock.set_trace(_trace(correction=None))

    assert dock.efficiency == "apparent"
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"
    _, y = dock.fret_curve.getData()
    np.testing.assert_array_equal(y, apparent_fret(DONOR, ACCEPTOR))
    assert dock.fret_note == NO_CORRECTION_TEXT
    assert dock._fret_note.isVisible()
    assert NO_CORRECTION_TEXT in dock._fret_note.text

    # The next molecule carries a correction: corrected E, and the note goes.
    dock.set_trace(_trace())
    assert dock.efficiency == "corrected"
    assert dock.fret_note is None
    assert not dock._fret_note.isVisible()


@pytest.mark.gui
@_needs_qt
def test_corrected_e_hides_the_idealized_path_fitted_on_apparent_e(dock) -> None:
    from tether.gui.trace_dock import IDEALIZATION_HIDDEN_TEXT

    path = np.array([0.4, 0.4, 0.7, 0.7, 0.4, np.nan])
    dock.set_trace(_trace())
    dock.set_idealization(path)
    dock.set_corrected_refusal(None)
    assert dock.idealization_curve.isVisible()

    dock.set_efficiency("corrected")
    assert not dock.idealization_curve.isVisible()
    assert dock.fret_note == IDEALIZATION_HIDDEN_TEXT
    # The path is kept, not dropped: apparent E shows it again.
    np.testing.assert_array_equal(dock.idealized_path, path)
    dock.set_efficiency("apparent")
    assert dock.idealization_curve.isVisible()
    assert dock.fret_note is None


@pytest.mark.gui
@_needs_qt
def test_a_refusal_falls_back_to_apparent_e_and_keeps_the_choice(dock) -> None:
    dock.set_trace(_trace())
    dock.set_corrected_refusal(None)
    dock.set_efficiency("corrected")
    assert dock.efficiency == "corrected"

    dock.set_corrected_refusal("the correction state is CALIBRATION_STALE")
    assert dock.efficiency == "apparent"
    assert not dock.efficiency_checkbox.isEnabled()
    assert not dock.efficiency_checkbox.isChecked()
    assert "CALIBRATION_STALE" in dock.efficiency_checkbox.toolTip()
    assert dock.fret_plot.getAxis("left").labelText == "apparent E"
    assert dock.efficiency_preference == "corrected"

    dock.set_corrected_refusal(None)
    assert dock.efficiency == "corrected"
    assert dock.efficiency_checkbox.isChecked()


@pytest.mark.gui
@_needs_qt
def test_a_click_tells_the_callbacks_and_a_call_does_not(dock) -> None:
    told: list[str] = []
    dock.connect_efficiency(told.append)
    dock.set_trace(_trace())
    dock.set_corrected_refusal(None)

    dock.efficiency_checkbox.click()
    assert told == ["corrected"]
    assert dock.efficiency == "corrected"
    dock.set_efficiency("apparent")
    assert told == ["corrected"]
    dock.efficiency_checkbox.click()
    dock.efficiency_checkbox.click()
    assert told == ["corrected", "corrected", "apparent"]


@pytest.mark.gui
@_needs_qt
def test_new_factors_redraw_the_shown_trace_and_keep_its_overlay(dock) -> None:
    path = np.array([0.4, 0.4, 0.7, 0.7, 0.4, np.nan])
    dock.set_trace(_trace(correction=None))
    dock.set_idealization(path)
    dock.set_corrected_refusal(None)
    dock.set_efficiency("corrected")
    assert dock.efficiency == "apparent"

    dock.set_correction((0.05, 0.8))
    expected = corrected_fret(DONOR, ACCEPTOR, alpha=0.05, gamma=0.8)
    _, y = dock.fret_curve.getData()
    np.testing.assert_array_equal(y, expected)
    np.testing.assert_array_equal(dock.idealized_path, path)
    with pytest.raises(ValueError, match="correction"):
        dock.set_correction((0.05, float("nan")))


@pytest.mark.gui
@_needs_qt
def test_with_no_trace_the_label_follows_the_side_and_shows_no_note(dock) -> None:
    dock.set_corrected_refusal(None)
    dock.set_efficiency("corrected")
    assert dock.fret_plot.getAxis("left").labelText == "corrected E"
    assert dock.fret_note is None
    dock.clear()
    assert dock.fret_plot.getAxis("left").labelText == "corrected E"
    with pytest.raises(ValueError, match="efficiency"):
        dock.set_efficiency("accurate")
