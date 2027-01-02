# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""tether.analysis.interval_plot — replicate intervals on a rendered figure (PRD §7.7, ADR-0180).

[`draw_intervals`][] adds the intervals of [`tether.analysis.replicates`][] to a figure that a
``render_*`` helper of [`tether.analysis.plot_export`][] drew. The plotted values do not change.
An interval is a band, or a bar on a bar chart, in the color of its series. The value of each
replicate alone is a thin line or a point. A line under the title says what the interval is, or
why there is none.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import numpy as np

from tether.analysis.dwell import DwellTimeAnalysis
from tether.analysis.footer import NO_INTERVAL, replicate_interval_sentences
from tether.analysis.histogram import Histogram1D, HistogramBootstrapCI
from tether.analysis.plot_export import (
    _FOOTER_ATTR,
    _PLOTTED_ATTR,
    _SERIES_ATTR,
    _drawn,
    _finite,
    _note_under_title,
    _rate_words,
    series_style,
    set_figure_footer,
)
from tether.analysis.replicates import ReplicateInterval
from tether.analysis.state_number import StateNumberCounts

if TYPE_CHECKING:  # pragma: no cover - typing only
    from matplotlib.figure import Figure

__all__ = ["draw_intervals"]

_BAND = {"alpha": 0.25, "linewidth": 0}
_REPLICATE = {"lw": 0.6, "alpha": 0.6}
#: Attribute of a drawn mark, ``"band"`` or ``"replicate"``: the preview of the Analyze page
#: draws both less transparent in a dark theme (ADR-0174). No exported file holds it.
_MARK_ATTR = "_tether_interval_mark"
#: Figure attribute with the sentences about the intervals that are drawn, as its footer has them.
_SAID_ATTR = "_tether_footer_intervals"


def draw_intervals(
    figure: Figure,
    intervals: Sequence[Sequence[ReplicateInterval]],
    *,
    colors: Sequence[str] | None = None,
) -> None:
    """Draw the intervals of each series on ``figure``, and record them for an export.

    [`export_figure`][tether.analysis.plot_export.export_figure] then writes each interval's
    level, method, resamples and seed to the provenance file, under its series. With
    ``data_csv=True`` it also writes the tables ``intervals`` and ``replicates``.

    A figure that has no footer gets one that says what the intervals are and where they are
    unreliable (#946), so that a figure from a script says it too. In the default footer of
    [`compose_plot`][tether.services.plots.compose_plot], these sentences replace what it said
    about error bars. A footer that you edited or hid stays edited or hidden.

    Parameters
    ----------
    figure
        A figure that ``render_histogram1d``, ``render_dwell_survival``,
        ``render_state_number`` or ``render_transition_prob`` drew from a sequence of
        ``(label, result)`` series.
    intervals
        For each series, in figure order, what
        [`population_intervals`][tether.analysis.replicates.population_intervals] gave. On a
        histogram, those of its model Gaussians can come with its own or alone: they are text.
    colors
        The color of each series. ``None`` takes the color cycle of a figure of several series.

    Raises
    ------
    ValueError
        The figure has no series record, or ``intervals`` is not one entry for each series. Or
        an interval is of a statistic that its series does not plot. Or a series has the
        bootstrap band of its molecules, which is another interval: draw the ``histogram`` of
        that result instead.
    """
    plotted = getattr(figure, _PLOTTED_ATTR, None)
    records = getattr(figure, _SERIES_ATTR, None)
    if plotted is None or records is None:
        raise ValueError("intervals are drawn on a figure of (label, result) series")
    series = list(plotted.data)
    if len(intervals) != len(series):
        raise ValueError(f"{len(intervals)} entries of intervals for {len(series)} series")
    if any(isinstance(result, HistogramBootstrapCI) for _, result in series):
        raise ValueError(
            "the figure already has a bootstrap band of molecules: draw its `histogram`, "
            "without the band, to add intervals over replicates"
        )
    for (label, result), given in zip(series, intervals, strict=True):
        for name in (interval.statistic for interval in given):
            if name not in _statistics(result):
                raise ValueError(f"{label!r} is a {type(result).__name__}, with no {name!r}")
    if colors is None:
        colors = [series_style(k).color for k in range(len(series))]
    ax = figure.axes[0]
    notes: list[str] = []
    for k, ((label, result), given) in enumerate(zip(series, intervals, strict=True)):
        lines = _draw_series(ax, result, given, colors[k], k, len(series))
        notes += [f"{_drawn(str(label))}: {line}" for line in lines] if len(series) > 1 else lines
    _note_under_title(ax, notes)
    # Copies, as the figure's own data are: a later change by the caller changes no table.
    kept = tuple(tuple(copy.deepcopy(given)) for given in intervals)
    companions = {**plotted.companions, "intervals": kept}
    setattr(figure, _PLOTTED_ATTR, replace(plotted, companions=companions))
    stamped = [
        {**record, "intervals": [_finite(i.record()) for i in given]}
        for record, given in zip(records, intervals, strict=True)
    ]
    setattr(figure, _SERIES_ATTR, stamped)
    named = [(str(label), given) for (label, _), given in zip(series, intervals, strict=True)]
    # One line, as a footer is. With no interval at all, it says that.
    said = " ".join(replicate_interval_sentences(named).split()) or NO_INTERVAL
    footer = getattr(figure, _FOOTER_ATTR, None)
    if footer is None:
        set_figure_footer(figure, said)
    else:
        before, shown = footer["default"], footer["shown"]
        default = before.replace(getattr(figure, _SAID_ATTR, NO_INTERVAL), said)
        set_figure_footer(figure, default, None if shown == before else shown or "")
    setattr(figure, _SAID_ATTR, said)


def _statistics(result: Any) -> tuple[str, ...]:
    """Name the statistics that ``result`` can have an interval of, its curve first."""
    if isinstance(result, DwellTimeAnalysis):
        return ("survival", "rate")
    if isinstance(result, StateNumberCounts):
        return ("state number",)
    if isinstance(result, Histogram1D):
        return ("histogram", "state share", "state mean E")
    return ("transition probability",)


def _draw_series(
    ax: Any, result: Any, given: Sequence[ReplicateInterval], color: str, k: int, n_series: int
) -> list[str]:
    """Draw the intervals of one series, and return its lines of text."""
    by = {interval.statistic: interval for interval in given}
    lines = list(dict.fromkeys(interval.label for interval in given))
    main = by.get(_statistics(result)[0])
    if isinstance(result, DwellTimeAnalysis):
        if main is not None:
            _draw_survival(ax, result, main, color)
        rate = by.get("rate")
        if rate is not None and rate.drawn:
            rates = ", ".join(_with_interval(rate, i) for i in _each(rate))
            lines.append(f"k = {rates} {_rate_words(result.dt)}")
    elif main is None:
        pass  # only the intervals of the model Gaussians, which are text
    elif isinstance(result, StateNumberCounts):
        width = 0.8 / n_series
        x = np.asarray(result.states) + (k - (n_series - 1) / 2) * width
        _draw_bars(ax, x, main, width)
    else:
        edges = result.bin_edges if isinstance(result, Histogram1D) else result.edges
        for values in main.replicate_values:
            _mark(ax.stairs(np.nan_to_num(values), edges, color=color, **_REPLICATE), "replicate")
        if main.low is not None and main.high is not None:
            low, high = (np.append(v, v[-1]) for v in (main.low, main.high))
            _mark(ax.fill_between(edges, low, high, step="post", color=color, **_BAND), "band")
    share, mean = by.get("state share"), by.get("state mean E")
    if share is not None and mean is not None and share.drawn:
        lines += [
            f"state {i}: not observed"
            if share.not_observed[i]
            else f"state {i}: {_with_interval(share, i, percent=True)} of frames, "
            f"apparent E {_with_interval(mean, i)}"
            for i in _each(share)
        ]
    return lines


def _mark(artist: Any, kind: str) -> None:
    """Say which mark ``artist`` is, for a draw in the colors of a dark theme."""
    setattr(artist, _MARK_ATTR, kind)


def _each(interval: ReplicateInterval) -> range:
    return range(interval.estimate.size)


def _with_interval(interval: ReplicateInterval, i: int, *, percent: bool = False) -> str:
    """Write value ``i`` with its interval in brackets, as text."""
    value, low, high = (
        float(v[i]) for v in (interval.estimate, interval.low, interval.high) if v is not None
    )
    if not np.isfinite([value, low, high]).all():
        return f"{value:.3g} (no interval)" if np.isfinite(value) else "undefined"
    if percent:
        return f"{_percent(value)} [{_percent(low)}, {_percent(high)}]"
    return f"{value:.3g} [{low:.3g}, {high:.3g}]"


def _percent(share: float) -> str:
    """Write a share in percent. A rare one keeps two digits, so it never reads as 0%."""
    return f"{100 * share:.2g}%" if 0 < share < 0.0995 else f"{share:.0%}"


def _draw_survival(
    ax: Any, analysis: DwellTimeAnalysis, interval: ReplicateInterval, color: str
) -> None:
    """Draw the band and the replicate curves of a survival, on its logarithmic axis."""
    tau = np.asarray(analysis.tau, dtype="float64")
    limits = ax.get_ylim()  # an interval that reaches 0 must not stretch a logarithmic axis
    for values in interval.replicate_values:
        shown = np.where(values > 0, values, np.nan)
        (line,) = ax.plot(tau, shown, color=color, ls="-", **_REPLICATE)
        _mark(line, "replicate")
    if interval.low is not None:
        low = np.maximum(interval.low, limits[0])
        high = np.maximum(interval.high, limits[0])
        _mark(ax.fill_between(tau, low, high, color=color, **_BAND), "band")
    ax.set_ylim(limits)


def _draw_bars(ax: Any, x: np.ndarray, interval: ReplicateInterval, width: float) -> None:
    """Draw the error bar of each bar, and one point for each replicate beside it."""
    n = interval.replicate_values.shape[0]
    for i, values in enumerate(interval.replicate_values):
        shift = width * 0.5 * ((i + 0.5) / n - 0.5)
        ax.plot(x + shift, values, "o", ms=3, mfc="white", mec="k", mew=0.6, ls="none")
    if interval.low is not None and interval.high is not None:
        # An empty bar gets no error bar: one of zero width would read as "shown to be absent".
        value = np.where(interval.not_observed, np.nan, interval.estimate)
        ax.errorbar(
            x,
            value,
            yerr=np.clip([value - interval.low, interval.high - value], 0, None),
            fmt="none",
            ecolor="k",
            elinewidth=1.0,
            capsize=3,
        )
