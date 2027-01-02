# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the pyqtgraph trace dock (M2 S1, PRD §7.3 / Appendix C D1).

Two layers, mirroring ``test_movie_panel``:

* **Pure-numpy** checks of the Qt-free value object (:class:`TraceView`), the
  marginal-histogram helper, and the SMD adapter — these run in the default
  matrix because ``tether.gui.trace_dock`` imports pyqtgraph/Qt lazily.
* **``@pytest.mark.gui``** smokes that construct a real :class:`TraceDock` with
  ``qtbot`` and assert the display contract: donor/acceptor/total colours (#636) +
  FRET(blue) curves render a committed fixture trace, the FRET axis is labelled
  **"apparent E"** and pinned to ``0–1``, the seconds/frame-index toggle works,
  and the idealization step overlay is drawn by ``set_idealization`` (empty/hidden
  until a molecule is idealized, cleared when the trace changes).
  pyqtgraph is CPU-rendered (no GL context), so these run headless
  (``QT_QPA_PLATFORM=offscreen``) on all three OSes. Pixel rendering is left to
  the live computer-use smoke.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from tether.gui import theme
from tether.gui.trace_dock import TraceView, _marginal_histogram, trace_from_smd
from tether.idealize.smd import read_smd

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "smd_4mol.hdf5"

# Gate the GUI smokes at COLLECTION time (before the ``qtbot`` fixture resolves),
# the same way test_movie_panel gates napari: find_spec only locates the packages.
_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


# --- pure value object + helpers (no Qt) -------------------------------------


def test_traceview_total_and_apparent_e() -> None:
    trace = TraceView(donor=np.array([100.0, 60.0]), acceptor=np.array([0.0, 40.0]))
    np.testing.assert_allclose(trace.total, [100.0, 100.0])
    np.testing.assert_allclose(trace.apparent_e, [0.0, 0.4])
    assert trace.n_frames == 2


def test_traceview_rejects_mismatched_empty_and_non1d() -> None:
    with pytest.raises(ValueError, match="same length"):
        TraceView(donor=np.zeros(3), acceptor=np.zeros(4))
    with pytest.raises(ValueError, match="at least one frame"):
        TraceView(donor=np.zeros(0), acceptor=np.zeros(0))
    with pytest.raises(ValueError, match="1-D"):
        TraceView(donor=np.zeros((2, 2)), acceptor=np.zeros((2, 2)))


def test_traceview_rejects_nonpositive_or_nonfinite_frame_time() -> None:
    # 0, negative, and non-finite (NaN / +inf) frame_times are all rejected at the
    # boundary so a corrupt movie FrameTime can never poison the seconds axis.
    for bad in (0.0, -0.1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="frame_time"):
            TraceView(donor=np.zeros(2), acceptor=np.zeros(2), frame_time=bad)


def test_traceview_time_axis_seconds_and_frames() -> None:
    trace = TraceView(donor=np.zeros(4), acceptor=np.zeros(4), frame_time=0.25)
    np.testing.assert_allclose(trace.time_axis("frames"), [0, 1, 2, 3])
    np.testing.assert_allclose(trace.time_axis("seconds"), [0.0, 0.25, 0.5, 0.75])


def test_traceview_time_axis_seconds_falls_back_without_frame_time() -> None:
    trace = TraceView(donor=np.zeros(3), acceptor=np.zeros(3), frame_time=None)
    # Requesting seconds with no frame_time returns the frame-index axis, not a
    # fabricated time scale.
    np.testing.assert_allclose(trace.time_axis("seconds"), [0, 1, 2])


def test_marginal_histogram_fret_drops_nan_and_fixes_range() -> None:
    values = np.array([0.1, 0.5, 0.5, np.nan, 0.9])
    counts, centers, width = _marginal_histogram(values, 0.0, 1.0, 40)
    assert counts.sum() == 4  # the NaN is dropped
    assert centers[0] > 0.0 and centers[-1] < 1.0
    assert width == pytest.approx(1.0 / 40)
    # Each bar sits on its own bin: compare the counts with NumPy bin by bin, so a
    # mirrored or shifted histogram (E = 0.1 drawn at 0.9) fails here (#745 GUI-F5).
    ref_counts, ref_edges = np.histogram([0.1, 0.5, 0.5, 0.9], bins=40, range=(0.0, 1.0))
    np.testing.assert_array_equal(counts, ref_counts)
    np.testing.assert_allclose(centers, 0.5 * (ref_edges[:-1] + ref_edges[1:]))


def test_marginal_histogram_all_nan_is_empty_not_error() -> None:
    counts, centers, _ = _marginal_histogram(np.full(5, np.nan), 0.0, 1.0, 10)
    assert counts.sum() == 0
    assert centers.size == 10


def test_trace_from_smd_slices_donor_acceptor() -> None:
    raw = np.arange(2 * 3 * 2, dtype=np.float64).reshape(2, 3, 2)
    trace = trace_from_smd(raw, 1, frame_time=0.1, name="mol-1")
    np.testing.assert_allclose(trace.donor, raw[1, :, 0])
    np.testing.assert_allclose(trace.acceptor, raw[1, :, 1])
    assert trace.frame_time == 0.1
    assert trace.name == "mol-1"


def test_traceview_arrays_are_readonly_copies() -> None:
    # The value object is documented immutable: it must not alias the caller's
    # buffer (trace_from_smd passes a view into an SMD raw array) and its stored
    # arrays must be read-only.
    src_donor = np.array([1.0, 2.0, 3.0])
    trace = TraceView(donor=src_donor, acceptor=np.array([3.0, 2.0, 1.0]))
    src_donor[0] = 999.0
    assert trace.donor[0] == 1.0  # no aliasing
    with pytest.raises(ValueError):  # read-only
        trace.donor[0] = 0.0


def test_traceview_is_hashable_and_identity_compared() -> None:
    # frozen dataclass + numpy fields would make the default __eq__/__hash__ crash
    # (ValueError / TypeError); eq=False gives safe identity semantics instead.
    trace = TraceView(donor=np.zeros(2), acceptor=np.zeros(2))
    assert hash(trace) == hash(trace)
    assert trace == trace
    assert trace != TraceView(donor=np.zeros(2), acceptor=np.zeros(2))
    assert trace in {trace}


# --- GUI smokes (@pytest.mark.gui, need a real QApplication via qtbot) --------


def _rgb(pen: object) -> tuple[int, int, int]:
    import pyqtgraph as pg

    return pg.mkPen(pen).color().getRgb()[:3]


@pytest.mark.gui
@_needs_qt
def test_dock_renders_fixture_trace(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    smd = read_smd(FIXTURE)
    trace = trace_from_smd(smd.raw, 0, frame_time=0.1, name="mol-0")

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)

        dx, dy = dock.donor_curve.getData()
        assert dy.shape == (trace.n_frames,)
        np.testing.assert_allclose(dy, trace.donor)
        np.testing.assert_allclose(dock.acceptor_curve.getData()[1], trace.acceptor)
        np.testing.assert_allclose(dock.total_curve.getData()[1], trace.total)

        # FRET curve matches apparent E on the finite frames.
        _, fy = dock.fret_curve.getData()
        exp = trace.apparent_e
        finite = np.isfinite(exp)
        np.testing.assert_allclose(fy[finite], exp[finite])


@pytest.mark.gui
@_needs_qt
def test_dock_axis_conventions_and_colors(qtbot) -> None:
    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        # The default is the colour-blind-safe set of the active theme (PRD §7.3, #636):
        # green donor, magenta acceptor, blue FRET, and a neutral total.
        safe = theme.TRACE_PALETTES["safe"][theme.current().name]
        for curve, token in (
            (dock.donor_curve, "donor"),
            (dock.acceptor_curve, "acceptor"),
            (dock.fret_curve, "fret"),
            (dock.total_curve, "total"),
        ):
            assert _rgb(curve.opts["pen"]) == theme.rgba(safe[token])[:3], token
        # The classic preference: donor green, acceptor red, FRET blue, total grey.
        try:
            theme.set_trace_palette("classic")
            assert _rgb(dock.donor_curve.opts["pen"]) == (0, 170, 0)
            assert _rgb(dock.acceptor_curve.opts["pen"]) == (220, 45, 45)
            assert _rgb(dock.fret_curve.opts["pen"]) == (40, 90, 220)
            assert _rgb(dock.total_curve.opts["pen"]) == (140, 140, 140)
        finally:
            theme.set_trace_palette(theme.DEFAULT_TRACE_PALETTE)


@pytest.mark.gui
@_needs_qt
def test_dock_fret_axis_labeled_apparent_e_and_pinned_0_1(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.array([90.0, 50.0, 10.0]), acceptor=np.array([10.0, 50.0, 90.0]))
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        assert dock.fret_plot.getAxis("left").labelText == "apparent E"
        ymin, ymax = dock.fret_plot.getViewBox().viewRange()[1]
        assert ymin == pytest.approx(0.0, abs=1e-6)
        assert ymax == pytest.approx(1.0, abs=1e-6)


@pytest.mark.gui
@_needs_qt
def test_dock_time_toggle_seconds_and_frames(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.zeros(5), acceptor=np.zeros(5), frame_time=0.2)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)

        # Defaults to seconds when a frame_time is present; toggle is enabled/checked.
        assert dock.time_mode == "seconds"
        assert dock.time_checkbox.isEnabled()
        assert dock.time_checkbox.isChecked()
        np.testing.assert_allclose(dock.donor_curve.getData()[0], [0.0, 0.2, 0.4, 0.6, 0.8])

        dock.set_time_mode("frames")
        assert dock.time_mode == "frames"
        assert not dock.time_checkbox.isChecked()
        np.testing.assert_allclose(dock.donor_curve.getData()[0], [0, 1, 2, 3, 4])

        # Clicking the checkbox drives the axis back to seconds.
        dock.time_checkbox.setChecked(True)
        assert dock.time_mode == "seconds"
        np.testing.assert_allclose(dock.donor_curve.getData()[0], [0.0, 0.2, 0.4, 0.6, 0.8])


@pytest.mark.gui
@_needs_qt
def test_dock_bottom_axis_label_follows_time_mode(qtbot) -> None:
    # The x data alone cannot tell "Frame" from "Time (s)": frame numbers shown
    # under the label "Time (s)" read as seconds. Read the label itself (#745 GUI-F5).
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.zeros(5), acceptor=np.zeros(5), frame_time=0.2)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        axis = dock.fret_plot.getAxis("bottom")
        assert dock.time_mode == "seconds"
        assert axis.labelText == "Time"
        assert axis.labelUnits == "s"

        dock.set_time_mode("frames")
        assert axis.labelText == "Frame"
        assert axis.labelUnits == ""

        dock.set_time_mode("seconds")
        assert axis.labelText == "Time"
        assert axis.labelUnits == "s"


@pytest.mark.gui
@_needs_qt
def test_dock_toggle_disabled_without_frame_time(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.zeros(3), acceptor=np.zeros(3), frame_time=None)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        assert dock.time_mode == "frames"
        assert not dock.time_checkbox.isEnabled()
        np.testing.assert_allclose(dock.donor_curve.getData()[0], [0, 1, 2])


@pytest.mark.gui
@_needs_qt
def test_dock_idealization_overlay_empty_and_hidden_before_idealize(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.ones(4), acceptor=np.ones(4))
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        # The step overlay exists but carries no data and stays hidden until a
        # molecule is idealized via set_idealization.
        assert dock.idealization_curve is not None
        assert not dock.idealization_curve.isVisible()
        assert dock.idealized_path is None
        xdata, _ = dock.idealization_curve.getData()
        assert xdata is None or len(xdata) == 0


@pytest.mark.gui
@_needs_qt
def test_dock_set_idealization_draws_centered_step(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    # A full-window two-level idealized path over a 6-frame trace (frame_time 0.1s).
    trace = TraceView(donor=np.ones(6), acceptor=np.ones(6), frame_time=0.1)
    path = np.array([0.3, 0.3, 0.3, 0.7, 0.7, 0.7])
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        dock.set_idealization(path)

        assert dock.idealization_curve.isVisible()
        assert dock.idealization_curve.opts["stepMode"] == "center"
        xe, ye = dock.idealization_curve.getData()
        # stepMode="center": n levels bracketed by n+1 edges centred on the frames.
        np.testing.assert_allclose(ye, path)
        assert len(xe) == len(ye) + 1
        # Seconds axis: frames 0..5 at 0.1s spacing -> half-step-overhung edges.
        np.testing.assert_allclose(xe, [-0.05, 0.05, 0.15, 0.25, 0.35, 0.45, 0.55])
        np.testing.assert_allclose(dock.idealized_path, path)


@pytest.mark.gui
@_needs_qt
def test_dock_set_idealization_draws_only_finite_window(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    # NaN outside the analysis window (frames 1..4); only that span is drawn.
    trace = TraceView(donor=np.ones(6), acceptor=np.ones(6), frame_time=0.1)
    path = np.array([np.nan, 0.3, 0.3, 0.7, 0.7, np.nan])
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        dock.set_idealization(path)

        xe, ye = dock.idealization_curve.getData()
        np.testing.assert_allclose(ye, [0.3, 0.3, 0.7, 0.7])
        assert len(xe) == len(ye) + 1
        # Edges bracket the in-window frames (0.1..0.4 s), not the NaN ends.
        np.testing.assert_allclose(xe, [0.05, 0.15, 0.25, 0.35, 0.45])


@pytest.mark.gui
@_needs_qt
def test_dock_idealization_overlay_relays_on_time_toggle(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.ones(6), acceptor=np.ones(6), frame_time=0.1)
    path = np.array([0.3, 0.3, 0.3, 0.7, 0.7, 0.7])
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        dock.set_idealization(path)
        np.testing.assert_allclose(
            dock.idealization_curve.getData()[0], [-0.05, 0.05, 0.15, 0.25, 0.35, 0.45, 0.55]
        )
        # Toggling to the frame-index axis re-lays the overlay in frame units.
        dock.set_time_mode("frames")
        xe, ye = dock.idealization_curve.getData()
        np.testing.assert_allclose(ye, path)
        np.testing.assert_allclose(xe, [-0.5, 0.5, 1.5, 2.5, 3.5, 4.5, 5.5])


@pytest.mark.gui
@_needs_qt
def test_dock_set_idealization_all_nan_hides(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.ones(4), acceptor=np.ones(4))
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        dock.set_idealization(np.full(4, np.nan))
        assert not dock.idealization_curve.isVisible()
        xe, _ = dock.idealization_curve.getData()
        assert xe is None or len(xe) == 0


@pytest.mark.gui
@_needs_qt
def test_dock_set_idealization_validates_trace_and_length(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        # No trace shown yet -> the overlay is always trace-relative.
        with pytest.raises(RuntimeError, match="set_trace"):
            dock.set_idealization(np.zeros(4))
        dock.set_trace(TraceView(donor=np.ones(4), acceptor=np.ones(4)))
        with pytest.raises(ValueError, match="length 4"):
            dock.set_idealization(np.zeros(3))


@pytest.mark.gui
@_needs_qt
def test_dock_new_trace_clears_stale_idealization(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    a = TraceView(donor=np.ones(6), acceptor=np.ones(6), frame_time=0.1)
    b = TraceView(donor=np.ones(5), acceptor=np.ones(5), frame_time=0.1)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(a)
        dock.set_idealization(np.array([0.3, 0.3, 0.3, 0.7, 0.7, 0.7]))
        assert dock.idealization_curve.isVisible()
        # Switching molecules drops the previous idealization (never bleeds over).
        dock.set_trace(b)
        assert dock.idealized_path is None
        assert not dock.idealization_curve.isVisible()


@pytest.mark.gui
@_needs_qt
def test_dock_clear_idealization_keeps_trace(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.ones(6), acceptor=np.ones(6), frame_time=0.1)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        dock.set_idealization(np.array([0.3, 0.3, 0.3, 0.7, 0.7, 0.7]))
        dock.clear_idealization()
        # Overlay gone, but the trace + FRET curve remain displayed.
        assert dock.idealized_path is None
        assert not dock.idealization_curve.isVisible()
        assert dock.trace is trace
        assert len(dock.fret_curve.getData()[1]) == trace.n_frames


@pytest.mark.gui
@_needs_qt
def test_dock_clear_blanks_everything(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.ones(4), acceptor=np.ones(4), frame_time=0.1)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        dock.set_idealization(np.array([0.3, 0.3, 0.7, 0.7]))
        dock.clear()
        assert dock.trace is None
        assert dock.idealized_path is None
        assert not dock.idealization_curve.isVisible()
        for curve in (dock.donor_curve, dock.acceptor_curve, dock.total_curve, dock.fret_curve):
            xdata, _ = curve.getData()
            assert xdata is None or len(xdata) == 0


@pytest.mark.gui
@_needs_qt
def test_dock_fret_curve_breaks_at_zero_total_frame(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    # Frame 1 has zero total intensity -> apparent E is undefined there. The FRET
    # curve must carry a NaN gap (drawn as a break via connect="finite"), never a
    # fabricated interpolated value across it (DoD: apparent-E is never fabricated).
    trace = TraceView(donor=np.array([100.0, 0.0, 50.0]), acceptor=np.array([0.0, 0.0, 50.0]))
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        _, fy = dock.fret_curve.getData()
        assert np.isnan(fy[1])
        assert np.isfinite(fy[0]) and np.isfinite(fy[2])
        assert dock.fret_curve.opts["connect"] == "finite"


@pytest.mark.gui
@_needs_qt
def test_dock_histograms_replace_on_update_and_clear(qtbot) -> None:
    import pyqtgraph as pg

    from tether.gui.trace_dock import TraceDock

    def n_bars(plot) -> int:
        return sum(isinstance(item, pg.BarGraphItem) for item in plot.items)

    t1 = TraceView(donor=np.ones(4), acceptor=np.ones(4))
    t2 = TraceView(donor=np.arange(1.0, 5.0), acceptor=np.arange(4.0, 0.0, -1.0))
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(t1)
        assert n_bars(dock.fret_histogram) == 1
        assert n_bars(dock.intensity_histogram) == 1
        # A second trace replaces the marginals rather than stacking new bars.
        dock.set_trace(t2)
        assert n_bars(dock.fret_histogram) == 1
        assert n_bars(dock.intensity_histogram) == 1
        # clear() really blanks "everything" — including the histogram bars.
        dock.clear()
        assert n_bars(dock.fret_histogram) == 0
        assert n_bars(dock.intensity_histogram) == 0


def _bars(plot):
    import pyqtgraph as pg

    (bars,) = [item for item in plot.items if isinstance(item, pg.BarGraphItem)]
    return bars


@pytest.mark.gui
@_needs_qt
def test_dock_marginals_draw_the_histograms_of_the_trace(qtbot) -> None:
    # The marginals are horizontal bars: bar length (``width``) is the count and
    # ``y`` the bin centre. Compare both with NumPy on the quantity each marginal
    # is documented to show — apparent E on 0-1 for the FRET panel, the total
    # intensity (auto range) for the intensity panel — so a marginal built from
    # the wrong signal, or drawn mirrored, fails (#745 GUI-F5). Donor, acceptor
    # and total are chosen so that no two of them share a histogram.
    from tether.gui.trace_dock import _FRET_RANGE, _N_HIST_BINS, TraceDock

    donor = np.array([90.0, 80.0, 70.0, 60.0, 20.0, 10.0, 15.0, 85.0])
    acceptor = np.array([10.0, 20.0, 60.0, 90.0, 100.0, 150.0, 30.0, 5.0])
    trace = TraceView(donor=donor, acceptor=acceptor)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)

        for plot, values, hist_range in (
            (dock.fret_histogram, trace.apparent_e, _FRET_RANGE),
            (dock.intensity_histogram, trace.total, None),
        ):
            ref_counts, ref_edges = np.histogram(values, bins=_N_HIST_BINS, range=hist_range)
            opts = _bars(plot).opts
            np.testing.assert_array_equal(np.asarray(opts["width"]), ref_counts)
            np.testing.assert_allclose(
                np.asarray(opts["y"]), 0.5 * (ref_edges[:-1] + ref_edges[1:])
            )

        # A second trace re-draws both marginals from its own data (the bars are
        # reused through setOpts, so the new values must reach the same item).
        # The total of t2 has another range, so the intensity bin centres move too.
        t2 = TraceView(donor=acceptor, acceptor=donor * 3.0)
        dock.set_trace(t2)
        for plot, values, hist_range in (
            (dock.fret_histogram, t2.apparent_e, _FRET_RANGE),
            (dock.intensity_histogram, t2.total, None),
        ):
            ref_counts, ref_edges = np.histogram(values, bins=_N_HIST_BINS, range=hist_range)
            opts = _bars(plot).opts
            np.testing.assert_array_equal(np.asarray(opts["width"]), ref_counts)
            np.testing.assert_allclose(
                np.asarray(opts["y"]), 0.5 * (ref_edges[:-1] + ref_edges[1:])
            )


# --- cross-correlation panel (#363) -------------------------------------------


def _anticorrelated(n_frames: int, *, frame_time: float | None = 0.1) -> TraceView:
    """A noisy two-level trace whose donor and acceptor move in anti-phase."""
    rng = np.random.default_rng(363)
    level = np.where((np.arange(n_frames) // 25) % 2 == 0, 0.3, 0.7)
    total = 1000.0
    acceptor = level * total + rng.normal(0.0, 20.0, n_frames)
    donor = (1.0 - level) * total + rng.normal(0.0, 20.0, n_frames)
    return TraceView(donor=donor, acceptor=acceptor, frame_time=frame_time)


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_panel_draws_the_library_curve(qtbot) -> None:
    from tether.analysis.crosscorr import cross_correlation
    from tether.gui.trace_dock import DEFAULT_CROSSCORR_MAX_LAG, TraceDock

    trace = _anticorrelated(400)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        # The panel is the grid's third row, under the time-series column.
        assert dock.graphics.ci.getItem(2, 0) is dock.crosscorr_plot
        dock.set_trace(trace)

        expected = cross_correlation(trace.donor, trace.acceptor, max_lag=DEFAULT_CROSSCORR_MAX_LAG)
        cc = dock.crosscorr
        assert cc is not None
        assert dock.crosscorr_message is None
        np.testing.assert_array_equal(cc.lags, expected.lags)
        np.testing.assert_allclose(cc.values, expected.values)
        assert cc.lag0 < 0  # anti-phase channels: the honest sign survives display
        x, y = dock.crosscorr_curve.getData()
        np.testing.assert_allclose(y, expected.values)
        np.testing.assert_allclose(x, expected.lags * 0.1)  # seconds mode by default
        assert x[0] == pytest.approx(-DEFAULT_CROSSCORR_MAX_LAG * 0.1)
        # The Pearson axis is pinned to [-1, 1].
        ymin, ymax = dock.crosscorr_plot.getViewBox().viewRange()[1]
        assert (ymin, ymax) == (pytest.approx(-1.0), pytest.approx(1.0))


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_is_driven_by_the_analysis_function(qtbot, monkeypatch) -> None:
    import tether.analysis.crosscorr as crosscorr
    from tether.gui.trace_dock import TraceDock

    calls: list[int | None] = []
    real = crosscorr.cross_correlation

    def spy(donor, acceptor, **kwargs):
        calls.append(kwargs.get("max_lag"))
        return real(donor, acceptor, **kwargs)

    monkeypatch.setattr(crosscorr, "cross_correlation", spy)
    with TraceDock(crosscorr_max_lag=7) as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(_anticorrelated(100))
        assert calls == [7]
        assert dock.crosscorr is not None
        assert dock.crosscorr.lags[0] == -7
        # A time-mode toggle re-lays the axis; it does not recompute the curve.
        dock.set_time_mode("frames")
        assert calls == [7]


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_lag_axis_follows_time_mode(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock(crosscorr_max_lag=10) as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(_anticorrelated(200, frame_time=0.05))
        axis = dock.crosscorr_plot.getAxis("bottom")
        assert axis.labelText == "Lag"
        assert axis.labelUnits == "s"
        np.testing.assert_allclose(dock.crosscorr_curve.getData()[0], np.arange(-10, 11) * 0.05)
        assert dock.crosscorr_plot.getViewBox().viewRange()[0] == [
            pytest.approx(-0.5),
            pytest.approx(0.5),
        ]

        dock.time_checkbox.setChecked(False)  # the user's frame-index toggle
        assert axis.labelUnits == "frames"
        np.testing.assert_allclose(dock.crosscorr_curve.getData()[0], np.arange(-10, 11))
        assert dock.crosscorr_plot.getViewBox().viewRange()[0] == [
            pytest.approx(-10.0),
            pytest.approx(10.0),
        ]

        # A trace with no frame_time can only show lags in frames.
        dock.set_time_mode("seconds")
        dock.set_trace(_anticorrelated(200, frame_time=None))
        assert axis.labelUnits == "frames"
        np.testing.assert_allclose(dock.crosscorr_curve.getData()[0], np.arange(-10, 11))


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_lag_in_frames_never_takes_an_si_prefix(qtbot) -> None:
    # 50 lags of 2 ms are a tenth of a second, so the seconds axis reads "Lag (ms)". That
    # prefix must not come along to the frames, neither from the toggle nor from clear().
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        axis = dock.crosscorr_plot.getAxis("bottom")
        for to_frames in (lambda: dock.set_time_mode("frames"), dock.clear):
            dock.set_time_mode("seconds")
            dock.set_trace(_anticorrelated(200, frame_time=0.002))
            assert "Lag (ms)" in axis.labelString()
            to_frames()
            assert "Lag (frames)" in axis.labelString()
            dock.set_trace(_anticorrelated(200, frame_time=None))
            assert "Lag (frames)" in axis.labelString()


@pytest.mark.gui
@_needs_qt
def test_a_new_trace_lays_out_no_text_that_stays_the_same(qtbot) -> None:
    # Text laid out anew with the same words took about a quarter of set_trace (#2579).
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(_anticorrelated(200))
        texts = {
            "E axis": dock.fret_plot.getAxis("left").label,
            "time axis": dock.fret_plot.getAxis("bottom").label,
            "lag axis": dock.crosscorr_plot.getAxis("bottom").label,
            "FRET note": dock._fret_note.item,
        }
        laid_out: list[str] = []
        for name, item in texts.items():
            item.document().contentsChanged.connect(lambda name=name: laid_out.append(name))

        dock.set_trace(_anticorrelated(200))
        assert laid_out == []

        # The count does see a text that changes: here the unit of both x-axes.
        dock.set_time_mode("frames")
        assert set(laid_out) == {"time axis", "lag axis"}


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_is_not_x_linked_to_the_time_series(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(_anticorrelated(400))
        vb = dock.crosscorr_plot.getViewBox()
        assert vb.linkedView(vb.XAxis) is None
        # Zooming the time series leaves the lag axis where it was.
        before = vb.viewRange()[0]
        dock.fret_plot.setXRange(10.0, 20.0, padding=0)
        assert vb.viewRange()[0] == before


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("n_frames", [1, 2, 10, 50])
def test_dock_crosscorr_too_short_trace_shows_empty_state(qtbot, n_frames: int) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock(crosscorr_max_lag=50) as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(_anticorrelated(n_frames))  # must not raise
        assert dock.crosscorr is None
        assert dock.crosscorr_message is not None
        assert "too short" in dock.crosscorr_message
        assert f"{n_frames} frame" in dock.crosscorr_message
        assert (
            dock.crosscorr_curve.getData()[1] is None or dock.crosscorr_curve.getData()[1].size == 0
        )
        assert dock.crosscorr_plot.listDataItems() == [dock.crosscorr_curve]
        # The note is drawn in the panel, and the other panels still show the trace.
        assert dock._crosscorr_text.isVisible()
        assert dock._crosscorr_text.textItem.toPlainText() == dock.crosscorr_message
        assert dock.donor_curve.getData()[1].size == n_frames


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_exactly_long_enough_draws(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock(crosscorr_max_lag=50) as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(_anticorrelated(51))
        assert dock.crosscorr is not None
        assert dock.crosscorr.lags.tolist() == list(range(-50, 51))
        assert not dock._crosscorr_text.isVisible()


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_non_finite_and_flat_traces_show_empty_state(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock(crosscorr_max_lag=5) as dock:
        qtbot.addWidget(dock.widget)
        gappy = np.full(100, 500.0) + np.arange(100.0)
        gappy[40] = np.nan
        dock.set_trace(TraceView(donor=gappy, acceptor=np.arange(100.0)))
        assert dock.crosscorr is None
        assert "non-finite" in (dock.crosscorr_message or "")

        dock.set_trace(TraceView(donor=np.full(100, 300.0), acceptor=np.arange(100.0)))
        assert dock.crosscorr is None
        assert "constant" in (dock.crosscorr_message or "")


def _no_crosscorr_traces() -> dict[str, TraceView]:
    """A trace for each reason for no cross-correlation, by words of the reason."""
    rising, gappy = np.arange(100.0), np.arange(100.0)
    gappy[40] = np.nan
    return {
        "too short": TraceView(donor=np.ones(10), acceptor=np.ones(10)),
        "non-finite": TraceView(donor=gappy, acceptor=rising),
        "constant": TraceView(donor=np.ones(100), acceptor=rising),
    }


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_empty_state_is_whole_in_a_narrow_dock(qtbot) -> None:
    """#2469: each reason for no curve is inside the plot at the smallest width of the dock,
    and is one line again when there is room."""
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        narrowest = dock.widget.minimumSizeHint().width()
        dock.widget.show()
        item = dock._crosscorr_text.textItem

        def height(width: int) -> float:
            """The height of the text in a dock of ``width``, where it is whole."""
            dock.widget.resize(width, 700)
            assert dock.widget.width() == width
            dock.graphics.grab()
            text = item.mapRectToScene(item.boundingRect())
            plot = dock.crosscorr_plot.getViewBox().sceneBoundingRect()
            assert plot.adjusted(-1, -1, 1, 1).contains(text)
            assert text.center().x() == pytest.approx(plot.center().x(), abs=1)
            return text.height()

        for reason, trace in _no_crosscorr_traces().items():
            dock.set_trace(trace)  # at the width that the last reason left: wide
            assert reason in (dock.crosscorr_message or "")
            one_line = height(1600)
            wrapped = height(narrowest)
            if reason == "too short":  # the longest one
                assert wrapped > 1.5 * one_line
            dock.set_trace(trace)  # and at a width that is narrow already
            assert height(narrowest) == wrapped
            assert item.toPlainText() == dock.crosscorr_message
            assert height(1600) == one_line
        assert dock.widget.minimumSizeHint().width() == narrowest


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("reason", ["too short", "non-finite", "constant"])
def test_dock_crosscorr_reference_lines_do_not_cross_the_empty_state(qtbot, reason: str) -> None:
    """#2541: the lines at correlation 0 and lag 0 cross in the middle of the plot, where the
    reason for no curve stands. They show with a curve and are hidden with a reason."""
    from tether.gui.trace_dock import TraceDock

    with_curve, without = _anticorrelated(300), _no_crosscorr_traces()[reason]
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        lines = (dock._crosscorr_zero, dock._crosscorr_lag0)

        def check(curve: bool) -> None:
            assert (dock.crosscorr is not None) is curve
            assert dock._crosscorr_text.isVisible() is not curve
            assert [line.isVisible() for line in lines] == [curve, curve]
            if not curve:
                assert reason in (dock.crosscorr_message or "")

        dock.set_trace(with_curve)
        check(curve=True)
        dock.set_trace(without)
        check(curve=False)
        # Hidden and shown again under View options, with the same trace and with another.
        dock.set_part_shown("crosscorr", False)
        dock.set_part_shown("crosscorr", True)
        check(curve=False)
        dock.set_part_shown("crosscorr", False)
        dock.set_trace(with_curve)
        dock.set_part_shown("crosscorr", True)
        check(curve=True)
        # A change of the theme keeps them hidden, and they come back in its colour.
        for name in theme.THEME_NAMES:
            active = theme.theme(name)
            dock.set_trace(without)
            dock.apply_theme(active)
            check(curve=False)
            dock.set_trace(with_curve)
            check(curve=True)
            for line in lines:
                assert _rgb(line.pen) == theme.rgba(active.color("plot-axis"))[:3]


@pytest.mark.gui
@_needs_qt
def test_dock_crosscorr_new_trace_replaces_and_clear_blanks(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock(crosscorr_max_lag=20) as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(_anticorrelated(300))
        assert dock.crosscorr is not None
        dock.set_trace(_anticorrelated(5))  # a stale curve must not survive
        assert dock.crosscorr is None
        assert (
            dock.crosscorr_curve.getData()[1] is None or dock.crosscorr_curve.getData()[1].size == 0
        )
        dock.set_trace(_anticorrelated(300))
        assert dock.crosscorr is not None
        assert not dock._crosscorr_text.isVisible()

        dock.clear()
        assert dock.crosscorr is None
        assert dock.crosscorr_message is None
        assert not dock._crosscorr_text.isVisible()
        assert (
            dock.crosscorr_curve.getData()[1] is None or dock.crosscorr_curve.getData()[1].size == 0
        )


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("bad", [0, -3, True, 2.5, "10"])
def test_dock_crosscorr_max_lag_must_be_a_positive_integer(qtbot, bad: object) -> None:
    from tether.gui.trace_dock import TraceDock

    with pytest.raises(ValueError, match="crosscorr_max_lag"):
        TraceDock(crosscorr_max_lag=bad)  # type: ignore[arg-type]


def test_curation_guide_states_the_crosscorr_lag_default() -> None:
    """The how-to page prints the panel's lag span; keep it equal to the constant."""
    from tether.gui.trace_dock import DEFAULT_CROSSCORR_MAX_LAG

    page = Path(__file__).resolve().parents[1] / "docs" / "how-to" / "curate-traces.md"
    text = " ".join(page.read_text(encoding="utf-8").split())
    assert f"spans {DEFAULT_CROSSCORR_MAX_LAG} frames either side of 0" in text
    assert f"shorter than {DEFAULT_CROSSCORR_MAX_LAG + 1} frames" in text


# --- the stored analysis window (#359) -----------------------------------------------


@pytest.mark.parametrize("window", [(5, 5), (6, 5), (-1, 4), (0, 11), (0.5, 4), (True, 4), (1,)])
def test_traceview_refuses_a_window_outside_the_trace(window) -> None:
    with pytest.raises(ValueError, match="analysis_window"):
        TraceView(donor=np.ones(10), acceptor=np.ones(10), analysis_window=window)


def test_traceview_window_is_an_int_pair() -> None:
    trace = TraceView(donor=np.ones(10), acceptor=np.ones(10), analysis_window=(np.int64(2), 9))
    assert trace.analysis_window == (2, 9)
    assert all(type(bound) is int for bound in trace.analysis_window)


@pytest.mark.gui
@_needs_qt
def test_dock_draws_the_window_and_follows_an_edit(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock(seconds_by_default=False) as dock:
        qtbot.addWidget(dock.widget)
        with pytest.raises(RuntimeError):
            dock.set_analysis_window((0, 1))
        dock.set_trace(TraceView(donor=np.ones(20), acceptor=np.ones(20)))
        assert dock.analysis_window is None
        assert not any(line.isVisible() for line in dock.window_lines)

        dock.set_idealization(np.full(20, 0.4))
        dock.set_analysis_window((3, 12))
        assert [line.value() for line in dock.window_lines] == [2.5, 11.5]
        x, y = dock.idealization_curve.getData()
        assert (x[0], x[-1], y.size) == (2.5, 11.5, 9)
        with pytest.raises(ValueError):
            dock.set_analysis_window((3, 21))
        assert dock.analysis_window == (3, 12)  # a refused window changes nothing

        dock.set_analysis_window(None)
        assert not any(line.isVisible() for line in dock.window_lines)
        assert dock.idealization_curve.getData()[1].size == 20

        dock.set_trace(
            TraceView(
                donor=np.ones(20), acceptor=np.ones(20), frame_time=0.5, analysis_window=(4, 8)
            )
        )
        dock.set_time_mode("seconds")
        assert [line.value() for line in dock.window_lines] == [1.75, 3.75]
        dock.clear()
        assert dock.analysis_window is None
        assert not any(line.isVisible() for line in dock.window_lines)


# --- the analysis window by mouse (#1956) ----------------------------------------------


@pytest.fixture
def every_move():
    """Deliver every mouse move: pyqtgraph drops the ones closer than its rate limit."""
    import pyqtgraph as pg

    before = pg.getConfigOption("mouseRateLimit")
    pg.setConfigOption("mouseRateLimit", 0)
    yield
    pg.setConfigOption("mouseRateLimit", before)


def mouse(view, kind: str, point) -> None:
    """Send one left-button event at ``point`` of ``view``: hover, press, move or release."""
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    left, none = QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.MouseButton.NoButton
    move = QtCore.QEvent.Type.MouseMove
    event_type, button, buttons = {
        "hover": (move, none, none),
        "press": (QtCore.QEvent.Type.MouseButtonPress, left, left),
        "move": (move, none, left),
        "release": (QtCore.QEvent.Type.MouseButtonRelease, left, none),
    }[kind]
    viewport = view.viewport()
    event = QtGui.QMouseEvent(
        event_type,
        point,
        QtCore.QPointF(viewport.mapToGlobal(point)),
        button,
        buttons,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    QtWidgets.QApplication.sendEvent(viewport, event)


def at_frame(dock, plot, frame: float, *, dx: float = 0.0):
    """The point of the plot area over axis frame ``frame``, ``dx`` pixels to its right."""
    from pyqtgraph.Qt import QtCore

    box = plot.getViewBox()
    scene = box.mapViewToScene(QtCore.QPointF(frame * dock._axis_step(), 0.0))
    # A quarter of the way down, clear of the curves' centre and of the axes.
    y = box.sceneBoundingRect().top() + box.sceneBoundingRect().height() / 4
    point = dock.graphics.mapFromScene(QtCore.QPointF(scene.x(), y))
    return QtCore.QPointF(point.x() + dx, point.y())


def press_and_move(dock, start, end) -> None:
    """Point at ``start``, press there and move to ``end`` with the button still down."""
    mouse(dock.graphics, "hover", start)
    mouse(dock.graphics, "press", start)
    for i in range(1, 6):
        mouse(dock.graphics, "move", start + (end - start) * (i / 5))


def drag_edge(dock, plot, start: float, end: float) -> None:
    """Drag from axis frame ``start`` to ``end`` on ``plot`` and let go."""
    press_and_move(dock, at_frame(dock, plot, start), at_frame(dock, plot, end))
    mouse(dock.graphics, "release", at_frame(dock, plot, end))


def _pointer(dock):
    return dock.graphics.viewport().cursor().shape()


@pytest.fixture
def edge_dock(qtbot, every_move):
    """A shown 100-frame dock on a seconds axis with the window ``[20, 80)``, and what it told."""
    from tether.gui.trace_dock import TraceDock

    rng = np.random.default_rng(5)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(1000, 700)
        dock.widget.show()
        qtbot.waitExposed(dock.widget)
        dock.set_trace(
            TraceView(
                donor=rng.uniform(100, 200, 100),
                acceptor=rng.uniform(100, 200, 100),
                frame_time=0.1,
                analysis_window=(20, 80),
            )
        )
        qtbot.wait(10)
        told: list[tuple[int, int]] = []
        dock.connect_window_edge(lambda bound, frame: told.append((bound, frame)))
        yield dock, told


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("panel", ["fret_plot", "intensity_plot"])
def test_dragging_a_window_edge_tells_the_frame_once_and_pans_nothing(edge_dock, panel) -> None:
    from pyqtgraph.Qt import QtCore

    dock, told = edge_dock
    plot = getattr(dock, panel)
    view = plot.getViewBox().viewRange()
    lines = dock.window_lines if panel == "fret_plot" else dock.window_grips

    # The pointer changes over an edge, and only there.
    mouse(dock.graphics, "hover", at_frame(dock, plot, 50))
    assert _pointer(dock) != QtCore.Qt.CursorShape.SizeHorCursor
    mouse(dock.graphics, "hover", at_frame(dock, plot, 19.5))
    assert _pointer(dock) == QtCore.Qt.CursorShape.SizeHorCursor

    press_and_move(dock, at_frame(dock, plot, 19.5), at_frame(dock, plot, 34.6))
    # The picture follows on both panels; the stored window and the callbacks wait.
    assert dock.window_drag == (35, 80)
    assert dock.outside_window == ((0, 35), (80, 100))
    assert [line.value() for line in lines] == pytest.approx([3.45, 7.95])
    assert np.flatnonzero(np.isfinite(dock.fret_window_curve.getData()[1]))[0] == 35
    assert dock.analysis_window == (20, 80)
    assert told == []
    assert _pointer(dock) == QtCore.Qt.CursorShape.SizeHorCursor

    mouse(dock.graphics, "release", at_frame(dock, plot, 34.6))
    assert told == [(0, 35)]
    assert dock.window_drag is None
    assert dock.analysis_window == (20, 80)  # until the shell gives the stored window
    dock.set_analysis_window((35, 80))

    drag_edge(dock, plot, 79.5, 59.5)
    assert told == [(0, 35), (1, 60)]
    assert plot.getViewBox().viewRange() == view
    assert dock.frame_cursor == 0


@pytest.mark.gui
@_needs_qt
def test_a_dragged_edge_stops_at_the_trace_and_keeps_a_frame(edge_dock) -> None:
    dock, told = edge_dock
    plot = dock.fret_plot
    drag_edge(dock, plot, 19.5, 95)  # past the other edge
    drag_edge(dock, plot, 19.5, -30)  # past the first frame, out of the plot
    drag_edge(dock, plot, 79.5, 5)
    drag_edge(dock, plot, 79.5, 140)
    assert told == [(0, 79), (0, 0), (1, 21), (1, 100)]
    # A drag that comes back to its start is no edit.
    start = at_frame(dock, plot, 19.5)
    press_and_move(dock, start, at_frame(dock, plot, 40))
    mouse(dock.graphics, "move", start)
    mouse(dock.graphics, "release", start)
    assert len(told) == 4
    assert dock.window_drag is None


@pytest.mark.gui
@_needs_qt
def test_escape_during_a_drag_restores_the_earlier_window(edge_dock, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    dock, told = edge_dock
    plot = dock.fret_plot
    view = plot.getViewBox().viewRange()
    end = at_frame(dock, plot, 50)
    press_and_move(dock, at_frame(dock, plot, 19.5), end)
    assert dock.window_drag is not None and dock.window_drag != (20, 80)

    qtbot.keyClick(dock.widget, QtCore.Qt.Key.Key_Escape)
    assert dock.window_drag is None
    assert [line.value() for line in dock.window_lines] == pytest.approx([1.95, 7.95])
    assert dock.outside_window == ((0, 20), (80, 100))
    # The rest of the movement and the release do nothing, and do not pan the plot.
    mouse(dock.graphics, "move", at_frame(dock, plot, 60))
    mouse(dock.graphics, "release", at_frame(dock, plot, 60))
    assert told == []
    assert plot.getViewBox().viewRange() == view

    # The next drag works, and another molecule ends one: its release is not that molecule's.
    press_and_move(dock, at_frame(dock, plot, 19.5), end)
    dock.set_trace(TraceView(donor=np.ones(100), acceptor=np.ones(100), analysis_window=(5, 9)))
    assert dock.window_drag is None
    mouse(dock.graphics, "release", end)
    assert told == []


@pytest.mark.gui
@_needs_qt
def test_the_nearer_of_an_edge_and_the_frame_cursor_takes_the_drag(edge_dock, qtbot) -> None:
    dock, told = edge_dock
    plot = dock.fret_plot
    n = 1500  # about half a pixel per frame: the edge and the cursor are under one pixel apart
    dock.set_trace(TraceView(donor=np.ones(n), acceptor=np.ones(n), analysis_window=(0, n)))
    qtbot.wait(10)
    assert dock.frame_cursor == 0

    end = at_frame(dock, plot, 700)
    press_and_move(dock, at_frame(dock, plot, 0, dx=2), end)
    mouse(dock.graphics, "release", end)
    assert dock.frame_cursor > 600 and told == []

    dock.set_frame_cursor(0)
    press_and_move(dock, at_frame(dock, plot, 0, dx=-2), end)
    mouse(dock.graphics, "release", end)
    assert dock.frame_cursor == 0
    assert len(told) == 1 and told[0][0] == 0 and told[0][1] > 600


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("panel", ["fret_plot", "intensity_plot"])
def test_the_plot_menu_starts_and_ends_the_window_at_the_pointer(edge_dock, qtbot, panel) -> None:
    from pyqtgraph.Qt import QtCore

    dock, told = edge_dock
    plot = getattr(dock, panel)
    menu = plot.getViewBox().menu
    start_here, end_here = dock.window_actions
    assert [start_here.text(), end_here.text()] == ["Start window here", "End window here"]
    assert menu.actions()[:2] == [start_here, end_here]
    for frame, action in ((33, start_here), (61, end_here)):
        point = at_frame(dock, plot, frame).toPoint()
        qtbot.mouseMove(dock.graphics.viewport(), point)
        qtbot.mouseClick(dock.graphics.viewport(), QtCore.Qt.MouseButton.RightButton, pos=point)
        qtbot.waitUntil(menu.isVisible)
        assert action.isEnabled()
        action.trigger()
        menu.close()
    # The frame under the pointer is the first, or the last, frame inside the window.
    assert told == [(0, 33), (1, 62)]
    dock.clear()
    assert not start_here.isEnabled() and not end_here.isEnabled()


@pytest.mark.gui
@_needs_qt
def test_the_window_edges_do_not_move_while_nobody_listens(qtbot) -> None:
    from tether.gui.trace_dock import WINDOW_EDGE_TEXT, TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(TraceView(donor=np.ones(9), acceptor=np.ones(9), analysis_window=(2, 7)))
        lines = (*dock.window_lines, *dock.window_grips)
        assert not any(line.movable for line in lines)
        assert not any(action.isEnabled() for action in dock.window_actions)
        dock.connect_window_edge(lambda *_: None)
        assert all(line.movable and line.toolTip() == WINDOW_EDGE_TEXT for line in lines)
        assert all(action.isEnabled() for action in dock.window_actions)


# --- the frame cursor of synchronized scrubbing (#366) --------------------------------


@pytest.mark.parametrize("offset", [-1, 1.0, True, "2"])
def test_traceview_frame_offset_is_a_non_negative_int(offset) -> None:
    with pytest.raises(ValueError, match="frame_offset"):
        TraceView(donor=np.ones(3), acceptor=np.ones(3), frame_offset=offset)


def test_traceview_frame_offset_defaults_to_the_first_movie_frame() -> None:
    assert TraceView(donor=np.ones(3), acceptor=np.ones(3)).frame_offset == 0
    trace = TraceView(donor=np.ones(3), acceptor=np.ones(3), frame_offset=np.int64(7))
    assert trace.frame_offset == 7 and type(trace.frame_offset) is int


@pytest.mark.gui
@_needs_qt
def test_dragging_the_frame_cursor_snaps_to_a_frame_and_tells_the_callbacks(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    told: list[int] = []
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        assert dock.frame_cursor is None
        assert not any(line.isVisible() for line in dock.cursor_lines)
        with pytest.raises(RuntimeError):
            dock.set_frame_cursor(0)
        # A seconds axis at 0.5 s per frame: the cursor sits at the centre of its frame.
        dock.set_trace(TraceView(donor=np.ones(20), acceptor=np.ones(20), frame_time=0.5))
        dock.connect_frame_cursor(told.append)
        assert dock.frame_cursor == 0
        assert all(line.isVisible() and line.movable for line in dock.cursor_lines)

        intensity_line, fret_line = dock.cursor_lines
        fret_line.setValue(3.3)  # what a drag does: frame 6.6 -> 7, both lines follow
        assert dock.frame_cursor == 7
        assert [line.value() for line in dock.cursor_lines] == [3.5, 3.5]
        intensity_line.setValue(99.0)  # past the end: the last frame
        assert dock.frame_cursor == 19
        fret_line.setValue(9.6)  # inside frame 19 still: no change, no callback
        assert told == [7, 19]

        # A call is not a drag: it moves the cursor and tells nobody.
        dock.set_frame_cursor(4)
        assert [line.value() for line in dock.cursor_lines] == [2.0, 2.0]
        assert told == [7, 19]
        for bad in (-1, 20):
            with pytest.raises(ValueError, match="frame must be in"):
                dock.set_frame_cursor(bad)
        with pytest.raises(TypeError):
            dock.set_frame_cursor(1.0)  # type: ignore[arg-type]

        # The frame-index axis moves the cursor with the curves.
        dock.set_time_mode("frames")
        assert [line.value() for line in dock.cursor_lines] == [4.0, 4.0]

        dock.disconnect_frame_cursor()
        fret_line.setValue(10.0)
        assert dock.frame_cursor == 10
        assert told == [7, 19]


@pytest.mark.gui
@_needs_qt
def test_a_new_trace_keeps_the_cursor_frame_and_clear_hides_it(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock(seconds_by_default=False) as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(TraceView(donor=np.ones(20), acceptor=np.ones(20)))
        dock.set_frame_cursor(12)
        dock.set_trace(TraceView(donor=np.ones(30), acceptor=np.ones(30)))
        assert dock.frame_cursor == 12
        dock.set_trace(TraceView(donor=np.ones(5), acceptor=np.ones(5)))
        assert dock.frame_cursor == 4  # a shorter trace: its last frame
        assert [line.value() for line in dock.cursor_lines] == [4.0, 4.0]

        dock.clear()
        assert dock.frame_cursor is None
        assert not any(line.isVisible() for line in dock.cursor_lines)


@pytest.mark.gui
@_needs_qt
def test_dock_marks_the_calibration_window_apart_from_the_analysis_window(qtbot) -> None:
    from tether.gui.trace_dock import ANALYSIS_WINDOW_TEXT, CALIBRATION_WINDOW_TEXT, TraceDock

    with TraceDock(seconds_by_default=False) as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(TraceView(donor=np.ones(20), acceptor=np.ones(20), analysis_window=(2, 9)))
        assert dock.calibration_window is None and not dock.calibration_band.isVisible()

        dock.set_trace(
            TraceView(
                donor=np.ones(20),
                acceptor=np.ones(20),
                analysis_window=(2, 9),
                calibration_window=(2, 16),
            )
        )
        assert dock.calibration_window == (2, 16)
        assert dock.calibration_band.isVisible()
        assert dock.calibration_band.getRegion() == (1.5, 15.5)
        assert [line.value() for line in dock.window_lines] == [1.5, 8.5]
        # Two different marks, and the text names each one.
        assert dock.calibration_band not in dock.window_lines
        assert dock.calibration_band.toolTip() == CALIBRATION_WINDOW_TEXT
        assert {line.toolTip() for line in dock.window_lines} == {ANALYSIS_WINDOW_TEXT}
        assert "Calibration window" in CALIBRATION_WINDOW_TEXT
        assert "Analysis window" in ANALYSIS_WINDOW_TEXT

        dock.clear()
        assert dock.calibration_window is None and not dock.calibration_band.isVisible()
    with pytest.raises(ValueError, match="calibration_window"):
        TraceView(donor=np.ones(10), acceptor=np.ones(10), calibration_window=(4, 11))


# --- the calibration band: named, optional, never the whole trace (#1958) ---------


def _visible_regions(plot) -> list:
    """The region items of ``plot`` that are drawn now."""
    import pyqtgraph as pg

    return [
        item for item in plot.items if isinstance(item, pg.LinearRegionItem) and item.isVisible()
    ]


@pytest.mark.gui
@_needs_qt
def test_calibration_band_is_named_in_the_legend(qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.trace_dock import CALIBRATION_WINDOW_TEXT, TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.show()
        entry = dock.legend.findChild(QtWidgets.QWidget, "trace-legend-calibration")
        assert entry is not None
        dock.set_trace(TraceView(donor=np.ones(20), acceptor=np.ones(20)))
        assert not entry.isVisible()  # no calibration window, nothing to name
        dock.set_trace(
            TraceView(donor=np.ones(20), acceptor=np.ones(20), calibration_window=(2, 16))
        )
        assert entry.isVisible() and dock.calibration_band.isVisible()
        assert dock.calibration_legend_text == "Calibration window"
        assert entry.toolTip() == CALIBRATION_WINDOW_TEXT
        swatch = dock.legend.findChild(QtWidgets.QLabel, "trace-legend-calibration-swatch")
        assert swatch is not None and not swatch.pixmap().isNull()
        dock.clear()
        assert not entry.isVisible()


@pytest.mark.gui
@_needs_qt
def test_calibration_band_view_option_hides_and_shows_it(qtbot) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.trace_dock import CALIBRATION_BAND_TEXT, TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.show()
        box = dock.calibration_band_checkbox
        assert box.text() == "Calibration band" and box.isChecked()
        assert box.toolTip() == CALIBRATION_BAND_TEXT
        # It takes no focus, so Space stays the accept key of curation.
        assert box.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus
        told: list[bool] = []
        dock.connect_calibration_band(told.append)
        dock.set_trace(
            TraceView(donor=np.ones(20), acceptor=np.ones(20), calibration_window=(2, 16))
        )
        entry = dock.legend.findChild(QtWidgets.QWidget, "trace-legend-calibration")
        assert dock.calibration_band in _visible_regions(dock.intensity_plot)

        box.click()  # a click is the user's choice, so the shell is told to store it
        assert told == [False] and not dock.calibration_band_shown
        assert dock.calibration_band not in _visible_regions(dock.intensity_plot)
        assert not entry.isVisible()
        # The choice holds for the next molecule.
        dock.set_trace(
            TraceView(donor=np.ones(30), acceptor=np.ones(30), calibration_window=(3, 20))
        )
        assert not dock.calibration_band.isVisible() and not entry.isVisible()

        box.click()
        assert told == [False, True] and dock.calibration_band.isVisible()
        assert dock.calibration_band.getRegion() == pytest.approx((2.5, 19.5))
        assert entry.isVisible()

        # A call applies a stored choice and tells nobody, so nothing is written back.
        dock.set_calibration_band_shown(False)
        assert told == [False, True]
        assert not box.isChecked() and not dock.calibration_band.isVisible()


@pytest.mark.gui
@_needs_qt
def test_calibration_window_of_the_whole_trace_draws_no_band(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock(seconds_by_default=False) as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.show()
        dock.set_trace(
            TraceView(donor=np.ones(20), acceptor=np.ones(20), calibration_window=(0, 20))
        )
        # No analysis window and a whole-trace calibration window: no region is drawn at all.
        assert _visible_regions(dock.intensity_plot) == []
        assert _visible_regions(dock.fret_plot) == []
        assert dock.calibration_legend_text == "Calibration window: whole trace"
        # A window one frame short of the trace is a band again.
        dock.set_trace(
            TraceView(donor=np.ones(20), acceptor=np.ones(20), calibration_window=(0, 19))
        )
        assert _visible_regions(dock.intensity_plot) == [dock.calibration_band]
        assert dock.calibration_legend_text == "Calibration window"


@pytest.mark.gui
@_needs_qt
def test_calibration_band_differs_from_the_analysis_window_by_more_than_colour(qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    with TraceDock(seconds_by_default=False) as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(
            TraceView(
                donor=np.ones(20),
                acceptor=np.ones(20),
                analysis_window=(2, 9),
                calibration_window=(2, 16),
            )
        )
        band = dock.calibration_band
        # The band is hatched, not a flat tint, and its edges are solid lines ...
        assert band.brush.style() == QtCore.Qt.BrushStyle.BDiagPattern
        assert {line.pen.style() for line in band.lines} == {QtCore.Qt.PenStyle.SolidLine}
        # ... while the analysis window is dashed lines over a flat grey shade.
        assert {line.pen.style() for line in dock.window_lines} == {QtCore.Qt.PenStyle.DashLine}
        for shade in (item for pair in dock.outside_window_shades for item in pair):
            assert shade.brush.style() == QtCore.Qt.BrushStyle.SolidPattern
        # A change of theme keeps the hatch and the solid edges.
        dock.apply_theme(theme.current())
        assert band.brush.style() == QtCore.Qt.BrushStyle.BDiagPattern
        assert {line.pen.style() for line in band.lines} == {QtCore.Qt.PenStyle.SolidLine}


# --- the legend strip (#1955) -------------------------------------------------


def _global_rect(widget):
    """``widget``'s rectangle in global screen coordinates."""
    from pyqtgraph.Qt import QtCore

    return QtCore.QRect(widget.mapToGlobal(QtCore.QPoint(0, 0)), widget.size())


def _data_rect(dock, plot):
    """The data area (view box) of ``plot`` in global screen coordinates."""
    view = dock.graphics
    rect = view.mapFromScene(plot.getViewBox().sceneBoundingRect()).boundingRect()
    return rect.translated(view.viewport().mapToGlobal(rect.topLeft()) - rect.topLeft())


def _drag(view, start, end) -> None:
    """Press the left button at ``start`` on ``view``'s viewport, move to ``end``, release."""
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    viewport = view.viewport()
    left = QtCore.Qt.MouseButton.LeftButton
    none = QtCore.Qt.MouseButton.NoButton
    modifiers = QtCore.Qt.KeyboardModifier.NoModifier
    steps = [
        (QtCore.QEvent.Type.MouseButtonPress, start, left, left),
        *(
            (QtCore.QEvent.Type.MouseMove, start + (end - start) * (i / 10), none, left)
            for i in range(1, 11)
        ),
        (QtCore.QEvent.Type.MouseButtonRelease, end, left, none),
    ]
    for kind, point, button, buttons in steps:
        local = QtCore.QPointF(point)
        event = QtGui.QMouseEvent(
            kind, local, QtCore.QPointF(viewport.mapToGlobal(local)), button, buttons, modifiers
        )
        QtWidgets.QApplication.sendEvent(viewport, event)


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("size", [(520, 380), (900, 640), (1600, 1000)])
def test_dock_legend_never_intersects_a_data_area(qtbot, size) -> None:
    from tether.gui.trace_dock import TraceDock

    smd = read_smd(FIXTURE)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(*size)
        dock.widget.show()
        qtbot.waitExposed(dock.widget)
        for molecule in (0, 1):  # a later molecule keeps the same legend
            dock.set_trace(trace_from_smd(smd.raw, molecule, frame_time=0.1))
            qtbot.wait(10)
            # The plot itself carries no pyqtgraph legend: nothing can be drawn over the data.
            assert dock.intensity_plot.legend is None
            legend = _global_rect(dock.legend)
            assert dock.legend.isVisible() and not legend.isEmpty()
            for plot in (
                dock.intensity_plot,
                dock.intensity_histogram,
                dock.fret_plot,
                dock.fret_histogram,
                dock.crosscorr_plot,
            ):
                data = _data_rect(dock, plot)
                assert not data.isEmpty()
                assert not legend.intersects(data), (size, plot, legend, data)
            # A strip above the plots, not beside or under them.
            assert legend.bottom() < _data_rect(dock, dock.intensity_plot).top()


@pytest.mark.gui
@_needs_qt
def test_dock_drag_from_the_top_right_of_the_data_area_pans_the_plot(qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.trace_dock import TraceDock

    smd = read_smd(FIXTURE)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(900, 640)
        dock.widget.show()
        qtbot.waitExposed(dock.widget)
        dock.set_trace(trace_from_smd(smd.raw, 0, frame_time=0.1))
        qtbot.wait(10)
        view = dock.graphics
        box = view.mapFromScene(dock.intensity_plot.getViewBox().sceneBoundingRect()).boundingRect()
        # Where the old legend sat: just inside the top-right corner of the data area.
        start = QtCore.QPointF(box.right() - 15, box.top() + 15)
        before = dock.intensity_plot.getViewBox().viewRange()[0]
        _drag(view, start, start - QtCore.QPointF(150, 0))
        after = dock.intensity_plot.getViewBox().viewRange()[0]
        assert after[0] > before[0] and after[1] > before[1]  # panned right along time


@pytest.mark.gui
@_needs_qt
def test_dock_legend_swatches_are_as_thick_as_their_curves(qtbot) -> None:
    from pyqtgraph.Qt import QtGui, QtWidgets

    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(TraceView(donor=np.ones(20), acceptor=np.ones(20)))
        for token, curve in (
            ("donor", dock.donor_curve),
            ("acceptor", dock.acceptor_curve),
            ("total", dock.total_curve),
        ):
            swatch = dock.legend.findChild(QtWidgets.QLabel, f"trace-legend-{token}-swatch")
            assert swatch is not None
            image = swatch.pixmap().toImage()
            pen = curve.opts["pen"]
            assert image.height() >= pen.widthF()
            assert image.height() < image.width()  # a bar, not a square
            assert QtGui.QColor(image.pixel(0, 0)) == pen.color()


@pytest.mark.gui
@_needs_qt
def test_dock_legend_names_the_total_only_while_it_is_drawn(qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.show()
        dock.set_trace(TraceView(donor=np.ones(20), acceptor=np.ones(20)))
        total = dock.legend.findChild(QtWidgets.QWidget, "trace-legend-total")
        assert total is not None and total.isVisible()
        dock.set_intensity_mode("relative")  # no total curve outside ND-Raw
        assert not dock.total_curve.isVisible() and not total.isVisible()
        dock.set_intensity_mode("raw")
        assert dock.total_curve.isVisible() and total.isVisible()


# --- Reset view and Keep zoom (#1957) ----------------------------------------


def _x_range(plot) -> tuple[float, float]:
    left, right = plot.getViewBox().viewRange()[0]
    return float(left), float(right)


def _shows_whole_trace(plot, trace: TraceView) -> bool:
    x = trace.time_axis("seconds")
    left, right = _x_range(plot)
    return left <= float(x[0]) and right >= float(x[-1])


@pytest.mark.gui
@_needs_qt
def test_reset_view_returns_both_plots_to_the_whole_trace(qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.trace_dock import RESET_VIEW_TEXT, TraceDock

    smd = read_smd(FIXTURE)
    trace = trace_from_smd(smd.raw, 0, frame_time=0.1)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(900, 640)
        dock.widget.show()
        qtbot.waitExposed(dock.widget)
        button = dock.reset_view_button
        assert button.text() == "Reset view" and button.toolTip() == RESET_VIEW_TEXT
        # It takes no keyboard focus, so Space and the arrows stay curation keys.
        assert button.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus
        button.click()  # nothing to reset yet: it does nothing

        dock.set_trace(trace)
        qtbot.wait(10)
        for plot in (dock.intensity_plot, dock.fret_plot):
            assert _shows_whole_trace(plot, trace)

        # A stray wheel zoom on the FRET plot, in time and in E, and one on the intensity.
        dock.fret_plot.getViewBox().scaleBy(x=0.2, y=0.5)
        dock.intensity_plot.getViewBox().scaleBy(y=0.1)
        for plot in (dock.intensity_plot, dock.fret_plot):
            assert not _shows_whole_trace(plot, trace)

        button.click()
        qtbot.wait(10)
        for plot in (dock.intensity_plot, dock.fret_plot):
            assert _shows_whole_trace(plot, trace)
        assert dock.fret_plot.getViewBox().viewRange()[1] == pytest.approx([0.0, 1.0])
        low, high = dock.intensity_plot.getViewBox().viewRange()[1]
        assert low <= float(np.nanmin(trace.donor)) and high >= float(np.nanmax(trace.total))


@pytest.mark.gui
@_needs_qt
def test_reset_view_restores_every_plot_after_a_drag(qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.trace_dock import TraceDock

    smd = read_smd(FIXTURE)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(900, 640)
        with qtbot.waitExposed(dock.widget):
            dock.widget.show()
        dock.set_trace(trace_from_smd(smd.raw, 0, frame_time=0.1))
        plots = {
            "intensity": dock.intensity_plot,
            "intensity histogram": dock.intensity_histogram,
            "FRET": dock.fret_plot,
            "E histogram": dock.fret_histogram,
            "cross-correlation": dock.crosscorr_plot,
        }

        def settled() -> dict[str, list]:
            """The ranges of every plot, once two more paints in a row leave them as they are.

            An axis takes the width of its values when it is painted. That can change the size of
            the plots, and the margin of an automatic range depends on that size in pixels. So a
            range read earlier depends on the default font (#2422).
            """
            readings: list[dict[str, list]] = []
            for _ in range(20):
                dock.graphics.grab()
                qtbot.wait(10)
                readings.append({name: p.getViewBox().viewRange() for name, p in plots.items()})
                if len(readings) > 2 and readings[-1] == readings[-2] == readings[-3]:
                    return readings[-1]
            pytest.fail(f"the ranges still change after 20 paints: {readings[-2:]}")

        def moved(plot, shown) -> list[float]:
            """How far the plot's x and y ranges are from ``shown``, in parts of their spans."""
            return [
                max(abs(low - low0), abs(high - high0)) / (high0 - low0)
                for (low, high), (low0, high0) in zip(
                    plot.getViewBox().viewRange(), shown, strict=True
                )
            ]

        shown = settled()
        for name, plot in plots.items():
            view = dock.graphics
            box = view.mapFromScene(plot.getViewBox().sceneBoundingRect()).boundingRect()
            # Far enough that the first move passes pyqtgraph's 5 px drag threshold: the scene
            # may drop the later ones, which come faster than its rate limit.
            start = QtCore.QPointF(box.x() + 0.2 * box.width(), box.y() + 0.2 * box.height())
            _drag(view, start, start + QtCore.QPointF(0.6 * box.width(), 0.6 * box.height()))
            qtbot.wait(10)
            # The drag panned this plot along both of its axes.
            assert min(moved(plot, shown[name])) > 0.4, name

            dock.reset_view_button.click()
            settled()
            # Not equal to the last digit: the plots can settle at a slightly different size.
            for other in plots:
                assert max(moved(plots[other], shown[other])) < 0.1, (name, other)


@pytest.mark.gui
@_needs_qt
def test_a_new_molecule_shows_its_whole_trace_unless_keep_zoom_is_on(qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.trace_dock import KEEP_ZOOM_TEXT, TraceDock

    smd = read_smd(FIXTURE)
    first, second, third = (trace_from_smd(smd.raw, m, frame_time=0.1) for m in (0, 1, 2))
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(900, 640)
        dock.widget.show()
        qtbot.waitExposed(dock.widget)
        box = dock.keep_zoom_checkbox
        assert box.text() == "Keep zoom" and box.toolTip() == KEEP_ZOOM_TEXT
        assert box.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus
        assert not dock.keep_zoom and not box.isChecked()  # off by default

        dock.set_trace(first)
        dock.fret_plot.getViewBox().scaleBy(x=0.2)
        dock.set_trace(second)
        qtbot.wait(10)
        for plot in (dock.intensity_plot, dock.fret_plot):
            assert _shows_whole_trace(plot, second)

        box.click()  # a click turns it on
        assert dock.keep_zoom
        dock.fret_plot.getViewBox().scaleBy(x=0.2)
        zoomed = _x_range(dock.intensity_plot)
        dock.set_trace(third)
        qtbot.wait(10)
        assert _x_range(dock.intensity_plot) == pytest.approx(zoomed)
        assert not _shows_whole_trace(dock.intensity_plot, third)

        dock.set_keep_zoom(False)  # a call moves the box too
        assert not box.isChecked() and not dock.keep_zoom


@pytest.mark.gui
@_needs_qt
def test_unequal_time_ranges_put_time_values_on_both_plots(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    smd = read_smd(FIXTURE)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace_from_smd(smd.raw, 0, frame_time=0.1))
        intensity_axis = dock.intensity_plot.getAxis("bottom")
        fret_axis = dock.fret_plot.getAxis("bottom")

        # Equal ranges: the FRET plot's axis below serves both, as before.
        assert _x_range(dock.intensity_plot) == pytest.approx(_x_range(dock.fret_plot))
        assert not dock.intensity_time_values
        assert not intensity_axis.style["showValues"] and fret_axis.style["showValues"]

        # The intensity plot moves while the FRET plot does not follow: the ranges differ.
        fret_view = dock.fret_plot.getViewBox()
        fret_view.blockLink(True)
        try:
            dock.intensity_plot.setXRange(20.0, 60.0, padding=0)
        finally:
            fret_view.blockLink(False)
        assert _x_range(dock.intensity_plot) != pytest.approx(_x_range(dock.fret_plot))
        assert dock.intensity_time_values
        assert intensity_axis.style["showValues"] and fret_axis.style["showValues"]

        dock.reset_view()  # equal again: the values go back to the plot below
        assert _x_range(dock.intensity_plot) == pytest.approx(_x_range(dock.fret_plot))
        assert not dock.intensity_time_values and not intensity_axis.style["showValues"]


@pytest.mark.gui
@_needs_qt
def test_pixel_aligned_plots_with_unequal_ranges_label_both_time_axes(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    smd = read_smd(FIXTURE)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(900, 640)
        dock.widget.show()
        qtbot.waitExposed(dock.widget)
        dock.set_trace(trace_from_smd(smd.raw, 0, frame_time=0.1))
        qtbot.wait(10)
        # Shown, the x-link lines the plots up by pixels; left axes of different widths
        # then give the two plots different time ranges, and the top plot its own values.
        widths = {plot.getAxis("left").width() for plot in (dock.intensity_plot, dock.fret_plot)}
        unequal = _x_range(dock.intensity_plot) != pytest.approx(_x_range(dock.fret_plot))
        assert unequal == (len(widths) == 2)
        assert dock.intensity_time_values == unequal
        assert dock.intensity_plot.getAxis("bottom").style["showValues"] == unequal


@pytest.mark.gui
@_needs_qt
def test_e_after_the_window_is_muted_and_does_not_set_the_y_range(qtbot) -> None:
    """#1959: after a bleach, E is drawn faint and only the window's E sets the auto range."""
    from tether.gui.trace_dock import TraceDock

    # Ten frames of E about 0.5, then ten bleached frames whose E is a wild ratio of noise.
    donor = np.concatenate([np.full(10, 500.0), [3.0, -2.0, 1.0, -4.0, 2.0] * 2])
    acceptor = np.concatenate([np.full(10, 500.0), [-2.9, 2.2, -0.8, 4.1, -1.9] * 2])
    trace = TraceView(donor=donor, acceptor=acceptor, frame_time=0.1, analysis_window=(0, 10))
    assert np.nanmax(np.abs(trace.apparent_e[10:])) > 5  # the spikes this is about
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        # The whole E stays on the faint layer; the full-contrast layer stops at the window.
        np.testing.assert_allclose(dock.fret_curve.getData()[1], trace.apparent_e)
        assert dock.fret_curve.opacity() < 0.5
        assert dock.fret_window_curve.opacity() == 1.0
        _, inside = dock.fret_window_curve.getData()
        np.testing.assert_allclose(inside[:10], trace.apparent_e[:10])
        assert np.isnan(inside[10:]).all()
        assert dock.fret_window_curve.opts["connect"] == "finite"
        # The default view is still 0-1, and an auto range reads only the window's E.
        assert tuple(dock.fret_plot.viewRange()[1]) == pytest.approx((0.0, 1.0))
        view = dock.fret_plot.getViewBox()
        assert dock.fret_curve not in view.addedItems
        view.autoRange(padding=0)
        low, high = view.viewRange()[1]
        assert low >= -1.0 and high <= 2.0  # around 0.5, not out at the spikes of +-40

        # With no window the full-contrast layer draws the whole trace.
        dock.set_analysis_window(None)
        np.testing.assert_allclose(dock.fret_window_curve.getData()[1], trace.apparent_e)
        dock.clear()
        xdata, _ = dock.fret_window_curve.getData()
        assert xdata is None or len(xdata) == 0


# --- the idealized path is easy to see (#1972) ---------------------------------


def test_state_levels_are_the_distinct_finite_levels_of_a_path() -> None:
    from tether.gui.trace_dock import state_levels

    path = np.array([np.nan, 0.7, 0.3, 0.3, 0.7, 0.5, np.nan])
    np.testing.assert_allclose(state_levels(path), [0.3, 0.5, 0.7])
    assert state_levels(None).size == 0
    assert state_levels(np.full(4, np.nan)).size == 0


@pytest.mark.gui
@_needs_qt
def test_the_idealized_path_is_drawn_above_and_wider_than_e(qtbot) -> None:
    from pyqtgraph.Qt import QtGui

    from tether.gui.trace_dock import IDEALIZED_PATH_WIDTH, TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(TraceView(donor=np.ones(6), acceptor=np.ones(6)))
        dock.set_idealization(np.array([0.3, 0.3, 0.3, 0.7, 0.7, 0.7]))
        path_pen = QtGui.QPen(dock.idealization_curve.opts["pen"])
        e_pen = QtGui.QPen(dock.fret_curve.opts["pen"])
        assert path_pen.widthF() == IDEALIZED_PATH_WIDTH > e_pen.widthF()
        assert path_pen.color().name() != e_pen.color().name()
        assert dock.idealization_curve.zValue() > dock.fret_curve.zValue()


@pytest.mark.gui
@_needs_qt
def test_the_fret_panel_names_the_model_only_while_its_path_is_drawn(qtbot) -> None:
    from tether.gui.trace_dock import IDEALIZATION_HIDDEN_TEXT, TraceDock

    trace = TraceView(donor=np.ones(6), acceptor=np.ones(6), correction=(0.1, 1.0))
    path = np.array([0.3, 0.3, 0.3, 0.7, 0.7, 0.7])
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        assert dock.fret_note is None
        dock.set_idealization(path, "a<b> & c")  # an imported model can have any name
        assert dock.fret_note == "Idealized path: a<b> & c"
        assert dock._fret_note.isVisible()
        assert dock._fret_note.item.toPlainText() == dock.fret_note
        # A redraw keeps the label, and it goes and comes with the line.
        dock.set_time_mode("frames")
        assert dock.fret_note == "Idealized path: a<b> & c"
        dock.set_idealization_shown(False)
        assert dock.fret_note is None and not dock._fret_note.isVisible()
        dock.set_idealization_shown(True)
        assert dock.fret_note == "Idealized path: a<b> & c"
        dock.set_corrected_refusal(None)
        dock.set_efficiency("corrected")
        assert dock.fret_note == IDEALIZATION_HIDDEN_TEXT
        dock.set_efficiency("apparent")
        assert dock.fret_note == "Idealized path: a<b> & c"
        dock.set_idealization(np.full(6, np.nan), "empty")  # nothing drawn, nothing named
        assert dock.fret_note is None
        dock.set_idealization(path, "vbconhmm")
        dock.set_trace(trace)  # the next molecule starts with no path and no label
        assert dock.fret_note is None


@pytest.mark.gui
@_needs_qt
def test_the_model_label_keeps_the_no_correction_warning(qtbot) -> None:
    from tether.gui.trace_dock import NO_CORRECTION_TEXT, TraceDock

    trace = TraceView(donor=np.ones(6), acceptor=np.ones(6))  # no valid correction
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_corrected_refusal(None)
        dock.set_efficiency("corrected")
        dock.set_trace(trace)
        assert dock.fret_note == NO_CORRECTION_TEXT
        # The path was fitted on apparent E, which this molecule shows: both facts are said.
        dock.set_idealization(np.full(6, 0.5), "vbconhmm")
        assert dock.idealization_curve.isVisible()
        assert dock.fret_note == f"{NO_CORRECTION_TEXT}\nIdealized path: vbconhmm"
        assert dock._fret_note.item.toPlainText() == dock.fret_note
        dock.set_time_mode("frames")  # a redraw does not repeat a line
        assert dock.fret_note == f"{NO_CORRECTION_TEXT}\nIdealized path: vbconhmm"
        dock.set_idealization_shown(False)
        assert dock.fret_note == NO_CORRECTION_TEXT


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("theme_name", theme.THEME_NAMES)
@pytest.mark.parametrize("lines", [1, 2])
def test_the_fret_note_is_readable_and_hides_no_line(qtbot, theme_name, lines) -> None:
    """#2159, #2313: in each theme the note stands out from all that is around its letters,
    and it covers no part of the trace or of the path."""
    from pyqtgraph.Qt import QtGui

    from tether.gui.trace_dock import TraceDock

    # E swings between 0.7 and 1.0, so the trace and the path fill the top of the panel.
    high = np.tile([0.7, 1.0, 0.85, 0.95], 30)
    trace = TraceView(donor=1000 * (1 - high), acceptor=1000 * high)
    active = theme.theme(theme_name)
    text = active.color("text")
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.apply_theme(active)
        dock.widget.resize(900, 700)
        dock.set_corrected_refusal(None)
        dock.set_efficiency("corrected" if lines == 2 else "apparent")
        dock.set_trace(trace)
        narrowest = dock.widget.minimumSizeHint().width()
        dock.set_idealization(high, "vbconhmm", left_out_by="ebhmm" if lines == 2 else None)
        dock.widget.show()
        assert len(dock.fret_note.split("\n")) == lines
        assert dock.widget.minimumSizeHint().width() == narrowest

        note = dock._fret_note.item
        note_box = note.mapRectToScene(note.boundingRect())
        panel = dock._fret_plot.sceneBoundingRect().united(note_box)
        area = dock.graphics.mapFromScene(panel).boundingRect()

        def picture(*, with_lines: bool, with_note: bool) -> np.ndarray:
            """The colours of the FRET panel, each as one number."""
            for curve in (dock.fret_curve, dock.fret_window_curve, dock.idealization_curve):
                curve.setVisible(with_lines)
            note.setVisible(with_note)
            image = dock.graphics.grab(area).toImage()
            image = image.convertToFormat(QtGui.QImage.Format.Format_RGB32)
            pixels = np.frombuffer(image.constBits(), dtype=np.uint32) & 0xFFFFFF
            return pixels.reshape(image.height(), image.width())

        def contrast(pixels: np.ndarray, colour: str) -> np.ndarray:
            values, where = np.unique(pixels, return_inverse=True)
            ratios = [theme.contrast_ratio(f"#{value:06x}", colour) for value in values]
            return np.array(ratios)[where].reshape(pixels.shape)

        empty = picture(with_lines=False, with_note=False)
        plain = picture(with_lines=False, with_note=True)
        bare = picture(with_lines=True, with_note=False)
        shown = picture(with_lines=True, with_note=True)

        # The letters without their soft rims, and each pixel that touches one.
        letters = plain != empty
        solid = letters & (contrast(plain, text) < contrast(plain, active.color("plot-background")))
        assert solid.sum() > 50
        near = np.zeros_like(solid)
        rows, columns = np.nonzero(solid)
        for down, right in np.ndindex(3, 3):
            near[rows + down - 1, columns + right - 1] = True
        assert contrast(shown[near & ~letters], text).min() >= 4.5

        line = bare != empty
        assert line.sum() > 50
        assert (shown[line] == bare[line]).all()


@pytest.mark.gui
@_needs_qt
def test_the_fret_note_has_its_own_strip_above_the_plot(qtbot) -> None:
    """#2313: the strip has the height of the note, the note stays at the plot's left edge,
    and the two E axes stay level."""
    from tether.gui.trace_dock import TraceDock

    high = np.full(50, 0.9)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(900, 700)
        dock.set_corrected_refusal(None)
        dock.set_trace(TraceView(donor=1000 * (1 - high), acceptor=1000 * high))
        dock.widget.show()

        def boxes(lines: int):
            """The boxes of the intensity panel and of the E plot, with the note between."""
            assert len((dock.fret_note or "").splitlines()) == lines
            dock.graphics.grab()  # an axis takes the width of its values when it is drawn
            for layout in (dock._fret_plot.layout, dock.graphics.ci.layout):
                layout.activate()
            views = (dock._fret_plot.getViewBox(), dock._fret_hist.getViewBox())
            plot, histogram = (view.sceneBoundingRect() for view in views)
            assert histogram.top() == pytest.approx(plot.top())
            assert histogram.bottom() == pytest.approx(plot.bottom())
            above = dock._intensity_plot.sceneBoundingRect()
            if lines:
                item = dock._fret_note.item
                note = item.mapRectToScene(item.boundingRect())
                assert above.bottom() <= note.top()
                assert note.bottom() == pytest.approx(plot.top(), abs=2)
                assert note.left() == pytest.approx(plot.left(), abs=2)
            return above, plot

        without_note = boxes(0)
        dock.set_efficiency("corrected")
        dock.set_idealization(high, "vbconhmm")
        boxes(2)
        dock.set_efficiency("apparent")  # from two lines to one
        _, plot = boxes(1)
        # The axis gets wider with its values, and moves the plot. A long value, because the
        # axis keeps room for short ones, and how many digits fit depends on the font.
        axis = dock._fret_plot.getAxis("left")
        axis.setTicks([[(0.5, "a long axis value")]])
        _, moved = boxes(1)
        assert moved.left() > plot.left() + 2
        axis.setTicks(None)
        boxes(1)
        dock.set_idealization_shown(False)
        assert boxes(0)[1].height() == pytest.approx(without_note[1].height())


@pytest.mark.gui
@_needs_qt
def test_a_note_wider_than_the_panel_takes_more_lines(qtbot) -> None:
    """#2224: the note of an older fit names two models, and shows both whole in a narrow
    window, with no part of it over a plot."""
    from tether.gui.trace_dock import TraceDock

    old, new = "a long name of a condition_vbconhmm", "a long name of a condition_vbconhmm_2"
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(TraceView(donor=np.ones(50), acceptor=np.ones(50)))
        dock.set_idealization(np.full(50, 0.5), old, left_out_by=new)
        assert dock.fret_note == f"Idealized path: {old} (older fit; {new} left this molecule out)"
        dock.widget.show()
        item = dock._fret_note.item

        def height(width: int) -> float:
            """The height of the note in a window of ``width``, where it is whole."""
            dock.widget.resize(width, 700)
            dock.graphics.grab()
            for layout in (dock._fret_plot.layout, dock.graphics.ci.layout):
                layout.activate()
            note = item.mapRectToScene(item.boundingRect())
            assert note.right() <= dock.graphics.sceneRect().right() + 1
            assert dock._intensity_plot.sceneBoundingRect().bottom() <= note.top()
            plot = dock._fret_plot.getViewBox().sceneBoundingRect()
            assert note.bottom() == pytest.approx(plot.top(), abs=2)
            return note.height()

        one_line = height(2400)
        assert height(dock.widget.minimumSizeHint().width()) > 1.5 * one_line
        assert height(2400) == pytest.approx(one_line)

        dock.clear_idealization()
        assert dock.fret_note is None
        dock.set_idealization(np.full(50, 0.5), new)  # the next path is from the latest fit
        assert dock.fret_note == f"Idealized path: {new}"


_DOCK_BEFORE_THE_STYLE = """
import faulthandler, os
import numpy as np
from pyqtgraph.Qt import QtWidgets
from tether.gui import theme
from tether.gui.trace_dock import TraceDock, TraceView

faulthandler.enable()
app = QtWidgets.QApplication([])
dock = TraceDock()
dock.widget.show()
dock.set_trace(TraceView(donor=np.ones(50), acceptor=np.ones(50)))
dock.graphics.grab()
layout = dock.graphics.ci.layout
for _ in range(50):  # until Qt has laid the plots out
    app.processEvents()
    if layout.isActivated():
        break
print("laid out", layout.isActivated(), flush=True)
theme.install(app)  # deletes the style that the plots were laid out with
app.processEvents()
print("gaps", layout.horizontalSpacing(), layout.verticalSpacing(), flush=True)
os._exit(0)
"""


@pytest.mark.gui
@_needs_qt
def test_a_dock_made_before_the_application_style_survives_the_style() -> None:
    """#2313: the dock reads no gap from a style that Qt has deleted. The read ended the
    process, so the check runs in one of its own."""
    out = subprocess.run(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", _DOCK_BEFORE_THE_STYLE],
        capture_output=True,
        text=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == ["laid out True", "gaps 6.0 6.0"]


@pytest.mark.gui
@_needs_qt
def test_the_e_histogram_marks_each_state_of_the_fit(qtbot) -> None:
    from pyqtgraph.Qt import QtGui

    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    trace = TraceView(donor=np.ones(8), acceptor=np.ones(8))
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        # A molecule with no fit draws no marker.
        assert dock.state_marker_levels == ()
        dock.set_idealization(np.array([np.nan, 0.2, 0.2, 0.55, 0.9, 0.9, 0.55, np.nan]))
        assert dock.state_marker_levels == pytest.approx((0.2, 0.55, 0.9))
        for marker in dock.state_markers:
            assert marker in dock.fret_histogram.items  # on the E histogram, not the trace
            assert marker.angle == 0  # a horizontal line at the state's E level
            colour = QtGui.QPen(marker.pen).color().name()
            assert colour == theme.current().trace("idealized")
        # A path with fewer states redraws the markers; a cleared fit draws none.
        dock.set_idealization(np.full(8, 0.4))
        assert dock.state_marker_levels == pytest.approx((0.4,))
        dock.clear_idealization()
        assert dock.state_marker_levels == ()
        # A new molecule starts with no marker, and so does an emptied dock.
        dock.set_idealization(np.full(8, 0.4))
        dock.set_trace(trace)
        assert dock.state_marker_levels == ()
        dock.set_idealization(np.full(8, 0.4))
        dock.clear()
        assert dock.state_marker_levels == ()


@pytest.mark.gui
@_needs_qt
def test_the_markers_follow_the_window_edits_of_the_drawn_path(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(TraceView(donor=np.ones(6), acceptor=np.ones(6)))
        dock.set_idealization(np.array([0.2, 0.2, 0.5, 0.5, 0.8, 0.8]))
        assert dock.state_marker_levels == pytest.approx((0.2, 0.5, 0.8))
        # A narrower window draws the path inside it only, so only its levels are marked.
        dock.set_analysis_window((2, 4))
        assert dock.state_marker_levels == pytest.approx((0.5,))


@pytest.mark.gui
@_needs_qt
def test_hiding_the_idealized_path_hides_its_markers_and_keeps_it(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    a = TraceView(donor=np.ones(4), acceptor=np.ones(4))
    path = np.array([0.3, 0.3, 0.7, 0.7])
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(a)
        dock.set_idealization(path)
        assert dock.idealization_shown
        assert dock.toggle_idealization() is False
        assert not dock.idealization_shown
        assert not dock.idealization_curve.isVisible()
        assert dock.state_marker_levels == ()
        np.testing.assert_allclose(dock.idealized_path, path)  # the path is kept
        # The choice holds for the next molecule's path.
        dock.set_trace(a)
        dock.set_idealization(path)
        assert not dock.idealization_curve.isVisible()
        assert dock.toggle_idealization() is True
        assert dock.idealization_curve.isVisible()
        assert dock.state_marker_levels == pytest.approx((0.3, 0.7))


@pytest.mark.gui
@_needs_qt
def test_the_markers_change_colour_with_the_theme(qtbot) -> None:
    from pyqtgraph.Qt import QtGui

    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(TraceView(donor=np.ones(4), acceptor=np.ones(4)))
        dock.set_idealization(np.array([0.3, 0.3, 0.7, 0.7]))
        for name in theme.THEME_NAMES:
            active = theme.theme(name)
            dock.apply_theme(active)
            for marker in dock.state_markers:
                assert QtGui.QPen(marker.pen).color().name() == active.trace("idealized")


# --- View options: the optional parts can be hidden (#1960) ----------------------------------


def _layout_holds(dock, plot) -> bool:
    return plot in dock.graphics.ci.items


@pytest.mark.gui
@_needs_qt
def test_view_options_lists_every_optional_part_and_shows_them_all_by_default(qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.trace_dock import TRACE_PART_LABELS, TRACE_PARTS, VIEW_OPTIONS_TEXT, TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        button = dock.view_options_button
        assert button.text() == "View options" and button.toolTip() == VIEW_OPTIONS_TEXT
        assert button.menu() is dock.view_options_menu
        # It takes no focus, so Space stays the accept key of curation.
        assert button.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus
        actions = dock.view_options_menu.actions()
        assert [a.text() for a in actions] == [
            "Cross-correlation",
            "Intensity histogram",
            "E histogram",
        ]
        assert [TRACE_PART_LABELS[p] for p in TRACE_PARTS] == [a.text() for a in actions]
        # The default shows what was shown before the menu existed.
        assert all(a.isCheckable() and a.isChecked() for a in actions)
        assert dock.hidden_parts == frozenset()
        for plot in (dock.crosscorr_plot, dock.intensity_histogram, dock.fret_histogram):
            assert _layout_holds(dock, plot)
        with pytest.raises(ValueError, match="part must be one of"):
            dock.set_part_shown("legend", False)  # type: ignore[arg-type]


@pytest.mark.gui
@_needs_qt
def test_a_hidden_part_gives_its_area_to_the_traces_and_comes_back(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.widget.resize(900, 700)
        dock.widget.show()
        qtbot.waitExposed(dock.widget)
        dock.set_trace(TraceView(donor=np.arange(80.0) + 1, acceptor=np.arange(80.0)[::-1] + 1))

        def size(plot):
            dock.graphics.ci.layout.activate()
            return plot.geometry().width(), plot.geometry().height()

        width, height = size(dock.fret_plot)
        told: list[frozenset[str]] = []
        dock.connect_hidden_parts(told.append)

        dock.part_action("crosscorr").trigger()  # a click: the shell is told to store it
        assert told == [frozenset({"crosscorr"})] and not dock.part_shown("crosscorr")
        assert not _layout_holds(dock, dock.crosscorr_plot)
        assert size(dock.fret_plot)[1] > height  # the time plots take the freed rows

        dock.part_action("intensity_histogram").trigger()
        dock.part_action("fret_histogram").trigger()
        assert told[-1] == frozenset({"crosscorr", "intensity_histogram", "fret_histogram"})
        assert not _layout_holds(dock, dock.intensity_histogram)
        assert not _layout_holds(dock, dock.fret_histogram)
        assert size(dock.fret_plot)[0] > width  # and the freed column
        assert size(dock.intensity_plot)[0] > width

        # Shown again, each part is back in its cell, drawn for the shown trace.
        dock.part_action("crosscorr").trigger()
        dock.part_action("intensity_histogram").trigger()
        dock.part_action("fret_histogram").trigger()
        assert told[-1] == frozenset() and dock.hidden_parts == frozenset()
        cells = dock.graphics.ci.items
        assert cells[dock.crosscorr_plot] == [(2, 0)]
        assert cells[dock.intensity_histogram] == [(0, 1)]
        assert cells[dock.fret_histogram] == [(1, 1)]
        assert dock.crosscorr is not None and len(dock.crosscorr_curve.getData()[0]) > 0
        assert dock.fret_histogram_bars is not None and dock.intensity_histogram_bars is not None
        assert size(dock.fret_plot) == pytest.approx((width, height), abs=2.0)


@pytest.mark.gui
@_needs_qt
def test_a_hidden_part_is_not_computed_when_a_molecule_is_selected(qtbot, monkeypatch) -> None:
    import tether.gui.trace_dock as trace_dock
    from tether.gui.trace_dock import TraceDock

    crosscorr_calls: list[int] = []
    real_crosscorr = trace_dock.cross_correlation

    def counting_crosscorr(donor, acceptor, **kwargs):
        crosscorr_calls.append(len(donor))
        return real_crosscorr(donor, acceptor, **kwargs)

    hist_calls: list[int] = []
    real_hist = trace_dock._marginal_histogram

    def counting_hist(values, *args):
        hist_calls.append(len(values))
        return real_hist(values, *args)

    monkeypatch.setattr(trace_dock, "cross_correlation", counting_crosscorr)
    monkeypatch.setattr(trace_dock, "_marginal_histogram", counting_hist)
    trace = TraceView(donor=np.arange(80.0) + 1, acceptor=np.arange(80.0)[::-1] + 1)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace)
        assert crosscorr_calls == [80] and hist_calls  # shown: both computed
        dock.set_hidden_parts(["crosscorr", "intensity_histogram", "fret_histogram"])
        assert dock.crosscorr is None and dock.crosscorr_message is None
        assert len(dock.crosscorr_curve.getData()[0] or []) == 0
        assert dock.intensity_histogram_bars is None and dock.fret_histogram_bars is None
        crosscorr_calls.clear()
        hist_calls.clear()

        dock.set_trace(TraceView(donor=np.arange(60.0) + 1, acceptor=np.arange(60.0)[::-1] + 1))
        dock.set_intensity_mode("relative")
        assert crosscorr_calls == [] and hist_calls == []  # hidden: neither is computed

        # Showing the cross-correlation computes it for the molecule now shown.
        dock.set_part_shown("crosscorr", True)
        assert crosscorr_calls == [60] and dock.crosscorr is not None
        assert hist_calls == []
        dock.set_part_shown("fret_histogram", True)
        assert hist_calls == [60] and dock.fret_histogram_bars is not None
        assert dock.intensity_histogram_bars is None


@pytest.mark.gui
@_needs_qt
def test_setting_the_hidden_parts_is_a_call_that_tells_nobody(qtbot) -> None:
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        told: list[frozenset[str]] = []
        dock.connect_hidden_parts(told.append)
        dock.set_hidden_parts({"fret_histogram"})
        assert told == []
        assert dock.hidden_parts == frozenset({"fret_histogram"})
        assert not dock.part_action("fret_histogram").isChecked()
        assert dock.part_action("crosscorr").isChecked()
        with pytest.raises(ValueError, match="part must be one of"):
            dock.set_hidden_parts({"fret_histogram", "movie"})  # type: ignore[arg-type]
        assert dock.hidden_parts == frozenset({"fret_histogram"})  # nothing changed


@pytest.mark.gui
@_needs_qt
def test_a_part_shown_again_takes_the_theme_chosen_while_it_was_hidden(qtbot) -> None:
    # Codex on PR 2050: a theme change reaches only the plots in the grid, so a part hidden
    # across one must take the current theme when it comes back.
    from pyqtgraph.Qt import QtGui

    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    names = list(theme.THEME_NAMES)
    first = theme.theme(names[0])
    axis_colour = first.color("plot-axis")
    second = next(t for t in map(theme.theme, names[1:]) if t.color("plot-axis") != axis_colour)
    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.apply_theme(first)
        dock.set_hidden_parts(["crosscorr", "fret_histogram"])
        dock.apply_theme(second)
        dock.set_hidden_parts([])
        for plot in (dock.crosscorr_plot, dock.fret_histogram):
            axis = plot.getAxis("bottom")
            assert QtGui.QPen(axis.pen()).color() == QtGui.QColor(second.color("plot-axis"))


@pytest.mark.gui
@_needs_qt
def test_every_grid_is_drawn_behind_what_its_plot_shows(qtbot) -> None:
    # #2135: the axes draw the grid, and pyqtgraph puts them over the curves, so a grid line
    # cut a trace into dashes. The scene lists its items in drawing order, topmost first.
    from pyqtgraph.Qt import QtGui

    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        dock.set_trace(trace_from_smd(read_smd(FIXTURE).raw, 0, frame_time=0.1))

        def check(grid_colour: str) -> None:
            order = {item: i for i, item in enumerate(dock.graphics.scene().items())}
            for plot in (dock.intensity_plot, dock.fret_plot, dock.crosscorr_plot):
                axes = [plot.getAxis(name) for name in ("left", "bottom", "top", "right")]
                assert plot.items
                assert max(order[i] for i in plot.items) < min(order[a] for a in axes)
                for axis in axes[:2]:
                    assert axis.grid is not False
                    assert QtGui.QPen(axis.tickPen()).color() == QtGui.QColor(grid_colour)

        check(theme.current().color("plot-grid"))
        for name in theme.THEME_NAMES:
            dock.apply_theme(theme.theme(name))
            dock.toggle_grid()
            assert dock.crosscorr_plot.getAxis("left").grid is False
            dock.toggle_grid()
            check(theme.theme(name).color("plot-grid"))


def _press_grid_key(qtbot, dock) -> None:
    """Press **G** on the dock, through the curation keys the shell gives it."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import CurationController, CurationEventFilter, CurationHandlers

    keys = CurationEventFilter(CurationController(CurationHandlers(grid=dock.toggle_grid)))
    dock.widget.installEventFilter(keys.qobject)
    try:
        qtbot.keyClick(dock.widget, QtCore.Qt.Key.Key_G)
    finally:
        dock.widget.removeEventFilter(keys.qobject)


def _grid_pens(dock) -> set[tuple[int | bool, str]]:
    """Each (opacity, colour) the left and bottom axes draw the dock's grids with."""
    from pyqtgraph.Qt import QtGui

    return {
        (axis.grid, QtGui.QPen(axis.tickPen()).color().name())
        for plot in (dock.intensity_plot, dock.fret_plot, dock.crosscorr_plot)
        for axis in (plot.getAxis("left"), plot.getAxis("bottom"))
    }


@pytest.mark.gui
@_needs_qt
def test_the_grid_key_brings_the_grid_back_as_the_theme_draws_it(qtbot) -> None:
    # #2139: the grid came back at a fifth of the theme's opacity.
    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        for name in theme.THEME_NAMES:
            active = theme.theme(name)
            dock.apply_theme(active)
            as_themed = {(255, active.color("plot-grid"))}
            assert _grid_pens(dock) == as_themed
            for _ in range(2):
                _press_grid_key(qtbot, dock)
                assert not dock.grid_visible
                # With no grid the same pen draws the tick marks, in the axis colour.
                assert _grid_pens(dock) == {(False, active.color("plot-axis"))}
                _press_grid_key(qtbot, dock)
                assert dock.grid_visible
                assert _grid_pens(dock) == as_themed


@pytest.mark.gui
@_needs_qt
def test_a_grid_shown_again_takes_the_theme_chosen_while_it_was_hidden(qtbot) -> None:
    # #2139: it came back faint, and in the axis colour instead of the grid's own.
    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        for name in theme.THEME_NAMES:
            active = theme.theme(name)
            _press_grid_key(qtbot, dock)
            dock.apply_theme(active)
            _press_grid_key(qtbot, dock)
            assert _grid_pens(dock) == {(255, active.color("plot-grid"))}


@pytest.mark.gui
@_needs_qt
def test_the_plot_menu_brings_the_grid_back_as_the_theme_draws_it(qtbot) -> None:
    # Greptile on PR 2233: the Grid boxes of a plot's own menu show the grid without the G key.
    from pyqtgraph.Qt import QtGui

    from tether.gui import theme
    from tether.gui.trace_dock import TraceDock

    with TraceDock() as dock:
        qtbot.addWidget(dock.widget)
        ctrl, left = dock.fret_plot.ctrl, dock.fret_plot.getAxis("left")
        _press_grid_key(qtbot, dock)
        for active in map(theme.theme, theme.THEME_NAMES):
            ctrl.yGridCheck.setChecked(False)
            dock.apply_theme(active)
            ctrl.yGridCheck.setChecked(True)
            assert left.grid == 255
            assert QtGui.QPen(left.tickPen()).color().name() == active.color("plot-grid")
            assert dock.fret_plot.getAxis("bottom").grid is False  # its box is not checked


def _time_box_says(shell, reason: str) -> None:
    """The box **Time axis in seconds** is off, and its tooltip and description give ``reason``."""
    box = shell.trace_dock.time_checkbox
    assert not box.isEnabled() and not shell.trace_dock.seconds_available
    assert box.toolTip().replace("\n", " ") == reason == box.accessibleDescription()


@pytest.mark.gui
@_needs_qt
def test_the_seconds_box_says_why_it_is_off_until_the_frame_time_is_confirmed(
    section_shell,
) -> None:
    """#2625: no project, then no verified frame time, then a confirmed one, in one session."""
    from tether.gui.requirements import NO_PROJECT_TEXT
    from tether.gui.trace_dock import NO_FRAME_TIME_TEXT, NO_TRACE_TIME_TEXT

    shell = section_shell("prepare")
    dock, page = shell.trace_dock, shell.import_page
    box = dock.time_checkbox
    (time,) = page.frame_times
    for words in ("missing or not verified", "Open project", "Import dock of Prepare"):
        assert words in NO_FRAME_TIME_TEXT
    _time_box_says(shell, NO_FRAME_TIME_TEXT)
    assert page.give_frame_time(time.movie_id, 0.1)
    _time_box_says(shell, NO_FRAME_TIME_TEXT)  # given, not confirmed

    assert page.confirm_frame_time(time.movie_id)
    assert box.isEnabled() and box.isChecked() and dock.time_mode == "seconds"
    assert box.toolTip() == "" == box.accessibleDescription()

    dock.clear()  # as a filter that shows no molecule does
    _time_box_says(shell, NO_TRACE_TIME_TEXT)
    assert shell.close_project()
    _time_box_says(shell, NO_PROJECT_TEXT)


@pytest.mark.gui
@_needs_qt
def test_the_seconds_box_of_a_molecule_with_no_movie_names_no_step(section_shell, tmp_path) -> None:
    """A subset and an analysis-only import have no movie, so the Import dock cannot help."""
    from _gui_harness import build_project
    from tether.gui.trace_dock import NO_MOVIE_TIME_TEXT
    from tether.project.export import export_subset_tether

    subset = tmp_path / "subset.tether"
    export_subset_tether(build_project(tmp_path), subset)
    shell = section_shell("curate", project=subset)
    assert shell.trace_dock.trace.movie_id  # a subset keeps the id and leaves out the movie
    _time_box_says(shell, NO_MOVIE_TIME_TEXT)
    shell.trace_dock.set_trace(TraceView(donor=np.ones(5), acceptor=np.ones(5), movie_id=""))
    _time_box_says(shell, NO_MOVIE_TIME_TEXT)


@pytest.mark.gui
@_needs_qt
def test_the_seconds_box_keeps_the_focus_and_the_curation_keys(section_shell, qtbot) -> None:
    """The box still takes the focus and Space, and the other curation keys still act."""
    from pyqtgraph.Qt import QtCore

    shell = section_shell("prepare")
    page = shell.import_page
    (time,) = page.frame_times
    assert page.give_frame_time(time.movie_id, 0.1) and page.confirm_frame_time(time.movie_id)
    shell.set_section("curate")
    shell.show()
    box = shell.trace_dock.time_checkbox
    assert box.focusPolicy() != QtCore.Qt.FocusPolicy.NoFocus
    box.setFocus()
    assert shell.window.focusWidget() is box
    before = len(shell.controller.history)
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Space)  # Space toggles a focused box (#1884)
    assert not box.isChecked() and shell.trace_dock.time_mode == "frames"
    assert len(shell.controller.history) == before
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Backspace)  # reject
    assert len(shell.controller.history) == before + 1
