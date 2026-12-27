# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which molecules are behind a part of a plot (#662, PRD §1 item 3, §7.7).

A histogram shows a shoulder, or a transition-density plot shows a spot off its diagonal, and
the next question is which molecules make it. [`molecules_in_region`][] answers it for the
result a plot was drawn from: a [`PlotRegion`][] in the units of the plot's axes goes in, and
the molecules with data in it come out, most first, each with how much it adds and the frames
it adds it in.

* [`Histogram1D`][tether.analysis.histogram.Histogram1D]: a region is a range of E bins, and a
  molecule adds frames.
* [`Histogram2D`][tether.analysis.histogram.Histogram2D]: a region is a range of time and one
  of E, and a molecule adds frames.
* [`TransitionDensityPlot`][tether.analysis.tdp.TransitionDensityPlot]: a region is a range of
  the E before and one of the E after, and a molecule adds transitions.
* [`DwellTimeAnalysis`][tether.analysis.dwell.DwellTimeAnalysis]: a region is a range of dwell
  times, both ends included, and a molecule adds dwells.

A region takes each bin that it touches, so what the molecules add sums to the counts of
those bins. A density is counted in frames or transitions too, and the smoothing of a
transition-density plot is a display choice that changes no count.

A result holds pooled counts and no molecule, so the molecules are read from the project
again, with the readers and the filters of the plot. The new counts must equal the counts of
the result, bin for bin. Equal counts alone do not prove that nothing changed: two molecules
can trade their data. So a caller that keeps a plot also keeps the ``fingerprint`` of what the
plot read, and the new read must have the same one. If not, the project changed since the plot
was drawn, and [`PlotChangedError`][] says so.
[`region_molecules`][tether.services.plots.region_molecules], which the application uses,
always compares the fingerprint, so its list never describes another plot than the one shown.

This module imports no Qt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from tether.analysis._store import (
    ReadRow,
    fresh_selection,
    record_reads,
    windowed_channels,
    windowed_channels_with_factors,
    windowed_states,
)
from tether.analysis.dwell import DwellTimeAnalysis
from tether.analysis.histogram import Histogram1D, Histogram2D, HistogramBootstrapCI
from tether.analysis.tdp import TransitionDensityPlot, _levels_from_states
from tether.fret.efficiency import apparent_fret, corrected_fret

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Sequence
    from os import PathLike

    from tether.analysis.selection import Selection
    from tether.project.core import Project

    ProjectRef = Project | str | PathLike[str]
    RegionResult = (
        Histogram1D | HistogramBootstrapCI | Histogram2D | TransitionDensityPlot | DwellTimeAnalysis
    )

__all__ = [
    "PlotChangedError",
    "PlotRegion",
    "RegionMolecule",
    "RegionMolecules",
    "molecules_in_region",
]


class PlotChangedError(ValueError):
    """The project no longer gives the plot that was drawn from it: draw the plot again."""

    def __init__(self) -> None:
        super().__init__("the project changed since this plot was drawn; draw the plot again")


@dataclass(frozen=True)
class PlotRegion:
    """A part of a plot: a range of its x axis, and one of its y axis where a bin has both.

    ``y`` is ``None`` for a histogram of E and for the dwell times, whose y axis is a count.
    The ranges are in the units of the axes. E is a ratio, so a range of E has no unit. A range
    of time is in the unit of the frame duration that the result was made with, which is a field
    of it: in seconds when that is the seconds per frame, and in frames when it is the default,
    ``1.0``.

    * ``Histogram1D``: ``x`` is E.
    * ``Histogram2D``: ``x`` is the time from the start of the analysis window, in the unit that
      ``time_dt`` sets, and ``y`` is E.
    * ``TransitionDensityPlot``: ``x`` is the E before the transition, and ``y`` the E after it.
    * ``DwellTimeAnalysis``: ``x`` is the dwell time, in the unit that ``dt`` sets.
    """

    x: tuple[float, float]
    y: tuple[float, float] | None = None

    def __post_init__(self) -> None:
        """Put each range low end first; refuse one that is not two finite numbers."""
        for name in ("x", "y"):
            given = getattr(self, name)
            if given is None:
                continue
            low, high = (float(v) for v in given)
            if not (math.isfinite(low) and math.isfinite(high)):
                raise ValueError(f"the {name} range of a region is two finite numbers")
            object.__setattr__(self, name, (min(low, high), max(low, high)))


@dataclass(frozen=True)
class RegionMolecule:
    """One molecule with data in the region.

    ``row`` is its row in ``/molecules``, by which the application names it: ``mol-4`` is the
    molecule of row 4. ``count`` is how many frames, transitions or dwells it has there.
    ``events`` are the frames they are in, as ``(start, stop)`` ranges of the molecule's stored
    trace, ``stop`` not included: runs of frames for a histogram, the frames from the one
    before each transition to the one whose state the plot takes as the state after it, and
    the frames of each dwell.
    """

    row: int
    molecule_id: str
    molecule_key: str
    count: int
    events: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class RegionMolecules:
    """The molecules behind a region, most first (then in the order the plot read them).

    ``region`` is the given one widened to whole bins, or to whole frames of dwell time.
    ``unit`` is ``"frame"``, ``"transition"`` or ``"dwell"``. ``total`` is what the plot
    counts in the region, and the sum of the molecules' ``count``. ``others`` are the
    ``(molecule_id, molecule_key)`` of the molecules that the plot read and that have nothing
    in the region.
    """

    region: PlotRegion
    unit: str
    total: int
    molecules: tuple[RegionMolecule, ...]
    others: tuple[tuple[str, str], ...]


def molecules_in_region(
    project: ProjectRef,
    result: RegionResult,
    region: PlotRegion,
    *,
    model_name: str | None = None,
    molecule_keys: Selection = None,
    include_rejected: bool = False,
    include_stale: bool = False,
    intensity_quantity: str = "corrected",
    include_first: bool = False,
    fingerprint: str | None = None,
) -> RegionMolecules:
    """Return the molecules that ``result`` counts in ``region``, most first.

    Pass the arguments that the population function made ``result`` with. Its other
    arguments (the bins, the ranges, the state, the frame time) are read from
    ``result``.

    Parameters
    ----------
    project
        The [`Project`][tether.project.core.Project], or the path of the ``.tether`` file.
    result
        The result of ``population_apparent_e_histogram`` (or its bootstrap form),
        ``population_time_signal_histogram2d``, ``population_transition_density``, or one
        state of ``population_dwell_times``.
    region
        The part of the plot, in the units of its axes. An E, on either axis, has no unit. The
        time of a ``Histogram2D`` is in the unit of ``result.time_dt``, and a dwell time in the
        unit of ``result.dt``: seconds when that field is the seconds per frame, and frames
        when it is the default, ``1.0``. [`PlotRegion`][] gives the ranges of each plot.
    model_name
        The idealization model, for a transition-density plot or dwell times.
    molecule_keys, include_rejected, include_stale
        The selection and the filters of the population function.
    intensity_quantity
        The trace layer that a histogram read E from: ``"corrected"`` (background-subtracted,
        the default there too) or ``"raw"``. A plot of an idealization does not use it.
    include_first
        Whether the dwell times count the first dwell of each molecule. Only they use it.
    fingerprint
        What the plot read: the ``fingerprint`` of the ``record_reads`` block (of
        ``tether.analysis._store``) around the call that made ``result``. Any other read
        raises [`PlotChangedError`][]. Without it only the counts are compared, so pass it when
        the project can have changed since.

    Raises
    ------
    PlotChangedError
        The project does not give the counts of ``result`` any more, or not the
        ``fingerprint``.
    ValueError
        ``region`` has no y range where the plot needs one, no ``model_name`` was given for
        a result that reads a model, or the histogram weights each molecule equally.
    TypeError
        ``result`` is of a plot that has no regions.
    """
    if isinstance(result, HistogramBootstrapCI):
        result = result.histogram
    if isinstance(result, Histogram1D | Histogram2D):
        if result.per_molecule_equal_weight:
            raise ValueError("a histogram that weights each molecule equally has no whole counts")
        efficiency = getattr(result, "efficiency", "apparent")
        with record_reads() as cohort:
            traces = _efficiencies(
                project, molecule_keys, intensity_quantity, include_rejected, efficiency
            )
        rows = [row for row, e in zip(cohort.rows, traces, strict=True) if e is not None]
        kept = [e for e in traces if e is not None]
        found = (
            _histogram1d(result, region, kept)
            if isinstance(result, Histogram1D)
            else _histogram2d(result, region, kept)
        )
    elif isinstance(result, TransitionDensityPlot | DwellTimeAnalysis):
        if model_name is None:
            raise ValueError("a plot of an idealization needs its model_name")
        keys = fresh_selection(project, model_name, molecule_keys, include_stale)
        with record_reads() as cohort:
            states = windowed_states(project, model_name, keys, include_rejected)
        rows = cohort.rows
        found = (
            _transitions(result, region, states, _means(project, model_name))
            if isinstance(result, TransitionDensityPlot)
            else _dwells(result, region, states, include_first)
        )
    else:
        raise TypeError(f"a {type(result).__name__} has no regions")
    if fingerprint is not None and fingerprint != cohort.fingerprint:
        raise PlotChangedError
    return _listed(*found, rows)


#: One molecule's part of a region: how much, and the frame ranges from its window's start.
_Part = tuple[int, list[tuple[int, int]]]


def _listed(
    region: PlotRegion, unit: str, parts: Sequence[_Part], rows: Sequence[ReadRow]
) -> RegionMolecules:
    molecules, others = [], []
    for (count, spans), row in zip(parts, rows, strict=True):
        if count == 0:
            others.append((row.molecule_id, row.molecule_key))
            continue
        events = tuple((row.first_frame + start, row.first_frame + stop) for start, stop in spans)
        molecules.append(RegionMolecule(row.row, row.molecule_id, row.molecule_key, count, events))
    molecules.sort(key=lambda m: -m.count)  # stable: equal counts keep the order of the read
    total = sum(m.count for m in molecules)
    return RegionMolecules(region, unit, total, tuple(molecules), tuple(others))


def _efficiencies(
    project: ProjectRef,
    molecule_keys: Selection,
    intensity_quantity: str,
    include_rejected: bool,
    efficiency: str,
) -> list[np.ndarray | None]:
    """Each molecule's E in its window as the histograms read it, ``None`` where left out."""
    if efficiency == "corrected":
        return [
            None if f is None else corrected_fret(donor, acceptor, alpha=f[0], gamma=f[1])
            for donor, acceptor, f in windowed_channels_with_factors(
                project, molecule_keys, intensity_quantity, include_rejected
            )
        ]
    return [
        apparent_fret(donor, acceptor)
        for donor, acceptor in windowed_channels(
            project, molecule_keys, intensity_quantity, include_rejected
        )
    ]


def _means(project: ProjectRef, model_name: str) -> np.ndarray:
    from tether.project.idealize import read_model_states  # noqa: PLC0415

    return np.asarray(read_model_states(project, model_name).means, dtype=np.float64)


def _touched(edges: np.ndarray, given: tuple[float, float]) -> tuple[slice, tuple[float, float]]:
    """Return the bins of ``edges`` that ``given`` touches, and the range they cover."""
    low, high = given
    # An upper end on an edge does not touch the bin that starts there.
    if high < edges[0] or low > edges[-1] or low < high == edges[0]:
        return slice(0, 0), given
    last = len(edges) - 2
    first = min(max(int(np.searchsorted(edges, low, side="right")) - 1, 0), last)
    stop = min(max(int(np.searchsorted(edges, high, side="left")) - 1, first), last) + 1
    return slice(first, stop), (float(edges[first]), float(edges[stop]))


def _bin_of(edges: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Return the bin `numpy.histogram` counts each value in: the top edge is in the last.

    ``-1`` for a value outside the edges.
    """
    at = np.searchsorted(edges, values, side="right") - 1
    at[values == edges[-1]] = len(edges) - 2
    at[(values < edges[0]) | (values > edges[-1])] = -1
    return at


def _inside(at: np.ndarray, bins: slice) -> np.ndarray:
    return (at >= bins.start) & (at < bins.stop)


def _runs(frames: np.ndarray) -> list[tuple[int, int]]:
    """Ascending frame numbers as ``(start, stop)`` ranges of consecutive ones."""
    if frames.size == 0:
        return []
    breaks = np.flatnonzero(np.diff(frames) != 1) + 1
    return [(int(run[0]), int(run[-1]) + 1) for run in np.split(frames, breaks)]


def _check_counts(
    counts: np.ndarray, shown: np.ndarray, area: float, *, density: bool, same_total: bool
) -> None:
    """Raise unless ``counts`` are what the plot shows, as a density over bins of ``area``.

    ``same_total`` says whether as many values were read as for the plot. A density alone
    cannot tell: it stays the same when each bin loses the same share of its counts.
    """
    if not same_total:
        raise PlotChangedError
    total = counts.sum()
    expected = counts / (total * area) if density and total > 0 else counts
    if not np.allclose(expected, np.nan_to_num(shown), rtol=1e-9, atol=1e-9):
        raise PlotChangedError


def _need_y(region: PlotRegion) -> tuple[float, float]:
    if region.y is None:
        raise ValueError("a region of this plot needs a range of the y axis too")
    return region.y


def _histogram1d(
    hist: Histogram1D, region: PlotRegion, traces: Sequence[np.ndarray]
) -> tuple[PlotRegion, str, list[_Part]]:
    edges = hist.bin_edges
    bins, x = _touched(edges, region.x)
    counts = np.zeros(hist.nbins)
    parts: list[_Part] = []
    read = 0
    for e in traces:
        frames = np.flatnonzero(np.isfinite(e))
        read += frames.size
        at = _bin_of(edges, e[frames])
        counts += np.bincount(at[at >= 0], minlength=hist.nbins)
        frames = frames[_inside(at, bins)]
        parts.append((int(frames.size), _runs(frames)))
    width = (edges[-1] - edges[0]) / hist.nbins
    same_total = read == hist.n_samples
    _check_counts(counts, hist.counts, width, density=hist.density, same_total=same_total)
    return PlotRegion(x), "frame", parts


def _histogram2d(
    hist: Histogram2D, region: PlotRegion, traces: Sequence[np.ndarray]
) -> tuple[PlotRegion, str, list[_Part]]:
    columns, x = _touched(hist.time_edges, region.x)
    bins, y = _touched(hist.signal_edges, _need_y(region))
    counts = np.zeros_like(hist.counts)
    parts: list[_Part] = []
    for e in traces:
        frames = np.flatnonzero(np.isfinite(e[: hist.time_bins]))
        at = _bin_of(hist.signal_edges, e[frames])
        binned = (at >= 0) & (e[frames] < hist.signal_range[1])  # the top is open here
        frames, at = frames[binned], at[binned]
        np.add.at(counts, (frames, at), 1)
        frames = frames[_inside(frames, columns) & _inside(at, bins)]
        parts.append((int(frames.size), _runs(frames)))
    area = hist.time_dt * (hist.signal_range[1] - hist.signal_range[0]) / hist.signal_bins
    same_total = counts.sum() == hist.n_samples
    _check_counts(counts, hist.counts, area, density=hist.density, same_total=same_total)
    return PlotRegion(x, y), "frame", parts


def _transitions(
    tdp: TransitionDensityPlot,
    region: PlotRegion,
    states: Sequence[np.ndarray],
    means: np.ndarray,
) -> tuple[PlotRegion, str, list[_Part]]:
    """Find the transitions of `transition_density`, each at the frame before the change."""
    from tether.idealize import NO_STATE  # noqa: PLC0415

    before, x = _touched(tdp.signal_edges, region.x)
    after, y = _touched(tdp.signal_edges, _need_y(region))
    counts = np.zeros_like(tdp.counts)
    parts: list[_Part] = []
    read = 0
    for path in states:
        level = _levels_from_states(path, means, NO_STATE)
        changes = np.flatnonzero(np.abs(np.diff(level)) > 0)
        changes = changes[changes + tdp.nskip < level.size]
        initial, final = level[changes], level[changes + tdp.nskip]
        finite = np.isfinite(initial) & np.isfinite(final)
        changes = changes[finite]
        read += changes.size
        i, j = (_bin_of(tdp.signal_edges, v[finite]) for v in (initial, final))
        binned = (i >= 0) & (j >= 0)
        np.add.at(counts, (i[binned], j[binned]), 1)
        at = changes[_inside(i, before) & _inside(j, after)]
        parts.append((int(at.size), [(int(t), int(t) + tdp.nskip + 1) for t in at]))
    side = (tdp.signal_range[1] - tdp.signal_range[0]) / tdp.signal_bins
    same_total = read == tdp.n_transitions
    _check_counts(counts, tdp.counts, side**2, density=tdp.density, same_total=same_total)
    return PlotRegion(x, y), "transition", parts


def _in_frames(time: float, dt: float, rounded: Callable[[float], int]) -> int:
    """Return ``time`` in frames of ``dt``, ``rounded`` unless it is a whole number of them.

    ``3 * 0.1`` is not ``0.3`` in floating point, but it is three frames: a difference that the
    rounding of the product can make is no difference.
    """
    whole = round(time / dt)
    return whole if abs(whole * dt - time) <= 4 * np.spacing(abs(time)) else rounded(time / dt)


def _dwells(
    dwells: DwellTimeAnalysis,
    region: PlotRegion,
    states: Sequence[np.ndarray],
    include_first: bool,
) -> tuple[PlotRegion, str, list[_Part]]:
    """Find the dwells of `state_dwells`: no molecule's last one, nor its first by default."""
    from tether.idealize import NO_STATE  # noqa: PLC0415

    shortest = _in_frames(region.x[0], dwells.dt, math.ceil)
    longest = _in_frames(region.x[1], dwells.dt, math.floor)
    x = (shortest * dwells.dt, longest * dwells.dt) if shortest <= longest else region.x
    lengths: list[int] = []
    parts: list[_Part] = []
    for path in states:
        frames = np.flatnonzero(path != NO_STATE)
        state = path[frames]
        cuts = np.flatnonzero(np.diff(state) != 0) + 1
        if include_first:
            cuts = np.concatenate(([0], cuts))
        spans = []
        for start, stop in zip(cuts[:-1], cuts[1:], strict=True):
            if state[start] != dwells.state:
                continue
            lengths.append(int(stop - start))
            if shortest <= stop - start <= longest:
                spans.append((int(frames[start]), int(frames[stop - 1]) + 1))
        parts.append((len(spans), spans))
    if not np.array_equal(lengths, dwells.dwell_lengths):
        raise PlotChangedError
    return PlotRegion(x), "dwell", parts
