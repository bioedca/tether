# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The trace dock's segmentation, intensity display switch and grid (#364), headless.

The dock shades the frames outside the stored analysis window, marks each channel's stored
first-bleach frame, draws the intensity panel as **Relative**, **Normalized** or **ND-Raw**,
and shows or hides its grid. Each mode is checked against the numbers it claims to draw,
computed here by hand, not only against the widgets existing.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

from tether.gui.trace_dock import INTENSITY_MODE_LABELS, OUTSIDE_WINDOW_TEXT, TraceView

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")

#: Ten frames. Inside the window [2, 8) the donor spans 100..400 and the acceptor 50..350.
DONOR = np.array([500.0, 450.0, 100.0, 200.0, 300.0, 400.0, 250.0, 150.0, 0.0, 0.0])
ACCEPTOR = np.array([0.0, 50.0, 350.0, 250.0, 150.0, 50.0, 200.0, 300.0, 0.0, 10.0])
WINDOW = (2, 8)


def _trace(**overrides) -> TraceView:
    fields = {
        "donor": DONOR,
        "acceptor": ACCEPTOR,
        "frame_time": 0.1,
        "molecule_key": "m0",
        "analysis_window": WINDOW,
        "bleach_frames": (8, 10),
    }
    fields.update(overrides)
    return TraceView(**fields)


# --- the value object (no Qt) ------------------------------------------------


def test_nd_raw_is_the_stored_intensities_and_their_total() -> None:
    donor, acceptor, total = _trace().intensity("raw")
    np.testing.assert_array_equal(donor, DONOR)
    np.testing.assert_array_equal(acceptor, ACCEPTOR)
    np.testing.assert_array_equal(total, DONOR + ACCEPTOR)


def test_relative_is_each_channels_share_of_the_total() -> None:
    donor, acceptor, total = _trace().intensity("relative")
    # By hand: frame 2 is 100 / 450 and 350 / 450; frame 8 has a zero total, so NaN.
    assert donor[2] == pytest.approx(100.0 / 450.0)
    assert acceptor[2] == pytest.approx(350.0 / 450.0)
    assert donor[0] == 1.0 and acceptor[0] == 0.0
    assert np.isnan(donor[8]) and np.isnan(acceptor[8])
    assert donor[9] == 0.0 and acceptor[9] == 1.0
    finite = np.isfinite(donor)
    np.testing.assert_allclose(donor[finite] + acceptor[finite], 1.0)
    assert total is None


def test_normalized_scales_each_channel_over_the_analysis_window() -> None:
    donor, acceptor, total = _trace().intensity("normalized")
    # The donor's window span is 100..400 and the acceptor's 50..350, both 300 wide.
    np.testing.assert_allclose(donor, (DONOR - 100.0) / 300.0)
    np.testing.assert_allclose(acceptor, (ACCEPTOR - 50.0) / 300.0)
    np.testing.assert_allclose(donor[2:8].min(), 0.0)
    np.testing.assert_allclose(donor[2:8].max(), 1.0)
    # Frames outside the window are scaled the same way, so they can leave [0, 1].
    assert donor[0] == pytest.approx(4.0 / 3.0)
    assert total is None


def test_normalized_uses_the_whole_trace_without_a_window() -> None:
    donor, _, _ = _trace(analysis_window=None).intensity("normalized")
    np.testing.assert_allclose(donor, DONOR / 500.0)


def test_normalized_is_nan_for_a_channel_flat_in_the_window() -> None:
    flat = ACCEPTOR.copy()
    flat[2:8] = 75.0
    donor, acceptor, _ = _trace(acceptor=flat).intensity("normalized")
    assert np.isnan(acceptor).all()
    assert np.isfinite(donor).all()


def test_an_unknown_intensity_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="mode"):
        _trace().intensity("smFRET")  # type: ignore[arg-type]


def test_the_switch_lists_the_three_modes_in_the_issue_order() -> None:
    assert list(INTENSITY_MODE_LABELS.values()) == ["Relative", "Normalized", "ND-Raw"]


@pytest.mark.parametrize("bad", [(-1, 5), (5, 11), (True, 5), (1.5, 2), (5,), "ab"])
def test_a_trace_view_refuses_bleach_frames_off_the_trace(bad) -> None:
    with pytest.raises(ValueError, match="bleach_frames"):
        _trace(bleach_frames=bad)


def test_bleach_frames_at_the_trace_end_mean_no_bleach() -> None:
    assert _trace(bleach_frames=(10, 10)).bleach_frames == (10, 10)
    assert _trace(bleach_frames=None).bleach_frames is None


# --- the dock ----------------------------------------------------------------


@pytest.fixture
def dock(qtbot):
    from tether.gui.trace_dock import TraceDock

    d = TraceDock(seconds_by_default=False)
    qtbot.addWidget(d.widget)
    yield d
    d.close()


def _y(curve) -> np.ndarray:
    return np.asarray(curve.getData()[1], dtype=np.float64)


def _bar_counts(bars) -> np.ndarray:
    return np.asarray(bars.opts["width"], dtype=np.float64)


@_needs_qt
def test_nd_raw_is_the_default_and_draws_the_intensities(dock) -> None:
    dock.set_trace(_trace())
    assert dock.intensity_mode == "raw"
    assert dock.intensity_mode_combo.currentText() == "ND-Raw"
    np.testing.assert_array_equal(_y(dock.donor_curve), DONOR)
    np.testing.assert_array_equal(_y(dock.acceptor_curve), ACCEPTOR)
    np.testing.assert_array_equal(_y(dock.total_curve), DONOR + ACCEPTOR)
    assert dock.total_curve.isVisible()
    assert dock.intensity_plot.getAxis("left").labelText == "Intensity"
    assert dock.intensity_plot.getAxis("left").labelUnits == "a.u."
    # The marginal is the total's, with no acceptor bars beside it.
    assert dock.acceptor_histogram_bars is None
    assert _bar_counts(dock.intensity_histogram_bars).sum() == DONOR.size


@_needs_qt
def test_relative_draws_each_share_and_hides_the_total(dock) -> None:
    dock.set_trace(_trace())
    dock.set_intensity_mode("relative")
    total = DONOR + ACCEPTOR
    with np.errstate(invalid="ignore", divide="ignore"):
        want_d = np.where(total != 0, DONOR / total, np.nan)
        want_a = np.where(total != 0, ACCEPTOR / total, np.nan)
    np.testing.assert_allclose(_y(dock.donor_curve), want_d)
    np.testing.assert_allclose(_y(dock.acceptor_curve), want_a)
    assert not dock.total_curve.isVisible()
    assert dock.total_curve.getData()[1] is None  # emptied, not left with stale values
    assert dock.intensity_plot.getAxis("left").labelText == "Relative intensity"
    assert dock.intensity_mode_combo.currentText() == "Relative"
    # The marginal shows the donor and the acceptor on shared bins over their finite values.
    finite = np.isfinite(want_d)
    lo = min(want_d[finite].min(), want_a[finite].min())
    hi = max(want_d[finite].max(), want_a[finite].max())
    d_counts, _ = np.histogram(want_d[finite], bins=40, range=(lo, hi))
    a_counts, _ = np.histogram(want_a[finite], bins=40, range=(lo, hi))
    np.testing.assert_array_equal(_bar_counts(dock.intensity_histogram_bars), d_counts)
    np.testing.assert_array_equal(_bar_counts(dock.acceptor_histogram_bars), a_counts)


@_needs_qt
def test_normalized_draws_the_window_scaled_channels(dock) -> None:
    dock.set_trace(_trace())
    dock.set_intensity_mode("normalized")
    np.testing.assert_allclose(_y(dock.donor_curve), (DONOR - 100.0) / 300.0)
    np.testing.assert_allclose(_y(dock.acceptor_curve), (ACCEPTOR - 50.0) / 300.0)
    assert not dock.total_curve.isVisible()
    assert dock.intensity_plot.getAxis("left").labelText == "Normalized intensity"
    # The displayed arrays are the ones the curves draw.
    donor, acceptor, total = dock.displayed_intensity
    np.testing.assert_array_equal(_y(dock.donor_curve), donor)
    assert total is None


@_needs_qt
def test_the_switch_changes_the_mode_and_back_to_nd_raw(dock) -> None:
    dock.set_trace(_trace())
    combo = dock.intensity_mode_combo
    combo.setCurrentIndex(combo.findText("Relative"))
    assert dock.intensity_mode == "relative"
    combo.setCurrentIndex(combo.findText("ND-Raw"))
    assert dock.intensity_mode == "raw"
    np.testing.assert_array_equal(_y(dock.total_curve), DONOR + ACCEPTOR)
    assert dock.total_curve.isVisible()
    assert dock.acceptor_histogram_bars is None


@_needs_qt
def test_the_mode_holds_across_traces_and_does_not_touch_the_fret_panel(dock) -> None:
    dock.set_intensity_mode("relative")
    dock.set_trace(_trace())
    fret = _y(dock.fret_curve)
    dock.set_trace(_trace(donor=DONOR[::-1], acceptor=ACCEPTOR[::-1], analysis_window=None))
    assert dock.intensity_mode == "relative"
    assert not dock.total_curve.isVisible()
    dock.set_trace(_trace())
    dock.set_intensity_mode("raw")
    np.testing.assert_array_equal(_y(dock.fret_curve), fret)


@_needs_qt
def test_the_switch_takes_no_keyboard_focus(dock) -> None:
    from pyqtgraph.Qt import QtCore

    policy = dock.intensity_mode_combo.focusPolicy()
    assert policy == QtCore.Qt.FocusPolicy.NoFocus


@_needs_qt
def test_an_unknown_mode_is_refused_by_the_dock(dock) -> None:
    with pytest.raises(ValueError, match="mode"):
        dock.set_intensity_mode("Normalised")  # type: ignore[arg-type]
    assert dock.intensity_mode == "raw"


@_needs_qt
def test_the_frames_outside_the_window_are_shaded_on_both_panels(dock) -> None:
    dock.set_trace(_trace())
    assert dock.outside_window == ((0, 2), (8, 10))
    for before, after in dock.outside_window_shades:
        assert before.isVisible() and after.isVisible()
        # Whole frames: from the edge before the first frame to the edge after the last.
        assert before.getRegion() == pytest.approx((-0.5, 1.5))
        assert after.getRegion() == pytest.approx((7.5, 9.5))
        assert before.toolTip() == OUTSIDE_WINDOW_TEXT


@_needs_qt
def test_the_shade_follows_the_seconds_axis(dock) -> None:
    dock.set_trace(_trace())
    dock.set_time_mode("seconds")
    before, after = dock.outside_window_shades[0]
    assert before.getRegion() == pytest.approx((-0.05, 0.15))
    assert after.getRegion() == pytest.approx((0.75, 0.95))


@_needs_qt
def test_a_window_edit_moves_the_shade(dock) -> None:
    dock.set_trace(_trace())
    dock.set_analysis_window((0, 6))
    assert dock.outside_window == ((6, 10),)
    for before, after in dock.outside_window_shades:
        assert not before.isVisible()
        assert after.isVisible() and after.getRegion() == pytest.approx((5.5, 9.5))
    dock.set_analysis_window(None)
    assert dock.outside_window == ()
    assert not any(s.isVisible() for pair in dock.outside_window_shades for s in pair)


@_needs_qt
def test_a_window_over_the_whole_trace_shades_nothing(dock) -> None:
    dock.set_trace(_trace(analysis_window=(0, 10)))
    assert dock.outside_window == ()
    assert not any(s.isVisible() for pair in dock.outside_window_shades for s in pair)


@_needs_qt
def test_the_stored_bleach_frames_are_marked(dock) -> None:
    dock.set_trace(_trace(bleach_frames=(8, 6)))
    assert dock.bleach_marks == (8, 6)
    donor_line, acceptor_line = dock.bleach_lines
    assert donor_line.isVisible() and donor_line.value() == pytest.approx(7.5)
    assert acceptor_line.isVisible() and acceptor_line.value() == pytest.approx(5.5)
    assert "Donor" in donor_line.toolTip() and "Acceptor" in acceptor_line.toolTip()


@_needs_qt
def test_a_channel_that_does_not_bleach_has_no_mark(dock) -> None:
    dock.set_trace(_trace(bleach_frames=(8, 10)))
    assert dock.bleach_marks == (8, None)
    assert dock.bleach_lines[0].isVisible()
    assert not dock.bleach_lines[1].isVisible()
    dock.set_trace(_trace(bleach_frames=None))
    assert dock.bleach_marks == (None, None)
    assert not any(line.isVisible() for line in dock.bleach_lines)


@_needs_qt
def test_clear_hides_the_segmentation(dock) -> None:
    dock.set_trace(_trace())
    dock.set_intensity_mode("relative")
    dock.clear()
    assert dock.outside_window == ()
    assert not any(s.isVisible() for pair in dock.outside_window_shades for s in pair)
    assert not any(line.isVisible() for line in dock.bleach_lines)
    assert dock.acceptor_histogram_bars is None


@_needs_qt
def test_the_grid_toggles_on_all_three_plots(dock) -> None:
    def shown(plot) -> bool:
        return bool(plot.ctrl.xGridCheck.isChecked() and plot.ctrl.yGridCheck.isChecked())

    plots = (dock.intensity_plot, dock.fret_plot, dock.crosscorr_plot)
    assert dock.grid_visible and all(shown(p) for p in plots)
    assert dock.toggle_grid() is False
    assert not any(shown(p) for p in plots)
    dock.set_grid(True)
    assert dock.grid_visible and all(shown(p) for p in plots)


@_needs_qt
def test_a_window_edit_rescales_the_normalized_channels(dock) -> None:
    # A window key, a reset, P or an undo moves the window through set_analysis_window. The
    # Normalized curves and their marginal must then scale over the new window, not the one
    # the trace was shown with (Codex on PR 1808).
    dock.set_trace(_trace())
    dock.set_intensity_mode("normalized")
    dock.set_analysis_window((0, 6))
    # Inside [0, 6) the donor spans 100..500 and the acceptor 0..350.
    np.testing.assert_allclose(_y(dock.donor_curve), (DONOR - 100.0) / 400.0)
    np.testing.assert_allclose(_y(dock.acceptor_curve), ACCEPTOR / 350.0)
    assert dock.trace.analysis_window == (0, 6)
    # A later switch of mode reads the same, edited window.
    dock.set_intensity_mode("raw")
    dock.set_intensity_mode("normalized")
    np.testing.assert_allclose(_y(dock.donor_curve), (DONOR - 100.0) / 400.0)
    want_d = (DONOR - 100.0) / 400.0
    want_a = ACCEPTOR / 350.0
    lo, hi = min(want_d.min(), want_a.min()), max(want_d.max(), want_a.max())
    d_counts, _ = np.histogram(want_d, bins=40, range=(lo, hi))
    np.testing.assert_array_equal(_bar_counts(dock.intensity_histogram_bars), d_counts)
