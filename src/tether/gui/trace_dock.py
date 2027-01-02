# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""pyqtgraph trace dock — the per-trace curation surface (PRD §7.3, Appendix C D1).

[`TraceDock`][] is the keyboard-driven per-trace viewer at the heart of the
FR-ROUNDTRIP browser: donor/acceptor/total intensity + the FRET time-series with
its marginal histograms. It is tMAVEN's per-trace viewer (Appendix C, **D1**)
reimagined as Tether's curation surface, so it keeps the familiar conventions —
**donor green / acceptor red / FRET blue** (the ``classic`` data colours of
[`tether.gui.theme`][], which also colours the plots for the light or dark theme
and redraws them when the theme changes), the FRET axis fixed to ``0–1``, the
x-axis in **seconds** (from the movie's verified frame time in the #911 record,
when it has one) with a **frame-index toggle**, an idealization **step
overlay** drawn over the FRET panel, and a per-trace donor–acceptor
**cross-correlation** panel (#363) — the curve
[`tether.analysis.crosscorr.cross_correlation`][] returns for the displayed trace,
on a lag axis in the same seconds or frames. A draggable **frame cursor** on the
two time-series panels marks one frame; the shell links it to the movie panel's
displayed frame (#366, [`tether.gui.roundtrip.FrameLink`][]).

**Apparent or corrected E** (#362). The FRET panel shows **apparent E** — the uncorrected
proximity ratio ``A / (D + A)`` (see [`tether.fret.apparent_fret`][]) — and its axis
reads ``"apparent E"``, unless the **Corrected E** checkbox chooses the corrected side. That
side is enabled only while the project's correction state allows the corrected view, from
CALIBRATION_APPROVED on ([`TraceDock.set_corrected_refusal`][]); the panel then shows the
molecule's corrected E ([`tether.fret.corrected_fret`][] with its applied α and γ,
[`TraceView.correction`][tether.gui.trace_dock.TraceView]) and its axis reads
``"corrected E"``. A molecule with no valid correction stays on apparent E, its axis reads
``"apparent E"``, and a note on the panel says so ([`NO_CORRECTION_TEXT`][]): never a blank
or a silently substituted value. The choice is a view: it writes nothing to the project.
The idealization **step overlay** is populated through [`TraceDock.set_idealization`][]:
the shell gives it the path the project stores for the shown molecule, on each selection and
when a whole-project fit ends (#625, #2132). It is cleared when a new trace is shown, so one
molecule's path never bleeds onto the next, and stays empty for a molecule with none. Its
states were fitted on apparent E, so it is hidden while the panel shows corrected E, and
the note says so ([`IDEALIZATION_HIDDEN_TEXT`][]). tMAVEN visual-parity
of this plot is verified with the M6 seven-plot gallery (§10), not in this PR.
Under the plots, the [`reject_reason`][tether.gui.trace_dock.TraceDock.reject_reason] row
shows the reason of the shown molecule's reject and lets the curator choose another (#1496,
[`tether.gui.reject_reason`][]). Under it, the [`tags`][tether.gui.trace_dock.TraceDock.tags] row
shows the free tags of the shown molecule, removes one on a click and adds one on ``Enter``
(#634, [`tether.gui.tags`][]).

**Segmentation** (#364). The dock shades the frames outside the stored analysis window on both
time-series panels, in a neutral grey ([`OUTSIDE_WINDOW_TEXT`][]), so the frames the analysis
reads stand out from the pre-window and post-bleach frames, as tMAVEN's three alpha-graded
segments do. A dotted line in each channel's colour marks that channel's first-bleach frame, as
the project's photobleach pass stores it in ``/molecules.bleach_frames``
([`TraceView.bleach_frames`][tether.gui.trace_dock.TraceView]). The calibration window keeps its
own mark, a band in the acceptor colour.

**Window by mouse** (#1956). The two edges of the analysis window can be dragged on both time
plots; the pointer changes over an edge. The edges snap to whole frames, keep at least one frame
between them and stop at the ends of the trace. While an edge moves, only the picture follows it;
the callbacks of [`TraceDock.connect_window_edge`][] hear the new frame once, when the button is
released, and ``Esc`` ends the drag at the earlier window. Where an edge and the frame cursor are
close together, the nearer one takes the drag. The plots' context menu has the same two edits,
**Start window here** and **End window here**, for the frame under the pointer. The dock writes
nothing itself: the shell stores the edge by the command that the window keys use.

**Muted E outside the window** (#1959). After both dyes bleach, E is a ratio of two values near
zero and the FRET panel fills with full-height spikes. So E is drawn in two layers: the whole
trace faint ([`TraceDock.fret_curve`][], at a low opacity), and the frames inside the analysis
window over it at full contrast ([`TraceDock.fret_window_curve`][]). Only the part inside the
window sets the FRET panel's auto range: the faint layer is added with ``ignoreBounds``, so an
auto-range of the panel never zooms out to the spikes. The default view stays ``0-1``
(PRD §7.3). It is a view: no stored E value changes.

**Calibration band** (#1958). The legend names the calibration window's band
(**Calibration window**), and the **Calibration band** box at the right end of the legend
hides and shows it
([`TraceDock.set_calibration_band_shown`][]); the shell stores that choice in the preferences
file. The band is hatched and has solid edges, so it differs from the analysis window's dashed
lines and grey shade by more than colour. A calibration window that covers the whole trace
draws no band, which would tint the whole plot and say nothing: the legend entry reads
**Calibration window: whole trace** instead. The choice is a view: it writes nothing to the
project.

**Intensity display** (#364). A **Relative / Normalized / ND-Raw** switch above the plots chooses
what the intensity panel draws ([`TraceView.intensity`][tether.gui.trace_dock.TraceView]):
**ND-Raw**, the default, the trace's intensities in a.u. with their total; **Relative**, each
channel's share of the frame's total, ``D / (D + A)`` and ``A / (D + A)``; **Normalized**, each
channel min–max scaled over the analysis window, as tMAVEN's ``normalize_minmax_ind`` scales it.
The FRET panel does not change with it. The **G** key shows or hides the grid
([`TraceDock.toggle_grid`][]). Both are views: they write nothing to the project.

**Legend** (#1955). A strip above the plots names the intensity curves, each with a swatch
at least as thick as its line ([`TraceDock.legend`][]). It sits outside every data area and
cannot be dragged, so it never covers a trace and never takes a drag meant for a plot.
The total's entry shows only while the total is drawn.

**Reset view** (#1957). A zoom or a pan of any plot is undone by the **Reset view** button
above the plots or its curation key (**Home** by default). It returns the time plots to the
whole trace, and the cross-correlation and the histograms to their full range (#2152,
[`TraceDock.reset_view`][]). Selecting another molecule does the same unless the
**Keep zoom** box is on. The intensity plot shows its own time-axis values whenever its time
range differs from the FRET plot's, so the top plot is never read off an axis that is not its own.

**Idealized path** (#1972). The step overlay is drawn above every E curve, wider than them
([`IDEALIZED_PATH_WIDTH`][]), in the theme's ``idealized`` token, which meets the 3 : 1
non-text contrast floor against the plot background in every theme and differs from the E
colour. The E histogram beside it draws one horizontal marker at each state level the drawn
path visits ([`state_levels`][], [`TraceDock.state_marker_levels`][]); a molecule with no
path draws none, and the markers hide whenever the path does. The overlay and its markers are
hidden and shown by [`TraceDock.set_idealization_shown`][] (the shell's curation key, **S**
by default); the path itself is kept, and the choice is a view that writes nothing. While a
path is drawn, a note at the top left of the FRET panel names the stored model it is from,
and the newer one that left the molecule out ([`idealized_path_text`][], #2132, #2224).

**View options** (#1960). The **View options** menu at the right end of the legend has a
check box for each optional part of the panel: **Cross-correlation**, **Intensity histogram**
and **E histogram** ([`TRACE_PARTS`][], [`TraceDock.set_part_shown`][]). A hidden part leaves
the plot grid, so the traces take its area, and it is not computed: a hidden cross-correlation
is not calculated when a molecule is selected, and a hidden histogram is not binned. Showing it
again computes it for the shown trace. Every part shows by default; the shell stores the choice
in the preferences file. The choice is a view: it writes nothing to the project.

**Lazy Qt import.** As in [`tether.gui.movie_panel`][], pyqtgraph and its Qt
binding are imported lazily inside [`TraceDock.__init__`][], so importing this
module (and using the Qt-free [`TraceView`][] value object) costs no Qt — the
pure trace/efficiency logic stays testable headless. Constructing a
[`TraceDock`][] needs a live ``QApplication`` (the embedding shell, ``qtbot``,
or ``pyqtgraph.mkQApp`` provides one).
"""

from __future__ import annotations

import functools
import html
import math
import weakref
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

from tether.gui import theme
from tether.services.curation import apparent_fret, corrected_fret, cross_correlation

if TYPE_CHECKING:
    # Type-only imports (never executed at runtime, so the module stays Qt-free to
    # import): give the accessors real pyqtgraph/Qt types for consumers/IDEs.
    from collections.abc import Callable, Iterable

    import pyqtgraph as pg
    from pyqtgraph.Qt import QtWidgets

    from tether.analysis.crosscorr import CrossCorrelation
    from tether.gui.reject_reason import RejectReasonPanel
    from tether.gui.tags import TagPanel

__all__ = [
    "ANALYSIS_WINDOW_TEXT",
    "CALIBRATION_BAND_TEXT",
    "CALIBRATION_WINDOW_TEXT",
    "DEFAULT_CROSSCORR_MAX_LAG",
    "END_WINDOW_TEXT",
    "IDEALIZATION_HIDDEN_TEXT",
    "IDEALIZED_PATH_WIDTH",
    "INTENSITY_MODE_LABELS",
    "KEEP_ZOOM_TEXT",
    "NO_CORRECTION_TEXT",
    "NO_FRAME_TIME_TEXT",
    "NO_MOVIE_TIME_TEXT",
    "NO_TRACE_TIME_TEXT",
    "OUTSIDE_WINDOW_TEXT",
    "RESET_VIEW_TEXT",
    "START_WINDOW_TEXT",
    "TRACE_PARTS",
    "TRACE_PART_LABELS",
    "UNREAD_STATE_TEXT",
    "VIEW_OPTIONS_TEXT",
    "WINDOW_EDGE_TEXT",
    "TracePart",
    "Efficiency",
    "IntensityMode",
    "TimeMode",
    "TraceDock",
    "TraceView",
    "idealized_path_text",
    "state_levels",
    "trace_from_smd",
]

TimeMode = Literal["seconds", "frames"]
#: The FRET efficiency the FRET panel shows (#362): the two analysis modes of PRD §7.2.
Efficiency = Literal["apparent", "corrected"]
#: What the intensity panel draws (#364): the stored intensities, each channel's share of the
#: total, or each channel min-max scaled over the analysis window.
IntensityMode = Literal["relative", "normalized", "raw"]
#: The switch's label for each intensity mode, in the order the switch lists them (#364). The
#: names are tMAVEN's trace-plot modes (``tmaven/tmaven/trace_plot/multi_plot.py``).
INTENSITY_MODE_LABELS: dict[IntensityMode, str] = {
    "relative": "Relative",
    "normalized": "Normalized",
    "raw": "ND-Raw",
}
#: An optional part of the trace panel that **View options** hides and shows (#1960).
TracePart = Literal["crosscorr", "intensity_histogram", "fret_histogram"]
#: The optional parts, in the order the **View options** menu lists them (#1960).
TRACE_PARTS: tuple[TracePart, ...] = ("crosscorr", "intensity_histogram", "fret_histogram")
#: The menu's label for each optional part (#1960).
TRACE_PART_LABELS: dict[TracePart, str] = {
    "crosscorr": "Cross-correlation",
    "intensity_histogram": "Intensity histogram",
    "fret_histogram": "E histogram",
}

# --- familiar smFRET display conventions (PRD §7.3) --------------------------
# The colours are named tokens of tether.gui.theme (donor green, acceptor red, FRET
# blue, total grey, and an idealized line that stays visible in both themes, #617).
_MARGINAL_ALPHA = 160  # opacity of the marginal-histogram bars (0-255)
#: The pen width of the idealized path, in pixels (#1972): wider than the E curve (1 px), so
#: the fitted steps read over a noisy trace. A rendering default; nothing stored depends on it.
IDEALIZED_PATH_WIDTH = 2.5
# The path's z-value: above every E curve, whatever order the curves were added in (#1972).
_IDEALIZED_Z = 10
_STATE_MARKER_WIDTH = 1.5  # the pen width of a state-level marker on the E histogram

_FRET_LABEL = "apparent E"
_CORRECTED_LABEL = "corrected E"
_FRET_RANGE = (0.0, 1.0)
_N_HIST_BINS = 40

#: How many frames either side of lag 0 the cross-correlation panel shows (#363).
#: A rendering default: the panel truncates the curve
#: [`tether.analysis.crosscorr.cross_correlation`][] returns, which changes neither its
#: values nor its ``lag0``, and the dock stores nothing. A trace with fewer than
#: ``max_lag + 1`` frames cannot fill that axis and shows an empty state instead.
DEFAULT_CROSSCORR_MAX_LAG = 50

#: The text that names each kind of window in the trace view (#928).
ANALYSIS_WINDOW_TEXT = "Analysis window: the frames the analysis reads (dashed lines)"
#: The tooltip of an edge of the analysis window while it can be dragged (#1956).
WINDOW_EDGE_TEXT = f"{ANALYSIS_WINDOW_TEXT}. Drag an edge to move it; Esc cancels the drag"
#: The two window edits of the time plots' context menu (#1956). Each uses the frame under the
#: pointer: it becomes the first, or the last, frame inside the window.
START_WINDOW_TEXT = "Start window here"
END_WINDOW_TEXT = "End window here"
CALIBRATION_WINDOW_TEXT = (
    "Calibration window: the frames whose bleach step is the gamma evidence "
    "(hatched band with solid edges)"
)
#: The tooltip of the box that hides and shows the calibration band (#1958).
CALIBRATION_BAND_TEXT = "Show the calibration window as a hatched band on the intensity plot"
#: The legend's name for the calibration band, and for a window that covers the whole trace,
#: which draws no band (#1958).
_CALIBRATION_LEGEND = "Calibration window"
_CALIBRATION_LEGEND_WHOLE = "Calibration window: whole trace"
_CALIBRATION_HATCH_ALPHA = 110  # opacity of the band's hatch lines (0-255)
_CALIBRATION_EDGE_ALPHA = 200  # opacity of the band's solid edges (0-255)
#: The note on the FRET panel for a molecule with no valid correction while the corrected
#: side is chosen (#362): it shows apparent E and says so, never a blank.
NO_CORRECTION_TEXT = "No valid correction for this molecule: showing apparent E"
#: The note on the FRET panel while corrected E shows over an idealized molecule (#362).
IDEALIZATION_HIDDEN_TEXT = "Idealized path hidden: its states were fitted on apparent E"
#: Why the corrected side is off before the dock is told a correction state (#362).
UNREAD_STATE_TEXT = "corrected E needs an approved correction, and no correction state is known"
#: Why **Time axis in seconds** is off (#2625): no trace shows, the shown molecule has no movie
#: to carry a frame time (an analysis-only import, or a project subset, which leaves the movies
#: out), or its movie has no verified frame time.
NO_TRACE_TIME_TEXT = (
    "Not available: no trace is shown. Select a molecule in the list, or extract the traces of "
    "a movie in Prepare."
)
NO_MOVIE_TIME_TEXT = (
    "Not available: this molecule has no movie in the project, so its frame time is not known."
)
NO_FRAME_TIME_TEXT = (
    "Not available: the frame time of this movie is missing or not verified. Enter it and "
    "confirm it under Open project, in the Import dock of Prepare."
)

#: What the grey shade on the time-series panels marks (#364).
OUTSIDE_WINDOW_TEXT = "Outside the analysis window: frames the analysis does not read (grey shade)"
_BLEACH_TEXT = "{channel} first-bleach frame, as the project's photobleach pass stored it"
#: The tooltips of the zoom controls above the plots (#1957).
RESET_VIEW_TEXT = "Show the whole trace again, and the full range of every plot"
KEEP_ZOOM_TEXT = "Keep the zoom of the plots when you select another molecule"
VIEW_OPTIONS_TEXT = "Choose which optional plots the trace panel shows"
#: Where each optional part sits in the plot grid: (row, column) (#1960).
_PART_CELLS: dict[TracePart, tuple[int, int]] = {
    "intensity_histogram": (0, 1),
    "fret_histogram": (1, 1),
    "crosscorr": (2, 0),
}
_INTENSITY_LABELS: dict[IntensityMode, tuple[str, str]] = {
    "raw": ("Intensity", "a.u."),
    "relative": ("Relative intensity", ""),
    "normalized": ("Normalized intensity", ""),
}
_SHADE_ALPHA = 40  # opacity of the out-of-window shade (0-255)
_NOTE_MARGIN = 2  # pixels around the text of the FRET panel's note
#: Pixels kept free at the left of that note for the E axis, which gets wider with its values. A
#: fixed number, so that the lines of the note do not change with the axis.
_NOTE_LEFT = 80
_PLOT_GAP = 6  # pixels between the plots, the gap that Qt's Fusion style gives
#: The opacity of E drawn outside the analysis window (#1959): faint, so the post-bleach
#: spikes do not catch the eye, but still there to read.
_MUTED_E_OPACITY = 0.3

#: The legend's entries, left to right: each curve of the intensity panel by its theme token
#: and the name the legend shows (#1955).
_LEGEND_ENTRIES: tuple[tuple[str, str], ...] = (
    ("donor", "Donor"),
    ("acceptor", "Acceptor"),
    ("total", "Total"),
)
#: A legend swatch, in pixels: a bar this long, and at least this thick or as thick as the
#: curve it names, whichever is thicker (#1955).
_LEGEND_SWATCH_LENGTH = 18
_LEGEND_SWATCH_THICKNESS = 4
_CROSSCORR_LABEL = "cross-correlation"
_CROSSCORR_RANGE = (-1.0, 1.0)  # a Pearson-normalized curve lies in [-1, 1]


@dataclass(frozen=True, eq=False)
class TraceView:
    """One molecule's donor/acceptor time-series to display (Qt-free).

    A thin, immutable value object decoupling the dock from any particular data
    source (an SMD file, a ``.tether`` ``/traces`` slice, a simulator): a caller
    resolves a molecule to its donor/acceptor arrays and its movie ``frame_time``
    and hands over a [`TraceView`][]. Apparent E and the total-intensity trace
    are derived here so the dock stays purely presentational.

    Parameters
    ----------
    donor, acceptor
        1-D per-frame intensities of equal length (``>= 1`` frame).
    frame_time
        Seconds per frame (from the movie metadata). ``None`` when unknown, in
        which case the dock can only show a frame-index axis.
    name
        Optional display label for the dock title / legend.
    molecule_key
        Optional ``/molecules`` identity (§5.1) of the molecule this trace came
        from. Carried so the shell's accept/reject handlers and the step line of a
        fit can resolve the selected trace back to its store row; ``None``
        for a synthetic trace with no backing store.
    analysis_window
        Optional stored analysis window as ``(start, stop)`` frame indices **into
        this trace** (``0 <= start < stop <= n_frames``), the frames the analysis
        reads (§7.2). The dock marks it and draws the idealization overlay only
        inside it. ``None`` when unknown, which the dock treats as the whole trace.
    calibration_window
        Optional calibration window as ``(start, stop)`` frame indices into this trace:
        the frames whose acceptor-bleach step is the γ evidence (#928). It is kept apart
        from ``analysis_window`` and the dock marks it differently, as a shaded band on
        the intensity panel. ``None`` when unknown, which draws no band.
    frame_offset
        The movie frame of this trace's first frame (``>= 0``): the start of the
        molecule's stored ``frame_range`` (§5.1). Trace frame ``i`` is movie frame
        ``frame_offset + i``, the mapping the trace↔movie frame link uses (#366).
        ``0`` (the default) for a trace that starts at the movie's first frame.
    movie_id
        Optional ``/movies`` identity of the molecule's movie. Carried so the shell can
        give the trace its movie's frame time again after it changes (#1517); ``None``
        for a trace with no backing movie.
    correction
        The ``(α, γ)`` the molecule's corrected E applies, or ``None`` (the default) when
        it carries no valid correction, as
        [`correction_factors`][tether.services.curation.correction_factors] reads it (#362),
        or when the trace holds the raw layer, on which corrected E is not defined.
        α must be finite and γ finite and above 0: a withheld factor is ``None`` here,
        never a NaN.
    bleach_frames
        Optional ``(donor, acceptor)`` first-bleach frames **into this trace** (#364), as the
        project's photobleach pass stores them in ``/molecules.bleach_frames``
        ([`compute_photobleach`][tether.project.photobleach.compute_photobleach]). Each is in
        ``[0, n_frames]``; ``n_frames`` means the channel does not bleach within the trace.
        ``None`` (the default) when no pass has run, which draws no bleach mark.
    """

    donor: np.ndarray
    acceptor: np.ndarray
    frame_time: float | None = None
    name: str | None = None
    molecule_key: str | None = None
    analysis_window: tuple[int, int] | None = None
    frame_offset: int = 0
    calibration_window: tuple[int, int] | None = None
    movie_id: str | None = None
    correction: tuple[float, float] | None = None
    bleach_frames: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        # Defensive copies (``np.array`` always copies), so the stored arrays never
        # alias the caller's buffer — e.g. ``trace_from_smd`` passes a *view* into an
        # SMD ``raw`` array. Frozen read-only below makes the "immutable value object"
        # claim true: neither an upstream mutation nor ``trace.donor[i] = x`` changes it.
        donor = np.array(self.donor, dtype=np.float64)
        acceptor = np.array(self.acceptor, dtype=np.float64)
        if donor.ndim != 1 or acceptor.ndim != 1:
            raise ValueError("donor and acceptor must be 1-D per-frame arrays")
        if donor.shape != acceptor.shape:
            raise ValueError(
                f"donor and acceptor must be the same length, got {donor.shape} vs {acceptor.shape}"
            )
        if donor.size == 0:
            raise ValueError("a trace needs at least one frame")
        if self.frame_time is not None and not (
            math.isfinite(self.frame_time) and float(self.frame_time) > 0.0
        ):
            # Reject 0, negatives, NaN, and +/-inf: a non-finite frame_time (e.g.
            # from corrupt movie metadata) would poison the seconds axis with a
            # non-finite time scale (arange * inf -> nan/inf) instead of failing here.
            raise ValueError(
                f"frame_time must be a finite positive number when given, got {self.frame_time!r}"
            )
        offset = self.frame_offset
        if isinstance(offset, bool) or not isinstance(offset, int | np.integer) or offset < 0:
            raise ValueError(f"frame_offset must be a non-negative integer, got {offset!r}")
        object.__setattr__(self, "frame_offset", int(offset))
        donor.setflags(write=False)
        acceptor.setflags(write=False)
        object.__setattr__(self, "donor", donor)
        object.__setattr__(self, "acceptor", acceptor)
        if self.analysis_window is not None:
            window = _checked_window(self.analysis_window, int(donor.size))
            object.__setattr__(self, "analysis_window", window)
        if self.calibration_window is not None:
            window = _checked_window(self.calibration_window, int(donor.size), "calibration_window")
            object.__setattr__(self, "calibration_window", window)
        if self.correction is not None:
            object.__setattr__(self, "correction", _checked_correction(self.correction))
        if self.bleach_frames is not None:
            frames = _checked_bleach_frames(self.bleach_frames, int(donor.size))
            object.__setattr__(self, "bleach_frames", frames)

    @property
    def n_frames(self) -> int:
        """Number of frames in this trace (donor and acceptor share this length)."""
        return int(self.donor.size)

    @property
    def total(self) -> np.ndarray:
        """Total intensity ``donor + acceptor`` (anticorrelation / bleaching cue)."""
        return self.donor + self.acceptor

    @property
    def apparent_e(self) -> np.ndarray:
        """Apparent FRET efficiency (proximity ratio); ``NaN`` where total is 0."""
        return apparent_fret(self.donor, self.acceptor)

    @property
    def corrected_e(self) -> np.ndarray | None:
        """Corrected FRET efficiency with [`correction`][], or ``None`` without one (#362).

        ``NaN`` where ``I_A,corr + γ·I_D,corr`` is 0, as
        [`corrected_fret`][tether.fret.efficiency.corrected_fret] gives it.
        """
        if self.correction is None:
            return None
        alpha, gamma = self.correction
        return corrected_fret(self.donor, self.acceptor, alpha=alpha, gamma=gamma)

    def intensity(self, mode: IntensityMode) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
        """Return ``(donor, acceptor, total)`` as the intensity panel draws them in ``mode``.

        - ``"raw"`` (the switch's **ND-Raw**): the stored intensities and their total, in a.u.
        - ``"relative"``: each channel's share of the frame's total, ``D / (D + A)`` and
          ``A / (D + A)``, as tMAVEN's ``calc_relative`` forms them
          (``tmaven/tmaven/maven.py``). ``NaN`` where the total is 0 or not finite, where
          tMAVEN's ``+ 1e-300`` gives 0. ``total`` is ``None``: it would be 1 wherever it is
          defined.
        - ``"normalized"``: each channel min–max scaled over the analysis window,
          ``(x − min) / (max − min)`` with ``min`` and ``max`` of its finite frames inside
          [`analysis_window`][] (the whole trace without one), as tMAVEN's
          ``normalize_minmax_ind`` scales a trace between its pre-truncation and photobleach
          frames (``tmaven/tmaven/controllers/normalize.py``). Frames outside the window are
          scaled the same way, so they can leave ``[0, 1]``. A channel that is flat or has no
          finite frame in the window is ``NaN``, where tMAVEN's ``+ 1e-300`` divides by almost
          nothing. ``total`` is ``None``: the scaled channels do not add up to one.

        Raises `ValueError` for any other ``mode``.
        """
        if mode == "raw":
            return self.donor, self.acceptor, self.total
        if mode == "relative":
            total = self.total
            valid = np.isfinite(total) & (total != 0.0)
            safe = np.where(valid, total, 1.0)
            donor = np.where(valid, self.donor / safe, np.nan)
            acceptor = np.where(valid, self.acceptor / safe, np.nan)
            return donor, acceptor, None
        if mode == "normalized":
            start, stop = self.analysis_window or (0, self.n_frames)
            return (
                _minmax_scaled(self.donor, start, stop),
                _minmax_scaled(self.acceptor, start, stop),
                None,
            )
        raise ValueError(f"mode must be one of {sorted(INTENSITY_MODE_LABELS)}, got {mode!r}")

    def time_axis(self, mode: TimeMode) -> np.ndarray:
        """Return the x-axis for ``mode``: frame index, or seconds if available.

        ``"seconds"`` requires [`frame_time`][]; without it the frame-index
        axis is returned regardless, so the caller never plots a bogus time axis.
        """
        frames = np.arange(self.n_frames, dtype=np.float64)
        if mode == "seconds" and self.frame_time is not None:
            return frames * float(self.frame_time)
        return frames


def _checked_window(
    window: object, n_frames: int, name: str = "analysis_window"
) -> tuple[int, int]:
    """Return ``window`` as an ``(start, stop)`` int pair inside ``[0, n_frames]``.

    Raises [`ValueError`][] unless it is two integers with ``0 <= start < stop <= n_frames``.
    """
    try:
        start, stop = window  # type: ignore[misc]
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a (start, stop) pair, got {window!r}") from None
    for value in (start, stop):
        if isinstance(value, bool) or not isinstance(value, int | np.integer):
            raise ValueError(f"{name} bounds must be integers, got {window!r}")
    start, stop = int(start), int(stop)
    if not 0 <= start < stop <= n_frames:
        raise ValueError(
            f"{name} must satisfy 0 <= start < stop <= {n_frames}, got ({start}, {stop})"
        )
    return start, stop


def _inside_window(values: np.ndarray, window: tuple[int, int] | None) -> np.ndarray:
    """``values`` with ``NaN`` on each frame outside ``window`` (all of them kept for ``None``)."""
    if window is None:
        return values
    inside = np.full(values.shape, np.nan, dtype=np.float64)
    start, stop = window
    inside[start:stop] = values[start:stop]
    return inside


def _checked_bleach_frames(frames: object, n_frames: int) -> tuple[int, int]:
    """Return ``frames`` as a ``(donor, acceptor)`` int pair inside ``[0, n_frames]``.

    Raises [`ValueError`][] unless it is two integers in ``[0, n_frames]``; ``n_frames``
    is a channel that does not bleach within the trace.
    """
    try:
        donor, acceptor = frames  # type: ignore[misc]
    except (TypeError, ValueError):
        raise ValueError(
            f"bleach_frames must be a (donor, acceptor) pair, got {frames!r}"
        ) from None
    for value in (donor, acceptor):
        if isinstance(value, bool) or not isinstance(value, int | np.integer):
            raise ValueError(f"bleach_frames must be integers, got {frames!r}")
        if not 0 <= int(value) <= n_frames:
            raise ValueError(f"bleach_frames must lie in [0, {n_frames}], got {frames!r}")
    return int(donor), int(acceptor)


def _minmax_scaled(values: np.ndarray, start: int, stop: int) -> np.ndarray:
    """``values`` scaled so their finite frames in ``[start, stop)`` span ``[0, 1]``.

    ``NaN`` everywhere when that span has no finite frame or is flat (#364).
    """
    inside = values[start:stop]
    finite = inside[np.isfinite(inside)]
    if finite.size == 0:
        return np.full(values.shape, np.nan)
    lo, hi = float(finite.min()), float(finite.max())
    if not hi > lo:
        return np.full(values.shape, np.nan)
    return (values - lo) / (hi - lo)


def _checked_correction(correction: object) -> tuple[float, float]:
    """Return ``correction`` as a valid ``(α, γ)`` pair of floats, or raise `ValueError`.

    α must be finite and γ finite and above 0, the factors a valid correction applies; a
    withheld (NaN) or non-physical factor is refused rather than drawn as a blank trace.
    """
    try:
        alpha, gamma = (float(value) for value in correction)  # type: ignore[attr-defined]
    except (TypeError, ValueError):
        raise ValueError(f"correction must be an (alpha, gamma) pair, got {correction!r}") from None
    if not (math.isfinite(alpha) and math.isfinite(gamma) and gamma > 0.0):
        raise ValueError(
            f"correction needs a finite alpha and a finite gamma above 0, got {correction!r}"
        )
    return alpha, gamma


def _marginal_histogram(
    values: np.ndarray, lo: float | None, hi: float | None, bins: int
) -> tuple[np.ndarray, np.ndarray, float]:
    """Return ``(counts, bin_centers, bin_width)`` of finite ``values``.

    Non-finite entries (the ``NaN`` gaps of apparent E) are dropped. ``lo``/``hi``
    fix the range for a stable axis (the FRET marginal spans ``0–1`` regardless of
    the trace); ``None`` lets NumPy pick from the data (intensity marginal).
    """
    finite = values[np.isfinite(values)]
    hist_range = None if lo is None or hi is None else (lo, hi)
    if finite.size == 0:
        # Empty (all-NaN) — return zero counts over the requested/degenerate range.
        edges = np.linspace(lo if lo is not None else 0.0, hi if hi is not None else 1.0, bins + 1)
        counts = np.zeros(bins, dtype=np.float64)
    else:
        counts, edges = np.histogram(finite, bins=bins, range=hist_range)
        counts = counts.astype(np.float64)
    centers = 0.5 * (edges[:-1] + edges[1:])
    width = float(edges[1] - edges[0]) if edges.size > 1 else 1.0
    return counts, centers, width


def _shared_range(*arrays: np.ndarray) -> tuple[float | None, float | None]:
    """The finite ``(min, max)`` over ``arrays``, for marginals on shared bins (#364).

    ``(None, None)`` when no value is finite or all are equal, which lets
    [`_marginal_histogram`][] choose its own range.
    """
    finite = np.concatenate([a[np.isfinite(a)] for a in arrays])
    if finite.size == 0 or not float(finite.max()) > float(finite.min()):
        return None, None
    return float(finite.min()), float(finite.max())


def _step_edges(centers: np.ndarray, step: float) -> np.ndarray:
    """``n`` frame x-positions → ``n + 1`` edges centred on each (for ``stepMode="center"``).

    Each edge sits halfway between adjacent centres, with a half-``step`` overhang at
    both ends, so the idealized level for frame ``i`` is drawn as a horizontal segment
    centred on that frame — aligned with the FRET curve's per-frame samples. ``step``
    is the (uniform) axis spacing (``frame_time`` in seconds mode, ``1.0`` in frames).
    """
    centers = np.asarray(centers, dtype=np.float64)
    n = centers.size
    if n == 1:
        half = step / 2.0
        return np.array([centers[0] - half, centers[0] + half])
    edges = np.empty(n + 1, dtype=np.float64)
    edges[1:-1] = 0.5 * (centers[:-1] + centers[1:])
    edges[0] = centers[0] - (edges[1] - centers[0])
    edges[-1] = centers[-1] + (centers[-1] - edges[-2])
    return edges


def idealized_path_text(model_name: str, left_out_by: str | None = None) -> str:
    """The FRET panel's note while a path is drawn: the stored model it is from (#2132).

    Two molecules can show paths of different models, so the panel names each one's.
    ``left_out_by`` is a newer model that left the molecule out: the note then says that the
    path is from an older fit (#2224).
    """
    older = "" if left_out_by is None else f" (older fit; {left_out_by} left this molecule out)"
    return f"Idealized path: {model_name}{older}"


def state_levels(idealized: np.ndarray | None) -> np.ndarray:
    """The distinct state levels an idealized path visits, ascending (#1972).

    ``idealized`` is a per-frame idealized FRET level, ``NaN`` where the path has no state
    (outside the analysis window). Each finite value is the mean of the state of that frame,
    so the distinct finite values are the states the path visits. ``None``, an empty path or
    an all-``NaN`` path visits none and returns an empty array.
    """
    if idealized is None:
        return np.empty(0, dtype=np.float64)
    arr = np.asarray(idealized, dtype=np.float64).ravel()
    return np.unique(arr[np.isfinite(arr)])


@functools.cache
def _window_mouse_classes() -> tuple[type, type, type]:
    """The Qt classes of the mouse edits of the analysis window (#1956).

    Returns ``(edge, view box, escape filter)``: a vertical line at one edge of the window,
    which hands its drag to the dock; a time plot's view box, which notes the frame under the
    pointer before its context menu shows; and the event filter that cancels a drag on
    ``Esc``. Built once, on first use, so importing this module needs no Qt. Each holds the
    dock weakly, so none of them keeps a closed dock alive.
    """
    import pyqtgraph as pg
    from pyqtgraph.Qt import QtCore

    left = QtCore.Qt.MouseButton.LeftButton

    class WindowEdge(pg.InfiniteLine):
        """One edge of the analysis window on one plot: ``bound`` 0 is the start, 1 the end."""

        def __init__(self, dock: TraceDock, bound: int) -> None:
            super().__init__(pos=0.0, angle=90, movable=False)
            self._dock = weakref.ref(dock)
            self.bound = bound
            self._offset = 0.0
            # Over the frame cursor's line, so an edge is asked first and can yield to it.
            self.setZValue(1)

        def _takes(self, event: Any) -> bool:
            """Whether a drag from ``event`` is this edge's: no other line is nearer."""
            dock = self._dock()
            return dock is not None and dock._nearest_line(self, event) is self

        def _show_hover(self, hover: bool) -> None:
            if hover == self.mouseHovering:
                return
            self.setMouseHover(hover)
            dock = self._dock()
            if dock is not None:
                dock._sync_pointer()

        def hoverEvent(self, ev: Any) -> None:  # noqa: N802 (pyqtgraph override)
            dock = self._dock()
            if dock is not None and dock.window_drag is not None:
                return  # the pointer keeps its shape until the drag ends
            self._show_hover(
                not ev.isExit() and self.movable and self._takes(ev) and ev.acceptDrags(left)
            )

        def mouseDragEvent(self, ev: Any) -> None:  # noqa: N802 (pyqtgraph override)
            dock = self._dock()
            if dock is None or not self.movable or ev.button() != left:
                ev.ignore()
                return
            if ev.isStart():
                if not self._takes(ev):
                    ev.ignore()
                    return
                self._offset = self.value() - self.mapToParent(ev.buttonDownPos()).x()
                dock._begin_window_drag(self.bound)
                self._show_hover(True)  # the press ended the hover
            # Accepted after a cancel too: the rest of the movement must not pan the plot.
            ev.accept()
            dock._move_window_drag(self._offset + self.mapToParent(ev.pos()).x())
            if ev.isFinish():
                dock._finish_window_drag()
                self._show_hover(False)

    class TimeViewBox(pg.ViewBox):
        """The view box of a time plot; its context menu edits the window at the pointer."""

        def __init__(self, dock: TraceDock) -> None:
            super().__init__()
            self._dock = weakref.ref(dock)

        def raiseContextMenu(self, ev: Any) -> None:  # noqa: N802 (pyqtgraph override)
            dock = self._dock()
            if dock is not None:
                dock._set_menu_position(self.mapSceneToView(ev.scenePos()).x())
            super().raiseContextMenu(ev)

    escape = QtCore.Qt.Key.Key_Escape
    key_press = QtCore.QEvent.Type.KeyPress
    shortcut_override = QtCore.QEvent.Type.ShortcutOverride

    class EscapeFilter(QtCore.QObject):
        """Cancels the drag of an edge on ``Esc``; on the application only while one runs."""

        def __init__(self, dock: TraceDock) -> None:
            super().__init__()
            self._dock = weakref.ref(dock)

        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 (Qt override)
            kind = event.type()
            if kind not in (key_press, shortcut_override) or event.key() != escape:
                return False
            dock = self._dock()
            if dock is None:
                return False
            if kind == shortcut_override:
                event.accept()  # the key then comes as a key press, not as a shortcut
            else:
                dock._cancel_window_drag()
            return True

    return WindowEdge, TimeViewBox, EscapeFilter


class TraceDock:
    """A pyqtgraph per-trace viewer: intensity + FRET efficiency + marginal histograms.

    Construct (needs a ``QApplication``), then [`set_trace`][] a
    [`TraceView`][]. Embed [`widget`][] (a ``QWidget``) into the Tether
    shell, or drive it in a ``qtbot`` test. Use as a context manager or call
    [`close`][].

    Above the plots sit two checkboxes: **Time axis in seconds** and **Corrected E**, the
    apparent/corrected toggle (#362). The second is off until [`set_corrected_refusal`][]
    says the corrected view is available. [`gate_time_axis`][] and [`gate_efficiency`][] hand
    the two to the shell's requirement gate, which says why one is off. Beside them, the
    **Intensity** switch chooses the intensity panel's display, **Relative**, **Normalized**
    or **ND-Raw** ([`set_intensity_mode`][], #364).

    Layout is a three-row pyqtgraph grid. The intensity time-series (top-left) sits
    over the FRET time-series (middle-left, x-linked), each with its marginal
    histogram in the right column (y-linked). The FRET panel carries the
    idealization step overlay. The bottom-left panel is the trace's donor–acceptor
    cross-correlation against lag; it is **not** x-linked to the panels above,
    because its axis is a lag (centred on zero, ``±max_lag``) rather than a time in
    the trace, though it shares their seconds or frames unit.

    Parameters
    ----------
    seconds_by_default
        Start with the seconds axis when the trace has a ``frame_time``.
    crosscorr_max_lag
        Frames either side of lag 0 on the cross-correlation panel
        (default [`DEFAULT_CROSSCORR_MAX_LAG`][]). A positive integer.

    Raises
    ------
    ValueError
        ``crosscorr_max_lag`` is not a positive integer.
    """

    def __init__(
        self,
        *,
        seconds_by_default: bool = True,
        crosscorr_max_lag: int = DEFAULT_CROSSCORR_MAX_LAG,
    ) -> None:
        if (
            isinstance(crosscorr_max_lag, bool)
            or not isinstance(crosscorr_max_lag, int | np.integer)
            or int(crosscorr_max_lag) < 1
        ):
            raise ValueError(
                f"crosscorr_max_lag must be a positive integer, got {crosscorr_max_lag!r}"
            )

        import pyqtgraph as pg
        from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

        self._pg = pg
        self._trace: TraceView | None = None
        self._crosscorr_max_lag = int(crosscorr_max_lag)
        # The current trace's cross-correlation, or None with the reason in
        # _crosscorr_message (no trace, too short, non-finite, a flat channel).
        self._crosscorr: CrossCorrelation | None = None
        self._crosscorr_message: str | None = None
        # The current idealization step path (per-frame FRET level, NaN outside the
        # analysis window), or None when nothing is idealized. Kept so a seconds/
        # frame-index toggle re-lays the overlay on the new x-axis (see _render).
        self._idealized: np.ndarray | None = None
        # The stored model that path is from, which the FRET panel names (#2132).
        self._idealized_model: str | None = None
        self._idealized_left_out_by: str | None = None
        # The stored analysis window drawn for the current trace, as trace-relative
        # (start, stop) frames, or None (the whole trace). set_trace takes it from the
        # trace; set_analysis_window replaces it after a curation edit (#359).
        self._window: tuple[int, int] | None = None
        # The mouse edits of the window (#1956): the edge being dragged and the window it
        # would give, the frame under the pointer when the context menu opened, and who hears
        # a finished edit. The key filter lives only while a drag runs.
        self._drag_bound: int | None = None
        self._drag_window: tuple[int, int] | None = None
        self._drag_key_filter: QtCore.QObject | None = None
        self._menu_frame: int | None = None
        self._window_edge_callbacks: list[Callable[[int, int], object]] = []
        # Preference; the *effective* mode also depends on whether the current
        # trace carries a frame_time (a frame-index-only trace forces "frames").
        self._time_mode: TimeMode = "seconds" if seconds_by_default else "frames"
        # The chosen side of the apparent/corrected toggle (#362). The *effective* E also
        # depends on the correction state (_corrected_refusal: None while the corrected view
        # is available) and on whether the shown molecule carries a valid correction.
        self._efficiency: Efficiency = "apparent"
        self._corrected_refusal: str | None = UNREAD_STATE_TEXT
        self._efficiency_callbacks: list[Callable[[Efficiency], object]] = []
        self._efficiency_gate: Any | None = None
        # What the intensity panel draws, and whether the plots show their grid (#364).
        self._intensity_mode: IntensityMode = "raw"
        self._grid = True

        # Container = the checkbox toggles above the plot grid.
        self._widget = QtWidgets.QWidget()
        vbox = QtWidgets.QVBoxLayout(self._widget)
        vbox.setContentsMargins(0, 0, 0, 0)
        toggles = QtWidgets.QHBoxLayout()
        self._time_checkbox = QtWidgets.QCheckBox("Time axis in seconds")
        self._time_checkbox.setChecked(self._time_mode == "seconds")
        # Off until a trace with a frame_time shows; _sync_time_checkbox says why (#2625).
        self._time_checkbox.setEnabled(False)
        self._time_gate: Any | None = None
        self._time_checkbox.toggled.connect(self._on_time_checkbox_toggled)
        toggles.addWidget(self._time_checkbox)
        self._efficiency_checkbox = QtWidgets.QCheckBox("Corrected E")
        self._efficiency_checkbox.setObjectName("trace-corrected-e")
        self._efficiency_checkbox.setChecked(False)
        self._efficiency_checkbox.setEnabled(False)  # until a state allows the corrected view
        self._efficiency_checkbox.setToolTip(f"Not available: {UNREAD_STATE_TEXT}.")
        # It takes no keyboard focus (#362). The curation filter takes Space as accept even
        # from a focused check box (PRD §7.3), so a box that Tab or a click could focus would
        # look as if Space toggled it, and accept the molecule instead. A click toggles it.
        self._efficiency_checkbox.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._efficiency_checkbox.toggled.connect(self._on_efficiency_checkbox_toggled)
        toggles.addWidget(self._efficiency_checkbox)
        # The intensity display switch (#364). Like the Corrected E box it takes no keyboard
        # focus, so Space and the arrow keys stay curation keys; a click opens its list.
        mode_label = QtWidgets.QLabel("Intensity:")
        self._intensity_combo = QtWidgets.QComboBox()
        self._intensity_combo.setObjectName("trace-intensity-mode")
        for mode, label in INTENSITY_MODE_LABELS.items():
            self._intensity_combo.addItem(label, mode)
        self._intensity_combo.setCurrentIndex(self._intensity_combo.findData(self._intensity_mode))
        self._intensity_combo.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._intensity_combo.setToolTip(
            "What the intensity panel draws: each channel's share of the total (Relative), "
            "each channel scaled to 0-1 over the analysis window (Normalized), or the "
            "intensities (ND-Raw)"
        )
        mode_label.setBuddy(self._intensity_combo)
        self._intensity_combo.currentIndexChanged.connect(self._on_intensity_combo_changed)
        toggles.addWidget(mode_label)
        toggles.addWidget(self._intensity_combo)
        # The calibration band's view option (#1958). Like the boxes above, it takes no
        # keyboard focus, so Space stays a curation key; the shell stores the choice. It sits
        # at the right end of the legend strip, beside the entry it hides, because one more
        # box in this row would widen the window past an 800-pixel screen.
        self._calibration_shown = True
        self._calibration_callbacks: list[Callable[[bool], object]] = []
        self._calibration_checkbox = QtWidgets.QCheckBox("Calibration band")
        self._calibration_checkbox.setObjectName("trace-calibration-band")
        self._calibration_checkbox.setChecked(True)
        self._calibration_checkbox.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._calibration_checkbox.setToolTip(CALIBRATION_BAND_TEXT)
        self._calibration_checkbox.toggled.connect(self._on_calibration_checkbox_toggled)
        toggles.addStretch(1)
        # The way back from a zoom or a pan (#1957). Like the boxes, neither control takes
        # keyboard focus, so Space and the arrow keys stay curation keys.
        self._keep_zoom = False
        self._keep_zoom_checkbox = QtWidgets.QCheckBox("Keep zoom")
        self._keep_zoom_checkbox.setObjectName("trace-keep-zoom")
        self._keep_zoom_checkbox.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._keep_zoom_checkbox.setToolTip(KEEP_ZOOM_TEXT)
        self._keep_zoom_checkbox.toggled.connect(self.set_keep_zoom)
        toggles.addWidget(self._keep_zoom_checkbox)
        self._reset_view_button = QtWidgets.QPushButton("Reset view")
        self._reset_view_button.setObjectName("trace-reset-view")
        self._reset_view_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._reset_view_button.setToolTip(RESET_VIEW_TEXT)
        self._reset_view_button.clicked.connect(self.reset_view)
        toggles.addWidget(self._reset_view_button)
        vbox.addLayout(toggles)

        # The legend (#1955): a strip of its own above the plots, outside every data area, so
        # it never covers a trace and a drag that starts on a plot always pans or zooms it. It
        # is a row of Qt widgets, not a pyqtgraph legend, so nothing can drag it anywhere.
        # Each swatch is a bar at least as thick as the curve it names (apply_theme draws it).
        self._legend = QtWidgets.QWidget()
        self._legend.setObjectName("trace-legend")
        legend_row = QtWidgets.QHBoxLayout(self._legend)
        legend_row.setContentsMargins(0, 0, 0, 0)
        legend_row.setSpacing(12)
        self._legend_entries: dict[str, QtWidgets.QWidget] = {}
        self._legend_swatches: dict[str, QtWidgets.QLabel] = {}
        for token, name in _LEGEND_ENTRIES:
            entry = QtWidgets.QWidget()
            entry.setObjectName(f"trace-legend-{token}")
            entry_row = QtWidgets.QHBoxLayout(entry)
            entry_row.setContentsMargins(0, 0, 0, 0)
            entry_row.setSpacing(4)
            swatch = QtWidgets.QLabel()
            swatch.setObjectName(f"trace-legend-{token}-swatch")
            entry_row.addWidget(swatch, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
            entry_row.addWidget(QtWidgets.QLabel(name))
            legend_row.addWidget(entry)
            self._legend_entries[token] = entry
            self._legend_swatches[token] = swatch
        # The calibration band's entry (#1958): a swatch drawn like the band, hatched between
        # two solid edges, and its name, which says when the window is the whole trace.
        calibration_entry = QtWidgets.QWidget()
        calibration_entry.setObjectName("trace-legend-calibration")
        calibration_row = QtWidgets.QHBoxLayout(calibration_entry)
        calibration_row.setContentsMargins(0, 0, 0, 0)
        calibration_row.setSpacing(4)
        self._calibration_swatch = QtWidgets.QLabel()
        self._calibration_swatch.setObjectName("trace-legend-calibration-swatch")
        calibration_row.addWidget(self._calibration_swatch, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        self._calibration_label = QtWidgets.QLabel(_CALIBRATION_LEGEND)
        self._calibration_label.setObjectName("trace-legend-calibration-label")
        calibration_row.addWidget(self._calibration_label)
        calibration_entry.setToolTip(CALIBRATION_WINDOW_TEXT)
        calibration_entry.setVisible(False)  # until a trace with a calibration window shows
        legend_row.addWidget(calibration_entry)
        self._legend_entries["calibration"] = calibration_entry
        legend_row.addStretch(1)
        legend_row.addWidget(self._calibration_checkbox)
        # The optional parts' view options (#1960): a menu, not three more boxes, so the strip
        # stays narrow. Like the boxes it takes no keyboard focus, so Space stays a curation key.
        self._shown_parts: dict[TracePart, bool] = dict.fromkeys(TRACE_PARTS, True)
        self._parts_callbacks: list[Callable[[frozenset[TracePart]], object]] = []
        self._view_options_menu = QtWidgets.QMenu(self._widget)
        self._view_options_menu.setObjectName("trace-view-options-menu")
        self._part_actions: dict[TracePart, Any] = {}
        for part in TRACE_PARTS:
            action = self._view_options_menu.addAction(TRACE_PART_LABELS[part])
            action.setCheckable(True)
            action.setChecked(True)
            action.setObjectName(f"trace-view-{part}")
            action.toggled.connect(
                lambda checked, part=part: self._on_part_action_toggled(part, checked)
            )
            self._part_actions[part] = action
        self._view_options_button = QtWidgets.QToolButton()
        self._view_options_button.setObjectName("trace-view-options")
        self._view_options_button.setText("View options")
        self._view_options_button.setAccessibleName("View options")
        self._view_options_button.setToolTip(VIEW_OPTIONS_TEXT)
        self._view_options_button.setMenu(self._view_options_menu)
        self._view_options_button.setPopupMode(
            QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup
        )
        self._view_options_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        legend_row.addWidget(self._view_options_button)
        vbox.addWidget(self._legend)

        self._graphics = pg.GraphicsLayoutWidget()
        # A gap that is not set is one the layout takes from the application's style, and Qt
        # keeps a pointer to that style after setStyle deletes it. The next read of the gap
        # then can end the process (#2313).
        self._graphics.ci.layout.setSpacing(_PLOT_GAP)
        vbox.addWidget(self._graphics)

        # The reason of the shown molecule's reject, and the control that chooses another
        # (#1496). The shell fills it and runs the write.
        from tether.gui.reject_reason import RejectReasonPanel

        self._reject_reason = RejectReasonPanel()
        vbox.addWidget(self._reject_reason.widget)
        # The free tags of the shown molecule (#634). The shell fills the row and writes.
        from tether.gui.tags import TagPanel

        self._tags = TagPanel()
        vbox.addWidget(self._tags.widget)

        # --- row 0: intensity time-series + its marginal ---------------------
        window_edge, time_view_box, self._escape_filter_class = _window_mouse_classes()
        self._intensity_plot = self._graphics.addPlot(row=0, col=0, viewBox=time_view_box(self))
        self._intensity_plot.setLabel("left", "Intensity", units="a.u.")
        # "a.u." is dimensionless — suppress pyqtgraph's auto SI prefixing, which
        # would relabel the axis "k a.u." and silently rescale the shown values.
        self._intensity_plot.getAxis("left").enableAutoSIPrefix(False)
        self._intensity_plot.getAxis("bottom").setStyle(showValues=False)  # shared axis below

        self._intensity_hist = self._graphics.addPlot(row=0, col=1)
        self._intensity_hist.setLabel("bottom", "count")
        self._intensity_hist.setYLink(self._intensity_plot)
        self._intensity_hist.getAxis("left").setStyle(showValues=False)

        # --- row 1: FRET time-series + its marginal --------------------------
        self._fret_plot = self._graphics.addPlot(row=1, col=0, viewBox=time_view_box(self))
        self._fret_plot.setLabel("left", _FRET_LABEL)
        self._fret_plot.setLabel("bottom", "Time", units="s")
        self._fret_plot.setXLink(self._intensity_plot)
        # Default view is exactly 0-1 (PRD §7.3), with no stray pyqtgraph margin.
        self._fret_plot.setYRange(*_FRET_RANGE, padding=0)
        self._fret_plot.enableAutoRange(axis="y", enable=False)
        # y-mouse stays enabled so the user can zoom out to inspect the (rare)
        # uncorrected-ratio excursions beyond 0-1 rather than have them hidden.
        self._fret_plot.setMouseEnabled(x=True, y=True)

        # The FRET panel's note (#362): at the panel's top left, in a strip of its own above
        # the plot (#2313), so no line passes behind it and it covers none. _set_fret_note
        # makes the strip. No layout holds the note, so a long one does not widen the plot. It
        # takes more lines instead, again for each new width of the panel (#2224), and
        # _place_fret_note moves it when the plot moves: the E axis beside it gets wider or
        # narrower with its values.
        self._fret_note = pg.LabelItem("", justify="left")
        self._fret_note.item.document().setDocumentMargin(_NOTE_MARGIN)
        self._fret_note.setParentItem(self._fret_plot)
        self._fret_note_strip = 0.0  # the height of the strip in pixels
        self._fret_plot.getViewBox().geometryChanged.connect(self._place_fret_note)
        self._graphics.ci.geometryChanged.connect(self._fit_fret_note)
        self._fret_note.setVisible(False)
        self._fret_note_text: str | None = None

        self._fret_hist = self._graphics.addPlot(row=1, col=1)
        self._fret_hist.setLabel("bottom", "count")
        self._fret_hist.setYLink(self._fret_plot)
        self._fret_hist.getAxis("left").setStyle(showValues=False)

        # --- row 2: the trace's donor-acceptor cross-correlation (#363) ------
        # Deliberately not x-linked: the axis is a lag centred on 0, not a time.
        self._crosscorr_plot = self._graphics.addPlot(row=2, col=0)
        self._crosscorr_plot.setLabel("left", _CROSSCORR_LABEL)
        self._crosscorr_plot.setYRange(*_CROSSCORR_RANGE, padding=0)
        self._crosscorr_plot.enableAutoRange(axis="y", enable=False)
        self._crosscorr_zero = pg.InfiniteLine(pos=0.0, angle=0, movable=False)
        self._crosscorr_lag0 = pg.InfiniteLine(pos=0.0, angle=90, movable=False)
        self._crosscorr_plot.addItem(self._crosscorr_zero, ignoreBounds=True)
        self._crosscorr_plot.addItem(self._crosscorr_lag0, ignoreBounds=True)
        # The empty state: a centred note naming why there is no curve.
        self._crosscorr_text = pg.TextItem("", anchor=(0.5, 0.5))
        self._crosscorr_plot.addItem(self._crosscorr_text, ignoreBounds=True)
        self._crosscorr_text.setPos(0.0, 0.0)
        document = self._crosscorr_text.textItem.document()
        document.setDefaultTextOption(QtGui.QTextOption(QtCore.Qt.AlignmentFlag.AlignHCenter))
        self._crosscorr_plot.getViewBox().sigResized.connect(self._fit_crosscorr_text)
        self._crosscorr_text.setVisible(False)

        # Give the time-series column the bulk of the width, and the two time-series
        # rows the bulk of the height.
        layout = self._graphics.ci.layout
        layout.setColumnStretchFactor(0, 4)
        layout.setColumnStretchFactor(1, 1)
        layout.setRowStretchFactor(0, 2)
        layout.setRowStretchFactor(1, 2)
        layout.setRowStretchFactor(2, 1)

        # --- persistent curves (updated in place by set_trace) ---------------
        # Pens come from the theme in apply_theme, which runs below and on each
        # change of theme.
        # The legend above the plots names them (#1955); the plot itself carries no legend.
        self._donor_curve = self._intensity_plot.plot([], [])
        self._acceptor_curve = self._intensity_plot.plot([], [])
        self._total_curve = self._intensity_plot.plot([], [])
        # E over the whole trace, faint, and the frames inside the analysis window over it at
        # full contrast (#1959). The faint layer ignores bounds, so the spikes after a bleach
        # never set the panel's auto range; the window layer does.
        self._fret_curve = pg.PlotDataItem([], [], connect="finite")
        self._fret_curve.setOpacity(_MUTED_E_OPACITY)
        self._fret_plot.addItem(self._fret_curve, ignoreBounds=True)
        self._fret_window_curve = self._fret_plot.plot([], [], connect="finite")
        # The idealization step overlay (empty/hidden until a fit draws one). Its z-value puts
        # it above every E curve, whatever order they were added in (#1972).
        self._idealization_curve = self._fret_plot.plot([], [], stepMode="center")
        self._idealization_curve.setZValue(_IDEALIZED_Z)
        self._idealization_curve.setVisible(False)
        # Whether the overlay and its state markers show (#1972): a view, toggled by a key.
        self._idealization_shown = True
        # The E histogram's state-level markers (#1972): one horizontal line at each level
        # the drawn path visits, redrawn by _render_idealization.
        self._state_markers: list[Any] = []
        # The analysis-window bounds on the FRET panel: a line at the first frame
        # inside the window and one at the first frame after it (#359).
        self._window_lines = (window_edge(self, 0), window_edge(self, 1))
        # The same two edges on the intensity panel (#1956). They draw nothing until the
        # pointer is over one: there the edge of the grey shade marks the bound.
        self._window_grips = (window_edge(self, 0), window_edge(self, 1))
        for plot, lines in (
            (self._fret_plot, self._window_lines),
            (self._intensity_plot, self._window_grips),
        ):
            for line in lines:
                plot.addItem(line, ignoreBounds=True)
                line.setVisible(False)
                line.setToolTip(ANALYSIS_WINDOW_TEXT)
        # The same two edits in the context menu of both time plots (#1956), off until
        # somebody listens (connect_window_edge) and a trace shows.
        self._window_actions = tuple(
            QtGui.QAction(text, self._widget) for text in (START_WINDOW_TEXT, END_WINDOW_TEXT)
        )
        for bound, action in enumerate(self._window_actions):
            action.setObjectName(f"trace-window-{('start', 'end')[bound]}-here")
            action.setEnabled(False)
            action.triggered.connect(lambda _=False, bound=bound: self._set_edge_here(bound))
        for plot in (self._intensity_plot, self._fret_plot):
            menu = plot.getViewBox().menu
            first = menu.actions()[0]
            menu.insertActions(first, self._window_actions)
            menu.insertSeparator(first)
        # The calibration window (#928): a band on the intensity panel, where the bleach
        # steps are, so it never reads as the analysis window's dashed lines. It is hatched
        # and has solid edges (#1958), so the two differ by more than colour.
        self._calibration_band = pg.LinearRegionItem(movable=False)
        self._calibration_band.setZValue(-10)
        self._calibration_band.setToolTip(CALIBRATION_WINDOW_TEXT)
        self._intensity_plot.addItem(self._calibration_band, ignoreBounds=True)
        self._calibration_band.setVisible(False)
        self._calibration: tuple[int, int] | None = None
        # The segmentation (#364): a grey shade before and after the analysis window on both
        # time-series panels, under the calibration band, and a dotted line at each
        # channel's stored first-bleach frame on the intensity panel.
        self._outside_shades: tuple[tuple[Any, Any], ...] = tuple(
            (pg.LinearRegionItem(movable=False), pg.LinearRegionItem(movable=False))
            for _ in range(2)
        )
        for plot, pair in zip(
            (self._intensity_plot, self._fret_plot), self._outside_shades, strict=True
        ):
            for shade in pair:
                shade.setZValue(-20)
                shade.setToolTip(OUTSIDE_WINDOW_TEXT)
                plot.addItem(shade, ignoreBounds=True)
                shade.setVisible(False)
        self._bleach_lines = (
            pg.InfiniteLine(pos=0.0, angle=90, movable=False),
            pg.InfiniteLine(pos=0.0, angle=90, movable=False),
        )
        for line, channel in zip(self._bleach_lines, ("Donor", "Acceptor"), strict=True):
            self._intensity_plot.addItem(line, ignoreBounds=True)
            line.setVisible(False)
            line.setToolTip(_BLEACH_TEXT.format(channel=channel))
        # The frame cursor (#366): one draggable line on each time-series panel, both
        # at the centre of the cursor frame. Dragging either moves both, snaps to a
        # whole frame, and tells the frame-cursor callbacks (the movie panel follows).
        self._cursor_frame: int | None = None
        self._cursor_callbacks: list[Callable[[int], object]] = []
        self._placing_cursor = False
        self._cursor_lines = (
            pg.InfiniteLine(pos=0.0, angle=90, movable=True),
            pg.InfiniteLine(pos=0.0, angle=90, movable=True),
        )
        for plot, line in zip(
            (self._intensity_plot, self._fret_plot), self._cursor_lines, strict=True
        ):
            plot.addItem(line, ignoreBounds=True)
            line.setVisible(False)
            line.setToolTip("Frame cursor: drag to move through the movie")
            line.sigPositionChanged.connect(self._on_cursor_dragged)
        self._crosscorr_curve = self._crosscorr_plot.plot([], [])
        self._set_crosscorr_axis_label()
        # The intensity plot's time-axis values show while its time range is not the FRET
        # plot's (#1957): the x-link lines the two up by pixels, so their ranges differ
        # whenever their left axes differ in width.
        self._intensity_time_values = False
        for plot in (self._intensity_plot, self._fret_plot):
            plot.getViewBox().sigXRangeChanged.connect(self._sync_time_values)

        # Marginal-histogram bar items (created lazily; replaced on each update). The
        # intensity marginal is the total in ND-Raw, and the donor beside the acceptor
        # (_acceptor_bars) in the Relative and Normalized modes (#364).
        self._intensity_bars: Any | None = None
        self._acceptor_bars: Any | None = None
        self._fret_bars: Any | None = None
        self._apply_grid()
        self._apply_intensity_labels()

        self._theme = theme.current()
        self.apply_theme(self._theme)
        theme.subscribe(self.apply_theme)
        # The G key and the plot's own Grid menu both set these boxes (#2139).
        for plot in (self._intensity_plot, self._fret_plot, self._crosscorr_plot):
            plot.ctrl.xGridCheck.toggled.connect(self._on_grid_toggled)
            plot.ctrl.yGridCheck.toggled.connect(self._on_grid_toggled)

    def apply_theme(self, active: theme.Theme) -> None:
        """Colour the plots, the curves and the bars from ``active`` (a theme change)."""
        pg = self._pg
        self._theme = active
        theme.style_graphics(self._graphics, active)
        for curve, token, width in (
            (self._donor_curve, "donor", 1.0),
            (self._acceptor_curve, "acceptor", 1.0),
            (self._total_curve, "total", 1.0),
            (self._fret_curve, "fret", 1.0),
            (self._fret_window_curve, "fret", 1.0),
            (self._idealization_curve, "idealized", IDEALIZED_PATH_WIDTH),
            (self._crosscorr_curve, "total", 1.5),
        ):
            curve.setPen(pg.mkPen(active.trace(token), width=width))
        for marker in self._state_markers:
            marker.setPen(self._state_marker_pen(active))
        self._draw_legend_swatches(active)
        reference = pg.mkPen(active.color("plot-axis"), width=1.0, style=self._dash_line())
        self._crosscorr_zero.setPen(reference)
        self._crosscorr_lag0.setPen(reference)
        bound = pg.mkPen(active.trace("idealized"), width=1.0, style=self._dash_line())
        grip = pg.mkPen(active.trace("idealized"), width=2.0)
        for line in self._window_lines:
            line.setPen(bound)
            line.setHoverPen(grip)
        for line in self._window_grips:
            line.setPen(None)
            line.setHoverPen(grip)
        self._calibration_band.setBrush(self._calibration_brush(active))
        edge = self._calibration_edge_pen(active)
        for line in self._calibration_band.lines:
            line.setPen(edge)
        self._draw_calibration_swatch(active)
        shade = pg.mkBrush(theme.rgba(active.color("plot-axis"), _SHADE_ALPHA))
        for pair in self._outside_shades:
            for item in pair:
                item.setBrush(shade)
        dotted = self._dot_line()
        for line, token in zip(self._bleach_lines, ("donor", "acceptor"), strict=True):
            line.setPen(pg.mkPen(active.trace(token), width=1.5, style=dotted))
        cursor = pg.mkPen(active.color("text"), width=1.5)
        for line in self._cursor_lines:
            line.setPen(cursor)
        self._crosscorr_text.setColor(active.color("text"))
        self._set_fret_note(self._fret_note_text)
        if self._fret_bars is not None:
            self._fret_bars.setOpts(brush=self._bar_brush())
        if self._intensity_bars is not None:
            self._intensity_bars.setOpts(brush=self._intensity_bar_brush())
        if self._acceptor_bars is not None:
            self._acceptor_bars.setOpts(brush=self._bar_brush("acceptor"))

    def _draw_legend_swatches(self, active: theme.Theme) -> None:
        """Draw each legend swatch as a bar in its curve's colour, at least as thick (#1955)."""
        from pyqtgraph.Qt import QtGui

        curves = {
            "donor": self._donor_curve,
            "acceptor": self._acceptor_curve,
            "total": self._total_curve,
        }
        for token, swatch in self._legend_swatches.items():
            width = curves[token].opts["pen"].widthF()
            thickness = max(_LEGEND_SWATCH_THICKNESS, math.ceil(width))
            pixmap = QtGui.QPixmap(_LEGEND_SWATCH_LENGTH, thickness)
            pixmap.fill(QtGui.QColor(active.trace(token)))
            swatch.setPixmap(pixmap)

    def _calibration_brush(self, active: theme.Theme) -> Any:
        """The calibration band's brush: diagonal hatch lines in the acceptor colour (#1958)."""
        from pyqtgraph.Qt import QtCore, QtGui

        colour = QtGui.QColor(*theme.rgba(active.trace("acceptor"), _CALIBRATION_HATCH_ALPHA))
        return QtGui.QBrush(colour, QtCore.Qt.BrushStyle.BDiagPattern)

    def _calibration_edge_pen(self, active: theme.Theme) -> Any:
        """The calibration band's edges: solid lines, unlike the analysis window's dashes."""
        colour = theme.rgba(active.trace("acceptor"), _CALIBRATION_EDGE_ALPHA)
        return self._pg.mkPen(colour, width=1.5)

    def _draw_calibration_swatch(self, active: theme.Theme) -> None:
        """Draw the calibration entry's swatch as the band looks: hatched, with solid edges."""
        from pyqtgraph.Qt import QtGui

        height = 3 * _LEGEND_SWATCH_THICKNESS
        pixmap = QtGui.QPixmap(_LEGEND_SWATCH_LENGTH, height)
        # Transparent outside the hatch lines: the acceptor colour at opacity 0.
        pixmap.fill(QtGui.QColor(*theme.rgba(active.trace("acceptor"), 0)))
        painter = QtGui.QPainter(pixmap)
        try:
            painter.fillRect(pixmap.rect(), self._calibration_brush(active))
            painter.setPen(self._calibration_edge_pen(active))
            painter.drawLine(0, 0, 0, height - 1)
            painter.drawLine(_LEGEND_SWATCH_LENGTH - 1, 0, _LEGEND_SWATCH_LENGTH - 1, height - 1)
        finally:
            painter.end()
        self._calibration_swatch.setPixmap(pixmap)

    def _dash_line(self) -> Any:
        from pyqtgraph.Qt import QtCore

        return QtCore.Qt.PenStyle.DashLine

    def _dot_line(self) -> Any:
        from pyqtgraph.Qt import QtCore

        return QtCore.Qt.PenStyle.DotLine

    def _bar_brush(self, token: str | None = None) -> tuple[int, int, int, int]:
        """The marginal bars' brush: neutral, or a channel's trace colour (``token``)."""
        colour = self._theme.color("plot-axis") if token is None else self._theme.trace(token)
        return theme.rgba(colour, _MARGINAL_ALPHA)

    def _intensity_bar_brush(self) -> tuple[int, int, int, int]:
        """The total's neutral brush in ND-Raw, the donor colour in the other modes (#364)."""
        return self._bar_brush(None if self._intensity_mode == "raw" else "donor")

    # --- accessors -----------------------------------------------------------

    @property
    def widget(self) -> QtWidgets.QWidget:
        """The embeddable ``QWidget`` (checkbox toggle + plot grid)."""
        return self._widget

    @property
    def legend(self) -> QtWidgets.QWidget:
        """The legend strip above the plots: a swatch and a name for each intensity curve (#1955).

        It sits outside every plot's data area and cannot be dragged, so it never covers a
        trace and never takes a drag meant for a plot.
        """
        return self._legend

    @property
    def graphics(self) -> pg.GraphicsLayoutWidget:
        """The underlying ``pyqtgraph.GraphicsLayoutWidget``."""
        return self._graphics

    @property
    def reject_reason(self) -> RejectReasonPanel:
        """The row under the plots that shows and chooses the reject reason (#1496)."""
        return self._reject_reason

    @property
    def tags(self) -> TagPanel:
        """The row under the reject reason that shows and edits the free tags (#634)."""
        return self._tags

    @property
    def reset_view_button(self) -> QtWidgets.QPushButton:
        """The **Reset view** button (#1957); without a trace it does nothing."""
        return self._reset_view_button

    @property
    def keep_zoom_checkbox(self) -> QtWidgets.QCheckBox:
        """The **Keep zoom** box (#1957): on, a new molecule keeps the zoom."""
        return self._keep_zoom_checkbox

    @property
    def keep_zoom(self) -> bool:
        """Whether a new molecule keeps the zoom of the time plots (#1957)."""
        return self._keep_zoom

    @property
    def intensity_time_values(self) -> bool:
        """Whether the intensity plot shows its own time-axis values (#1957)."""
        return self._intensity_time_values

    @property
    def time_checkbox(self) -> QtWidgets.QCheckBox:
        """The seconds/frame-index toggle ``QCheckBox``."""
        return self._time_checkbox

    @property
    def efficiency_checkbox(self) -> QtWidgets.QCheckBox:
        """The apparent/corrected toggle ``QCheckBox``, **Corrected E** (#362).

        Checked while the corrected side is chosen and available; off while the corrected
        view is not available ([`corrected_refusal`][]).
        """
        return self._efficiency_checkbox

    @property
    def intensity_mode_combo(self) -> QtWidgets.QComboBox:
        """The **Intensity** switch: Relative, Normalized or ND-Raw (#364)."""
        return self._intensity_combo

    @property
    def intensity_mode(self) -> IntensityMode:
        """What the intensity panel draws: ``"relative"``, ``"normalized"`` or ``"raw"`` (#364)."""
        return self._intensity_mode

    @property
    def grid_visible(self) -> bool:
        """Whether the three plots show their grid (the **G** key toggles it, #364)."""
        return self._grid

    @property
    def outside_window(self) -> tuple[tuple[int, int], ...]:
        """The shaded frame ranges outside the analysis window, as trace-relative ``[start, stop)``.

        ``()`` with no trace, no known window, or a window over the whole trace (#364). Each
        range is shaded on the intensity and the FRET panel.
        """
        trace, window = self._trace, self._shown_window
        if trace is None or window is None:
            return ()
        ranges = ((0, window[0]), (window[1], trace.n_frames))
        return tuple((start, stop) for start, stop in ranges if start < stop)

    @property
    def outside_window_shades(self) -> tuple[tuple[pg.LinearRegionItem, pg.LinearRegionItem], ...]:
        """The shades before and after the window, on the intensity then the FRET panel."""
        return self._outside_shades

    @property
    def bleach_marks(self) -> tuple[int | None, int | None]:
        """The marked ``(donor, acceptor)`` first-bleach frames, trace-relative (#364).

        A channel is ``None`` with no trace, with no stored bleach frames, or when it does not
        bleach within the trace (its stored frame is the trace end).
        """
        trace = self._trace
        if trace is None or trace.bleach_frames is None:
            return (None, None)
        donor, acceptor = (f if f < trace.n_frames else None for f in trace.bleach_frames)
        return donor, acceptor

    @property
    def bleach_lines(self) -> tuple[pg.InfiniteLine, pg.InfiniteLine]:
        """The intensity panel's dotted donor and acceptor first-bleach lines."""
        return self._bleach_lines

    @property
    def displayed_intensity(self) -> tuple[np.ndarray, np.ndarray, np.ndarray | None] | None:
        """``(donor, acceptor, total)`` as the intensity panel draws them, or ``None`` (#364).

        [`TraceView.intensity`][tether.gui.trace_dock.TraceView] in [`intensity_mode`][];
        ``total`` is ``None`` outside ND-Raw, where no total curve is drawn.
        """
        return None if self._trace is None else self._trace.intensity(self._intensity_mode)

    @property
    def intensity_plot(self) -> pg.PlotItem:
        """The top-left ``PlotItem``: the donor/acceptor/total intensity time-series (a.u.)."""
        return self._intensity_plot

    @property
    def fret_plot(self) -> pg.PlotItem:
        """The middle-left ``PlotItem``: the FRET-efficiency time-series and its step overlay."""
        return self._fret_plot

    @property
    def fret_label(self) -> str:
        """The FRET panel's axis label: ``"apparent E"`` or ``"corrected E"`` (#362)."""
        return _CORRECTED_LABEL if self.efficiency == "corrected" else _FRET_LABEL

    @property
    def fret_note(self) -> str | None:
        """The note on the FRET panel, or ``None`` while it shows none (#362).

        [`NO_CORRECTION_TEXT`][] for a molecule with no valid correction while the corrected
        side is chosen, [`IDEALIZATION_HIDDEN_TEXT`][] while corrected E shows over an
        idealized molecule, and [`idealized_path_text`][] while the path of a named
        model is drawn (#2132). A molecule with no valid correction and a drawn path shows
        both, one on each line.
        """
        return self._fret_note_text

    @property
    def intensity_histogram(self) -> pg.PlotItem:
        """The top-right ``PlotItem``: the intensity panel's total-intensity marginal (y-linked)."""
        return self._intensity_hist

    @property
    def fret_histogram(self) -> pg.PlotItem:
        """The middle-right ``PlotItem``: the FRET marginal, y-linked to the FRET panel."""
        return self._fret_hist

    @property
    def view_options_button(self) -> QtWidgets.QToolButton:
        """The **View options** button at the right end of the legend (#1960)."""
        return self._view_options_button

    @property
    def view_options_menu(self) -> QtWidgets.QMenu:
        """The **View options** menu: one check box for each of [`TRACE_PARTS`][] (#1960)."""
        return self._view_options_menu

    def part_action(self, part: TracePart) -> Any:
        """The ``QAction`` (a check box in **View options**) that hides and shows ``part``."""
        return self._part_actions[self._checked_part(part)]

    def part_shown(self, part: TracePart) -> bool:
        """Whether ``part``, one of [`TRACE_PARTS`][], shows on the panel (#1960)."""
        return self._shown_parts[self._checked_part(part)]

    @property
    def hidden_parts(self) -> frozenset[TracePart]:
        """The optional parts **View options** hides now; empty by default (#1960)."""
        return frozenset(part for part in TRACE_PARTS if not self._shown_parts[part])

    @property
    def crosscorr_plot(self) -> pg.PlotItem:
        """The bottom-left ``PlotItem``: the trace's donor–acceptor cross-correlation vs lag."""
        return self._crosscorr_plot

    @property
    def crosscorr_curve(self) -> pg.PlotDataItem:
        """The cross-correlation curve; empty while the panel shows its empty state."""
        return self._crosscorr_curve

    @property
    def crosscorr(self) -> CrossCorrelation | None:
        """The displayed trace's cross-correlation, or ``None`` when none is drawn.

        ``None`` with no trace, or when [`crosscorr_message`][] says why the trace
        has no curve to show. The lags are in frames whatever the time mode.
        """
        return self._crosscorr

    @property
    def crosscorr_message(self) -> str | None:
        """The panel's empty-state note, or ``None`` while it shows a curve or no trace."""
        return self._crosscorr_message

    @property
    def crosscorr_max_lag(self) -> int:
        """Frames either side of lag 0 on the cross-correlation panel."""
        return self._crosscorr_max_lag

    @property
    def donor_curve(self) -> pg.PlotDataItem:
        """The green donor-intensity curve (a.u.) in the intensity panel."""
        return self._donor_curve

    @property
    def acceptor_curve(self) -> pg.PlotDataItem:
        """The red acceptor-intensity curve (a.u.) in the intensity panel."""
        return self._acceptor_curve

    @property
    def total_curve(self) -> pg.PlotDataItem:
        """The grey total-intensity (donor + acceptor) curve (a.u.), hidden outside ND-Raw."""
        return self._total_curve

    @property
    def acceptor_histogram_bars(self) -> pg.BarGraphItem | None:
        """The acceptor's marginal bars, drawn beside the donor's outside ND-Raw (#364)."""
        return self._acceptor_bars

    @property
    def fret_histogram_bars(self) -> pg.BarGraphItem | None:
        """The E histogram's bars, or ``None`` while it is hidden or has no trace (#1960)."""
        return self._fret_bars

    @property
    def intensity_histogram_bars(self) -> pg.BarGraphItem | None:
        """The intensity marginal's bars: the total in ND-Raw, else the donor (#364)."""
        return self._intensity_bars

    @property
    def fret_curve(self) -> pg.PlotDataItem:
        """The blue FRET-efficiency curve in the FRET panel, broken at non-finite samples.

        It draws [`displayed_e`][] over the whole trace: apparent E, or corrected E on the
        corrected side (#362). It is drawn faint and does not set the panel's auto range;
        [`fret_window_curve`][] draws the frames inside the analysis window over it (#1959).
        """
        return self._fret_curve

    @property
    def fret_window_curve(self) -> pg.PlotDataItem:
        """The part of [`fret_curve`][] inside the analysis window, at full contrast (#1959).

        The same values, with ``NaN`` on each frame outside the window, so the curve breaks
        there. It is the only E curve that sets the FRET panel's auto range. With no window it
        draws the whole trace.
        """
        return self._fret_window_curve

    @property
    def idealization_curve(self) -> pg.PlotDataItem:
        """The idealized-path step overlay (empty/hidden until [`set_idealization`][])."""
        return self._idealization_curve

    @property
    def analysis_window(self) -> tuple[int, int] | None:
        """The analysis window drawn, as trace-relative ``(start, stop)`` frames, or ``None``.

        ``None`` means no window is known and the whole trace is shown as analysed. While an
        edge is dragged this stays the window as it was; [`window_drag`][] is the new one.
        """
        return self._window

    @property
    def window_drag(self) -> tuple[int, int] | None:
        """The window the drag of an edge would give now, or ``None`` with no drag (#1956)."""
        return self._drag_window

    @property
    def _shown_window(self) -> tuple[int, int] | None:
        """The window the plots draw: the dragged one while an edge moves, else the stored."""
        return self._window if self._drag_window is None else self._drag_window

    @property
    def window_lines(self) -> tuple[pg.InfiniteLine, pg.InfiniteLine]:
        """The FRET panel's two analysis-window bound lines (hidden with no window)."""
        return self._window_lines

    @property
    def window_grips(self) -> tuple[pg.InfiniteLine, pg.InfiniteLine]:
        """The same two bounds on the intensity panel (#1956), drawn only under the pointer."""
        return self._window_grips

    @property
    def window_actions(self) -> tuple[Any, Any]:
        """**Start window here** and **End window here** of the plots' context menu (#1956)."""
        return self._window_actions

    @property
    def calibration_window(self) -> tuple[int, int] | None:
        """The calibration window drawn, as trace-relative ``(start, stop)``, or ``None``."""
        return self._calibration

    @property
    def calibration_band(self) -> pg.LinearRegionItem:
        """The intensity panel's calibration-window band.

        Hidden with no window, with a window that covers the whole trace, and while the
        **Calibration band** box is off (#1958).
        """
        return self._calibration_band

    @property
    def calibration_band_checkbox(self) -> QtWidgets.QCheckBox:
        """The **Calibration band** box (#1958): off hides the band and its legend entry."""
        return self._calibration_checkbox

    @property
    def calibration_band_shown(self) -> bool:
        """Whether the calibration band is chosen to show (#1958); on by default."""
        return self._calibration_shown

    @property
    def calibration_legend_text(self) -> str:
        """The legend's name for the calibration window, as it reads now (#1958)."""
        return self._calibration_label.text()

    @property
    def cursor_lines(self) -> tuple[pg.InfiniteLine, pg.InfiniteLine]:
        """The frame cursor's draggable lines, on the intensity and the FRET panel (#366)."""
        return self._cursor_lines

    @property
    def frame_cursor(self) -> int | None:
        """The frame the cursor marks, as a frame index **into the trace**, or ``None``.

        ``None`` while no trace is shown. A new trace keeps the cursor frame, moved to
        the trace's last frame when the new trace is shorter, so a selection of another
        molecule of the same movie stays on the same movie frame (#366).
        """
        return self._cursor_frame

    @property
    def idealized_path(self) -> np.ndarray | None:
        """The current per-frame idealization overlay array, or ``None`` if unset."""
        return self._idealized

    @property
    def idealization_shown(self) -> bool:
        """Whether the idealized path and its state markers show when there is one (#1972)."""
        return self._idealization_shown

    @property
    def state_marker_levels(self) -> tuple[float, ...]:
        """The E level of each state marker the E histogram draws now, ascending (#1972).

        One per state the drawn path visits; empty with no path, while the path is hidden,
        or while the panel shows corrected E, over which the path is not drawn (#362).
        """
        return tuple(float(marker.value()) for marker in self._state_markers)

    @property
    def state_markers(self) -> tuple[pg.InfiniteLine, ...]:
        """The E histogram's state-level markers, horizontal lines (#1972)."""
        return tuple(self._state_markers)

    @property
    def trace(self) -> TraceView | None:
        """The currently displayed [`TraceView`][], or ``None``."""
        return self._trace

    @property
    def time_mode(self) -> TimeMode:
        """The *effective* x-axis mode given the current trace's ``frame_time``."""
        if self._time_mode == "seconds" and self._trace is not None and self.seconds_available:
            return "seconds"
        return "frames" if self._trace is not None else self._time_mode

    @property
    def seconds_available(self) -> bool:
        """Whether the current trace can show a seconds axis (has a ``frame_time``)."""
        return self._trace is not None and self._trace.frame_time is not None

    @property
    def efficiency_preference(self) -> Efficiency:
        """The chosen side of the apparent/corrected toggle, available or not (#362)."""
        return self._efficiency

    @property
    def corrected_refusal(self) -> str | None:
        """Why the corrected view is not available, or ``None`` while it is (#362)."""
        return self._corrected_refusal

    @property
    def efficiency(self) -> Efficiency:
        """The *effective* FRET efficiency of the FRET panel (#362).

        ``"corrected"`` while the corrected side is chosen, the corrected view is available
        ([`corrected_refusal`][] is ``None``), and the shown molecule carries a valid
        correction; ``"apparent"`` otherwise. With no trace, the chosen side while it is
        available.
        """
        if self._efficiency != "corrected" or self._corrected_refusal is not None:
            return "apparent"
        if self._trace is not None and self._trace.correction is None:
            return "apparent"
        return "corrected"

    @property
    def displayed_e(self) -> np.ndarray | None:
        """The FRET efficiency the panel draws for the shown trace, or ``None`` with none."""
        return None if self._trace is None else self._displayed(self._trace)

    def _displayed(self, trace: TraceView) -> np.ndarray:
        """Corrected E of ``trace`` on the effective corrected side, else its apparent E."""
        corrected = trace.corrected_e if self.efficiency == "corrected" else None
        return trace.apparent_e if corrected is None else corrected

    # --- display -------------------------------------------------------------

    def set_trace(self, trace: TraceView) -> None:
        """Display ``trace``, replacing any previous one, and refresh histograms."""
        if not isinstance(trace, TraceView):
            raise TypeError(f"set_trace expects a TraceView, got {type(trace).__name__}")
        self._end_window_drag()  # the drag was the previous molecule's
        self._menu_frame = None
        self._trace = trace
        # A new molecule invalidates any prior idealization overlay (_render below
        # hides it via _render_idealization); the shell then gives this one's own (#2132).
        self._idealized = None
        self._idealized_model = None
        self._idealized_left_out_by = None
        # The reason row showed the previous molecule; the shell shows this one's.
        self._reject_reason.clear()
        self._tags.clear()
        self._window = trace.analysis_window
        self._sync_window_actions()
        self._calibration = trace.calibration_window
        # The cross-correlation depends only on the trace, so it is computed once
        # here; a time-mode toggle only re-lays its lag axis (_render_crosscorr). A hidden
        # one is not computed (#1960); showing it again computes it (set_part_shown).
        if self._shown_parts["crosscorr"]:
            self._crosscorr, self._crosscorr_message = self._compute_crosscorr(trace)
        else:
            self._crosscorr, self._crosscorr_message = None, None

        self._sync_time_checkbox()

        last = trace.n_frames - 1
        self._cursor_frame = 0 if self._cursor_frame is None else min(self._cursor_frame, last)
        self._render()
        if not self._keep_zoom:
            self.reset_view()

    def set_frame_time(self, frame_time: float | None) -> None:
        """Give the shown trace a new ``frame_time`` and re-render (#1517).

        Unlike [`set_trace`][], this keeps the idealization overlay and the windows: only
        the time scale changes. ``None`` leaves the frame-index axis. Raises if no trace is
        shown, or as [`TraceView`][] for a ``frame_time`` that is not finite and positive.
        """
        if self._trace is None:
            raise RuntimeError("set_trace before its frame time")
        self._trace = replace(self._trace, frame_time=frame_time)
        self._sync_time_checkbox()
        self._render()

    def gate_time_axis(self, require: Callable[..., Any], has_movie: Callable[[str], bool]) -> Any:
        """Hand the **Time axis in seconds** checkbox to the shell's gate and return it (#2625).

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require]. The
        checkbox needs an open project, then a shown trace whose movie has a verified frame
        time (FR-WORKFLOW-4, #898, #941). ``has_movie`` says whether the open project records the
        movie of an id: only such a movie has a frame time to confirm. From then on the gate
        owns its enabled state, tooltip and accessible description.
        """
        from tether.gui.requirements import PROJECT_OPEN

        self._time_gate = require(
            self._time_checkbox, PROJECT_OPEN, rule=lambda: self._time_axis_rule(has_movie)
        )
        return self._time_gate

    def _time_axis_rule(self, has_movie: Callable[[str], bool]) -> str | None:
        """Why the shown trace has no seconds axis, or ``None`` when it has one."""
        if self._trace is None:
            return NO_TRACE_TIME_TEXT
        if self._trace.frame_time is not None:
            return None
        movie_id = self._trace.movie_id
        return NO_FRAME_TIME_TEXT if movie_id and has_movie(movie_id) else NO_MOVIE_TIME_TEXT

    def _sync_time_checkbox(self) -> None:
        """Turn the seconds checkbox on or off for the shown trace, and check the axis in use."""
        if self._time_gate is not None:
            self._time_gate.recheck()
        else:
            self._time_checkbox.setEnabled(self.seconds_available)
        self._time_checkbox.blockSignals(True)
        self._time_checkbox.setChecked(self.time_mode == "seconds")
        self._time_checkbox.blockSignals(False)

    def connect_window_edge(self, callback: Callable[[int, int], object]) -> None:
        """Call ``callback(bound, frame)`` when the mouse moved an edge of the window (#1956).

        Once per finished drag that changed the window, and once per **Start window here** or
        **End window here**. ``bound`` is 0 for the start and 1 for the end, and ``frame`` the
        new value of that bound in the trace-relative ``(start, stop)``, so for the end it is
        the first frame after the window. The dock keeps showing the earlier window until
        [`set_analysis_window`][] gives it the stored one. Until a callback is connected, the
        edges cannot be dragged and the two menu items are off.
        """
        self._window_edge_callbacks.append(callback)
        self._sync_window_actions()

    def set_frame_cursor(self, frame: int) -> None:
        """Move the frame cursor to trace frame ``frame`` (a call, not a drag: no callback).

        The frame-cursor callbacks fire only when the user drags the cursor, so a caller
        that keeps the cursor in step with something else (the movie panel, #366) cannot
        start a loop. Raises if no trace is shown or ``frame`` is not a frame of it.
        """
        if self._trace is None:
            raise RuntimeError("set_trace before its frame cursor")
        if isinstance(frame, bool) or not isinstance(frame, int | np.integer):
            raise TypeError(f"frame must be an integer, got {frame!r}")
        if not 0 <= int(frame) < self._trace.n_frames:
            raise ValueError(
                f"frame must be in [0, {self._trace.n_frames}) for this trace, got {frame}"
            )
        self._cursor_frame = int(frame)
        self._render_cursor()

    def connect_frame_cursor(self, callback: Callable[[int], object]) -> None:
        """Call ``callback(frame)`` each time a drag moves the cursor to another frame.

        ``frame`` is the new trace-relative cursor frame. Moving the cursor with
        [`set_frame_cursor`][] calls nothing.
        """
        self._cursor_callbacks.append(callback)

    def disconnect_frame_cursor(self) -> None:
        """Detach every callback registered by [`connect_frame_cursor`][]."""
        self._cursor_callbacks.clear()

    def set_time_mode(self, mode: TimeMode) -> None:
        """Set the x-axis to ``"seconds"`` or ``"frames"`` and re-render.

        Requesting ``"seconds"`` for a trace with no ``frame_time`` falls back to
        the frame-index axis rather than fabricating a time scale.
        """
        if mode not in ("seconds", "frames"):
            raise ValueError(f"mode must be 'seconds' or 'frames', got {mode!r}")
        self._time_mode = mode
        self._sync_time_checkbox()
        if self._trace is not None:
            self._render()

    def set_intensity_mode(self, mode: IntensityMode) -> None:
        """Choose what the intensity panel draws and re-render (#364).

        ``"relative"``, ``"normalized"`` or ``"raw"``, as
        [`TraceView.intensity`][tether.gui.trace_dock.TraceView] computes them. The switch
        follows. The y-axis label and unit say which, and the axis ranges itself again on the
        new values. Raises `ValueError` for any other value.
        """
        if mode not in INTENSITY_MODE_LABELS:
            raise ValueError(f"mode must be one of {sorted(INTENSITY_MODE_LABELS)}, got {mode!r}")
        self._intensity_mode = mode
        blocker = self._intensity_combo.blockSignals(True)
        self._intensity_combo.setCurrentIndex(self._intensity_combo.findData(mode))
        self._intensity_combo.blockSignals(blocker)
        self._apply_intensity_labels()
        self._intensity_plot.enableAutoRange(axis="y", enable=True)
        if self._trace is not None:
            self._render()

    def reset_view(self) -> None:
        """Return every plot to its full range, the time plots to the whole trace (#1957).

        The time axis and the intensity axis range themselves on the trace again, as on a
        first show, and the FRET axis goes back to ``0-1``. The cross-correlation goes back to
        every lag it shows and to ``-1`` to ``1``, and the histograms' count axes range
        themselves on their bars again (#2152). The **Reset view** button and its curation key
        call this. Without a trace it does nothing.
        """
        if self._trace is None:
            return
        view = self._intensity_plot.getViewBox()
        view.enableAutoRange(x=True, y=True)
        view.updateAutoRange()
        self._fret_plot.setYRange(*_FRET_RANGE, padding=0)
        # The histograms' value axes follow the time plots (y-linked); the count axes do not.
        for histogram in (self._intensity_hist, self._fret_hist):
            histogram.getViewBox().enableAutoRange(x=True)
        self._show_every_lag()
        self._crosscorr_plot.setYRange(*_CROSSCORR_RANGE, padding=0)
        self._sync_time_values()

    def set_keep_zoom(self, keep: bool) -> None:
        """Keep the zoom when another molecule shows (``True``), or show its whole trace."""
        self._keep_zoom = bool(keep)
        blocker = self._keep_zoom_checkbox.blockSignals(True)
        self._keep_zoom_checkbox.setChecked(self._keep_zoom)
        self._keep_zoom_checkbox.blockSignals(blocker)

    def set_calibration_band_shown(self, shown: bool) -> None:
        """Show (``True``) or hide the calibration band and its legend entry (#1958).

        A call, not a click: the callbacks of [`connect_calibration_band`][] are not told,
        so the shell can apply the stored choice without writing it back.
        """
        self._calibration_shown = bool(shown)
        blocker = self._calibration_checkbox.blockSignals(True)
        self._calibration_checkbox.setChecked(self._calibration_shown)
        self._calibration_checkbox.blockSignals(blocker)
        self._render_calibration(self._axis_step() if self._trace is not None else 1.0)

    def connect_calibration_band(self, callback: Callable[[bool], object]) -> None:
        """Call ``callback(shown)`` each time a click on **Calibration band** changes it."""
        self._calibration_callbacks.append(callback)

    def _on_calibration_checkbox_toggled(self, checked: bool) -> None:
        self.set_calibration_band_shown(checked)
        for callback in list(self._calibration_callbacks):
            callback(self._calibration_shown)

    def set_part_shown(self, part: TracePart, shown: bool) -> None:
        """Show (``True``) or hide ``part``, one of [`TRACE_PARTS`][] (#1960).

        A hidden part leaves the plot grid, so the traces take its area, and is not computed;
        a part shown again is computed for the shown trace. A call, not a click: the callbacks
        of [`connect_hidden_parts`][] are not told, so the shell can apply the stored choice
        without writing it back. Raises `ValueError` for a name not in [`TRACE_PARTS`][].
        """
        part = self._checked_part(part)
        shown = bool(shown)
        action = self._part_actions[part]
        blocker = action.blockSignals(True)
        action.setChecked(shown)
        action.blockSignals(blocker)
        if self._shown_parts[part] == shown:
            return
        self._shown_parts[part] = shown
        plot = {
            "crosscorr": self._crosscorr_plot,
            "intensity_histogram": self._intensity_hist,
            "fret_histogram": self._fret_hist,
        }[part]
        if shown:
            row, col = _PART_CELLS[part]
            self._graphics.addItem(plot, row=row, col=col)
            plot.setVisible(True)
            # A theme change styles only the plots in the grid, so a part hidden across one
            # takes the current theme as it comes back.
            theme.style_graphics(self._graphics, self._theme)
        else:
            self._graphics.removeItem(plot)
        self._graphics.ci.layout.activate()
        trace = self._trace
        if part == "crosscorr":
            if shown and trace is not None:
                self._crosscorr, self._crosscorr_message = self._compute_crosscorr(trace)
                self._render_crosscorr()
            elif not shown:
                self._crosscorr, self._crosscorr_message = None, None
                self._crosscorr_curve.setData([], [])
                self._show_crosscorr_text(False)
        elif not shown:
            self._remove_bars(part)
        elif trace is not None:
            self._render()

    def set_hidden_parts(self, parts: Iterable[TracePart]) -> None:
        """Hide exactly ``parts`` and show every other of [`TRACE_PARTS`][] (#1960).

        A call, not a click, as [`set_part_shown`][]. Raises `ValueError`, and changes
        nothing, for a name not in [`TRACE_PARTS`][].
        """
        hidden = {self._checked_part(part) for part in parts}
        for part in TRACE_PARTS:
            self.set_part_shown(part, part not in hidden)

    def connect_hidden_parts(self, callback: Callable[[frozenset[TracePart]], object]) -> None:
        """Call ``callback(hidden_parts)`` each time a click in **View options** changes it."""
        self._parts_callbacks.append(callback)

    def _on_part_action_toggled(self, part: TracePart, checked: bool) -> None:
        self.set_part_shown(part, checked)
        hidden = self.hidden_parts
        for callback in list(self._parts_callbacks):
            callback(hidden)

    @staticmethod
    def _checked_part(part: object) -> TracePart:
        if part not in TRACE_PARTS:
            raise ValueError(f"part must be one of {list(TRACE_PARTS)}, got {part!r}")
        return part  # type: ignore[return-value]

    def set_grid(self, visible: bool) -> None:
        """Show or hide the grid of the intensity, FRET and cross-correlation plots (#364)."""
        self._grid = bool(visible)
        self._apply_grid()

    def toggle_grid(self) -> bool:
        """Flip the grid (the **G** key, #364) and return whether it now shows."""
        self.set_grid(not self._grid)
        return self._grid

    def set_efficiency(self, efficiency: Efficiency) -> None:
        """Choose the side of the apparent/corrected toggle and re-render (#362).

        A call, not a click: the efficiency callbacks are not told. ``"corrected"`` while the
        correction state does not allow the corrected view is kept as the choice and takes
        effect once [`set_corrected_refusal`][] allows it; until then the panel shows
        apparent E. Raises `ValueError` for any other value.
        """
        if efficiency not in ("apparent", "corrected"):
            raise ValueError(f"efficiency must be 'apparent' or 'corrected', got {efficiency!r}")
        self._efficiency = efficiency
        self._sync_efficiency_checkbox()
        self._render_efficiency()

    def set_corrected_refusal(self, refusal: str | None) -> None:
        """Say whether the corrected view is available, and re-render (#362).

        ``None`` means it is. The correction state allows it from CALIBRATION_APPROVED on, as
        [`corrected_view_refusal`][tether.services.corrections.corrected_view_refusal]
        decides, and the shell can still refuse it for a reason of its own, such as traces on
        the raw layer or stored factors it could not read. Otherwise ``refusal`` is the
        reason: the **Corrected E** checkbox is off and
        unchecked, its tooltip says why, and the panel shows apparent E. The chosen side is
        kept. Under the shell's gate ([`gate_efficiency`][]) the gate shows the reason.
        """
        self._corrected_refusal = refusal
        if self._efficiency_gate is not None:
            self._efficiency_gate.recheck()
        else:
            self._efficiency_checkbox.setEnabled(refusal is None)
            self._efficiency_checkbox.setToolTip(
                "" if refusal is None else f"Not available: {refusal}."
            )
        self._sync_efficiency_checkbox()
        self._render_efficiency()

    def gate_efficiency(self, require: Callable[..., Any]) -> Any:
        """Hand the **Corrected E** checkbox to the shell's requirement gate and return it.

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require]. The
        checkbox needs an open project, then a correction state that allows the corrected
        view: its rule gives [`corrected_refusal`][] (FR-WORKFLOW-4, #898). From then on the
        gate owns its enabled state, tooltip and accessible description.
        """
        from tether.gui.requirements import PROJECT_OPEN

        # The gate restores the tooltip the box had when it was installed, so drop the
        # build-time "Not available" text: an enabled box then says nothing, and the rule
        # still gives the reason while it is off (#1771).
        self._efficiency_checkbox.setToolTip("")
        self._efficiency_gate = require(
            self._efficiency_checkbox, PROJECT_OPEN, rule=self._efficiency_rule
        )
        return self._efficiency_gate

    def _efficiency_rule(self) -> str | None:
        refusal = self._corrected_refusal
        return None if refusal is None else f"Not available: {refusal}."

    def connect_efficiency(self, callback: Callable[[Efficiency], object]) -> None:
        """Call ``callback(efficiency)`` each time a click on **Corrected E** changes the side.

        ``efficiency`` is the new chosen side. [`set_efficiency`][] calls nothing, so a caller
        that keeps another view on the same side (the Analyze page) cannot start a loop.
        """
        self._efficiency_callbacks.append(callback)

    def set_correction(self, correction: tuple[float, float] | None) -> None:
        """Give the shown trace a new correction and re-render (#362).

        Like [`set_frame_time`][], this keeps the idealization overlay and the windows: only
        the factors change, after a correction pass or a review changed them. Raises if no
        trace is shown, or as [`TraceView`][] for factors that are not valid.
        """
        if self._trace is None:
            raise RuntimeError("set_trace before its correction")
        self._trace = replace(self._trace, correction=correction)
        self._render()

    def set_analysis_window(self, window: tuple[int, int] | None) -> None:
        """Redraw the current trace's analysis window after it was edited (#359).

        ``window`` is trace-relative ``(start, stop)``, as
        [`TraceView.analysis_window`][tether.gui.trace_dock.TraceView]; ``None`` shows
        the whole trace. The bound lines and the shade move, the idealization overlay is
        redrawn inside the new bounds, and the shown trace takes the new window, so the
        **Normalized** intensities scale over it (#364): the window on screen is the stored
        one. Raises if no trace is shown or the window does not fit it.
        """
        if self._trace is None:
            raise RuntimeError("set_trace before its analysis window")
        checked = None if window is None else _checked_window(window, self._trace.n_frames)
        self._end_window_drag()  # it started from the window this call replaces
        self._window = checked
        self._trace = replace(self._trace, analysis_window=self._window)
        self._render()

    def clear(self) -> None:
        """Remove the current trace and blank every curve/histogram, the reason and tag rows."""
        self._end_window_drag()
        self._menu_frame = None
        self._trace = None
        self._reject_reason.clear()
        self._tags.clear()
        self._idealized = None
        self._idealized_model = None
        self._idealized_left_out_by = None
        self._window = None
        self._calibration = None
        self._cursor_frame = None
        self._sync_window_actions()
        self._sync_time_checkbox()
        for line in (
            *self._window_lines,
            *self._window_grips,
            *self._cursor_lines,
            *self._bleach_lines,
        ):
            line.setVisible(False)
        for pair in self._outside_shades:
            for shade in pair:
                shade.setVisible(False)
        self._calibration_band.setVisible(False)
        self._legend_entries["calibration"].setVisible(False)
        for curve in (
            self._donor_curve,
            self._acceptor_curve,
            self._total_curve,
            self._fret_curve,
            self._fret_window_curve,
        ):
            curve.setData([], [])
        self._idealization_curve.setData([], [])
        self._idealization_curve.setVisible(False)
        self._draw_state_markers(np.empty(0))
        self._crosscorr = None
        self._crosscorr_message = None
        self._crosscorr_curve.setData([], [])
        self._show_crosscorr_text(False)
        self._set_crosscorr_axis_label()
        self._render_efficiency()
        self._remove_bars()

    def set_idealization(
        self,
        idealized: np.ndarray,
        model_name: str | None = None,
        *,
        left_out_by: str | None = None,
    ) -> None:
        """Draw the idealized FRET **step overlay** over the FRET panel (§7.4).

        ``idealized`` is the per-frame idealized FRET level for the *current* trace
        (the row [`tether.project.idealize.idealize_molecules`][] returns), NaN
        outside the molecule's analysis window. It must be a 1-D array matching the
        displayed trace length. Only the (contiguous) in-window finite span is
        drawn, as a centred step aligned to the FRET curve's x-axis; a toggle
        between the seconds and frame-index axes re-lays it. Raises if no trace is
        shown yet or the length disagrees — the overlay is always trace-relative.

        ``model_name`` is the stored model the path is from. The panel names it while the
        path is drawn ([`fret_note`][]), since two molecules can show paths of different
        models (#2132). ``left_out_by`` is a newer model that left the molecule out, which the
        panel names too (#2224).
        """
        if self._trace is None:
            raise RuntimeError("set_trace before its idealization overlay")
        # Copy + freeze (like TraceView) so the overlay never aliases the caller's
        # buffer: a later mutation of the passed array must not change what the dock
        # re-lays on the next toggle, and idealized_path hands back a read-only view.
        arr = np.array(idealized, dtype=np.float64, copy=True)
        if arr.ndim != 1 or arr.size != self._trace.n_frames:
            raise ValueError(
                "idealized must be a 1-D per-frame array of length "
                f"{self._trace.n_frames}, got shape {arr.shape}"
            )
        arr.setflags(write=False)
        self._idealized = arr
        self._idealized_model = model_name
        self._idealized_left_out_by = left_out_by
        self._render_idealization()

    def clear_idealization(self) -> None:
        """Hide the idealization step overlay (keeps the trace displayed)."""
        self._idealized = None
        self._idealized_model = None
        self._idealized_left_out_by = None
        self._render_idealization()

    def set_idealization_shown(self, shown: bool) -> None:
        """Show (``True``) or hide the idealized path and its state markers (#1972).

        A view: the path is kept, so showing it again draws it at once, and a new molecule
        keeps the choice. It writes nothing to the project.
        """
        self._idealization_shown = bool(shown)
        self._render_idealization()

    def toggle_idealization(self) -> bool:
        """Flip [`idealization_shown`][]; return the new value (the curation key's action)."""
        self.set_idealization_shown(not self._idealization_shown)
        return self._idealization_shown

    # --- internals -----------------------------------------------------------

    def _on_time_checkbox_toggled(self, checked: bool) -> None:
        self.set_time_mode("seconds" if checked else "frames")

    def _on_intensity_combo_changed(self, index: int) -> None:
        mode = self._intensity_combo.itemData(index)
        if mode in INTENSITY_MODE_LABELS and mode != self._intensity_mode:
            self.set_intensity_mode(mode)

    def _sync_time_values(self, *_: object) -> None:
        """Show the intensity plot's time-axis values while its range is not the FRET plot's."""
        (left, right), (f_left, f_right) = (
            self._intensity_plot.getViewBox().viewRange()[0],
            self._fret_plot.getViewBox().viewRange()[0],
        )
        tolerance = 1e-6 * max(abs(right - left), abs(f_right - f_left), 1e-12)
        show = abs(left - f_left) > tolerance or abs(right - f_right) > tolerance
        if show != self._intensity_time_values:
            self._intensity_time_values = show
            self._intensity_plot.getAxis("bottom").setStyle(showValues=show)

    def _apply_grid(self) -> None:
        for plot in (self._intensity_plot, self._fret_plot, self._crosscorr_plot):
            # Full opacity, as theme.style_graphics sets it: the token is the colour seen.
            plot.showGrid(x=self._grid, y=self._grid, alpha=1.0)
            # The axes draw the grid, and pyqtgraph puts them over the view box and its
            # curves, so a line would cut a trace into dashes (#2135).
            below = plot.getViewBox().zValue() - 1
            for name in ("left", "bottom", "top", "right"):
                plot.getAxis(name).setZValue(below)

    def _on_grid_toggled(self, _shown: bool) -> None:
        """Colour the grid that now shows, or the tick marks its pen draws while it is hidden."""
        theme.style_graphics(self._graphics, self._theme)

    def _apply_intensity_labels(self) -> None:
        label, units = _INTENSITY_LABELS[self._intensity_mode]
        self._intensity_plot.setLabel("left", label, units=units)

    def _on_efficiency_checkbox_toggled(self, checked: bool) -> None:
        efficiency: Efficiency = "corrected" if checked else "apparent"
        if efficiency == self._efficiency:
            return
        self.set_efficiency(efficiency)
        for callback in list(self._efficiency_callbacks):
            callback(efficiency)

    def _sync_efficiency_checkbox(self) -> None:
        """Check **Corrected E** while the corrected side is chosen and available."""
        checked = self._efficiency == "corrected" and self._corrected_refusal is None
        blocker = self._efficiency_checkbox.blockSignals(True)
        self._efficiency_checkbox.setChecked(checked)
        self._efficiency_checkbox.blockSignals(blocker)

    @staticmethod
    def _set_axis_label(plot: Any, name: str, text: str, units: str = "") -> None:
        """Label an axis of ``plot``, unless it says that already: a label is laid out anew."""
        axis = plot.getAxis(name)
        if (axis.labelText, axis.labelUnits) != (text, units):
            plot.setLabel(name, text, units=units)

    def _render_efficiency(self) -> None:
        """Re-draw what the side of the toggle changes, or only the label with no trace."""
        if self._trace is not None:
            self._render()
            return
        self._fret_plot.setLabel("left", self.fret_label)
        self._set_fret_note(None)

    def _set_fret_note(self, text: str | None) -> None:
        """Show ``text`` as the FRET panel's note in the theme's text colour, or hide it."""
        if text is None and self._fret_note_text is None:
            return  # no note, as before: its strip has no height
        self._fret_note_text = text
        # The label takes HTML, and a model's name can hold any character.
        shown = html.escape(text or "", quote=False).replace("\n", "<br>")
        self._fret_note.setText(shown, color=self._theme.color("text"), size="9pt")
        self._fret_note.setVisible(text is not None)
        self._fit_fret_note()

    def _fit_fret_note(self) -> None:
        """Give the note as many lines as it needs in the width of the panel, and its strip."""
        item = self._fret_note.item
        item.setTextWidth(-1)
        room = self._graphics.ci.geometry().width() - _NOTE_LEFT
        if 0 < room < item.boundingRect().width():
            item.setTextWidth(room)
        # The strip is a wider gap above the FRET row, so all rows of plots give height to it
        # and the E histogram stays level with the trace.
        height = item.boundingRect().height()
        self._fret_note_strip = 0.0 if self._fret_note_text is None else height
        self._graphics.ci.layout.setRowSpacing(0, _PLOT_GAP + self._fret_note_strip)
        self._place_fret_note()

    def _place_fret_note(self) -> None:
        """Put the note in the strip above the FRET plot, at the plot's left edge."""
        corner = (self._fret_plot.getViewBox().geometry().left(), -self._fret_note_strip)
        self._fret_note.anchor(itemPos=(0, 0), parentPos=(0, 0), offset=corner)

    def _fret_note_for(self, trace: TraceView) -> str | None:
        """The note the FRET panel shows for ``trace`` on the current side (#362)."""
        if self._efficiency != "corrected" or self._corrected_refusal is not None:
            return None
        if trace.correction is None:
            return NO_CORRECTION_TEXT
        if self._idealized is not None:
            return IDEALIZATION_HIDDEN_TEXT
        return None

    def _render(self) -> None:
        trace = self._trace
        if trace is None:  # _render is only reached with a trace; defensive guard
            return
        mode = self.time_mode
        x = trace.time_axis(mode)

        # The intensity panel in the chosen mode (#364): one set of arrays for the curves
        # and the marginal, so the two never disagree.
        donor, acceptor, total = trace.intensity(self._intensity_mode)
        self._donor_curve.setData(x, donor, connect="finite")
        self._acceptor_curve.setData(x, acceptor, connect="finite")
        if total is None:
            self._total_curve.setData([], [])
        else:
            self._total_curve.setData(x, total, connect="finite")
        self._total_curve.setVisible(total is not None)
        self._legend_entries["total"].setVisible(total is not None)
        # One array for the curve and its marginal, so the two never disagree (#362).
        efficiency = self._displayed(trace)
        self._fret_curve.setData(x, efficiency, connect="finite")
        self._fret_window_curve.setData(
            x, _inside_window(efficiency, self._shown_window), connect="finite"
        )
        self._set_axis_label(self._fret_plot, "left", self.fret_label)
        self._set_axis_label(
            self._fret_plot,
            "bottom",
            "Time" if mode == "seconds" else "Frame",
            "s" if mode == "seconds" else "",
        )

        # Marginal histograms: FRET pinned to 0-1; intensity auto-ranged on total. A hidden
        # one is not binned (#1960).
        if self._shown_parts["fret_histogram"]:
            f_counts, f_centers, f_width = _marginal_histogram(
                efficiency, _FRET_RANGE[0], _FRET_RANGE[1], _N_HIST_BINS
            )
            self._fret_bars = self._draw_bars(
                self._fret_hist, self._fret_bars, f_counts, f_centers, f_width, self._bar_brush()
            )
        if self._shown_parts["intensity_histogram"]:
            self._render_intensity_marginal(donor, acceptor, total)
        # Re-lay the idealization overlay and the window bounds on the (possibly new)
        # x-axis so a seconds/frame-index toggle moves them with the FRET curve.
        self._render_window()
        self._render_cursor()
        self._render_idealization()
        self._render_crosscorr()

    def _render_intensity_marginal(
        self, donor: np.ndarray, acceptor: np.ndarray, total: np.ndarray | None
    ) -> None:
        """Histogram the total in ND-Raw, or the donor and acceptor on shared bins (#364)."""
        if total is not None:
            counts, centers, width = _marginal_histogram(total, None, None, _N_HIST_BINS)
            self._intensity_bars = self._draw_bars(
                self._intensity_hist,
                self._intensity_bars,
                counts,
                centers,
                width,
                self._intensity_bar_brush(),
            )
            if self._acceptor_bars is not None:
                self._intensity_hist.removeItem(self._acceptor_bars)
                self._acceptor_bars = None
            return
        lo, hi = _shared_range(donor, acceptor)
        d_counts, d_centers, d_width = _marginal_histogram(donor, lo, hi, _N_HIST_BINS)
        a_counts, a_centers, a_width = _marginal_histogram(acceptor, lo, hi, _N_HIST_BINS)
        self._intensity_bars = self._draw_bars(
            self._intensity_hist,
            self._intensity_bars,
            d_counts,
            d_centers,
            d_width,
            self._intensity_bar_brush(),
        )
        self._acceptor_bars = self._draw_bars(
            self._intensity_hist,
            self._acceptor_bars,
            a_counts,
            a_centers,
            a_width,
            self._bar_brush("acceptor"),
        )

    def _render_cursor(self) -> None:
        """Place both cursor lines at the centre of the cursor frame, or hide them."""
        frame = self._cursor_frame
        self._placing_cursor = True
        try:
            for line in self._cursor_lines:
                if frame is None or self._trace is None:
                    line.setVisible(False)
                    continue
                line.setPos(frame * self._axis_step())
                line.setVisible(True)
        finally:
            self._placing_cursor = False

    def _on_cursor_dragged(self, line: Any) -> None:
        """A drag moved a cursor line: snap to the nearest frame, move both, tell the callbacks."""
        if self._placing_cursor or self._trace is None:
            return
        position = float(line.value())
        if not math.isfinite(position):
            return
        frame = min(max(round(position / self._axis_step()), 0), self._trace.n_frames - 1)
        changed = frame != self._cursor_frame
        self._cursor_frame = frame
        self._render_cursor()
        if changed:
            for callback in list(self._cursor_callbacks):
                callback(frame)

    def _render_window(self) -> None:
        """Place the two bound lines at the window's first frame and first frame after it.

        Each line sits on a frame edge (half a step before the frame), the same edges
        the idealization step overlay is drawn between. No window hides both lines.
        """
        window = self._shown_window
        step = self._axis_step() if self._trace is not None else 1.0
        self._render_calibration(step)
        self._render_segments(step)
        for lines in (self._window_lines, self._window_grips):
            if window is None or self._trace is None:
                for line in lines:
                    line.setVisible(False)
                continue
            for line, frame in zip(lines, window, strict=True):
                line.setPos((frame - 0.5) * step)
                line.setVisible(True)

    # --- the window by mouse (#1956) -----------------------------------------

    def _sync_window_actions(self) -> None:
        """Let the edges move and the menu items work while somebody listens and a trace shows."""
        on = bool(self._window_edge_callbacks)
        for line in (*self._window_lines, *self._window_grips):
            line.setMovable(on)
            line.setToolTip(WINDOW_EDGE_TEXT if on else ANALYSIS_WINDOW_TEXT)
        for action in self._window_actions:
            action.setEnabled(on and self._trace is not None)

    def _sync_pointer(self) -> None:
        """Show the resize pointer while it is over any edge, else the plots' own pointer.

        Asked of all the edges, because the edge the pointer enters is told before the one it
        leaves.
        """
        from pyqtgraph.Qt import QtCore

        viewport = self._graphics.viewport()
        if any(line.mouseHovering for line in (*self._window_lines, *self._window_grips)):
            viewport.setCursor(QtCore.Qt.CursorShape.SizeHorCursor)
        else:
            viewport.unsetCursor()

    def _nearest_line(self, edge: Any, event: Any) -> Any:
        """The draggable line of ``edge``'s plot nearest the pointer of ``event``.

        An edge sits half a frame from the frames beside it, so on a long trace the frame
        cursor, or the other edge of a short window, can be a pixel away. The nearer line
        takes the drag, so each of them can be reached from its own side.
        """
        view = edge.getViewBox()
        down = getattr(event, "buttonDownScenePos", None)
        x = view.mapSceneToView(event.scenePos() if down is None else down()).x()
        if edge in self._window_lines:
            lines = (*self._window_lines, self._cursor_lines[1])
        else:
            lines = (*self._window_grips, self._cursor_lines[0])
        shown = [line for line in lines if line.isVisible()]
        return min(shown, key=lambda line: abs(line.value() - x), default=None)

    def _begin_window_drag(self, bound: int) -> None:
        """Start the drag of the window's start (``bound`` 0) or end (1); ``Esc`` cancels it."""
        if self._trace is None or self._window is None:
            return
        self._end_window_drag()  # a drag whose release never came
        self._drag_bound, self._drag_window = bound, self._window
        from pyqtgraph.Qt import QtWidgets

        # On the application, because the drag leaves the keyboard focus where it was.
        app = QtWidgets.QApplication.instance()
        if app is not None:
            self._drag_key_filter = self._escape_filter_class(self)
            app.installEventFilter(self._drag_key_filter)

    def _move_window_drag(self, position: float) -> None:
        """Put the dragged edge at the frame edge nearest axis ``position`` and draw it."""
        bound, window, trace = self._drag_bound, self._drag_window, self._trace
        if bound is None or window is None or trace is None or not math.isfinite(position):
            return
        frame = round(position / self._axis_step() + 0.5)
        if bound == 0:
            wanted = (min(max(frame, 0), window[1] - 1), window[1])
        else:
            wanted = (window[0], max(min(frame, trace.n_frames), window[0] + 1))
        if wanted != window:
            self._drag_window = wanted
            self._draw_shown_window()

    def _finish_window_drag(self) -> None:
        """End the drag; tell the callbacks when the window it leaves is another one."""
        bound, wanted = self._drag_bound, self._drag_window
        self._cancel_window_drag()
        if bound is not None and wanted is not None and wanted != self._window:
            self._tell_window_edge(bound, wanted[bound])

    def _cancel_window_drag(self) -> None:
        """End the drag of an edge and draw the window as it was before it."""
        if self._end_window_drag():
            self._draw_shown_window()

    def _end_window_drag(self) -> bool:
        """Forget the drag and its key filter without drawing; return whether there was one."""
        if self._drag_key_filter is not None:
            from pyqtgraph.Qt import QtWidgets

            app = QtWidgets.QApplication.instance()
            if app is not None:
                app.removeEventFilter(self._drag_key_filter)
            self._drag_key_filter = None
        dragged = self._drag_window is not None
        self._drag_bound = self._drag_window = None
        return dragged

    def _draw_shown_window(self) -> None:
        """Redraw only what follows the window while an edge moves: edges, shades, bright E.

        The marginals, the **Normalized** scale and the idealized path wait for the stored
        window ([`set_analysis_window`][]).
        """
        trace = self._trace
        if trace is None:
            return
        self._render_window()
        self._fret_window_curve.setData(
            trace.time_axis(self.time_mode),
            _inside_window(self._displayed(trace), self._shown_window),
            connect="finite",
        )

    def _set_menu_position(self, position: float) -> None:
        """Note the frame at axis ``position``, where a time plot's context menu opens."""
        if self._trace is None or not math.isfinite(position):
            self._menu_frame = None
            return
        frame = round(position / self._axis_step())
        self._menu_frame = min(max(frame, 0), self._trace.n_frames - 1)

    def _set_edge_here(self, bound: int) -> None:
        """**Start window here** (``bound`` 0) or **End window here** (1) at the menu's frame."""
        frame = self._menu_frame
        if self._trace is not None and frame is not None:
            # The end is the first frame after the window, so the frame itself stays inside.
            self._tell_window_edge(bound, frame + bound)

    def _tell_window_edge(self, bound: int, frame: int) -> None:
        for callback in list(self._window_edge_callbacks):
            callback(bound, frame)

    def _render_calibration(self, step: float) -> None:
        """Draw the calibration band and name it in the legend (#928, #1958).

        No window, or the **Calibration band** box off, hides both. A window that covers the
        whole trace draws no band, which would only tint the whole plot, and its legend entry
        says so.
        """
        trace = self._trace
        calibration = self._calibration if trace is not None else None
        entry = self._legend_entries["calibration"]
        if calibration is None or trace is None or not self._calibration_shown:
            self._calibration_band.setVisible(False)
            entry.setVisible(False)
            return
        whole = calibration == (0, trace.n_frames)
        self._calibration_label.setText(_CALIBRATION_LEGEND_WHOLE if whole else _CALIBRATION_LEGEND)
        entry.setVisible(True)
        if whole:
            self._calibration_band.setVisible(False)
            return
        self._calibration_band.setRegion(
            ((calibration[0] - 0.5) * step, (calibration[1] - 0.5) * step)
        )
        self._calibration_band.setVisible(True)

    def _render_segments(self, step: float) -> None:
        """Shade the frames outside the window and mark the stored bleach frames (#364).

        Each shade spans whole frames, from the edge before its first frame to the edge
        after its last, the edges the window's bound lines sit on.
        """
        before_after = {start == 0: (start, stop) for start, stop in self.outside_window}
        for pair in self._outside_shades:
            for shade, is_before in zip(pair, (True, False), strict=True):
                frames = before_after.get(is_before)
                if frames is None:
                    shade.setVisible(False)
                    continue
                shade.setRegion(((frames[0] - 0.5) * step, (frames[1] - 0.5) * step))
                shade.setVisible(True)
        for line, frame in zip(self._bleach_lines, self.bleach_marks, strict=True):
            if frame is None:
                line.setVisible(False)
                continue
            line.setPos((frame - 0.5) * step)
            line.setVisible(True)

    def _compute_crosscorr(self, trace: TraceView) -> tuple[CrossCorrelation | None, str | None]:
        """Return ``(curve, None)`` for ``trace``, or ``(None, note)`` when there is none.

        The maths is [`tether.analysis.crosscorr.cross_correlation`][]'s, reached through
        [`tether.services.curation.cross_correlation`][]; this only decides when to ask
        it. Each refusal is a named empty state rather than a crash or a fabricated
        curve: a trace shorter than ``max_lag + 1`` frames, a non-finite frame (the
        function raises on one), or a flat channel (the function returns ``NaN`` at
        every lag).
        """
        max_lag = self._crosscorr_max_lag
        n = trace.n_frames
        if n < max_lag + 1:
            return None, (
                f"Trace too short for cross-correlation: {n} frame{'s' if n != 1 else ''}, "
                f"needs at least {max_lag + 1} for lags of ±{max_lag} frames"
            )
        if not (np.isfinite(trace.donor).all() and np.isfinite(trace.acceptor).all()):
            return None, "No cross-correlation: the trace has non-finite frames"
        cc = cross_correlation(trace.donor, trace.acceptor, max_lag=max_lag)
        if not np.isfinite(cc.values).any():
            return None, "No cross-correlation: a channel is constant, so it is undefined"
        return cc, None

    def _set_crosscorr_axis_label(self) -> None:
        seconds = self.time_mode == "seconds" and self.seconds_available
        units = "s" if seconds else "frames"
        axis = self._crosscorr_plot.getAxis("bottom")
        if axis.labelUnits == units:
            return  # the label says that already, and would be laid out anew
        # A lag in frames is a count: no SI prefix ("kframes", or "mframes" from a short axis
        # in seconds). pyqtgraph works a prefix out even as it turns them off, except for a
        # label that is hidden; setLabel shows it again.
        axis.showLabel(False)
        axis.enableAutoSIPrefix(seconds)
        axis.setLabel("Lag", units=units)

    def _render_crosscorr(self) -> None:
        """Draw the cross-correlation on the lag axis of the current time mode.

        Lags are frames; the seconds axis multiplies them by the same per-frame step
        as the time-series panels ([`_axis_step`][]), so one unit reads across the
        dock. With no curve the panel keeps its ``±max_lag`` axis and shows its note in
        place of the reference lines.
        """
        self._set_crosscorr_axis_label()
        step = self._axis_step()
        cc = self._crosscorr
        if cc is None:
            self._crosscorr_curve.setData([], [])
            self._crosscorr_text.setText(self._crosscorr_message or "")
            self._show_crosscorr_text(self._crosscorr_message is not None)
            self._fit_crosscorr_text()
        else:
            self._crosscorr_curve.setData(cc.lags.astype(np.float64) * step, cc.values)
            self._show_crosscorr_text(False)
        self._show_every_lag()

    def _show_crosscorr_text(self, shown: bool) -> None:
        """Show the reason for no curve, or else the reference lines, which would cross in it."""
        self._crosscorr_text.setVisible(shown)
        for line in (self._crosscorr_zero, self._crosscorr_lag0):
            line.setVisible(not shown)

    def _fit_crosscorr_text(self) -> None:
        """Give the empty-state text as many lines as it needs in the width of the plot."""
        item = self._crosscorr_text.textItem
        item.setTextWidth(-1)
        room = self._crosscorr_plot.getViewBox().width()
        if 0 < room < item.boundingRect().width():
            item.setTextWidth(room)
        self._crosscorr_text.updateTextPos()

    def _show_every_lag(self) -> None:
        """Range the lag axis on ``±max_lag`` frames, in the unit of the current time mode."""
        half = self._crosscorr_max_lag * self._axis_step()
        self._crosscorr_plot.setXRange(-half, half, padding=0)

    def _axis_step(self) -> float:
        """The x-axis spacing between adjacent frames in the effective time mode."""
        if (
            self.time_mode == "seconds"
            and self._trace is not None
            and self._trace.frame_time is not None
        ):
            return float(self._trace.frame_time)
        return 1.0

    def _render_idealization(self) -> None:
        """Draw ``self._idealized`` as a centred step over the FRET panel, or hide it.

        Uses ``stepMode="center"`` (pyqtgraph 0.14: ``len(x) == len(y) + 1``), so the
        in-window finite levels are bracketed by ``n + 1`` edges centred on the same
        frame positions as the FRET curve. Nothing to draw (no overlay, no trace, or
        an all-NaN path) hides the reserved curve. The E histogram's state markers follow
        the path drawn (#1972): one at each level it visits, none while it is hidden.
        """
        if self._trace is not None:
            self._set_fret_note(self._fret_note_for(self._trace))
        arr = self._idealized if self._idealization_shown else None
        if self.efficiency == "corrected":
            # The states were fitted on apparent E: their levels are not corrected E, so they
            # are not drawn over it (#362). The note says why; the path itself is kept.
            arr = None
        if arr is not None and self._window is not None:
            # Only the stored window is drawn: after a window edit the overlay shows
            # the fitted levels inside the new bounds and nothing outside them (#359).
            inside = np.zeros(arr.size, dtype=bool)
            inside[self._window[0] : self._window[1]] = True
            arr = np.where(inside, arr, np.nan)
        if arr is None or self._trace is None or not np.isfinite(arr).any():
            self._idealization_curve.setData([], [])
            self._idealization_curve.setVisible(False)
            self._draw_state_markers(np.empty(0))
            return
        # vbFRET idealizes one contiguous analysis window, so the finite span is a
        # single block; take first..last finite frame as that window.
        finite = np.flatnonzero(np.isfinite(arr))
        lo, hi = int(finite[0]), int(finite[-1]) + 1
        x = self._trace.time_axis(self.time_mode)[lo:hi]
        y = arr[lo:hi]
        edges = _step_edges(x, self._axis_step())
        self._idealization_curve.setData(edges, y)
        self._idealization_curve.setVisible(True)
        if self._idealized_model is not None:
            # Under the warning that apparent E stands in for corrected E, never over it (#362).
            named = idealized_path_text(self._idealized_model, self._idealized_left_out_by)
            lines = (self._fret_note_text, named)
            self._set_fret_note("\n".join(line for line in lines if line))
        self._draw_state_markers(state_levels(y))

    def _draw_state_markers(self, levels: np.ndarray) -> None:
        """Draw one horizontal line on the E histogram at each of ``levels`` (#1972)."""
        current = [float(marker.value()) for marker in self._state_markers]
        if current == [float(level) for level in levels]:
            return
        for marker in self._state_markers:
            self._fret_hist.removeItem(marker)
        self._state_markers = []
        pen = self._state_marker_pen(self._theme)
        for level in levels:
            marker = self._pg.InfiniteLine(pos=float(level), angle=0, movable=False, pen=pen)
            marker.setZValue(_IDEALIZED_Z)
            marker.setToolTip(f"State level: E = {float(level):.3f}")
            self._fret_hist.addItem(marker, ignoreBounds=True)
            self._state_markers.append(marker)

    def _state_marker_pen(self, active: theme.Theme) -> Any:
        """The pen of a state marker: the idealized path's colour, so the two read as one."""
        return self._pg.mkPen(active.trace("idealized"), width=_STATE_MARKER_WIDTH)

    def _draw_bars(
        self,
        plot: Any,
        existing: Any,
        counts: np.ndarray,
        centers: np.ndarray,
        width: float,
        brush: tuple[int, int, int, int],
    ) -> Any:
        """Update ``existing`` horizontal bars on ``plot`` in place, or create them.

        Reusing the ``BarGraphItem`` via ``setOpts`` (rather than remove + recreate)
        avoids tearing down and rebuilding two graphics items on every trace step —
        the dock is stepped through many molecules quickly.
        """
        if existing is not None:
            existing.setOpts(x0=0.0, width=counts, y=centers, height=width * 0.9, brush=brush)
            return existing
        bars = self._pg.BarGraphItem(
            x0=0.0, width=counts, y=centers, height=width * 0.9, brush=brush
        )
        plot.addItem(bars)
        return bars

    def _remove_bars(self, part: TracePart | None = None) -> None:
        """Remove the marginal bars of one histogram ``part``, or of both (``None``)."""
        for owner, plot, attr in (
            ("fret_histogram", self._fret_hist, "_fret_bars"),
            ("intensity_histogram", self._intensity_hist, "_intensity_bars"),
            ("intensity_histogram", self._intensity_hist, "_acceptor_bars"),
        ):
            if part is not None and owner != part:
                continue
            bars = getattr(self, attr)
            if bars is not None:
                plot.removeItem(bars)
                setattr(self, attr, None)

    # --- lifecycle -----------------------------------------------------------

    def close(self) -> None:
        """Close and release the dock widget."""
        theme.unsubscribe(self.apply_theme)
        self._end_window_drag()
        self._window_edge_callbacks.clear()
        self._cursor_callbacks.clear()
        self._efficiency_callbacks.clear()
        self._parts_callbacks.clear()
        self._reject_reason.disconnect_apply()
        self._tags.disconnect()
        self._widget.close()

    def __enter__(self) -> TraceDock:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


def trace_from_smd(
    raw: np.ndarray,
    index: int,
    *,
    frame_time: float | None = None,
    name: str | None = None,
    molecule_key: str | None = None,
) -> TraceView:
    """Build a [`TraceView`][] from an SMD ``raw`` array's molecule ``index``.

    ``raw`` is the ``(n_molecules, n_frames, 2)`` array from
    [`tether.idealize.smd.read_smd`][] (``[..., 0]`` donor, ``[..., 1]``
    acceptor). A convenience for wiring a stored/handed-off trace into the dock;
    pass ``molecule_key`` to keep the trace's store identity for curation and fits.
    """
    donor = np.asarray(raw)[index, :, 0]
    acceptor = np.asarray(raw)[index, :, 1]
    return TraceView(
        donor=donor, acceptor=acceptor, frame_time=frame_time, name=name, molecule_key=molecule_key
    )
