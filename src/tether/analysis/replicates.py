# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""tether.analysis.replicates — confidence intervals over replicates (PRD §7.7, ADR-0180).

A movie is a technical replicate. A biological replicate is a group of movies that the user
makes. Molecules of one movie share its slide and its day, so they are not independent, and an
interval that resamples molecules is too narrow for a statement about the sample [Lord2020].

One function, [`population_intervals`][], gives the interval of each plotted statistic, at one
of two levels ([`ReplicateLevel`][]). The data decides the level: with a biological replicate
assigned it is ``nested``, and else ``technical``. Both use one method. Whole replicates are
drawn with replacement, each with all its movies and molecules, and the interval is the
Student's t interval of the bootstrap standard error around the plotted value.

The core, [`replicate_interval`][], reads arrays only. It takes what each replicate *adds* to a
statistic (counts, sums), so a resample is a weighted sum of a few rows and reads no trace
again.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import numpy as np

from tether.analysis.dwell import DwellTimeAnalysis, _t_multiplier, fit_survival, state_dwells
from tether.analysis.histogram import (
    DEFAULT_BOOTSTRAP_RESAMPLES,
    DEFAULT_CI_LEVEL,
    DEFAULT_SEED,
    Histogram1D,
    HistogramBootstrapCI,
    ModelGaussianOverlay,
)
from tether.analysis.state_number import StateNumberCounts, occupied_state_count
from tether.analysis.transition_prob import (
    TransitionProbHistogram,
    empirical_transition_probability,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from os import PathLike

    from tether.analysis.selection import Selection
    from tether.project.analysis_sets import FrozenMovie
    from tether.project.core import Project

    ProjectRef = Project | str | PathLike[str]

__all__ = [
    "DEFAULT_MIN_REPLICATES",
    "INTERVAL_METHOD",
    "ReplicateAssignment",
    "ReplicateInterval",
    "ReplicateLevel",
    "population_intervals",
    "replicate_interval",
]

#: The fewest replicates that an interval is drawn from, at either level (PRD §11.2).
DEFAULT_MIN_REPLICATES = 3

#: The method of every interval of this module, as its record names it.
INTERVAL_METHOD = "whole-replicate bootstrap standard error, Student's t interval"

#: Maps rows of summed contributions, ``(n, p)``, to rows of the statistic, ``(n, q)``.
Statistic = Callable[[np.ndarray], np.ndarray]


class ReplicateLevel(StrEnum):
    """The unit of replication of an interval."""

    #: The movie. The interval shows technical variation only.
    TECHNICAL = "technical"
    #: The biological replicate, with its movies and their molecules inside it.
    NESTED = "nested"


@dataclass(frozen=True)
class ReplicateAssignment:
    """The replicates of the movies of one project, by ``movie_id``.

    A movie with no entry in ``biological`` has no biological replicate, and a movie with no
    entry in ``technical`` is a technical replicate of its own. Two movies with one
    ``technical`` id are one replicate: the same file, twice in the project.
    """

    biological: Mapping[str, str] = field(default_factory=dict)
    technical: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_movies(cls, movies: Iterable[FrozenMovie]) -> ReplicateAssignment:
        """Read the assignment from the frozen movies of one project of an analysis set."""
        movies = tuple(movies)
        return cls(
            {m.movie_id: m.biological_replicate for m in movies if m.biological_replicate},
            {m.movie_id: m.technical_replicate for m in movies if m.technical_replicate},
        )


@dataclass(frozen=True)
class ReplicateInterval:
    """The interval of one statistic, or the reason that there is none.

    An interval is pointwise: each value has its own, and together they are not a statement about
    all values at once. ``low`` and ``high`` are ``None`` with a ``reason``. An element that a
    resample leaves undefined, such as the mean E of a state that one replicate never visits,
    is ``NaN`` in both.
    """

    #: What the interval is of, for example ``"survival"``.
    statistic: str
    level: ReplicateLevel
    method: str
    ci_level: float
    n_resamples: int
    seed: int
    min_replicates: int
    #: The replicates that the interval counts: biological ones when nested, else movies.
    n_replicates: int
    n_movies: int
    n_molecules: int
    #: The value of the pooled data, as plotted.
    estimate: np.ndarray
    low: np.ndarray | None
    high: np.ndarray | None
    #: The bootstrap standard error, with its small-sample correction.
    std: np.ndarray | None
    #: The label of each replicate: the user's name of a biological one, else a movie id.
    replicates: tuple[str, ...]
    #: The statistic of each replicate alone, ``(n_replicates, q)``.
    replicate_values: np.ndarray
    reason: str | None = None
    #: Whether the values are shares, or densities and counts made of shares. The coverage of
    #: the interval is unreliable for a share near 0 or 1 (ADR-0180).
    is_share: bool = False

    @property
    def drawn(self) -> bool:
        """Whether there is an interval."""
        return self.low is not None

    @property
    def not_observed(self) -> np.ndarray:
        """Which values these data hold no observation of: an empty bin, or an unvisited state.

        The interval of an empty bin has no width. That does not show that its share in the
        sample is 0.
        """
        return np.isnan(self.estimate) | (self.is_share & (self.estimate == 0))

    @property
    def label(self) -> str:
        """The words for a figure: the interval and its level, or why there is none."""
        if not self.drawn:
            return f"No error bars: {self.reason}"
        if self.level is ReplicateLevel.NESTED:
            what = f"{self.n_replicates} biological replicates (nested)"
        else:
            what = f"{self.n_replicates} movies (technical variation only)"
        return f"Pointwise {self.ci_level:.0%} CI, {what}"

    def record(self) -> dict[str, Any]:
        """Return the settings and the counts of the interval, for a provenance file."""
        return {
            "statistic": self.statistic,
            "level": self.level.value,
            "method": self.method,
            "ci_level": self.ci_level,
            "n_resamples": self.n_resamples,
            "seed": self.seed,
            "min_replicates": self.min_replicates,
            "n_replicates": self.n_replicates,
            "n_movies": self.n_movies,
            "n_molecules": self.n_molecules,
            "replicates": list(self.replicates),
            "pointwise": True,
            "is_share": self.is_share,
            "n_not_observed": int(self.not_observed.sum()),
            "drawn": self.drawn,
            "reason": self.reason,
        }


def replicate_interval(
    contributions: np.ndarray,
    statistic: Statistic,
    *,
    name: str = "statistic",
    movies: Sequence[str],
    assignment: ReplicateAssignment | Mapping[str, str] | None = None,
    n_molecules: int | None = None,
    limits: tuple[float, float] = (-math.inf, math.inf),
    ci_level: float = DEFAULT_CI_LEVEL,
    n_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = DEFAULT_SEED,
    min_replicates: int = DEFAULT_MIN_REPLICATES,
) -> ReplicateInterval:
    """Return the interval of ``statistic`` over whole replicates (ADR-0180).

    ``contributions`` has one row for each molecule (or for each movie), and a row holds what
    it adds to the sums that ``statistic`` reads. The rows are summed by replicate. Each
    resample draws as many replicates as there are, with replacement, and the interval is
    ``estimate ± t · sqrt(G / (G - 1)) · s``, with ``s`` the standard deviation over the
    resamples, ``G`` the number of replicates and ``t`` the two-sided quantile of Student's t
    with ``G - 1`` degrees of freedom. The factor corrects the bootstrap standard error, which
    divides by ``G`` [Hesterberg2015].

    Parameters
    ----------
    contributions
        ``(n, p)`` additive contributions. A row of zeros says nothing about the statistic, so
        it counts as no replicate. Its movie still takes part in the choice of the level.
    statistic
        A function from ``(k, p)`` sums to ``(k, q)`` values.
    name
        What the statistic is.
    movies
        The ``movie_id`` of each row. An empty id is a molecule with no movie.
    assignment
        The replicates of the movies: an assignment, or a mapping of ``movie_id`` to the name of
        its biological replicate. ``None`` makes each movie a technical replicate.
    n_molecules
        How many molecules the rows hold, when they are not one each.
    limits
        The range that the statistic cannot leave. The interval is cut to it. A range from 0 to
        a finite value marks a share, whose interval is unreliable near 0.
    ci_level, n_resamples, seed
        The level of the interval, the number of resamples, and the seed of their draw.
    min_replicates
        The fewest replicates to give an interval from, at least 2.

    Raises
    ------
    ValueError
        A setting is out of its range, or ``movies`` does not name each row.
    """
    if not 0.0 < float(ci_level) < 1.0:
        raise ValueError(f"ci_level must be in (0, 1), got {ci_level!r}")
    if int(n_resamples) < 2:
        raise ValueError(f"n_resamples must be 2 or more, got {n_resamples!r}")
    if int(min_replicates) < 2:
        raise ValueError(f"min_replicates must be 2 or more, got {min_replicates!r}")
    rows = np.asarray(contributions, dtype=np.float64)
    if rows.ndim != 2 or rows.shape[0] != len(movies):
        raise ValueError(f"movies must name each of the {rows.shape[0]} rows, got {len(movies)}")
    estimate = _values(statistic, rows.sum(axis=0, keepdims=True))[0]
    n_molecules = rows.shape[0] if n_molecules is None else int(n_molecules)

    if not isinstance(assignment, ReplicateAssignment):
        assignment = ReplicateAssignment(assignment or {})
    technical = [assignment.technical.get(m, m) for m in movies]
    biological = [assignment.biological.get(m, "") for m in movies]
    # The level comes from every movie of the series, also one that adds nothing to this
    # statistic. Else one series could be nested in one plot and technical in another.
    nested = any(biological)
    units = biological if nested else technical
    word = "biological replicate" if nested else "movie"
    unassigned = {t for t, u in zip(technical, units, strict=True) if not u}

    counted = rows.any(axis=1)
    labels = tuple(dict.fromkeys(u for u, use in zip(units, counted, strict=True) if u and use))
    sums = np.zeros((len(labels), rows.shape[1]))
    for unit, row, use in zip(units, rows, counted, strict=True):
        if unit and use:
            sums[labels.index(unit)] += row

    reason = None
    if unassigned and nested:
        reason = f"{_count(len(unassigned), 'movie')} with no biological replicate"
    elif unassigned:
        reason = "some molecules have no movie"
    elif len(labels) < min_replicates:
        reason = f"{_count(len(labels), word)}, and {min_replicates} are needed"

    low = high = std = None
    if reason is None:
        g = len(labels)
        drawn, back = _resampled_sums(sums, int(n_resamples), int(seed))
        values = _values(statistic, drawn)[back]
        std = values.std(axis=0, ddof=1) * math.sqrt(g / (g - 1))
        half = _t_multiplier(float(ci_level), g - 1) * std
        low, high = (np.clip(estimate + s * half, *limits) for s in (-1, 1))
    return ReplicateInterval(
        statistic=name,
        level=ReplicateLevel.NESTED if nested else ReplicateLevel.TECHNICAL,
        method=INTERVAL_METHOD,
        ci_level=float(ci_level),
        n_resamples=int(n_resamples),
        seed=int(seed),
        min_replicates=int(min_replicates),
        n_replicates=len(labels),
        n_movies=len({t for t, use in zip(technical, counted, strict=True) if t and use}),
        n_molecules=n_molecules,
        estimate=estimate,
        low=low,
        high=high,
        std=std,
        replicates=labels,
        replicate_values=_values(statistic, sums),
        reason=reason,
        is_share=limits[0] == 0 and math.isfinite(limits[1]),
    )


def _resampled_sums(sums: np.ndarray, n: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Draw ``n`` resamples: the sums of each distinct one, and which of them each resample is.

    This is the depth of the resampling (ADR-0180): whole replicates, each with all its movies
    and molecules. With few replicates most resamples repeat, and a statistic that is slow to
    evaluate, such as a fitted rate, is evaluated once for each distinct one.
    """
    g = sums.shape[0]
    draws = np.random.default_rng(seed).multinomial(g, [1.0 / g] * g, size=n)
    distinct, back = np.unique(draws, axis=0, return_inverse=True)
    return distinct @ sums, back.ravel()


def _values(statistic: Statistic, sums: np.ndarray) -> np.ndarray:
    """``statistic`` of each row, with ``NaN`` where it is undefined and no warning."""
    with np.errstate(divide="ignore", invalid="ignore"):
        values = np.asarray(statistic(np.asarray(sums, dtype=np.float64)), dtype=np.float64)
    return np.where(np.isfinite(values), values, np.nan)


def _count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# --- the plotted statistics ----------------------------------------------------------------


@dataclass(frozen=True)
class _Part:
    """One statistic of a result: what each molecule adds to it, and how to read the sums."""

    name: str
    rows: np.ndarray
    statistic: Statistic
    limits: tuple[float, float]
    #: The plotted values, which the sums must give again. ``None`` when none are plotted.
    plotted: np.ndarray | None


def population_intervals(
    project: ProjectRef,
    result: object,
    *,
    model_name: str | None = None,
    assignment: ReplicateAssignment | Mapping[str, str] | None = None,
    molecule_keys: Selection = None,
    intensity_quantity: str = "corrected",
    include_rejected: bool = False,
    include_stale: bool = False,
    include_first: bool = False,
    ci_level: float = DEFAULT_CI_LEVEL,
    n_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = DEFAULT_SEED,
    min_replicates: int = DEFAULT_MIN_REPLICATES,
) -> tuple[ReplicateInterval, ...]:
    """Return the interval of each statistic that ``result`` plots (PRD §7.7, ADR-0180).

    ``result`` is what a population function returned, and the other arguments are the ones
    that it was called with. The molecules are read again, each with its movie, and
    [`replicate_interval`][] gives the interval over whole replicates.

    The intervals of each kind of result, by their ``statistic``:

    - [`Histogram1D`][tether.analysis.histogram.Histogram1D]: ``histogram``, for each bin;
    - [`DwellTimeAnalysis`][tether.analysis.dwell.DwellTimeAnalysis]: ``survival``, for each
      time, and ``rate``, for each rate of a fit that succeeded;
    - [`StateNumberCounts`][tether.analysis.state_number.StateNumberCounts]: ``state number``,
      for each bar;
    - [`TransitionProbHistogram`][tether.analysis.transition_prob.TransitionProbHistogram]:
      ``transition probability``, for each bin;
    - [`ModelGaussianOverlay`][tether.analysis.histogram.ModelGaussianOverlay]: ``state share``,
      the share of the frames in each state, and ``state mean E``, their mean apparent E.

    A result in counts is scaled: the interval is of the share of each bin, times the plotted
    total.

    Parameters
    ----------
    project
        A [`Project`][tether.project.core.Project] or a path to a ``.tether`` store.
    result
        The plotted result, of a kind above. A
        [`HistogramBootstrapCI`][tether.analysis.histogram.HistogramBootstrapCI] is read as
        its histogram.
    model_name
        The model of a result that reads one.
    assignment
        The replicates of the movies: an assignment, or a mapping of ``movie_id`` to the name of
        its biological replicate. ``None`` makes each movie a technical replicate.
    molecule_keys, intensity_quantity, include_rejected, include_stale, include_first
        As given to the population function.
    ci_level, n_resamples, seed, min_replicates
        See [`replicate_interval`][].

    Raises
    ------
    TypeError
        ``result`` is of another kind.
    ValueError
        ``result`` is not what these arguments give, or it needs a ``model_name``.
    """
    if isinstance(result, HistogramBootstrapCI):
        result = result.histogram
    if isinstance(result, Histogram1D):
        movies, parts = _histogram_parts(
            project, result, molecule_keys, intensity_quantity, include_rejected
        )
    elif isinstance(result, tuple(_MODEL_PARTS)):
        from tether.analysis._store import fresh_selection

        if model_name is None:
            raise ValueError(f"a {type(result).__name__} needs the model_name it was made with")
        keys = fresh_selection(project, model_name, molecule_keys, include_stale)
        if isinstance(result, ModelGaussianOverlay):
            movies, parts = _state_parts(
                project, result, model_name, keys, intensity_quantity, include_rejected
            )
        else:
            from tether.analysis._store import windowed_states_with_movies

            pairs = windowed_states_with_movies(project, model_name, keys, include_rejected)
            movies = [movie for movie, _path in pairs]
            paths = [path for _movie, path in pairs]
            parts = _MODEL_PARTS[type(result)](result, paths, include_first)
    else:
        raise TypeError(f"no replicate interval is defined for a {type(result).__name__}")
    out = []
    for part in parts:
        interval = replicate_interval(
            part.rows,
            part.statistic,
            name=part.name,
            movies=movies,
            assignment=assignment,
            n_molecules=int(part.rows.any(axis=1).sum()),
            limits=part.limits,
            ci_level=ci_level,
            n_resamples=n_resamples,
            seed=seed,
            min_replicates=min_replicates,
        )
        if part.plotted is not None and not _same(part.plotted, interval.estimate):
            raise ValueError(
                f"the {part.name} was made from other molecules or settings than the interval"
            )
        out.append(interval)
    return tuple(out)


def _same(plotted: np.ndarray, estimate: np.ndarray) -> bool:
    plotted = np.asarray(plotted, dtype=np.float64)
    # An empty population is plotted as zeros, and its share is undefined.
    return plotted.shape == estimate.shape and np.allclose(
        plotted, np.nan_to_num(estimate), rtol=1e-6, atol=1e-9
    )


def _share(scale: np.ndarray | float, bars: slice = slice(None)) -> Statistic:
    """Return the share of each column in the sum of the row, times ``scale``."""
    return lambda sums: sums[:, bars] / sums.sum(axis=1, keepdims=True) * scale


def _bins(name: str, rows: np.ndarray, plotted: np.ndarray, edges: np.ndarray, density: bool):
    """Return the part of a histogram: densities, or counts scaled to the plotted total."""
    scale = 1.0 / np.diff(edges) if density else float(np.sum(plotted))
    return _Part(name, rows, _share(scale), (0.0, float(np.max(scale))), plotted)


def _histogram_parts(
    project: ProjectRef,
    hist: Histogram1D,
    molecule_keys: Selection,
    intensity_quantity: str,
    include_rejected: bool,
) -> tuple[list[str], list[_Part]]:
    from tether.analysis._store import _to_str, _windowed_rows
    from tether.fret import apparent_fret, corrected_fret
    from tether.project.correct import applied_factors

    movies: list[str] = []
    rows: list[np.ndarray] = []
    for record, donor, acceptor in _windowed_rows(
        project, molecule_keys, intensity_quantity, include_rejected
    ):
        if hist.efficiency == "corrected":
            factors = applied_factors(
                float(record["alpha"]),
                float(record["gamma"]),
                _to_str(record["correction_method"]),
            )
            if factors is None:
                # The histogram leaves it out: apparent E never joins a corrected one. Its movie
                # is a movie of the series, so it has a row that adds nothing.
                movies.append(_to_str(record["movie_id"]))
                rows.append(np.zeros(hist.nbins))
                continue
            e = corrected_fret(donor, acceptor, alpha=factors[0], gamma=factors[1])
        else:
            e = apparent_fret(donor, acceptor)
        e = e[np.isfinite(e)]
        counts = np.histogram(e, bins=hist.nbins, range=hist.value_range)[0]
        if hist.per_molecule_equal_weight and e.size:
            counts = counts / e.size
        movies.append(_to_str(record["movie_id"]))
        rows.append(counts)
    stacked = np.array(rows, dtype=np.float64).reshape(len(rows), hist.nbins)
    return movies, [_bins("histogram", stacked, hist.counts, hist.bin_edges, hist.density)]


def _state_parts(
    project: ProjectRef,
    overlay: ModelGaussianOverlay,
    model_name: str,
    keys: list[str] | None,
    intensity_quantity: str,
    include_rejected: bool,
) -> tuple[list[str], list[_Part]]:
    from tether.analysis._store import windowed_state_and_channels_with_movies
    from tether.fret import apparent_fret

    n = overlay.nstates
    movies: list[str] = []
    frames: list[np.ndarray] = []
    sums: list[np.ndarray] = []
    for movie, path, donor, acceptor in windowed_state_and_channels_with_movies(
        project, model_name, keys, intensity_quantity, include_rejected
    ):
        e = apparent_fret(donor, acceptor)
        use = np.isfinite(e) & (path >= 0) & (path < n)
        movies.append(movie)
        frames.append(np.bincount(path[use], minlength=n))
        sums.append(np.bincount(path[use], weights=e[use], minlength=n))
    count = np.array(frames, dtype=np.float64).reshape(len(movies), n)
    both = np.hstack([count, np.array(sums, dtype=np.float64).reshape(len(movies), n)])
    return movies, [
        _Part("state share", count, _share(1.0), (0.0, 1.0), None),
        _Part("state mean E", both, lambda s: s[:, n:] / s[:, :n], (-math.inf, math.inf), None),
    ]


def _dwell_parts(
    analysis: DwellTimeAnalysis, paths: list[np.ndarray], include_first: bool
) -> list[_Part]:
    n = int(analysis.dwell_lengths.max()) if analysis.n_dwells else 1
    rows = np.zeros((len(paths), n + 1))
    for row, path in zip(rows, paths, strict=True):
        lengths = state_dwells([path], include_first=include_first).lengths.get(analysis.state)
        if lengths is not None and lengths.max() <= n:
            row += np.bincount(lengths, minlength=n + 1)

    def survival(sums: np.ndarray) -> np.ndarray:
        return 1.0 - np.cumsum(sums, axis=1)[:, :n] / sums.sum(axis=1, keepdims=True)

    parts = [_Part("survival", rows, survival, (0.0, 1.0), analysis.survival)]
    fit = analysis.fit
    if fit is not None and fit.success:

        def rates(sums: np.ndarray) -> np.ndarray:
            out = np.full((sums.shape[0], fit.rates.size), np.nan)
            for k, (row, curve) in enumerate(zip(sums, survival(sums), strict=True)):
                last = int(np.flatnonzero(row).max(initial=0))  # the curve ends at its last dwell
                out[k] = fit_survival(analysis.tau[:last], curve[:last], model=fit.model).rates
            return out

        parts.append(_Part("rate", rows, rates, (0.0, math.inf), fit.rates))
    return parts


def _state_number_parts(
    counts: StateNumberCounts, paths: list[np.ndarray], _include_first: bool
) -> list[_Part]:
    # One column for each bar, and one for the molecules outside the bars.
    rows = np.zeros((len(paths), counts.n_bars + 1))
    for row, path in zip(rows, paths, strict=True):
        n = occupied_state_count(path)
        if n:
            row[n - counts.states_low if counts.states_low <= n <= counts.states_high else -1] = 1
    total = float(counts.n_molecules)
    share = _share(total, slice(None, -1))
    return [_Part("state number", rows, share, (0.0, total), counts.counts)]


def _transition_prob_parts(
    hist: TransitionProbHistogram, paths: list[np.ndarray], _include_first: bool
) -> list[_Part]:
    rows = np.zeros((len(paths), hist.n_bins))
    for row, path in zip(rows, paths, strict=True):
        p = empirical_transition_probability(path, hist.init_state, hist.final_state)
        if p is not None:
            row += np.histogram([p], bins=hist.n_bins, range=hist.prob_range)[0]
    return [_bins("transition probability", rows, hist.counts, hist.edges, hist.density)]


#: The results that read a model, and how their parts are made from the state paths. The
#: overlay needs the intensities too, so `population_intervals` calls `_state_parts` for it.
_MODEL_PARTS: Mapping[type, Callable[..., Any]] = {
    DwellTimeAnalysis: _dwell_parts,
    StateNumberCounts: _state_number_parts,
    TransitionProbHistogram: _transition_prob_parts,
    ModelGaussianOverlay: _state_parts,
}
