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

import math
from collections.abc import Iterable, Mapping, Sequence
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
    "PROBABILITY_SENTENCES",
    "RATE_SENTENCES",
    "NO_LENGTH",
    "SERIES_LISTED",
    "TECHNICAL_ONLY",
    "FigureFacts",
    "LayerFit",
    "SeriesReplicates",
    "SeriesWithoutFit",
    "elsewhere_text",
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
#: What a figure of transition probabilities says about them, and about the frame time that they
#: are of (#2669). The first has the frame time in seconds in place of ``{}``.
PROBABILITY_SENTENCES = {
    "verified": "Transition probabilities are per frame, and the verified frame time is {} s.",
    "unknown": "Transition probabilities are per frame, and the frame time is not verified.",
}
#: What an error bar with no length says about a value that was observed: its resamples have no
#: spread (ADR-0180). It says nothing about the replicates, which can still differ.
NO_LENGTH = "An error bar with no visible length does not mean that the value is certain."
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
    elsewhere
        How many molecules of the series are in projects that the figure does not read
        (#2623). Only a series of an analysis set can have some.
    """

    label: str
    movies: Mapping[str, str]
    biological: Mapping[str, str] = field(default_factory=dict)
    drawn: int | None = None
    analysis_set: str | None = None
    technical: Mapping[str, str] = field(default_factory=dict)
    elsewhere: int = 0

    @property
    def nested(self) -> bool:
        """Whether each molecule is in a movie that has a biological replicate."""
        return bool(self.movies) and all(m and m in self.biological for m in self.movies.values())


@dataclass(frozen=True)
class LayerFit:
    """The fit that one series of a figure reads, when each series has its own (#2225).

    Attributes
    ----------
    label
        The name of the series.
    model_name
        The name of the model.
    model_type
        The stored type of the fit.
    n_states
        The number of states that the molecules share, or ``None`` when each trace has its own.
    levels
        The apparent-E level of each state, by state index, or ``None`` where none is stored.
    states
        The states of this fit that the series draws, by option name.
    created_utc
        The time that the project stores with the model.
    n_molecules
        How many molecules the series selects, less the ones that curation leaves out.
    n_without_fit
        How many of them have no fit in the model, so the figure does not draw them.
    """

    label: str
    model_name: str
    model_type: str
    n_states: int | None
    levels: tuple[float | None, ...] = ()
    states: tuple[tuple[str, int], ...] = ()
    created_utc: str = ""
    n_molecules: int = 0
    n_without_fit: int = 0

    def text(self, name: str | None = None) -> str:
        """Return the model, or ``name`` for it, with its states, their levels and what it lacks."""
        return f"{name or self.model_name}, {self.states_text()}{self.lacking_text()}"

    def warning(self) -> str:
        """Return the sentences of a command on the molecules with no fit, or ``""`` for none."""
        if not self.n_without_fit:
            return ""
        return (
            f"Layer {self.label!r}: {self.n_without_fit} of its {self.n_molecules} molecule(s) "
            f"have no fit in its model {self.model_name!r}. No other model is used for them."
        )

    def lacking_text(self) -> str:
        """Return the words on the molecules with no fit in the model, or ``""`` for none."""
        if not self.n_without_fit:
            return ""
        return f"; {self.n_without_fit} of {_count(self.n_molecules, 'molecule')} have no fit in it"

    def states_text(self) -> str:
        """Return the number of states and their levels, in the order of the state index."""
        text = _states(self.n_states)
        if self.n_states is None or not any(map(_known, self.levels)):
            return text
        levels = ", ".join(f"{level:.2f}" if _known(level) else "?" for level in self.levels)
        return f"{text} at apparent E {levels}"

    def record(self) -> dict[str, object]:
        """Return the provenance record of the fit."""
        return {
            "name": self.model_name,
            "type": self.model_type,
            "n_states": self.n_states,
            "state_levels": [level if _known(level) else None for level in self.levels],
            "states": dict(self.states),
            "created_utc": self.created_utc,
            "molecules": self.n_molecules,
            "molecules_without_fit": self.n_without_fit,
        }


@dataclass(frozen=True)
class SeriesWithoutFit:
    """The molecules of one series that the model of the whole plot does not hold (#2638).

    It is of the histogram under the model Gaussians. The curves come from the fit, so they say
    nothing of these molecules.

    Attributes
    ----------
    label
        The name of the series.
    model_name
        The name of the model.
    n_molecules
        How many molecules the series selects, less the ones that curation leaves out.
    n_without_fit
        How many of them have no fit in the model.
    n_counted
        How many of those the histogram counts all the same. A molecule whose key a stale fit leaves
        out is not one of them, and neither is a molecule with no finite apparent E.
    """

    label: str
    model_name: str
    n_molecules: int
    n_without_fit: int
    n_counted: int = 0

    def warning(self) -> str:
        """Return the sentences of a command on these molecules, or ``""`` for none."""
        if not self.n_without_fit:
            return ""
        does = _histogram_does(self.n_counted, self.n_without_fit)
        if self.n_counted:
            does += ", but the curves do not describe them"
        return (
            f"Layer {self.label!r}: {self.n_without_fit} of its {self.n_molecules} molecule(s) "
            f"have no fit in the model {self.model_name!r}. The histogram {does}."
        )

    def record(self) -> dict[str, int]:
        """Return the provenance record: how many the histogram left out, and how many it counts."""
        return {
            "without_fit_excluded": self.n_without_fit - self.n_counted,
            "without_fit_included": self.n_counted,
        }


def _histogram_does(n_counted: int, n_without_fit: int) -> str:
    """Say what the histogram does with the molecules that have no fit."""
    if not n_counted:
        return "leaves them out"
    return "counts them" if n_counted == n_without_fit else f"counts {n_counted} of them"


#: The most characters of a model name in the small lines of a figure.
_NAME_LENGTH = 36


def fit_lines(fits: Sequence[LayerFit]) -> list[str]:
    """Return the small lines of a figure about ``fits``: the model, its states and their levels.

    The series that read the same model share a line. A long name is cut in its middle, unless
    two names would then be the same; the footer and the provenance file have it whole.
    """
    names = {fit.model_name: fit.model_name for fit in fits}
    if len({_shortened(name) for name in names}) == len(names):
        names = {name: _shortened(name) for name in names}
    return _by_series((fit, fit.text(names[fit.model_name])) for fit in fits)


def _shortened(name: str) -> str:
    half = _NAME_LENGTH // 2
    return name if len(name) <= _NAME_LENGTH else f"{name[:half]}…{name[-half + 1 :]}"


def _by_series(said: Iterable[tuple[LayerFit, str]]) -> list[str]:
    """Return one line for all the series of which the same is said, in their order."""
    labels: dict[str, list[str]] = {}
    for fit, text in said:
        labels.setdefault(text, []).append(fit.label)
    return [f"{', '.join(names)}: {text}" for text, names in labels.items()]


def _known(level: float | None) -> bool:
    return level is not None and math.isfinite(level)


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
    per_frame
        Whether the figure draws a probability per frame.
    frame_time
        The verified frame time, in seconds, that all series of such a figure share, or ``None``
        when none of them has one.
    model_type
        The stored type of the fit that the figure draws, or ``None`` for no fit.
    n_states
        The number of states that all molecules of the fit share, or ``None`` when each
        trace has its own.
    fits
        The fit of each series, when each has its own. ``model_type`` is ``None`` then.
    without_fit
        The molecules of each series that the fit of a histogram with model Gaussians does not
        hold, when all series read one fit.
    """

    efficiency: str | None
    series: Sequence[SeriesReplicates]
    app_version: str
    correction_version: int | None = None
    interval: str = NO_INTERVAL
    rate_unit: str | None = None
    per_frame: bool = False
    frame_time: float | None = None
    model_type: str | None = None
    n_states: int | None = None
    fits: Sequence[LayerFit] = ()
    without_fit: Sequence[SeriesWithoutFit] = ()


def interval_sentence(*results: object) -> str:
    """Return the sentences that say what the error bars or the bands of a figure show.

    ``results`` holds what a population function returned for each series of the figure.
    """
    bands = [result for result in results if isinstance(result, HistogramBootstrapCI)]
    if not bands:
        return NO_INTERVAL
    sentences = [
        f"The band is the pointwise {band.ci_level * 100:g}% percentile interval of "
        f"{band.n_resamples} bootstrap resamples of the molecules, not of the replicates "
        f"(seed {band.seed})."
        for band in bands
    ]
    if any((band.histogram.counts == 0).any() for band in bands):
        sentences.append(f"An empty bin means {NOT_OBSERVED}.")
    return " ".join(dict.fromkeys(sentences))


def _no_length(interval: ReplicateInterval) -> bool:
    """Return whether an observed value of ``interval`` has an error bar with no length."""
    fixed = (interval.high - interval.low < 1e-12) & ~interval.not_observed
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

    def whose(same: Sequence[tuple[str, ReplicateInterval]]) -> str:
        """Name what ``same`` is of, unless it is each interval of the figure."""
        names = []
        for label in dict.fromkeys(label for label, _ in same):
            mine = [i.statistic for name, i in same if name == label]
            whole = len(mine) == sum(name == label for name, _ in drawn)
            names.append(label if whole else f"{label} ({', '.join(mine)})")
        if len(same) == len(drawn) and len(names) == len(series):
            return ""
        return f" of {', '.join(names)}"

    sentences = []
    for nested, unit in (
        (True, "biological replicates"),
        (False, "movies, so they show technical variation only"),
    ):
        unit_of = [(label, i) for label, i in drawn if (i.level == "nested") is nested]
        for level in dict.fromkeys(i.ci_level for _, i in unit_of):
            same = [(label, i) for label, i in unit_of if i.ci_level == level]
            sentences.append(
                f"The error bars{whose(same)} are pointwise {level * 100:g}% CIs over {unit}."
            )
    methods = [(i.method, i.n_resamples, i.seed) for _, i in drawn]
    for method in dict.fromkeys(methods):
        same = [entry for entry, its in zip(drawn, methods, strict=True) if its == method]
        named = whose(same) if len(same) < len(drawn) else ""
        name, n_resamples, seed = method
        sentences.append(f"Method{named}: {name}, {n_resamples} resamples (seed {seed}).")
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
        *_probability(facts),
        *_model(facts),
        *_without_fit(facts.without_fit),
        *_analysis_sets(facts.series),
        *_elsewhere(facts.series),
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


def _probability(facts: FigureFacts) -> list[str]:
    """Return the sentence of a figure of a probability per frame, or nothing for another."""
    if not facts.per_frame:
        return []
    if facts.frame_time is None:
        return [PROBABILITY_SENTENCES["unknown"]]
    return [PROBABILITY_SENTENCES["verified"].format(f"{facts.frame_time:g}")]


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def elsewhere_text(label: str, n: int) -> str:
    """Return the words of a command for a series that leaves out ``n`` molecules (#2623)."""
    they = "it is in another project" if n == 1 else "they are in other projects"
    return (
        f"The series {label!r} leaves out {_count(n, 'molecule')} of the analysis set, because "
        f"{they} and a figure reads one project."
    )


def _replicates(series: Sequence[SeriesReplicates]) -> list[str]:
    """Return one sentence for each series, or for each level when the series are many.

    Two analysis sets can group the same movies in different ways. So the nested series have
    one total for each grouping, and no total mixes two.
    """
    if len(series) <= SERIES_LISTED:
        several = len(series) > 1
        return [f"{s.label}: {_level(s)}." if several else f"{_level(s)}." for s in series]
    sentences = []
    groups: dict[object, list[SeriesReplicates]] = {None: []}
    for s in series:
        groups.setdefault(frozenset(s.biological.items()) if s.nested else None, []).append(s)
    for same in filter(None, groups.values()):
        # A movie has a replicate in the total only when each series that draws it gives it one.
        # So the total has the level of its series, whatever they cover together.
        without = {m for s in same for m in s.movies.values() if m not in s.biological}
        total = SeriesReplicates(
            "",
            {molecule: movie for s in same for molecule, movie in s.movies.items()},
            {m: name for s in same for m, name in s.biological.items() if m not in without},
            technical={m: file for s in same for m, file in s.technical.items()},
        )
        sets = dict.fromkeys(s.analysis_set for s in same if s.nested and s.analysis_set)
        named = f" ({', '.join(sets)})" if sets and len(groups) > 2 else ""
        sentences.append(f"{len(same)} of the {len(series)} series{named}: {_level(total)}.")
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


def _states(n_states: int | None) -> str:
    return "each trace has its own states" if n_states is None else _count(n_states, "state")


def _model(facts: FigureFacts) -> list[str]:
    """Return the sentences about the fit or the fits, or nothing for a figure that draws none."""

    def named(model_type: str, states: str) -> str:
        family = model_family(model_type)
        title = model_type if family is None else family.title
        mark = f"; {NO_PARITY_EVIDENCE}" if parity_mark(model_type) else ""
        return f"{title} ({states}{mark})"

    if facts.fits:
        each = _by_series(
            (
                fit,
                f"{fit.model_name}, {named(fit.model_type, fit.states_text())}{fit.lacking_text()}",
            )
            for fit in facts.fits
        )
        sentences = [f"State model of each series. {'. '.join(each)}."]
        if len({fit.model_name for fit in facts.fits}) > 1:
            sentences.append("States of different fits are not the same states.")
        return sentences
    if facts.model_type is None:
        return []
    return [f"State model: {named(facts.model_type, _states(facts.n_states))}."]


def _without_fit(series: Sequence[SeriesWithoutFit]) -> list[str]:
    """Return the sentence about the molecules that the fit does not hold, or nothing for none."""
    some = [s for s in series if s.n_without_fit]
    if not some:
        return []
    does = _histogram_does(sum(s.n_counted for s in some), sum(s.n_without_fit for s in some))
    of = [f"{s.n_without_fit} of {_count(s.n_molecules, 'molecule')}" for s in some]
    if len(series) > 1:
        of = [f"{s.label}: {text}" for s, text in zip(some, of, strict=True)]
    return [f"With no fit in the model: {', '.join(of)}. The histogram {does}."]


def _elsewhere(series: Sequence[SeriesReplicates]) -> list[str]:
    """Return the sentence about the molecules in projects that the figure does not read.

    It is absent when there is no such molecule. With several series it counts them for each
    series that has some, however many the series are: a total would hide which one is not whole.
    """
    some = [s for s in series if s.elsewhere]
    if not some:
        return []
    if len(series) == 1:
        n = some[0].elsewhere
        are, where = ("is", "another project") if n == 1 else ("are", "other projects")
        what = f"{_count(n, 'molecule')} of the analysis set {are} in {where} and {are} not drawn"
    else:
        counts = ", ".join(f"{s.label}: {_count(s.elsewhere, 'molecule')}" for s in some)
        what = f"molecules that an analysis set has in other projects are not drawn ({counts})"
    return [f"A figure reads one project: {what}."]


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
