# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The default footer of a figure: one template that says what the figure shows (#946).

A reader of a figure must know which E it draws, how many replicates of which kind it has,
what its error bars are and which model made its states (PRD §7.7). [`figure_footer`][] makes
that text from [`FigureFacts`][], so each caller gives the same footer for the same facts.
[`tether.services.plots.compose_plot`][] finds the facts and
[`set_figure_footer`][tether.analysis.plot_export.set_figure_footer] draws the text.

**The replicate level.** A movie is a technical replicate by default. A biological replicate
is a group of movies that the user made in an analysis set (#934). A series has the nested
level only when each of its movies has a biological replicate. The two levels start with
different words, [`TECHNICAL_ONLY`][] and [`NESTED`][], and neither text holds the words of
the other.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tether.analysis.capabilities import NO_PARITY_EVIDENCE, model_family, parity_mark
from tether.analysis.histogram import HistogramBootstrapCI

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tether.analysis.replicates import ReplicateInterval

__all__ = [
    "NESTED",
    "NOT_OBSERVED",
    "NO_INTERVAL",
    "RATE_SENTENCES",
    "NO_LENGTH",
    "SERIES_LISTED",
    "TECHNICAL_ONLY",
    "FigureFacts",
    "SeriesReplicates",
    "figure_footer",
    "interval_sentence",
    "replicate_interval_sentences",
]

#: How the text of a series starts when its movies are the only replicates.
TECHNICAL_ONLY = "Technical replicates only"
#: How the text of a series starts when its movies are in biological replicates.
NESTED = "Nested in biological replicates"
#: The interval sentence of a figure that draws none.
NO_INTERVAL = "No error bars or intervals are drawn."
#: What a value of zero says in a figure with an interval: a resample of the data cannot fill
#: an empty bin, so its interval has no width.
NOT_OBSERVED = '"not observed", not "demonstrated absent"'
#: What a figure with rates says about its times and rates, by the unit of the time (#941).
RATE_SENTENCES = {
    "s": "Times are in seconds and rates in s⁻¹.",
    "frame": "Times are in frames and rates are per frame.",
}
#: What an error bar with no length says about a value that was observed: the replicates agree,
#: and the bootstrap of a few equal values has no spread (ADR-0180).
NO_LENGTH = (
    "An error bar with no length means that all replicates have the same value, not that the "
    "value is certain."
)
#: The most series that the footer counts one by one. With more, it gives the total of each
#: replicate level. A limit of the layout, not a §11.2 tunable.
SERIES_LISTED = 6


@dataclass(frozen=True)
class SeriesReplicates:
    """The molecules of one series and the replicates that they come from.

    Attributes
    ----------
    label
        The name of the series.
    movies
        The movie of each molecule that was read for the series, by ``molecule_id``. It is
        ``""`` for a molecule with no linked movie.
    biological
        The biological replicate of each movie that has one.
    drawn
        How many molecules the plot itself counts, or ``None`` when it does not say. It can
        be lower than the number read: a molecule with no transition adds nothing to a
        transition-density plot.
    analysis_set
        The analysis-set version that the series draws, as ``name, version N``, or ``None``.
    technical
        The technical replicate of a movie that is not one of its own. Two movies with one
        ``technical`` id count as one movie: the same file, twice in the project. The level
        still needs a biological replicate for each of the two, as it does for the intervals.
    """

    label: str
    movies: Mapping[str, str]
    biological: Mapping[str, str] = field(default_factory=dict)
    drawn: int | None = None
    analysis_set: str | None = None
    technical: Mapping[str, str] = field(default_factory=dict)

    @property
    def nested(self) -> bool:
        """Whether each molecule is in a movie that has a biological replicate."""
        return bool(self.movies) and all(m and m in self.biological for m in self.movies.values())


@dataclass(frozen=True)
class FigureFacts:
    """What a figure draws, as [`figure_footer`][] states it.

    Attributes
    ----------
    efficiency
        ``"apparent"``, ``"corrected"``, or ``None`` for a plot that draws no value of E.
    series
        The replicates of each series, in the order of the figure.
    app_version
        The Tether version.
    correction_version
        The version of the corrections behind corrected E, or ``None`` when no approved
        version made it.
    interval
        The sentence of [`interval_sentence`][].
    rate_unit
        ``"s"`` for a figure that draws rates in s⁻¹, ``"frame"`` for rates per frame, or
        ``None`` for a figure that draws no rate.
    model_type
        The stored type of the fit that the figure draws, or ``None`` for no fit.
    n_states
        The number of states that all molecules of the fit share, or ``None`` when each
        trace has its own.
    """

    efficiency: str | None
    series: Sequence[SeriesReplicates]
    app_version: str
    correction_version: int | None = None
    interval: str = NO_INTERVAL
    rate_unit: str | None = None
    model_type: str | None = None
    n_states: int | None = None


def interval_sentence(result: object) -> str:
    """Return the sentence that says what the error bars or the band of ``result`` show.

    ``result`` is what a population function returned.
    """
    if isinstance(result, HistogramBootstrapCI):
        band = (
            f"The band is the pointwise {result.ci_level * 100:g}% percentile interval of "
            f"{result.n_resamples} bootstrap resamples of the molecules, not of the replicates "
            f"(seed {result.seed})."
        )
        empty = bool((result.histogram.counts == 0).any())
        return f"{band} An empty bin means {NOT_OBSERVED}." if empty else band
    return NO_INTERVAL


def _no_length(interval: ReplicateInterval) -> bool:
    """Return whether an observed value of ``interval`` has an error bar with no length."""
    fixed = (interval.std < 1e-12) & ~interval.not_observed
    if interval.statistic == "survival":
        fixed = fixed[1:]  # a survival curve starts at 1 by definition
    return bool(fixed.any())


def replicate_interval_sentences(
    series: Sequence[tuple[str, Sequence[ReplicateInterval]]],
) -> str:
    """Return the sentences about the intervals over replicates of a figure (ADR-0180).

    ``series`` holds the label and the intervals of each series, in the order of the figure.
    The sentences give the unit of replication, the method, and the limits that a reader of
    the figure must know: the coverage near 0 and 1, what an error bar with no length means,
    and what an empty bin means. A series with no interval gives its reason.
    """
    drawn = [(label, i) for label, given in series for i in given if i.drawn]
    several = len(series) > 1
    sentences = []
    for nested, unit in (
        (True, "biological replicates"),
        (False, "movies, so they show technical variation only"),
    ):
        same = [(label, i) for label, i in drawn if (i.level == "nested") is nested]
        if not same:
            continue
        levels = ", ".join(dict.fromkeys(f"{i.ci_level * 100:g}%" for _, i in same))
        labels = list(dict.fromkeys(label for label, _ in same))
        whose = f" of {', '.join(labels)}" if len(labels) < len(series) else ""
        sentences.append(f"The error bars{whose} are pointwise {levels} CIs over {unit}.")
    if drawn:
        first = drawn[0][1]
        sentences.append(
            f"Method: {first.method}, {first.n_resamples} resamples (seed {first.seed})."
        )
    if any(i.is_share for _, i in drawn):
        sentences.append("The coverage of these CIs is unreliable for a share near 0 or 1.")
    if any(_no_length(i) for _, i in drawn):
        sentences.append(NO_LENGTH)
    empty = {i.statistic for _, i in drawn if i.is_share and i.not_observed.any()}
    zeros = ["an empty bin"] if empty - {"state share"} else []
    zeros += ["a state share of 0"] if "state share" in empty else []
    if zeros:
        what = " or ".join(zeros)
        sentences.append(f"{what[0].upper()}{what[1:]} means {NOT_OBSERVED}.")
    for label, given in series:
        for reason in dict.fromkeys(i.reason for i in given if not i.drawn):
            sentences.append(f"No error bars{f' for {label}' if several else ''}: {reason}.")
    return " ".join(sentences)


def figure_footer(facts: FigureFacts) -> str:
    """Return the default footer of a figure, as one paragraph of plain text.

    Examples
    --------
    >>> from tether.analysis.footer import FigureFacts, SeriesReplicates, figure_footer
    >>> series = SeriesReplicates("WT", {"mol-1": "movie-1", "mol-2": "movie-2"})
    >>> print(figure_footer(FigureFacts("apparent", [series], "1.0.0")))
    The plot shows apparent E. Technical replicates only: 2 movies, 2 molecules. \
No error bars or intervals are drawn. Tether 1.0.0.
    """
    sentences = [
        _efficiency(facts),
        *_replicates(facts.series),
        facts.interval,
        *([] if facts.rate_unit is None else [RATE_SENTENCES[facts.rate_unit]]),
        *_model(facts),
        *_analysis_sets(facts.series),
        f"Tether {facts.app_version}.",
    ]
    # One line, so that it is one comment line of a data table: a label can hold a line break.
    return " ".join(" ".join(sentences).split())


def _efficiency(facts: FigureFacts) -> str:
    if facts.efficiency is None:
        return "The plot shows no FRET efficiency."
    if facts.efficiency == "apparent":
        return "The plot shows apparent E."
    number = facts.correction_version
    version = "no approved correction version" if number is None else f"correction version {number}"
    return f"The plot shows corrected E ({version})."


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _replicates(series: Sequence[SeriesReplicates]) -> list[str]:
    """Return one sentence for each series, or for each level when the series are many."""
    if len(series) <= SERIES_LISTED:
        several = len(series) > 1
        return [f"{s.label}: {_level(s)}." if several else f"{_level(s)}." for s in series]
    sentences = []
    for nested in (False, True):
        same = [s for s in series if s.nested is nested]
        if not same:
            continue
        # A movie has a replicate in the total only when each series that draws it gives it one.
        # So the total has the level of its series, whatever they cover together.
        without = {m for s in same for m in s.movies.values() if m not in s.biological}
        total = SeriesReplicates(
            "",
            {molecule: movie for s in same for molecule, movie in s.movies.items()},
            {m: name for s in same for m, name in s.biological.items() if m not in without},
            technical={m: file for s in same for m, file in s.technical.items()},
        )
        sentences.append(f"{len(same)} of the {len(series)} series: {_level(total)}.")
    return sentences


def _level(series: SeriesReplicates) -> str:
    """Return the replicate level of one series, with its counts."""
    linked = {m for m in series.movies.values() if m}
    movies = {series.technical.get(m, m) for m in linked}
    n = len(series.movies)
    counts = [_count(len(movies), "movie")] if movies else []
    counts.append(_count(n, "molecule"))
    unlinked = sum(not m for m in series.movies.values())
    notes = []
    if series.drawn is not None and series.drawn != n:
        notes.append(f"{series.drawn} of them in the plot")
    if unlinked and movies:
        notes.append(f"{unlinked} with no linked movie")
    if series.nested:
        named = {series.biological[m] for m in linked}
        counts.insert(0, _count(len(named), "biological replicate"))
        level = NESTED
    elif movies:
        level = TECHNICAL_ONLY
        without = len({series.technical.get(m, m) for m in linked - series.biological.keys()})
        if any(m in series.biological for m in linked):
            notes.append(
                f"{without} of the movies {'has' if without == 1 else 'have'} no biological "
                "replicate"
            )
    else:
        level = "No linked movie, so the replicates are not known" if n else "No replicates"
    return f"{level}: {', '.join(counts)}" + (f" ({'; '.join(notes)})" if notes else "")


def _model(facts: FigureFacts) -> list[str]:
    """Return the sentence about the fit, or nothing for a figure that draws none."""
    if facts.model_type is None:
        return []
    family = model_family(facts.model_type)
    title = facts.model_type if family is None else family.title
    states = "each trace has its own states"
    if facts.n_states is not None:
        states = _count(facts.n_states, "state")
    mark = f"; {NO_PARITY_EVIDENCE}" if parity_mark(facts.model_type) else ""
    return [f"State model: {title} ({states}{mark})."]


def _analysis_sets(series: Sequence[SeriesReplicates]) -> list[str]:
    """Return the sentence that names each analysis-set version, or nothing when none is drawn.

    A version that only some of the series draw says which series, or how many of them.
    """
    drawn: dict[str, list[str]] = {}
    for s in series:
        if s.analysis_set is not None:
            drawn.setdefault(s.analysis_set, []).append(s.label)
    if not drawn:
        return []
    named = []
    for name, labels in drawn.items():
        if len(labels) < len(series):
            listed = len(series) <= SERIES_LISTED
            some = ", ".join(labels) if listed else f"{len(labels)} of the {len(series)} series"
            name = f"{name} (for {some})"
        named.append(name)
    return [f"Analysis {'set' if len(named) == 1 else 'sets'}: {'; '.join(named)}."]
