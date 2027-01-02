# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The plot registry of the Analyze section: one entry for each population plot (#374).

The Analyze section of the application draws one plot at a time from a *layer list*: an
ordered list of named series, each a selection of molecules
([ADR-0124](../adr/0124-the-plot-builder-s-composition-unit-renderer-and-staleness-and-frame-time-policies.md)).
This module holds the part of that which is not a widget:

* [`PLOTS`][] — one [`PlotSpec`][] for each of the sixteen population plot functions of
  [`tether.analysis`][], keyed by the function's own name, in the order the section lists
  them;
* [`compose_plot`][] — run the entry's population function once for each series and draw the
  results with the entry's [`tether.analysis.plot_export`][] renderer, so the figure the
  section previews is the `Figure` an export writes (one renderer, ADR-0124);
* [`selection_presets`][] and [`idealization_models`][] — what the section offers to add to
  the layer list, and the models a model-derived plot can read.

**Stale fits** (#375, ADR-0124). A plot that reads an ``/idealization`` model leaves out the
molecules whose fit is stale — whose inputs changed since the fit (ADR-0103) — unless the series
opts in with ``include_stale``. [`compose_plot`][] passes each series' ``include_stale`` to the
population function itself, whose one freshness rule keeps only the model's live keys
(``Project.live_idealization_keys``, ADR-0109), and counts the stale members of each series with
``Project.stale_idealization_keys`` for the badge ([`SeriesStaleness`][]). The count and the
choice travel into an export's provenance through [`PlotOutcome.export_parameters`][]. The
model-Gaussian overlay draws the model's own curves whatever the selection, so over a cohort
with stale members the outcome carries a warning (``PlotOutcome.warnings``) that the section
shows with the figure.

**Frame time** (#376, ADR-0124). A plot with a time axis or a rate — the dwell times, the
time-vs-signal and transition-synchronized heatmaps, the raw FRET cloud and its alpha shape
([`TIME_PLOTS`][]) — takes its ``dt`` from the movies its series read, never from the ``1.0``
default of the population function. The caller passes ``frame_times``: each ``movie_id``
mapped to its **verified** frame time in seconds, or ``None`` (the Analyze section passes the
shell's ``_movie_frame_times``, which reads the #911 record). A series whose movies share one
verified frame time is drawn in seconds with it. A series whose movies have no verified frame
time is drawn in frames — the function's default, whose axis the renderer labels in frames —
and the outcome warns that its times are in frames and its rates per frame. A series whose
movies have **different** frame times, or series that differ from each other, are refused
with the reason; nothing is averaged or defaulted. A series that reads no molecule has no frame
time to compare, so it takes the ``dt`` of the others (#2738). The ``dt`` each series used and where
it came from travel into an export's provenance ([`SeriesFrameTime.record`][]).

**The unit of a rate** (#941). A plot that draws a rate ([`RATE_PLOTS`][]) draws it in s⁻¹
only when each series has a verified frame time. Otherwise it is drawn per frame, and
``PlotOutcome.rate_refusal`` says why s⁻¹ is not available: the one text that the Analyze
section, ``save-composition`` and ``open-composition`` show ([`rate_refusal`][]). The setting
``rate_unit`` chooses the unit: ``"frame"`` draws a rate per frame although the frame time is
verified, and ``"s"``, when it is given, refuses the plot rather than draw it per frame.

**A probability per frame** (#2669). The transition-probability histogram
([`PER_FRAME_PLOTS`][]) has no time axis and no rate, but each of its values is the probability
of one frame, so it depends on the frame time. It reads the frame times by the same rule, and its
numbers never change with them. Series or movies with different frame times are refused. With no
verified frame time the plot is drawn, and the outcome warns that the length of the frame is not
known.

**Apparent or corrected E** (#362). The FRET-efficiency histograms ([`EFFICIENCY_PLOTS`][])
can pool corrected E in place of apparent E: the corrected side of the application's
apparent/corrected toggle. [`compose_plot`][] takes ``efficiency`` and draws corrected E only
where the project's correction state allows the corrected view, from CALIBRATION_APPROVED on
([`corrected_view_refusal`][tether.services.corrections.corrected_view_refusal]); elsewhere,
and for a plot that pools apparent E only, it refuses with the reason rather than draw apparent
E under a corrected request. A corrected histogram leaves out each molecule that carries no
valid correction and says how many on the plot: it never mixes the two (PRD §7.2).

**Apparent E** (#933). Apart from the corrected side of the FRET-efficiency histograms
(above), no population function applies the leakage factor α or γ, so every plot that draws
a value of E draws apparent E ([`APPARENT_E_PLOTS`][]), and the Analyze section shows the
apparent-E warning above it, but not above a histogram drawn in corrected E (#1784). Each
axis of E says which E it shows.

**Display settings** (#1975). [`compose_plot`][] takes the ``settings`` of the drawing: the
number of bins, the frames a heatmap shows, the limits of each axis, counts or density, and
the smoothing of the transition-density plot ([`setting_defaults`][] says which a plot
takes). A setting that is not given takes the population function's own default, but for
[`TDP_SMOOTH_BINS`][] and [`HEATMAP_COVERAGE`][]. A heatmap counts only the frames it shows,
the same ones for every series, and states on the figure where it leaves later frames out. One
that counted nothing says "No data" and draws no color field (#2150). A
[`PlotSeries`][] can have a ``color``, and the legend names each series by its label. The
colors, the limits and the smoothing are applied to the figure the renderer drew, never to
the results, so the numbers behind the plot stay those of the population function, and the
figure records them for an export's provenance.

A plot whose prerequisites are missing — no series, no idealization model, a state the
model does not have — is not drawn: [`compose_plot`][] returns a [`PlotOutcome`][] whose
``missing`` names what is missing, and the section shows that text in place of a figure. It
never draws a placeholder result (PRD §7.7).

**Molecule identities** (#2121). Each drawn series also records which molecules its population
function read ([`SeriesMolecules`][]), so an export's provenance file tells two cohorts of
the same size apart. Equal identities mean the same read cohort, not necessarily the same
event contributors or figure data.

**A part of a plot** (#662). [`region_molecules`][] lists the molecules behind a region of one
series of a drawn plot, for each plot of [`REGION_PLOTS`][], and [`region_layer`][] makes the
series that draws those molecules alone, or the plot without them.

**A model for each series** (#2225). A plot reads one model for all its series, or each
[`PlotSeries`][] names its own [`LayerModel`][]: a fit of its condition alone, with the states
that the series draws of it. The figure, its footer and its provenance then give the model, the
number of states and their levels for each series ([`PlotOutcome.fits`][]). A state of one fit is
not the same state of another, so a plot of [`COMMON_STATE_PLOTS`][] is refused.

**The molecules under the model Gaussians** (#2638). When all series of that plot read one model,
its histogram counts only the molecules that the model holds, as each other plot of a fit does. The
setting ``only_fitted`` off counts the others too: a composition that was saved before the setting
keeps its numbers so. In both cases a warning, the footer and the provenance file give the number
of the others for each series ([`PlotOutcome.without_fit`][]). The curves are those of the fit
whatever a series holds, and their label says so ([`STORED_FIT`][]).

**The footer** (#946). Each figure has a footer that says what it shows: the FRET efficiency,
the replicate level with its counts, the error bars, the model, the analysis set and the
Tether version. [`tether.analysis.footer.figure_footer`][] makes the text and
[`PlotOutcome.footer`][] holds it. The setting ``footer`` puts another text on the figure, or
hides it; the default text stays in the outcome, the provenance file and the data tables.

Like a status read ([`tether.services.status`][]), drawing a plot writes nothing, so it is a
plain function here and not a registered service command. It imports no Qt module, and it
imports the core and Matplotlib only when it runs.
"""

from __future__ import annotations

import contextlib
import functools
import importlib
import inspect
import math
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from tether.services.base import ServiceError

if TYPE_CHECKING:
    from os import PathLike

    from matplotlib.figure import Figure

    from tether.analysis._store import ReadCohort
    from tether.analysis.footer import LayerFit, SeriesReplicates, SeriesWithoutFit
    from tether.analysis.region import PlotRegion, RegionMolecules
    from tether.analysis.replicates import ReplicateAssignment, ReplicateInterval
    from tether.analysis.saved_selection import SavedSelection
    from tether.analysis.selection import MoleculeSelection
    from tether.project.analysis_sets import AnalysisSetVersion

__all__ = [
    "ALL_MOLECULES",
    "APPARENT_E_PLOTS",
    "COLOR_PLOTS",
    "COMMON_STATE_PLOTS",
    "EFFICIENCIES",
    "EFFICIENCY_PLOTS",
    "FOOTER_LIMIT",
    "FULL_LENGTH",
    "HEATMAP_COVERAGE",
    "INTERVAL_PLOTS",
    "PER_FRAME_PLOTS",
    "PLOTS",
    "PRESET_TITLES",
    "RATE_PLOTS",
    "RATE_UNITS",
    "REGION_PLOTS",
    "SETTING_LIMITS",
    "STORED_FIT",
    "STALE_REASON",
    "TDP_SMOOTH_BINS",
    "TIME_PLOTS",
    "LayerModel",
    "LayerProposal",
    "ModelFit",
    "PlotOutcome",
    "PlotSeries",
    "PlotSpec",
    "PopulationRow",
    "SeriesFrameTime",
    "SeriesMolecules",
    "SeriesStaleness",
    "bin_span",
    "check_settings",
    "compose_plot",
    "condition_fits",
    "footer_height",
    "idealization_models",
    "layer_proposals",
    "is_replaced_active_fit",
    "matplotlib_defaults",
    "model_fit",
    "new_active_fit",
    "plot_region",
    "plot_spec",
    "population_rows",
    "rate_refusal",
    "region_layer",
    "region_molecules",
    "selected_keys",
    "selection_presets",
    "series_color",
    "setting_defaults",
    "state_levels",
    "value_selections",
]

#: The name of the series that holds every molecule of the project.
ALL_MOLECULES = "All molecules"

#: The preset groupings the section offers, with the words its menu shows for each.
PRESET_TITLES: Mapping[str, str] = {
    "condition": "By condition",
    "movie": "By movie",
    "source_file": "By source file",
}

#: Why a fit is stale, in the words of ADR-0103: the badge says it beside the count.
STALE_REASON = "inputs changed since the fit"

#: The FRET efficiencies a plot can be drawn in (#362): the two analysis modes of PRD §7.2.
EFFICIENCIES: tuple[str, ...] = ("apparent", "corrected")

#: The Gaussian width, in E bins on both axes, that smooths the transition-density plot as
#: it is drawn (#1975, PRD §11.2). A display choice: the plot says so, and the counts of the
#: result and of an exported data table stay the unsmoothed ones. ``0`` draws the counts.
TDP_SMOOTH_BINS = 2.0

#: The share of a series' molecules that must reach a frame for the time-vs-signal heatmap
#: to count it (#1975, PRD §11.2): with one half, the heatmap ends where half of the traces
#: have ended. With several series, the one that lasts longest sets the end for all. It is a
#: cut of the data, not of the view: a later frame is in no bin of the result or of an
#: exported data table, and the figure says where it was cut and how many traces go on.
HEATMAP_COVERAGE = 0.5
#: The value of the setting ``time_bins`` that counts every frame of the longest trace.
FULL_LENGTH = "full"

#: The highest value of each setting that is a number: a file with a larger one is refused
#: before it asks for an array that does not fit in memory.
SETTING_LIMITS: Mapping[str, float] = {"bins": 1000, "time_bins": 100_000, "smooth": 20}

#: The most characters that the setting ``footer`` can have. A file with a longer one is
#: refused before it asks for a layout that leaves the plot no room.
FOOTER_LIMIT = 2000

# The state options a plot can take, with the value the section starts from.
_STATE_DEFAULTS: Mapping[str, int] = {"state": 0, "init_state": 0, "final_state": 1}
#: The words the section and the missing-prerequisite text use for each state option.
_STATE_WORDS: Mapping[str, str] = {
    "state": "the state",
    "init_state": "the from-state",
    "final_state": "the to-state",
}


@dataclass(frozen=True)
class PlotSpec:
    """One entry of the plot registry.

    ``id`` is the name of the population function in [`tether.analysis`][] and ``title`` the
    words that the section, its messages and the figure show. ``needs_model`` says the plot
    reads an ``/idealization`` model;
    ``states`` names the state options it takes (``state`` for the dwell times,
    ``init_state`` and ``final_state`` for the transition probabilities). ``time_keyword``
    is the population function's frame-time keyword (``dt`` or ``time_dt``) when the plot
    has a time axis or a rate, else ``None`` (#376). ``efficiency_choice`` says the plot can
    be drawn in corrected E as well as apparent E (#362); every other plot pools apparent E
    only. ``code`` is the plot's code in the PRD, such as ``B2``, or ``None``: no message and no
    figure shows it (#2142). ``per_frame`` says that the plot draws a probability per frame, so it
    needs one frame time although its function takes none (#2669).
    """

    id: str
    title: str
    needs_model: bool
    compute: Callable[..., Any] = field(repr=False, compare=False)
    render: Callable[..., Figure] = field(repr=False, compare=False)
    states: tuple[str, ...] = ()
    time_keyword: str | None = None
    efficiency_choice: bool = False
    code: str | None = None
    per_frame: bool = False

    @property
    def reads_frame_times(self) -> bool:
        """Whether [`compose_plot`][] needs the frame times of the movies for this plot."""
        return self.time_keyword is not None or self.per_frame

    def state_defaults(self) -> dict[str, int]:
        """Return the state options of this plot with the value the section starts from."""
        return {name: _STATE_DEFAULTS[name] for name in self.states}


@dataclass(frozen=True)
class LayerModel:
    """The model that one series of a plot reads, when each series has its own (#2225).

    ``states`` holds the state options of the plot for this series, as ``(name, value)`` pairs:
    they are states of this model alone. ``fit`` says which fit of the model a saved composition
    was drawn with, and is ``None`` when that is not known (#2149).
    """

    name: str
    states: tuple[tuple[str, int], ...] = ()
    fit: ModelFit | None = None


@dataclass(frozen=True)
class PlotSeries:
    """One entry of the layer list: a name and the molecules it draws.

    ``selection`` is passed as the ``molecule_keys`` of the population function (ADR-0109):
    ``None`` is every molecule of the project, and a
    [`SavedSelection`][tether.analysis.saved_selection.SavedSelection] or an analysis-set
    version (#934) names its own. ``include_stale`` is the explicit opt-out of a plot that
    reads a model: ``False`` (the default) leaves the series' stale fits out, ``True`` keeps
    them, and an export records which (ADR-0124). ``color`` is the ``#rrggbb`` color a plot
    of [`COLOR_PLOTS`][] draws the series in, or ``None`` for the renderer's own (#1975).
    ``model`` is the series' own model (#2225), or ``None`` for the one of the whole plot.
    """

    label: str
    selection: MoleculeSelection | None = None
    include_stale: bool = False
    color: str | None = None
    model: LayerModel | None = None

    def __post_init__(self) -> None:
        """Refuse an empty label, which names the series, and a color that is not #rrggbb."""
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("a series needs a non-empty label")
        if self.color is not None:
            if not isinstance(self.color, str) or not re.fullmatch("#[0-9a-fA-F]{6}", self.color):
                raise ValueError(f"a series color is #rrggbb, not {self.color!r}")
            object.__setattr__(self, "color", self.color.lower())


@dataclass(frozen=True)
class SeriesStaleness:
    """The stale fits of one series of a model-derived plot (#375, ADR-0124).

    ``stale`` is how many molecules of the series — selected and not rejected by curation —
    have a stale fit in the model ``model_name``: their inputs changed since the fit
    (ADR-0103), counted with ``Project.stale_idealization_keys``. With ``include_stale``
    ``False`` the plot left them out; with ``True`` it drew them.
    """

    label: str
    model_name: str
    include_stale: bool
    stale: int

    @property
    def excluded(self) -> int:
        """How many molecules the plot left out of this series for a stale fit."""
        return 0 if self.include_stale else self.stale

    def badge(self) -> str | None:
        """Return the words beside the series' N, or ``None`` when the series has no stale fit."""
        if self.stale == 0:
            return None
        if self.include_stale:
            return f"includes {self.stale} stale ({STALE_REASON})"
        return f"{self.stale} stale excluded ({STALE_REASON})"

    def record(self) -> dict[str, Any]:
        """Return the provenance record of this series: the choice and both counts."""
        return {
            "include_stale": self.include_stale,
            "stale_excluded": self.excluded,
            "stale_included": self.stale - self.excluded,
        }


@dataclass(frozen=True)
class SeriesFrameTime:
    """The frame time one series of a time plot was drawn with (#376, ADR-0124).

    ``dt`` is the verified frame time, in seconds, that every movie of the series shares, or
    ``None`` when they have none: the series is then drawn in frames with the population
    function's ``1.0`` default. ``movie_ids`` are the movies the series' molecules come from,
    sorted. ``given`` is ``False`` when the caller passed no frame times at all, and
    ``per_frame`` is ``True`` when the setting ``rate_unit`` asked for frames (#941).
    ``probability`` is ``True`` for a plot of [`PER_FRAME_PLOTS`][]: it has no time axis, and
    ``dt`` is the length of the frame that its probabilities are of (#2669).
    """

    label: str
    dt: float | None
    movie_ids: tuple[str, ...]
    given: bool = True
    per_frame: bool = False
    probability: bool = False

    @property
    def source(self) -> str:
        """Where ``dt`` came from, in the words an export's provenance records."""
        if self.dt is not None and not self.movie_ids:
            return "the series reads no molecule; the verified frame time of the other series"
        if self.dt is not None:
            return "verified frame time of the series' movies (#911 record)"
        if self.per_frame:
            return "rates per frame were chosen; drawn in frames"
        drawn = "the length of a frame is not known" if self.probability else "drawn in frames"
        if not self.given:
            return f"no frame times were given; {drawn}"
        if not self.movie_ids:
            return f"no movie is linked to the series' molecules; {drawn}"
        return f"the series' movies have no verified frame time; {drawn}"

    def words(self) -> str:
        """Return the words beside the series' N in the status line and in ``tether plot``."""
        if self.dt is not None:
            return f"{self.dt:g} s per frame"
        return "frame time not verified" if self.probability else "in frames"

    def record(self) -> dict[str, Any]:
        """Return the provenance record: the ``dt`` used, its unit, its source and the movies.

        A probability per frame has the key ``probability_unit`` in place of ``time_unit``.
        """
        unit = (
            {"probability_unit": "per frame"}
            if self.probability
            else {"time_unit": "s" if self.dt is not None else "frame"}
        )
        return {
            "dt": self.dt,
            **unit,
            "source": self.source,
            "movie_ids": list(self.movie_ids),
        }


@dataclass(frozen=True)
class SeriesMolecules:
    """The read cohort of one series of a plot: the molecules read for it (#2121, ADR-0132).

    ``molecule_ids`` are the ``molecule_id`` values of the molecules that the population
    function read: those the series selects, less the ones that curation, a stale fit or the
    model leaves out. They come from the read that the figure was drawn from, so a change of
    the store after it does not change them. A molecule that was read but has nothing to show
    in this plot, such as one with no transition in a transition-density plot, is one of them,
    so the count can be above the ``N`` on the figure. Two series with the same cohort can
    therefore differ in the molecules that add to the plot, and in the data drawn.
    ``elsewhere`` is how many molecules of a series of an analysis set are in projects that the
    figure does not read, and ``None`` for a series of no analysis set (#2623).
    ``uncorrected_ids`` are the molecules that a histogram of corrected E left out for want of
    a valid correction, and ``None`` for any other plot. ``fingerprint`` is a hash of the data
    that was read of them (#662). It tells whether the project still gives the plot, and an
    export does not record it.
    """

    label: str
    molecule_ids: tuple[str, ...]
    uncorrected_ids: tuple[str, ...] | None = None
    fingerprint: str | None = None
    elsewhere: int | None = None

    def record(self) -> dict[str, Any]:
        """Return the provenance record: the identity of each of the two sets, and the count."""
        identity = _plot_export().molecule_identity
        out: dict[str, Any] = {"molecule_identity": identity(self.molecule_ids)}
        if self.uncorrected_ids is not None:
            out["uncorrected_identity"] = identity(self.uncorrected_ids)
        if self.elsewhere is not None:
            out["molecules_in_other_projects"] = self.elsewhere
        return out


@dataclass(frozen=True)
class PlotOutcome:
    """What [`compose_plot`][] made: a figure, or the reason there is none.

    Exactly one of ``figure`` and ``missing`` is set. ``results`` holds the result of the
    population function for each series, in layer-list order, when a figure was drawn.
    ``staleness`` holds one [`SeriesStaleness`][] per series, in the same order, when the
    plot reads a model, and is empty otherwise; it is kept when the population function or
    the renderer refuses after the counts were made, so each series still shows what it left
    out (#1485). ``warnings`` holds what the section shows with the figure: the
    model-Gaussian overlay drawn over a cohort with stale members, a time plot drawn in frames
    for want of a verified frame time, a probability per frame whose frame time is not verified,
    and a series that leaves out the molecules of an analysis set that are in other projects.
    ``frame_times`` holds one [`SeriesFrameTime`][]
    per series, in the same order, when the plot is one of [`TIME_PLOTS`][] or
    [`PER_FRAME_PLOTS`][], and is empty otherwise. ``molecules`` holds one
    [`SeriesMolecules`][] per series, in the same order,
    when a figure was drawn. ``settings`` holds the display settings the figure was drawn
    with, the defaults included ([`setting_defaults`][], #1975). ``rate_refusal`` says why a
    plot of [`RATE_PLOTS`][] cannot be drawn in s⁻¹ now, and is ``None`` when it can (#941).
    ``series`` holds the series that were drawn, when a figure was: those given, with a one-shot
    iterable of keys read into a list, so they can be read again (#662).
    ``footer`` is the full default footer of the figure, whatever the setting ``footer`` shows
    in its place, and ``""`` when no figure was drawn (#946). ``intervals`` holds the replicate
    intervals of each series, in the same order, when they were asked for (ADR-0180).
    ``fits`` holds the fit of each series, in the same order, when each reads its own (#2225).
    ``without_fit`` holds the count of the molecules with no fit for each series, in the same order,
    when the plot is the histogram with model Gaussians over one model for all series (#2638).
    """

    plot_id: str
    figure: Figure | None = None
    missing: str | None = None
    results: tuple[tuple[str, Any], ...] = ()
    staleness: tuple[SeriesStaleness, ...] = ()
    warnings: tuple[str, ...] = ()
    frame_times: tuple[SeriesFrameTime, ...] = ()
    molecules: tuple[SeriesMolecules, ...] = ()
    include_rejected: bool = False
    settings: Mapping[str, Any] = field(default_factory=dict)
    series: tuple[PlotSeries, ...] = ()
    rate_refusal: str | None = None
    footer: str = ""
    intervals: tuple[tuple[ReplicateInterval, ...], ...] = ()
    fits: tuple[LayerFit, ...] = ()
    without_fit: tuple[SeriesWithoutFit, ...] = ()

    @property
    def drawn(self) -> bool:
        """Whether a figure was drawn."""
        return self.figure is not None

    def export_parameters(self) -> dict[str, Any]:
        """Return the ``parameters`` an export of this figure records (PRD §7.9, ADR-0124).

        Under ``series`` there is one record per drawn series, in figure order. It says which
        molecules were read for the series ([`SeriesMolecules.record`][], #2121). For a plot
        that reads a model, the record also has its ``include_stale`` choice and how many
        stale molecules it left out and drew ([`SeriesStaleness.record`][]), so a figure
        drawn over stale fits says so in its provenance file, and ``model_name`` is beside
        ``series``. When each series reads its own fit, ``model`` in its record describes that
        fit, and there is no ``model_name`` (#2225). The histogram with model Gaussians over one
        model records how many molecules with no fit it left out, and how many it counts (#2638).
        For a plot with a time axis or a rate
        ([`TIME_PLOTS`][]), each series record also carries ``frame_time``: the ``dt`` it was
        drawn with, its unit and its source ([`SeriesFrameTime.record`][], #376). A plot of
        [`PER_FRAME_PLOTS`][] carries it too, for the frame of its probabilities. A plot drawn
        with rejected molecules records ``include_rejected: true`` (#643); the default, rejected
        left out, records nothing. Pass it as the ``parameters`` of
        [`export_figure`][tether.analysis.plot_export.export_figure].
        """
        parameters: dict[str, Any] = {}
        if self.staleness and not self.fits:
            parameters["model_name"] = self.staleness[0].model_name
        count = max(len(self.molecules), len(self.staleness), len(self.frame_times))
        series: list[dict[str, Any]] = [{} for _ in range(count)]
        for record, molecules in zip(series, self.molecules, strict=False):
            record.update(molecules.record())
        for record, entry in zip(series, self.staleness, strict=False):
            record.update(entry.record())
        for record, frame_time in zip(series, self.frame_times, strict=False):
            record["frame_time"] = frame_time.record()
        for record, lacking in zip(series, self.without_fit, strict=False):
            record.update(lacking.record())
        for record, fit in zip(series, self.fits, strict=False):
            record["model"] = fit.record()
        if series:
            parameters["series"] = series
        if self.include_rejected:
            parameters["include_rejected"] = True
        return parameters


def _analysis() -> Any:
    import tether.analysis as analysis  # noqa: PLC0415 - the core loads only when a plot runs

    return analysis


def _plot_export() -> Any:
    from tether.analysis import plot_export  # noqa: PLC0415 - Matplotlib loads only here

    return plot_export


def matplotlib_defaults() -> contextlib.AbstractContextManager[None]:
    """Return a block in which no ``matplotlibrc`` file changes a figure (#2652).

    Matplotlib reads some of its settings each time a figure is drawn or saved. So what draws or
    saves the figure of a [`PlotOutcome`][] does it inside this block, as [`compose_plot`][]
    makes it in one. The settings of the process come back when the last block ends.
    """
    return _plot_export()._matplotlib_defaults()


def _drawn_with_matplotlib_defaults(
    compose: Callable[..., PlotOutcome],
) -> Callable[..., PlotOutcome]:
    """Compose a plot with no setting of a ``matplotlibrc`` file (#2652).

    With no project or no series there is nothing to draw, and Matplotlib is not loaded: the
    Analyze page asks for such an outcome when the application starts.
    """

    @functools.wraps(compose)
    def run(
        project: str | PathLike[str] | None, plot_id: str, series: Sequence[PlotSeries], **options
    ) -> PlotOutcome:
        if project is None or not series:
            return compose(project, plot_id, series, **options)
        with matplotlib_defaults():
            return compose(project, plot_id, series, **options)

    return run


def _time(keyword: str | None, dt: float | None) -> dict[str, float]:
    """Return the frame-time keyword argument of a population function, or none (its ``1.0``)."""
    return {} if keyword is None or dt is None else {keyword: float(dt)}


def _call(name: str, time_keyword: str | None = None) -> Callable[..., Any]:
    """Compute one series with the population function ``name`` (no model, no state)."""

    def compute(
        project: Any,
        selection: Any,
        *,
        dt: float | None = None,
        include_rejected: bool = False,
        keywords: Mapping[str, Any] | None = None,
        **_: Any,
    ) -> Any:
        return getattr(_analysis(), name)(
            project,
            molecule_keys=selection,
            include_rejected=include_rejected,
            **_time(time_keyword, dt),
            **(keywords or {}),
        )

    return compute


def _call_efficiency(name: str) -> Callable[..., Any]:
    """Compute one series with the population function ``name`` in apparent or corrected E."""

    def compute(
        project: Any,
        selection: Any,
        *,
        efficiency: str = "apparent",
        include_rejected: bool = False,
        keywords: Mapping[str, Any] | None = None,
        **_: Any,
    ) -> Any:
        return getattr(_analysis(), name)(
            project,
            molecule_keys=selection,
            efficiency=efficiency,
            include_rejected=include_rejected,
            **(keywords or {}),
        )

    return compute


def _call_model(name: str, time_keyword: str | None = None) -> Callable[..., Any]:
    """Compute one series with the model-derived population function ``name``."""

    def compute(
        project: Any,
        selection: Any,
        *,
        model_name: str,
        include_stale: bool,
        dt: float | None = None,
        include_rejected: bool = False,
        keywords: Mapping[str, Any] | None = None,
        **_: Any,
    ) -> Any:
        return getattr(_analysis(), name)(
            project,
            model_name,
            molecule_keys=selection,
            include_stale=include_stale,
            include_rejected=include_rejected,
            **_time(time_keyword, dt),
            **(keywords or {}),
        )

    return compute


def _dwell(
    project: Any,
    selection: Any,
    *,
    model_name: str,
    state: int,
    include_stale: bool,
    dt: float | None = None,
    include_rejected: bool = False,
    **_: Any,
) -> Any:
    return _analysis().population_dwell_times(
        project,
        model_name,
        state=state,
        molecule_keys=selection,
        include_stale=include_stale,
        include_rejected=include_rejected,
        **_time("dt", dt),
    )[state]


def _transition_prob(
    project: Any,
    selection: Any,
    *,
    model_name: str,
    init_state: int,
    final_state: int,
    include_stale: bool,
    include_rejected: bool = False,
    keywords: Mapping[str, Any] | None = None,
    **_: Any,
) -> Any:
    return _analysis().population_transition_prob_histogram(
        project,
        model_name,
        init_state,
        final_state,
        molecule_keys=selection,
        include_stale=include_stale,
        include_rejected=include_rejected,
        **(keywords or {}),
    )


def _without_stale(project: Any, model_name: str, selection: Any) -> Any:
    """Return ``selection`` less the molecules whose fit in ``model_name`` is stale.

    The FRET histogram under the model Gaussians reads no model, so it has no
    ``include_stale`` of its own; this is the pre-filtered ``molecule_keys`` that leaves the
    series' stale fits out of it (#375), the molecules [`SeriesStaleness`][] counts. A
    selection with no stale member is passed on unchanged.
    """
    from tether.analysis.selection import resolve_selection  # noqa: PLC0415
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415

    proj = project if isinstance(project, Project) else Project.open(project)
    stale = set(proj.stale_idealization_keys(model_name))
    if not stale:
        return selection
    keys = resolve_selection(selection, proj)
    if keys is None:
        keys = [_text(k) for k in read_molecules(proj.path)["molecule_key"]]
    return [k for k in keys if k not in stale]


def _overlay_keys(
    project: Any,
    model_name: str,
    selection: Any,
    *,
    include_stale: bool,
    include_rejected: bool,
    only_fitted: bool,
) -> Any:
    """Return the keys that the FRET histogram under the model Gaussians reads.

    Each reader of that histogram takes them from here: the plot, its error bars and the
    molecules behind a part of it. With ``only_fitted``, for a layer that reads its own model
    (#2225) and for a plot with that setting (#2638), the molecules that the model does not hold
    are left out, as in each other plot of a fit.

    A key is not unique (§7.10), and the histogram reads each molecule of a key. So this raises
    ``ValueError`` when the model holds only some of the molecules of a key. A key that a stale
    fit leaves out is not read, so it is no obstacle.
    """
    without: set[str] = set()
    if only_fitted:
        from tether.imaging.extract import read_molecules  # noqa: PLC0415
        from tether.project.labels import curation_filter_mask  # noqa: PLC0415

        molecules = read_molecules(project)
        keep = curation_filter_mask(molecules, include_rejected=include_rejected)
        fitted = _fitted_rows(project, model_name, molecules)
        [wanted] = selected_keys(project, [selection])
        having: dict[bool, set[str]] = {True: set(), False: without}
        for key, kept, has in zip(molecules["molecule_key"], keep, fitted, strict=True):
            if kept and (wanted is None or _text(key) in wanted):
                having[bool(has)].add(_text(key))
        selection = sorted(having[True])
    keys = selection if include_stale else _without_stale(project, model_name, selection)
    if shared := without.intersection(keys if without else ()):
        raise ValueError(
            f"{len(shared)} of its molecules share a key with a molecule that has no fit in "
            f"the model {model_name!r}, which the histogram would count too"
        )
    return keys


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _gaussian_overlay(
    project: Any,
    selection: Any,
    *,
    model_name: str,
    include_stale: bool,
    include_rejected: bool = False,
    only_fitted: bool = False,
    keywords: Mapping[str, Any] | None = None,
    **_: Any,
) -> Any:
    from tether.analysis._store import record_reads  # noqa: PLC0415

    analysis = _analysis()
    keys = _overlay_keys(
        project,
        model_name,
        selection,
        include_stale=include_stale,
        include_rejected=include_rejected,
        only_fitted=only_fitted,
    )
    histogram = analysis.population_apparent_e_histogram(
        project, molecule_keys=keys, include_rejected=include_rejected, **(keywords or {})
    )
    # The curves are the model's own: this read only checks that the model describes the
    # selection, so it is not part of the cohort of the figure.
    with record_reads():
        overlay = analysis.population_model_gaussian_overlay(
            project,
            model_name,
            molecule_keys=selection,
            include_stale=include_stale,
            include_rejected=include_rejected,
        )
    return histogram, overlay


def _render(name: str) -> Callable[..., Figure]:
    def render(series: list[tuple[str, Any]], **_: Any) -> Figure:
        return getattr(_plot_export(), name)(series)

    return render


def _render_alpha_shape(series: list[tuple[str, Any]], *, dt: float | None = None) -> Figure:
    """Draw the alpha shapes with their time axis: a shape carries no frame time of its own."""
    return _plot_export().render_alpha_shape(series, time_dt=dt)


def _render_transition_prob(
    series: list[tuple[str, Any]], *, own_states: bool = False, **_: Any
) -> Figure:
    return _plot_export().render_transition_prob(series, own_states=own_states)


#: The label of the curve of a model that all series read (#2638). The curve is that of the fit, and
#: the molecules of a series and those of the fit can differ.
STORED_FIT = "Stored fit; not refit to displayed layer."


def _render_gaussian_overlay(
    series: list[tuple[str, Any]], *, own_states: bool = False, **_: Any
) -> Figure:
    histograms = [(label, pair[0]) for label, pair in series]
    overlays = [pair[1] for _, pair in series]
    return _plot_export().render_histogram1d(
        histograms, overlay=overlays, overlay_label="model" if own_states else STORED_FIT
    )


def _spec(
    name: str,
    title: str,
    renderer: str,
    *,
    model: bool = False,
    states: tuple[str, ...] = (),
    time: str | None = None,
    efficiency: bool = False,
    code: str | None = None,
) -> PlotSpec:
    if efficiency:
        compute = _call_efficiency(name)
    else:
        compute = _call_model(name, time) if model else _call(name, time)
    render = _render(renderer)
    return PlotSpec(name, title, model, compute, render, states, time, efficiency, code)


#: The sixteen population plots, in the order the section lists them: the trace views
#: first, then the plots that read an ``/idealization`` model.
PLOTS: tuple[PlotSpec, ...] = (
    _spec(
        "population_apparent_e_histogram",
        "FRET-efficiency histogram",
        "render_histogram1d",
        efficiency=True,
        code="A1",
    ),
    _spec(
        "population_apparent_e_histogram_ci",
        "FRET-efficiency histogram with bootstrap band",
        "render_histogram1d",
        efficiency=True,
        code="A1",
    ),
    _spec(
        "per_condition_apparent_e_histograms",
        "Per-condition FRET-efficiency histograms",
        "render_per_condition_histograms",
        code="A1",
    ),
    _spec(
        "population_time_signal_histogram2d",
        "Time-vs-signal heatmap",
        "render_histogram2d",
        time="time_dt",
        code="A2",
    ),
    _spec(
        "population_cross_correlation",
        "Donor–acceptor cross-correlation",
        "render_cross_correlation",
    ),
    _spec(
        "population_anticorrelation_events",
        "Donor–acceptor anticorrelation events",
        "render_population_anticorrelation",
    ),
    _spec("population_raw_fret_cloud", "Raw FRET cloud", "render_raw_fret_cloud", time="time_dt"),
    PlotSpec(
        "population_fret_cloud_alpha_shape",
        "FRET-cloud support (alpha shape)",
        False,
        _call("population_fret_cloud_alpha_shape", "time_dt"),
        _render_alpha_shape,
        time_keyword="time_dt",
    ),
    _spec(
        "population_fret_cloud_state_number_elbow",
        "State-number hint (k-vs-RMSE elbow)",
        "render_state_number_elbow",
    ),
    _spec(
        "population_successive_frame_cloud",
        "Successive-frame FRET cloud (E at frame i vs i + 1)",
        "render_successive_frame_cloud",
    ),
    PlotSpec(
        "population_model_gaussian_overlay",
        "FRET-efficiency histogram with model Gaussians",
        True,
        _gaussian_overlay,
        _render_gaussian_overlay,
        code="A1",
    ),
    _spec(
        "population_transition_sync_histogram2d",
        "Transition-synchronized heatmap",
        "render_transition_sync_histogram2d",
        model=True,
        time="time_dt",
        code="A2b",
    ),
    _spec(
        "population_transition_density",
        "Transition-density plot",
        "render_transition_density",
        model=True,
        code="B1",
    ),
    PlotSpec(
        "population_dwell_times",
        "Dwell-time survival",
        True,
        _dwell,
        _render("render_dwell_survival"),
        ("state",),
        "dt",
        code="B2",
    ),
    PlotSpec(
        "population_transition_prob_histogram",
        "Transition-probability histogram",
        True,
        _transition_prob,
        _render_transition_prob,
        ("init_state", "final_state"),
        code="B3",
        per_frame=True,
    ),
    _spec(
        "population_state_number",
        "State-number distribution",
        "render_state_number",
        model=True,
        code="C1",
    ),
)

_BY_ID: dict[str, PlotSpec] = {spec.id: spec for spec in PLOTS}

#: The plots with a time axis or a rate, which take their ``dt`` from the movies (#376).
TIME_PLOTS: frozenset[str] = frozenset(spec.id for spec in PLOTS if spec.time_keyword)

#: The plots that draw a probability per frame, so they need one frame time too (#2669).
PER_FRAME_PLOTS: frozenset[str] = frozenset(spec.id for spec in PLOTS if spec.per_frame)

#: The plots that draw a rate: in s⁻¹ with a verified frame time, else per frame (#941).
RATE_PLOTS: frozenset[str] = frozenset({"population_dwell_times"})

#: The values of the setting ``rate_unit`` of a plot of [`RATE_PLOTS`][].
RATE_UNITS: tuple[str, ...] = ("s", "frame")

#: The plots that need states common to all series, so each series cannot read its own fit
#: (#2225): this one counts how many states of its fit each molecule visits.
COMMON_STATE_PLOTS: frozenset[str] = frozenset({"population_state_number"})

#: The plots that can be drawn in corrected E as well as apparent E (#362).
EFFICIENCY_PLOTS: frozenset[str] = frozenset(spec.id for spec in PLOTS if spec.efficiency_choice)

#: The plots that draw values of the FRET efficiency E: on an axis, or (the dwell times) as
#: the level in the note of each state's dwells. Each reads **apparent E**, except a
#: FRET-efficiency histogram drawn on the corrected side ([`EFFICIENCY_PLOTS`][], #362),
#: and the Analyze section shows the apparent-E warning above each while it draws apparent E
#: (#933, #1784, [`tether.services.notices.apparent_e_warning`][]). The intensity
#: cross-correlation, the anticorrelation events, the transition probabilities and the state
#: number draw no value of E, and carry no warning.
APPARENT_E_PLOTS: frozenset[str] = frozenset(
    {
        "population_apparent_e_histogram",
        "population_apparent_e_histogram_ci",
        "per_condition_apparent_e_histograms",
        "population_time_signal_histogram2d",
        "population_raw_fret_cloud",
        "population_fret_cloud_alpha_shape",
        "population_fret_cloud_state_number_elbow",
        "population_successive_frame_cloud",
        "population_model_gaussian_overlay",
        "population_transition_sync_histogram2d",
        "population_transition_density",
        "population_dwell_times",
    }
)


# The keyword that each plot's population function (the histogram's, under the model
# Gaussians) takes for the number of bins, and the one for the range they divide.
_E_BINS = ("bins", "value_range")
_SIGNAL_BINS = ("signal_bins", "signal_range")
_BIN_KEYWORDS: Mapping[str, tuple[str, str]] = {
    "population_apparent_e_histogram": _E_BINS,
    "population_apparent_e_histogram_ci": _E_BINS,
    "per_condition_apparent_e_histograms": _E_BINS,
    "population_model_gaussian_overlay": _E_BINS,
    "population_time_signal_histogram2d": _SIGNAL_BINS,
    "population_transition_sync_histogram2d": _SIGNAL_BINS,
    "population_transition_density": _SIGNAL_BINS,
    "population_transition_prob_histogram": ("prob_bins", "prob_range"),
}
# The plots drawn as counts or as a density. The model Gaussians and the kernel density of
# the transition probabilities are densities, so their histograms stay densities.
_DENSITY_PLOTS = frozenset(_BIN_KEYWORDS) - {
    "population_model_gaussian_overlay",
    "population_transition_prob_histogram",
}
_HEATMAP = "population_time_signal_histogram2d"
# The plots that count into bins of time and E, and say so when they counted nothing (#2150).
_HEATMAPS = frozenset({_HEATMAP, "population_transition_sync_histogram2d"})
_TDP = "population_transition_density"
_OVERLAY = "population_model_gaussian_overlay"
_MOLECULE_BAND = "population_apparent_e_histogram_ci"

# The color that the figure of one series draws it in, for each plot that draws a series in
# one color. Several series take the colors of ``plot_export.series_style``.
_ONE_SERIES_COLORS: Mapping[str, str] = {
    "population_apparent_e_histogram": "#4c72b0",
    "population_apparent_e_histogram_ci": "#4c72b0",
    "population_model_gaussian_overlay": "#4c72b0",
    "population_cross_correlation": "#4c72b0",
    "population_fret_cloud_state_number_elbow": "#4c72b0",
    "population_fret_cloud_alpha_shape": "#000000",
    "population_dwell_times": "#4c72b0",
    "population_transition_prob_histogram": "#55a868",
    "population_state_number": "#8172b3",
}
#: The plots that draw each series in one color, which ``PlotSeries.color`` sets (#1975).
#: Every other plot colors by density, by condition or by event.
COLOR_PLOTS: frozenset[str] = frozenset(_ONE_SERIES_COLORS)

# What the figure of one series calls it in its legend; the series' label takes its place.
_ONE_SERIES_NAMES = frozenset({"histogram", "survival", "RMSE"})


#: The plots that take the intervals of ADR-0180: technical replicates, or nested ones.
INTERVAL_PLOTS: frozenset[str] = frozenset(
    {
        "population_apparent_e_histogram",
        _MOLECULE_BAND,
        _OVERLAY,
        "population_dwell_times",
        "population_transition_prob_histogram",
        "population_state_number",
    }
)


def _replicate_intervals(
    project: str | PathLike[str],
    entry: PlotSeries,
    result: Any,
    replicates: ReplicateAssignment,
    model_name: str | None,
    *,
    include_rejected: bool,
    only_fitted: bool,
) -> tuple[ReplicateInterval, ...]:
    """Return the intervals of one series, from the molecules that ``result`` was made of."""
    from tether.analysis.replicates import population_intervals  # noqa: PLC0415

    made_with = {"assignment": replicates, "include_rejected": include_rejected}
    of_model = {
        **made_with,
        "model_name": model_name,
        "molecule_keys": entry.selection,
        "include_stale": entry.include_stale,
    }
    if not isinstance(result, tuple):
        return population_intervals(project, result, **of_model)
    histogram, overlay = result
    keys = _overlay_keys(
        project,
        str(model_name),
        entry.selection,
        include_stale=entry.include_stale,
        include_rejected=include_rejected,
        only_fitted=only_fitted,
    )
    return (
        *population_intervals(project, histogram, molecule_keys=keys, **made_with),
        *population_intervals(project, overlay, **of_model),
    )


def _function_default(plot_id: str, keyword: str) -> Any:
    """Return the default of ``keyword`` in the population function behind the plot ``plot_id``."""
    modules = {_TDP: "tdp", "population_transition_prob_histogram": "transition_prob"}
    module = importlib.import_module(f"tether.analysis.{modules.get(plot_id, 'histogram')}")
    name = plot_id
    if plot_id == "population_model_gaussian_overlay":
        name = "population_apparent_e_histogram"
    return inspect.signature(getattr(module, name)).parameters[keyword].default


def setting_defaults(plot_id: str) -> dict[str, Any]:
    """Return the display settings the plot ``plot_id`` takes, each with its default (#1975).

    * ``bins`` — how many bins divide [`bin_span`][];
    * ``time_bins`` — how many frames the time-vs-signal heatmap counts, from the first;
      ``None`` ends it by [`HEATMAP_COVERAGE`][] and [`FULL_LENGTH`][] at the longest trace;
    * ``x_range``, ``y_range`` — the ``(low, high)`` limits of the axes as drawn; ``None``
      is the renderer's own. They cut the view, never the data;
    * ``density`` — draw a probability density (``True``) or counts;
    * ``smooth`` — the Gaussian width, in bins, of the transition-density plot as drawn
      ([`TDP_SMOOTH_BINS`][]); ``0`` draws the counts;
    * ``rate_unit`` — ``"s"``, a rate in s⁻¹ and its times in seconds, or ``"frame"``, both
      in frames (#941). The default is in s⁻¹ where that is available, else per frame;
    * ``intervals`` — error bars over the replicates of each series (ADR-0180), for a plot of
      [`INTERVAL_PLOTS`][]. It is off by default (#2459). The data decides the level;
    * ``only_fitted`` — the histogram under the model Gaussians counts only the molecules that the
      model holds (#2638). It is on by default, and always on when each series has its own model;
    * ``footer`` — the text under the plot (#946): ``None`` is the default footer and ``""``
      hides it.
    """
    plot_spec(plot_id)
    defaults: dict[str, Any] = {}
    if plot_id in _BIN_KEYWORDS:
        defaults["bins"] = int(_function_default(plot_id, _BIN_KEYWORDS[plot_id][0]))
    if plot_id == _HEATMAP:
        defaults["time_bins"] = None
    defaults.update(x_range=None, y_range=None)
    if plot_id in _DENSITY_PLOTS:
        defaults["density"] = bool(_function_default(plot_id, "density"))
    if plot_id == _TDP:
        defaults["smooth"] = TDP_SMOOTH_BINS
    if plot_id in RATE_PLOTS:
        defaults["rate_unit"] = "s"
    if plot_id in INTERVAL_PLOTS:
        defaults["intervals"] = False
    if plot_id == _OVERLAY:
        defaults["only_fitted"] = True
    defaults["footer"] = None
    return defaults


def bin_span(plot_id: str) -> tuple[float, float] | None:
    """Return the range that the bins of ``plot_id`` divide, or ``None`` if it has no bins."""
    if plot_id not in _BIN_KEYWORDS:
        return None
    low, high = _function_default(plot_id, _BIN_KEYWORDS[plot_id][1])
    return float(low), float(high)


def series_color(plot_id: str, index: int, count: int) -> str:
    """Return the color that ``plot_id`` draws series ``index`` of ``count`` in by default (#1975).

    One series alone has the color of its plot; several take the color cycle in order. A plot
    that is not one of [`COLOR_PLOTS`][] has no color of its own here and gives the cycle's.
    """
    if count == 1 and plot_id in COLOR_PLOTS:
        return _ONE_SERIES_COLORS[plot_id]
    return str(_plot_export().series_style(index).color)


def _number(value: object) -> bool:
    return isinstance(value, int | float) and type(value) is not bool and math.isfinite(value)


def check_settings(plot_id: str, settings: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``settings`` with each range as a tuple of floats, or raise `ValueError`.

    A setting the plot does not take, or a value that is not one it can be, is refused with
    the reason. Only the settings given come back; [`setting_defaults`][] has the others. A
    setting that is ``None`` by default can be given as ``None``, and does not come back.
    """
    title = plot_spec(plot_id).title
    known = setting_defaults(plot_id)
    checked: dict[str, Any] = {}
    for name, value in settings.items():
        if name not in known:
            raise ValueError(f"{title} takes no setting {name!r}")
        if value is None and known[name] is None:
            continue
        if name in ("x_range", "y_range"):
            if (
                not isinstance(value, list | tuple)
                or len(value) != 2
                or not all(map(_number, value))
                or not value[0] < value[1]
            ):
                raise ValueError(f"the setting {name!r} is a low and a higher limit, not {value!r}")
            value = (float(value[0]), float(value[1]))
        elif name in ("density", "intervals", "only_fitted"):
            if type(value) is not bool:
                raise ValueError(f"the setting {name!r} is true or false, not {value!r}")
        elif name == "rate_unit":
            if value not in RATE_UNITS:
                raise ValueError(f"the setting 'rate_unit' is 's' or 'frame', not {value!r}")
        elif name == "footer":
            if not isinstance(value, str) or len(value) > FOOTER_LIMIT:
                raise ValueError(
                    f"the setting 'footer' is a text of at most {FOOTER_LIMIT} characters"
                )
            value = value.strip()
        elif name != "time_bins" or value != FULL_LENGTH:
            whole = name != "smooth"
            least, most = (1 if whole else 0), SETTING_LIMITS[name]
            if (whole and type(value) is not int) or not _number(value):
                raise ValueError(f"the setting {name!r} is a number, not {value!r}")
            if not least <= value <= most:
                raise ValueError(f"the setting {name!r} is {least} to {most:g}, not {value!r}")
            value = value if whole else float(value)
        checked[name] = value
    return checked


def plot_spec(plot_id: str) -> PlotSpec:
    """Return the registry entry ``plot_id``; raise `KeyError` for a name that is not one."""
    try:
        return _BY_ID[plot_id]
    except KeyError:
        raise KeyError(f"no plot {plot_id!r} in the plot registry") from None


def idealization_models(project: str | PathLike[str], *, conditions: bool = False) -> list[str]:
    """Return the names of the models of ``project`` that a plot can read.

    The active fits of the shared models of its analysis sets come first (#939), each as
    ``scan_candidates/<name>``, because the active fit drives the plots (PRD §7.4). The models
    under ``/idealization`` follow, sorted. A stale active fit is last. With ``conditions``, the
    active fits of single conditions follow those of the shared models: a layer can read one as
    its own model (#2225).
    """
    from tether.project.idealize import list_idealizations  # noqa: PLC0415
    from tether.project.scan_active import (  # noqa: PLC0415
        active_model_names,
        readable_model_names,
    )

    current, stale = active_model_names(project)
    if conditions:
        shared = {*current, *stale}
        names = readable_model_names(project, conditions=True)
        current = [*current, *(name for name in names if name not in shared)]
    return [*current, *list_idealizations(project), *stale]


def new_active_fit(models: Sequence[str], listed: Sequence[str]) -> str | None:
    """Return the active fit that was selected since the models ``listed`` were read, or ``None``.

    ``models`` is what [`idealization_models`][] returns now. The newest selection is first
    there, and a stale one is never a new active fit.
    """
    from tether.project.scan_active import is_active_model_name  # noqa: PLC0415

    first = models[0] if models else ""
    return first if is_active_model_name(first) and first not in listed else None


def condition_fits(project: str | PathLike[str]) -> dict[str, list[str]]:
    """Return the models that were fitted for one condition alone, by condition (#2225).

    The active fit of the condition is first, then the models under ``/idealization`` that record
    the condition, the newest first. A stale active fit is last.
    """
    from tether.project.idealize import read_model_origins  # noqa: PLC0415
    from tether.project.scan_active import active_condition_fits  # noqa: PLC0415

    current, stale = active_condition_fits(project)
    recorded = [
        (model_fit(project, name).created_utc, name, origin.condition.condition_id)
        for name, origin in read_model_origins(project).items()
        if origin.condition is not None
    ]
    newest = [(name, condition) for _, name, condition in sorted(recorded, reverse=True)]
    found: dict[str, list[str]] = {}
    for name, condition in [*current, *newest, *stale]:
        found.setdefault(condition, []).append(name)
    return found


@dataclass(frozen=True)
class LayerProposal:
    """The model to propose for a series, and the condition that decides it (#2225).

    ``condition_id`` is the one condition of the molecules, and ``condition`` its readable label.
    Both are ``None`` for a series with molecules of ``n_conditions`` other than one. ``model`` is
    the first of [`condition_fits`][], or ``None`` when the condition has no fit of its own.
    """

    n_conditions: int
    condition_id: str | None = None
    condition: str | None = None
    model: str | None = None


def layer_proposals(
    project: str | PathLike[str], series: Sequence[PlotSeries]
) -> tuple[LayerProposal, ...]:
    """Return what to propose for each series; the name of a model decides nothing (#2225)."""
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.conditions import condition_labels  # noqa: PLC0415

    fits, labels = condition_fits(project), condition_labels(project)
    molecules = read_molecules(project)
    rows = [
        (_text(key), _text(condition))
        for key, condition in zip(molecules["molecule_key"], molecules["condition_id"], strict=True)
    ]
    out: list[LayerProposal] = []
    for wanted in selected_keys(project, [entry.selection for entry in series]):
        of = {condition for key, condition in rows if wanted is None or key in wanted}
        if len(of) != 1:
            out.append(LayerProposal(len(of)))
            continue
        [one] = of
        out.append(LayerProposal(1, one, labels.get(one, one), fits.get(one, [None])[0]))
    return tuple(out)


def is_replaced_active_fit(
    project: str | PathLike[str], model_name: str, *, conditions: bool = False
) -> bool:
    """Whether ``model_name`` was an active fit until another one took its place (#939).

    A plot can still read it by name, as an opened composition does. It is not in
    [`idealization_models`][], because a new plot reads the active fit. With ``conditions``, an
    active fit of a single condition counts too: a series can read it, a whole plot cannot (#2225).
    """
    from tether.project.scan_active import is_replaced_active_model  # noqa: PLC0415

    return is_replaced_active_model(project, model_name, conditions=conditions)


def state_levels(project: str | PathLike[str], model_name: str) -> list[float | None]:
    """Return the level of each state of the model ``model_name``, by state index (#1976).

    The levels are the model's means (``/idealization/{model_name}/mean``), the apparent-E
    level the dwell-time figure names for each state. A model that stores no means gives
    ``None`` for each of its states. Raise `KeyError` when the project has no such model.
    """
    from tether.project.idealize import read_model_states  # noqa: PLC0415

    stored = read_model_states(project, model_name)
    if stored.means is None:
        return [None] * stored.nstates
    return [float(m) for m in stored.means]


@dataclass(frozen=True)
class ModelFit:
    """Which fit a stored model holds: a fit under the same name replaces it (#2149).

    ``n_states`` is the number of states that the molecules share, or ``None`` when each trace
    has its own states (ADR-0110). ``created_utc`` is the time at which the project got the
    model, as the project stores it: the time of the fit, or of the import of one.
    """

    n_states: int | None
    created_utc: str

    def states_text(self) -> str:
        """Return the number of states in words."""
        if self.n_states is None:
            return "each trace has its own states"
        return f"{self.n_states} state{'' if self.n_states == 1 else 's'}"

    def text(self) -> str:
        """Return the states and the local time of the fit, to the minute."""
        from tether.services.ranking import _stored_minute  # noqa: PLC0415

        if not self.created_utc:
            return self.states_text()
        return f"{self.states_text()}, fit of {_stored_minute(self.created_utc)}"


def model_fit(project: str | PathLike[str], model_name: str) -> ModelFit:
    """Return the [`ModelFit`][] that ``project`` holds under ``model_name`` now (a read).

    Raise `KeyError` when the project has no such model.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from tether.project.idealize import _model_group, _to_str  # noqa: PLC0415

    with h5py.File(project, "r") as f:
        group = _model_group(f, model_name, project)
        # The means of a fit with states of its own for each trace are NaN (ADR-0110). A fit
        # that stores no means has its number of states.
        shared = "mean" not in group or np.isfinite(group["mean"][()]).any()
        return ModelFit(
            int(group.attrs["nstates"]) if shared else None,
            _to_str(group.attrs.get("created_utc", "")),
        )


def selection_presets(project: str | PathLike[str]) -> dict[str, tuple[SavedSelection, ...]]:
    """Return the one-click selections of ``project``, by preset grouping (ADR-0124).

    Each key of [`PRESET_TITLES`][] maps to one frozen
    [`SavedSelection`][tether.analysis.saved_selection.SavedSelection] per group value, in
    first-seen order, as [`preset_selections`][tether.analysis.saved_selection.preset_selections]
    makes them.
    """
    from tether.analysis.saved_selection import preset_selections  # noqa: PLC0415

    return {by: preset_selections(project, by) for by in PRESET_TITLES}


@dataclass(frozen=True)
class PopulationRow:
    """One ``/molecules`` row as the Analyze section counts it (#1973).

    ``decision`` is the row's ``curation_label`` code (1 accepted, 0 undecided, -1
    rejected, §7.5). ``fitted`` says whether the model [`population_rows`][] was asked for
    holds a fit of the row (``None`` when no model was asked).
    """

    molecule_key: str
    decision: int
    category: str
    tags: tuple[str, ...]
    fitted: bool | None = None


def population_rows(
    project: str | PathLike[str], model_name: str | None = None
) -> tuple[PopulationRow, ...]:
    """Read every ``/molecules`` row of ``project`` in store order, for its population line.

    Read-only (#1973). With ``model_name``, each row also says whether that model under
    ``/idealization`` holds its fit, joined on the unique ``molecule_id`` as the
    model-derived population functions join it.
    """
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.molecule_edits import split_tags  # noqa: PLC0415

    molecules = read_molecules(project)
    fitted: set[str] | None = None
    if model_name is not None:
        from tether.project.idealize import read_idealization  # noqa: PLC0415

        fitted = {_text(m) for m in read_idealization(project, model_name).molecule_ids}
    return tuple(
        PopulationRow(
            molecule_key=_text(molecules["molecule_key"][i]),
            decision=int(molecules["curation_label"][i]),
            category=_text(molecules["category"][i]).strip(),
            tags=tuple(split_tags(molecules["tags"][i])),
            fitted=None if fitted is None else _text(molecules["molecule_id"][i]) in fitted,
        )
        for i in range(molecules.shape[0])
    )


def selected_keys(
    project: str | PathLike[str], selections: Iterable[MoleculeSelection | Iterable[str] | None]
) -> Iterator[frozenset[str] | None]:
    """Yield the keys that each of ``selections`` takes in ``project``, or ``None`` for every one.

    Read-only (#2081). The keys come from
    [`resolve_selection`][tether.analysis.selection.resolve_selection], the one path that the
    population functions read a selection by, so the population line counts each selection
    that a plot can draw, and refuses what a plot refuses.

    The project is opened one time for all the selections, at the first one that must ask it
    for its keys (#2306). A selection is read only when its keys are taken, so one that a
    plot refuses raises after the keys of those before it.
    """
    from tether.analysis.selection import MoleculeSelection, resolve_selection  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415

    opened: Project | None = None
    for selection in selections:
        if opened is None and isinstance(selection, MoleculeSelection):
            opened = Project.open(project)
        keys = resolve_selection(selection, project if opened is None else opened)
        yield None if keys is None else frozenset(keys)


def value_selections(project: str | PathLike[str]) -> dict[str, tuple[SavedSelection, ...]]:
    """Return one frozen selection per decision, category and tag of ``project`` (#1973).

    The keys are ``decision``, ``category`` and ``tag``. Each selection holds every molecule
    with that value, of every condition and movie, in store order, and is named by the value:
    a decision ``Accepted``, ``Undecided`` or ``Rejected``, in that order and only those
    present; a category or a tag in first-seen order. A molecule with no category or no tag
    is in no category or tag selection. Like [`selection_presets`][], the membership is
    frozen when the selection is made (ADR-0124).

    A selection draws every row of each ``molecule_key`` it holds, and that key is not
    unique (§7.10). So a value is left out when a row of one of its keys lacks the value:
    its selection would also draw that row.
    """
    from tether.analysis.saved_selection import SavedSelection  # noqa: PLC0415

    rows = population_rows(project)
    path = str(project)
    decisions: dict[str, list[str]] = {}
    for code, name in ((1, "Accepted"), (0, "Undecided"), (-1, "Rejected")):
        keys = [r.molecule_key for r in rows if r.decision == code]
        if keys:
            decisions[name] = keys
    categories: dict[str, list[str]] = {}
    tags: dict[str, list[str]] = {}
    for r in rows:
        if r.category:
            categories.setdefault(r.category, []).append(r.molecule_key)
        for tag in r.tags:
            tags.setdefault(tag, []).append(r.molecule_key)

    by_key: dict[str, list[PopulationRow]] = {}
    for r in rows:
        by_key.setdefault(r.molecule_key, []).append(r)
    codes = {"Accepted": 1, "Undecided": 0, "Rejected": -1}

    def frozen(
        groups: dict[str, list[str]], holds: Callable[[PopulationRow, str], bool]
    ) -> tuple[SavedSelection, ...]:
        out = []
        for name, keys in groups.items():
            unique = tuple(dict.fromkeys(keys))
            if all(holds(row, name) for key in unique for row in by_key[key]):
                out.append(SavedSelection(name, path, unique))
        return tuple(out)

    return {
        "decision": frozen(decisions, lambda r, name: r.decision == codes[name]),
        "category": frozen(categories, lambda r, name: r.category == name),
        "tag": frozen(tags, lambda r, name: name in r.tags),
    }


def _model_state_count(project: str | PathLike[str], model_name: str) -> int:
    """How many states the model ``model_name`` of ``project`` has."""
    return len(state_levels(project, model_name))


def _missing_states(spec: PlotSpec, options: Mapping[str, Any], n_states: int) -> str | None:
    """Name a state option that the model does not have, or return ``None``."""
    for name in spec.states:
        value = options[name]
        if not 0 <= value < n_states:
            return (
                f"{spec.title} needs a state of the model {options['model_name']!r}, which has "
                f"the states 0 to {n_states - 1}; {_STATE_WORDS[name]} {value} is not one."
            )
    return None


def _models(project: str | PathLike[str], *, conditions: bool = False) -> list[str]:
    """Return the names of [`idealization_models`][], in another order and with no data read.

    With ``conditions``, the active fits of single conditions are in the list too (#2225).
    """
    from tether.project.idealize import list_idealizations  # noqa: PLC0415
    from tether.project.scan_active import readable_model_names  # noqa: PLC0415

    return [*readable_model_names(project, conditions=conditions), *list_idealizations(project)]


def _missing_model(spec: PlotSpec, models: Sequence[str], model_name: str | None) -> str | None:
    if not models:
        return (
            f"{spec.title} needs an idealization model, and this project has none. "
            "Idealize the molecules in Curate and correct first."
        )
    if model_name is None:
        return f"{spec.title} needs an idealization model. Choose one of: {', '.join(models)}."
    if model_name not in models:
        return (
            f"{spec.title} needs the idealization model {model_name!r}, which this project "
            f"does not have. It has: {', '.join(models)}."
        )
    return None


def _model_of(entry: PlotSeries, model_name: str | None) -> str | None:
    """Return the model that ``entry`` reads: its own, else the one of the whole plot."""
    return model_name if entry.model is None else entry.model.name


def _fitted_rows(project: Any, model_name: str, molecules: Any) -> Any:
    """Return, for each row of ``molecules``, whether the model ``model_name`` holds its fit."""
    import numpy as np  # noqa: PLC0415

    from tether.project.idealize import read_idealization  # noqa: PLC0415

    fitted = {_text(m) for m in read_idealization(project, model_name).molecule_ids}
    return np.array([_text(m) in fitted for m in molecules["molecule_id"]], dtype=bool)


def _fit_counts(
    project: str | PathLike[str],
    series: Sequence[PlotSeries],
    model_name: str | None = None,
    *,
    include_rejected: bool,
) -> list[tuple[int, list[tuple[str, str]]]]:
    """Return how many molecules each series has after curation, and each of them with no fit.

    Such a molecule is given by its ``molecule_id`` and its ``molecule_key``.

    The fit is that of ``model_name``, or of the series' own model.
    """
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.labels import curation_filter_mask  # noqa: PLC0415

    molecules = read_molecules(project)
    keep = curation_filter_mask(molecules, include_rejected=include_rejected)
    keys = [_text(k) for k in molecules["molecule_key"]]
    ids = [_text(m) for m in molecules["molecule_id"]]
    counts = []
    for entry, wanted in zip(
        series, selected_keys(project, [entry.selection for entry in series]), strict=True
    ):
        fitted = _fitted_rows(project, str(_model_of(entry, model_name)), molecules)
        own = [
            ((molecule, key), has)
            for molecule, key, kept, has in zip(ids, keys, keep, fitted, strict=True)
            if kept and (wanted is None or key in wanted)
        ]
        counts.append((len(own), [molecule for molecule, has in own if not has]))
    return counts


def _layer_fits(
    project: str | PathLike[str],
    series: Sequence[PlotSeries],
    states: Mapping[str, int],
    *,
    include_rejected: bool,
) -> tuple[LayerFit, ...]:
    """Describe the fit of each series, for a plot in which each reads its own (#2225).

    ``states`` are the state options of the plot, for a series that does not name its own.
    """
    from tether.analysis._store import stored_model_type  # noqa: PLC0415
    from tether.analysis.footer import LayerFit  # noqa: PLC0415

    out = []
    counts = _fit_counts(project, series, include_rejected=include_rejected)
    for entry, (n_molecules, lacking) in zip(series, counts, strict=True):
        assert entry.model is not None
        name = entry.model.name
        fit = model_fit(project, name)
        chosen = dict(entry.model.states)
        out.append(
            LayerFit(
                entry.label,
                name,
                stored_model_type(project, name),
                fit.n_states,
                tuple(state_levels(project, name)),
                tuple((k, int(chosen.get(k, v))) for k, v in states.items()),
                fit.created_utc,
                n_molecules,
                len(lacking),
            )
        )
    return tuple(out)


def _without_fit(
    project: str | PathLike[str],
    series: Sequence[PlotSeries],
    model_name: str,
    *,
    include_rejected: bool,
    counted: bool,
) -> tuple[SeriesWithoutFit, ...]:
    """Count the molecules of each series that the one model of the plot does not hold (#2638).

    ``counted`` says that the histogram reads them. It leaves out each key of a stale fit, also for
    a molecule with no fit that has the same key (`_overlay_keys`). It counts no molecule without a
    finite apparent E.
    """
    from tether.analysis.footer import SeriesWithoutFit  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415

    stale = set(Project.open(project).stale_idealization_keys(model_name)) if counted else set()
    counts = _fit_counts(project, series, model_name, include_rejected=include_rejected)
    out = []
    for entry, (n_molecules, lacking) in zip(series, counts, strict=True):
        read = {
            molecule: key
            for molecule, key in lacking
            if counted and (entry.include_stale or key not in stale)
        }
        drawn = _with_finite_e(project, set(read.values()), include_rejected=include_rejected)
        n_counted = len(drawn.intersection(read))
        out.append(SeriesWithoutFit(entry.label, model_name, n_molecules, len(lacking), n_counted))
    return tuple(out)


def _with_finite_e(
    project: str | PathLike[str], keys: Collection[str], *, include_rejected: bool
) -> set[str]:
    """Return the ``molecule_id`` of each molecule of ``keys`` that has a finite apparent E.

    The histogram under the model Gaussians counts only these. The traces are read as it reads them.
    """
    import numpy as np  # noqa: PLC0415

    from tether.analysis._store import record_reads, windowed_channels  # noqa: PLC0415
    from tether.fret.efficiency import apparent_fret  # noqa: PLC0415

    if not keys:
        return set()
    quantity = str(_function_default(_OVERLAY, "intensity_quantity"))
    with record_reads() as cohort:
        traces = windowed_channels(project, sorted(keys), quantity, include_rejected)
    return {
        row.molecule_id
        for row, (donor, acceptor) in zip(cohort.rows, traces, strict=True)
        if np.isfinite(apparent_fret(donor, acceptor)).any()
    }


def _empty_layers(
    project: str | PathLike[str], series: Sequence[PlotSeries], *, include_rejected: bool
) -> list[str]:
    """Name each of ``series`` that curation leaves with no molecule (#2656).

    A selection that cannot be read is passed over: the population function refuses it, and that
    refusal names the layer.
    """
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.labels import curation_filter_mask  # noqa: PLC0415

    molecules = read_molecules(project)
    keep = curation_filter_mask(molecules, include_rejected=include_rejected)
    kept = {_text(k) for k in molecules["molecule_key"][keep]}
    out = []
    for entry in series:
        with contextlib.suppress(ValueError, KeyError):
            [wanted] = selected_keys(project, [entry.selection])
            if not (kept if wanted is None else kept & wanted):
                out.append(
                    f"Layer {entry.label!r} has no molecule that the plot can draw after curation."
                )
    return out


def _refused_models(spec: PlotSpec, series: Sequence[PlotSeries]) -> str | None:
    """Say why the plot cannot read the model that each of ``series`` names, or ``None``."""
    without = [repr(entry.label) for entry in series if entry.model is None]
    if without:
        return (
            f"{spec.title} reads one model for each layer, and {', '.join(without)} has none. "
            "Select the layer and choose its idealization model."
        )
    names = {entry.model.name for entry in series if entry.model is not None}
    if spec.id in COMMON_STATE_PLOTS and len(names) > 1:
        return (
            f"{spec.title} needs states that are common to all layers. The layers read "
            f"different models ({', '.join(sorted(names))}), and a state of one fit is not the "
            "same state of another. Choose one model for all layers."
        )
    return None


def _staleness(
    project: str | PathLike[str],
    model_name: str | None,
    series: Sequence[PlotSeries],
    *,
    include_rejected: bool = False,
) -> tuple[SeriesStaleness, ...]:
    """Count the stale fits of each series in its model (the badge, ADR-0124).

    The model is ``model_name``, or the series' own (#2225).

    A molecule counts when the series selects it, curation does not reject it (the
    default of every population function, §7.5; ``include_rejected`` counts rejected
    molecules too, #643) and ``Project.stale_idealization_keys``
    names its key. The key-level granularity is the population functions' own: a
    ``molecule_key`` with any stale row is left out whole (ADR-0029). The count is of
    ``/molecules`` rows, not of keys, so two accepted rows that share a stale key (§7.10)
    count as the two molecules the plot leaves out.
    """
    from tether.analysis.selection import resolve_selection  # noqa: PLC0415
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.labels import curation_filter_mask  # noqa: PLC0415

    proj = Project.open(project)
    stale_in: dict[str, set[str]] = {}
    counts: list[SeriesStaleness] = []
    accepted: list[str] | None = None
    for entry in series:
        name = str(_model_of(entry, model_name))
        if name not in stale_in:
            stale_in[name] = set(proj.stale_idealization_keys(name))
        stale = stale_in[name]
        if not stale:
            counts.append(SeriesStaleness(entry.label, name, entry.include_stale, 0))
            continue
        if accepted is None:
            molecules = read_molecules(proj.path)
            keep = curation_filter_mask(molecules, include_rejected=include_rejected)
            accepted = [_text(k) for k in molecules["molecule_key"][keep]]
        keys = resolve_selection(entry.selection, proj)
        chosen = None if keys is None else set(keys)
        n_stale = sum(1 for k in accepted if k in stale and (chosen is None or k in chosen))
        counts.append(SeriesStaleness(entry.label, name, entry.include_stale, n_stale))
    return tuple(counts)


def _once(project: str | PathLike[str], entry: PlotSeries) -> PlotSeries:
    """Return ``entry`` with a one-shot iterable of keys read into a list (#1481 review).

    The stale count reads a series' selection before its population function does, so a
    generator of keys would reach the function exhausted. A list of the same keys, in the
    same order, is passed instead; ``None`` and a
    [`MoleculeSelection`][tether.analysis.selection.MoleculeSelection], which can be asked
    again, are passed on as they are.
    """
    from tether.analysis.selection import MoleculeSelection  # noqa: PLC0415

    if entry.selection is None or isinstance(entry.selection, MoleculeSelection | list):
        return entry
    from tether.analysis.selection import resolve_selection  # noqa: PLC0415

    return replace(entry, selection=resolve_selection(entry.selection, project))


def _overlay_warnings(staleness: Sequence[SeriesStaleness]) -> tuple[str, ...]:
    """Return the warnings of a model-Gaussian overlay drawn over a cohort with stale members."""
    warnings: list[str] = []
    for entry in staleness:
        if entry.stale == 0:
            continue
        drawn = (
            "drawn over them"
            if entry.include_stale
            else "the histogram leaves them out but the curves still include their fit"
        )
        warnings.append(
            f"{entry.label!r} has {entry.stale} molecule(s) whose fit in {entry.model_name!r} "
            f"is stale ({STALE_REASON}). The model Gaussians are the model's own fit of every "
            f"molecule it was fitted on, {drawn}."
        )
    return tuple(warnings)


def _series_movies(
    project: str | PathLike[str],
    series: Sequence[PlotSeries],
    model_name: str | None,
    *,
    include_rejected: bool = False,
) -> list[tuple[str, ...]]:
    """Return the movies each series reads: its selected, accepted (and fresh) molecules'.

    A molecule counts when the series selects it and curation does not reject it (the
    default of every population function, §7.5; ``include_rejected`` counts rejected
    molecules too, #643). A plot that reads a model counts only the
    molecules the model was fitted on — the rows its ``molecule_ids`` name, the join the
    model-derived population functions read — and leaves out those whose fit is stale unless
    the series includes them, with the population functions' one freshness rule
    (``fresh_selection``, ADR-0109). A molecule with no linked movie (an analysis-only
    import) counts as the movie ``""``, whose frame time nobody knows (#941).
    """
    from tether.analysis._store import fresh_selection  # noqa: PLC0415
    from tether.analysis.selection import resolve_selection  # noqa: PLC0415
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.labels import curation_filter_mask  # noqa: PLC0415

    proj = Project.open(project)
    molecules = read_molecules(proj.path)
    keep = curation_filter_mask(molecules, include_rejected=include_rejected)
    fitted: dict[str | None, Any] = {None: keep}
    out: list[tuple[str, ...]] = []
    for entry in series:
        name = _model_of(entry, model_name)
        if name not in fitted:
            fitted[name] = keep & _fitted_rows(proj, str(name), molecules)
        keys = [_text(k) for k in molecules["molecule_key"][fitted[name]]]
        movies = [_text(m) for m in molecules["movie_id"][fitted[name]]]
        if name is not None:
            chosen = fresh_selection(proj, name, entry.selection, entry.include_stale)
        else:
            chosen = resolve_selection(entry.selection, proj)
        wanted = None if chosen is None else set(chosen)
        out.append(
            tuple(
                sorted(
                    {m for k, m in zip(keys, movies, strict=True) if wanted is None or k in wanted}
                )
            )
        )
    return out


def _trace_lengths(
    project: str | PathLike[str], series: Sequence[PlotSeries], *, include_rejected: bool
) -> list[list[int]]:
    """Return how many frames each trace of each series has on the heatmap, longest first.

    The traces are read as the heatmap reads them. One with no finite apparent E draws
    nothing and is not in the heatmap's ``N``, so it has no part in where the heatmap ends.
    """
    import numpy as np  # noqa: PLC0415

    from tether.analysis._store import windowed_channels  # noqa: PLC0415
    from tether.fret.efficiency import apparent_fret  # noqa: PLC0415

    quantity = str(_function_default(_HEATMAP, "intensity_quantity"))
    out = []
    for entry in series:
        traces = windowed_channels(project, entry.selection, quantity, include_rejected)
        efficiencies = [apparent_fret(donor, acceptor) for donor, acceptor in traces]
        out.append(sorted((len(e) for e in efficiencies if np.isfinite(e).any()), reverse=True))
    return out


def _heatmap_frames(lengths: Sequence[Sequence[int]], asked: int | str | None) -> int:
    """How many frames every panel of the heatmap counts: ``asked``, or what it stands for."""
    if isinstance(asked, int):
        return asked
    share = 0.0 if asked == FULL_LENGTH else HEATMAP_COVERAGE
    ends = [own[max(0, math.ceil(share * len(own)) - 1)] for own in lengths if own]
    return max(ends, default=0) or int(_function_default(_HEATMAP, "time_bins"))


def _say_cut(
    figure: Figure, lengths: Sequence[Sequence[int]], frames: int, dt: float | None
) -> None:
    """Say on each heatmap panel where it was cut, and how many of its traces go on (#1975)."""

    def when(n: int) -> str:
        return f"frame {n}" if dt is None else f"{n * dt:g} s"

    for ax, own in zip(_panel_axes(figure), lengths, strict=True):
        longer = sum(n > frames for n in own)
        if longer:
            ax.annotate(
                f"Cut at {when(frames)}: {longer} of {len(own)} traces\n"
                f"go on, the longest to {when(own[0])}",
                xy=(0.03, 0.03),
                xycoords="axes fraction",
                color="white",
                fontsize=7,
            )


def _say_empty(figure: Figure, results: Sequence[tuple[str, Any]]) -> None:
    """Write "No data" on each heatmap panel that counted nothing, in place of its color field.

    One color over the whole panel, on a scale around zero, reads as a value. The color bar
    goes too when no panel is left that uses it (#2150).
    """
    import numpy as np  # noqa: PLC0415

    empty = [not np.any(np.nan_to_num(result.counts)) for _, result in results]
    if all(empty):
        for bar in [ax.collections[0].colorbar for ax in _panel_axes(figure)]:
            if bar is not None:
                bar.remove()
    for ax, (_, result), nothing in zip(_panel_axes(figure), results, empty, strict=True):
        if not nothing:
            continue
        ax.set(xlim=ax.get_xlim(), ylim=ax.get_ylim())  # the mesh set them, and it goes
        ax.collections[0].remove()
        for mark in (*ax.texts, *ax.lines):  # white on the color field, so black on the paper
            mark.set_color("black")
        ax.annotate(
            "No data" if result.n_molecules == 0 else "No data in the range of the plot",
            xy=(0.5, 0.5),
            xycoords="axes fraction",
            ha="center",
            va="center",
        )


def _smooth_tdp(figure: Figure, results: Sequence[tuple[str, Any]], width: float) -> None:
    """Draw the transition-density panels smoothed over ``width`` bins, and say so on each.

    Only the drawn image changes. The result, and the data table an export writes from it,
    keep the binned counts.
    """
    import numpy as np  # noqa: PLC0415

    from tether.analysis.tdp import smooth_transition_density  # noqa: PLC0415

    export = _plot_export()
    smooth = (width, width)
    drawn = [
        smooth_transition_density(r, smooth=smooth, interp_res=0, normalize=False).values
        for _, r in results
    ]
    pooled = np.concatenate([values.ravel() for values in drawn])
    norm = export._tdp_norm(pooled, export.DEFAULT_TDP_COLOR_SCALE, smoothed=True)
    for ax, values in zip(_panel_axes(figure), drawn, strict=True):
        mesh = ax.collections[0]
        mesh.set_array(values.T)
        mesh.set_norm(norm)
        if mesh.colorbar is not None:
            mesh.colorbar.set_label(
                "Smoothed density" if results[0][1].density else "Smoothed counts"
            )
        bins = f"(σ = {width:g} bins)"
        export._write_in_panel(ax, "Smoothed for display", bins, top=False, fontsize=7)
    export._set_display(
        figure, smoothing={"smooth": list(smooth), "interp_res": 0, "normalized": False}
    )


def _panel_axes(figure: Figure) -> list[Any]:
    """Return the axes of ``figure`` that hold data: every one but a color bar."""
    return [ax for ax in figure.axes if ax.get_label() != "<colorbar>"]


def _set_limits(figure: Figure, settings: Mapping[str, Any]) -> None:
    """Set the limits of each data panel; the residuals under a dwell fit keep their own y."""
    for name, axis in (("x_range", "x"), ("y_range", "y")):
        limits = settings.get(name)
        if limits is None:
            continue
        for ax in _panel_axes(figure):
            if axis == "y" and ax.get_ylabel() == "Resid.":
                continue
            if getattr(ax, f"get_{axis}scale")() == "log" and limits[0] <= 0:
                raise ValueError(f"its {axis} axis is logarithmic, so its low limit is above 0")
            getattr(ax, f"set_{axis}lim")(*limits)


def _repaint(artist: Any, old: str, new: str | None) -> bool:
    """Draw in ``new`` what ``artist`` draws in ``old``; say whether it draws in ``old``."""
    from matplotlib.colors import to_rgb, to_rgba_array  # noqa: PLC0415

    found = False
    for prop in ("color", "facecolor", "edgecolor", "markeredgecolor", "markerfacecolor"):
        getter = getattr(artist, f"get_{prop}", None)
        if getter is None:
            continue
        colors = to_rgba_array(getter())
        if len(colors) and tuple(colors[0][:3]) == to_rgb(old) and colors[0][3] > 0:
            found = True
            if new is not None:
                getattr(artist, f"set_{prop}")(new)
    return found


def _name_and_color(
    figure: Figure, plot_id: str, series: Sequence[PlotSeries], results: Sequence[tuple[str, Any]]
) -> None:
    """Give each series its chosen color, and one series alone its label in the legend.

    A renderer draws the series in order, each in the color of its place, so an artist
    belongs to the next series of that color. From the fifth series on, a color comes
    again with another line style, marker or hatch, which tells the two apart; the lines of
    an alpha shape carry no such name, but each shape that is not empty draws exactly one.
    """
    export = _plot_export()
    one = len(series) == 1
    axes = _panel_axes(figure)
    legends = [ax.get_legend() for ax in axes if ax.get_legend() is not None]
    if one:
        label = export._drawn(series[0].label)
        for ax in axes:
            for artist in ax.get_children():
                if artist.get_label() in _ONE_SERIES_NAMES:
                    artist.set_label(label)
        for legend in legends:
            for text in legend.get_texts():
                if text.get_text() in _ONE_SERIES_NAMES:
                    text.set_text(label)
            if plot_id == "population_dwell_times":
                legend.set_bbox_to_anchor((1.0, 0.93))  # under the rate, which a label can reach
    if plot_id not in COLOR_PLOTS or all(entry.color is None for entry in series):
        return
    cycle = len(export.SERIES_COLORS)
    marks = (export.SERIES_LINESTYLES, export._SERIES_MARKERS, export._SERIES_HATCHES)

    def slot(artist: Any) -> int:
        """Which turn of the color cycle the line style, marker or hatch names (0: none)."""
        if plot_id == _OVERLAY and str(artist.get_label()).endswith((": model", STORED_FIT)):
            return 0  # its dots name no turn, and Matplotlib reports them as "--"
        for get, names in zip(("linestyle", "marker", "hatch"), marks, strict=True):
            mark = getattr(artist, f"get_{get}", lambda: None)()
            if isinstance(mark, str) and mark in names[1:]:
                return names.index(mark)
        return 0

    old = [series_color(plot_id, k, len(series)) for k in range(len(series))]
    shapes = plot_id == "population_fret_cloud_alpha_shape"
    places = [k for k, (_, r) in enumerate(results) if not (shapes and r.is_empty)]
    # The data artists in drawing order: never a spine, a title or a note, which are black too.
    data = [
        [a for a in ax.get_children() if a in {*ax.lines, *ax.patches, *ax.collections}]
        for ax in axes
    ]
    for artists in data + [g.legend_handles for g in legends]:
        at = 0
        for artist in artists:
            turn = 0 if shapes else slot(artist)
            left = [k for k in places if k >= at]
            # Series of the named turn first; with none, the series last drawn or the next one.
            left.sort(key=lambda k: bool(turn) and k // cycle % len(marks[0]) != turn)
            for k in left:
                if _repaint(artist, old[k], series[k].color):
                    at = k + 1 if shapes else k
                    break
    records = [dict(record) for record in getattr(figure, export._SERIES_ATTR)]
    for record, entry in zip(records, series, strict=True):
        if entry.color is not None:
            record["display"] = {**record["display"], "color": entry.color}
    setattr(figure, export._SERIES_ATTR, records)


def _assigned_replicates(
    project: Any, entry: PlotSeries, given: ReplicateAssignment | None
) -> ReplicateAssignment:
    """Return the replicates of the movies of one series, for its intervals and its footer.

    They are the ``given`` ones, else those that the analysis-set version of the series froze
    (#934). Else each movie is a technical replicate, the default of PRD §7.7, and two movies
    of one file are one (ADR-0180).
    """
    from tether.analysis.replicates import ReplicateAssignment  # noqa: PLC0415

    if given is not None:
        return given
    version = _set_version(entry)
    if version is None:
        return ReplicateAssignment(technical=_copies(project))
    return ReplicateAssignment.from_movies(version.movies_in(project).values())


def _copies(project: Any) -> dict[str, str]:
    """Return the first movie with the same file, for each movie that is a copy in the project."""
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    first: dict[str, str] = {}
    copies: dict[str, str] = {}
    with h5py.File(project.path, "r") as f:
        for row in f["movies"][TABLE][()]:
            movie, sha256 = (_text(row[name]) for name in ("movie_id", "sha256"))
            if sha256 and first.setdefault(sha256, movie) != movie:
                copies[movie] = first[sha256]
    return copies


def _set_version(entry: PlotSeries) -> AnalysisSetVersion | None:
    """Return the analysis-set version that a series draws, or ``None``."""
    from tether.project.analysis_sets import AnalysisSetVersion, VersionSeries  # noqa: PLC0415

    version = entry.selection
    if isinstance(version, VersionSeries):
        version = version.version
    return version if isinstance(version, AnalysisSetVersion) else None


def _elsewhere(project: str | PathLike[str], entry: PlotSeries) -> int | None:
    """Return how many molecules of a series are in projects that the figure does not read (#2623).

    ``None`` for a series of no analysis set. Raises ``ValueError`` with the reason when the
    project has none of its molecules: the figure would be empty.
    """
    version = _set_version(entry)
    if version is None:
        return None
    from tether.project.core import Project  # noqa: PLC0415

    here, molecules = Project.open(project), entry.selection.molecules
    n = version.n_elsewhere(here, molecules)
    if n == len(molecules):
        entry.selection.molecule_keys_in(here)  # a linked project that moved has its own reason
        raise ValueError(
            f"its molecules are in other projects, not in {here.path.name}, and a figure reads "
            "one project"
        )
    return n


def _series_replicates(
    assigned: ReplicateAssignment,
    entry: PlotSeries,
    result: Any,
    cohort: ReadCohort,
    elsewhere: int | None,
) -> SeriesReplicates:
    """Return the replicates of one series, from the molecules that were read for it (#946)."""
    from tether.analysis.footer import SeriesReplicates  # noqa: PLC0415

    movies = {molecule: cohort.movie_ids[molecule] for molecule in cohort.molecule_ids}
    version = _set_version(entry)
    named = None if version is None else f"{version.definition.name}, version {version.version}"
    counted = result[0] if isinstance(result, tuple) else result  # the histogram of the overlay
    drawn = getattr(counted, "n_molecules", None)
    return SeriesReplicates(
        entry.label, movies, assigned.biological, drawn, named, assigned.technical, elsewhere or 0
    )


def _default_footer(
    spec: PlotSpec,
    project: str | PathLike[str],
    replicates: Sequence[SeriesReplicates],
    interval: str,
    *,
    efficiency: str,
    model_name: str | None,
    rate_unit: str | None,
    fits: Sequence[LayerFit] = (),
    without_fit: Sequence[SeriesWithoutFit] = (),
    frame_time: float | None = None,
) -> str:
    """Return the default footer of a figure (#946, [`tether.analysis.footer`][])."""
    from tether.analysis import footer  # noqa: PLC0415
    from tether.analysis._store import stored_model_type  # noqa: PLC0415
    from tether.project.correction_versions import applied_correction_version  # noqa: PLC0415

    corrected = spec.efficiency_choice and efficiency == "corrected"
    shown = "corrected" if corrected else "apparent" if spec.id in APPARENT_E_PLOTS else None
    model_type = n_states = None
    if spec.needs_model and not fits:
        model_type = stored_model_type(project, model_name)
        n_states = model_fit(project, model_name).n_states
    return footer.figure_footer(
        footer.FigureFacts(
            efficiency=shown,
            series=replicates,
            app_version=_plot_export()._app_version(),
            correction_version=applied_correction_version(project) if corrected else None,
            interval=interval,
            rate_unit=rate_unit,
            per_frame=spec.per_frame,
            frame_time=frame_time if spec.per_frame else None,
            model_type=model_type,
            n_states=n_states,
            fits=fits,
            without_fit=without_fit,
        )
    )


def footer_height(figure: Figure) -> float:
    """Return the height in pixels that the footer takes in a drawn figure (#946).

    It is that of the lines and of the space that the layout keeps above and below them, or
    ``0.0`` with no footer. The footer wraps at the width of the figure, so a narrower figure
    has a higher one. The lines under a title wrap too, and what that adds to their height
    counts here (#2321). So a caller that gives the figure this height more keeps the plot
    readable at each width.
    """
    export = _plot_export()
    with matplotlib_defaults():
        return float(export._footer_height(figure) + export._wrapped_height(figure))


def _seconds(dt: float | None) -> str:
    return "no verified frame time" if dt is None else f"{dt:g} s per frame"


#: Why a plot of `PER_FRAME_PLOTS` with two frame times is refused (#2669).
_NOT_COMPARABLE = (
    "A transition probability is per frame, so values at different frame times cannot be compared"
)


def _resolve_frame_times(
    spec: PlotSpec,
    project: str | PathLike[str],
    series: Sequence[PlotSeries],
    model_name: str | None,
    frame_times: Mapping[str, float | None] | None,
    *,
    include_rejected: bool = False,
) -> tuple[tuple[SeriesFrameTime, ...], str | None]:
    """Resolve each series' ``dt`` from its movies' frame times, or say why it cannot be.

    Returns one [`SeriesFrameTime`][] per series and ``None``, or the reason the plot is
    refused: a series whose movies have different frame times (one with none counts as
    different, and so do molecules with no linked movie), or series whose frame times differ
    from each other, since one figure has one time axis, or one length of the frame that its
    probabilities are of (#2669). A series that reads no molecule takes the frame time of the
    others (#2738). Nothing is averaged and no default is put in its place (#376).
    """
    per_frame = spec.per_frame
    if frame_times is None:
        none = (SeriesFrameTime(e.label, None, (), False, probability=per_frame) for e in series)
        return tuple(none), None
    resolved: list[SeriesFrameTime] = []
    movies = _series_movies(project, series, model_name, include_rejected=include_rejected)
    for entry, movie_ids in zip(series, movies, strict=True):
        values = {movie: frame_times.get(movie) for movie in movie_ids}
        distinct = set(values.values())
        if len(distinct) > 1:
            listed = ", ".join(
                f"{m or 'molecules with no movie'}: {_seconds(v)}" for m, v in values.items()
            )
            why = (
                _NOT_COMPARABLE
                if per_frame
                else "Times and rates are not averaged across frame times"
            )
            return tuple(resolved), (
                f"{spec.title} cannot be drawn for {entry.label!r}: its molecules come from "
                f"movies with different frame times ({listed}). {why}; make one selection for "
                "each frame time."
            )
        dt = distinct.pop() if distinct else None
        linked = tuple(filter(None, movie_ids))
        resolved.append(SeriesFrameTime(entry.label, dt, linked, probability=per_frame))
    # A series that reads no molecule has no frame time to compare, so it refuses nothing (#2738).
    compared = [entry for entry, used in zip(resolved, movies, strict=True) if used]
    if len({entry.dt for entry in compared}) > 1:
        listed = ", ".join(f"{e.label!r}: {_seconds(e.dt)}" for e in compared)
        why = f". {_NOT_COMPARABLE}" if per_frame else ", and one figure has one time axis"
        return tuple(resolved), (
            f"{spec.title} cannot be drawn: its series have different frame times ({listed}){why}. "
            "Draw each frame time in its own plot."
        )
    if compared:
        resolved = [replace(entry, dt=compared[0].dt) for entry in resolved]
    return tuple(resolved), None


#: The frame-axis labels the renderers draw when ``dt == 1.0``, and their seconds words.
_SECONDS_LABELS: Mapping[str, str] = {
    "Frame": "Time (s)",
    "Dwell time (frames)": "Dwell time (s)",
    "Frames from transition": "Time from transition (s)",
}


def _label_seconds(figure: Figure) -> None:
    """Relabel a frame axis in seconds: a verified frame time of exactly ``1.0`` s.

    The renderers tell seconds from frames by ``dt != 1.0``, so a verified one-second frame
    time would be drawn with a frame axis whose numbers are seconds. The numbers are the
    same either way; only the words are put right, on the figure the preview shows and an
    export writes, and the unit in the data tables of the dwell times (#941).
    """
    export = _plot_export()
    plotted = getattr(figure, export._PLOTTED_ATTR)
    if plotted.renderer == "render_dwell_survival":
        plotted.companions["time_unit"] = "s"
        frames, seconds = export._RATE_WORDS["frames"], export._RATE_WORDS["s"]
        for text in (text for ax in figure.axes for text in ax.texts):
            lines = text.get_text().split("\n")
            text.set_text(
                "\n".join(
                    n.removesuffix(frames) + seconds if n.endswith(frames) else n for n in lines
                )
            )
    for ax in figure.axes:
        label = _SECONDS_LABELS.get(ax.get_xlabel())
        if label is not None:
            ax.set_xlabel(label)


def _rate_reason(spec: PlotSpec, frame_times: Sequence[SeriesFrameTime]) -> str | None:
    """Return why the rates of ``spec`` are not available in s⁻¹, or ``None`` (#941)."""
    if spec.id not in RATE_PLOTS:
        return None
    from tether.analysis.capabilities import missing_frame_interval  # noqa: PLC0415

    missing = missing_frame_interval({entry.label: entry.dt for entry in frame_times})
    if missing is None:
        return None
    return (
        f"{spec.title}: {missing}. Its times are in frames and its rates per frame, not per "
        "second, until you confirm the frame time of its movies on the Import dock or with "
        "tether metadata --confirm-frame-time."
    )


def _verified_frame_times(project: str | PathLike[str]) -> dict[str, float | None]:
    """Return each movie's verified frame time in seconds, or ``None`` (the #911 record).

    The rule of the application's own reader: a movie whose record is damaged has none.
    """
    from tether.services.movie_import import read_frame_times_each  # noqa: PLC0415

    records, damaged = read_frame_times_each(project)
    times: dict[str, float | None] = {
        r.movie_id: r.seconds if r.verified and _number(r.seconds) and r.seconds > 0 else None
        for r in records
    }
    return {**times, **dict.fromkeys(damaged)}


def rate_refusal(
    project: str | PathLike[str],
    plot_id: str,
    series: Sequence[PlotSeries],
    *,
    model_name: str | None = None,
    include_rejected: bool = False,
) -> str | None:
    """Return why ``plot_id`` over ``series`` cannot be drawn with rates in s⁻¹, or ``None``.

    The rule and the words of [`compose_plot`][], for a command that draws nothing (#941):
    a series with no verified frame time, and a mix of frame times (#376). It reads the
    verified frame times from ``project``. ``include_rejected`` counts the movies of the
    rejected molecules too, as the plot does. A plot that draws no rate gives ``None``.
    """
    spec = plot_spec(plot_id)
    if spec.id not in RATE_PLOTS:
        return None
    try:
        resolved, refusal = _resolve_frame_times(
            spec,
            project,
            series,
            model_name,
            _verified_frame_times(project),
            include_rejected=include_rejected,
        )
    except (ServiceError, OSError, ValueError, KeyError) as exc:
        reason = exc.args[0] if exc.args else type(exc).__name__
        return f"{spec.title} cannot be drawn: {reason}"
    return refusal or _rate_reason(spec, resolved)


def _frame_warnings(frame_times: Sequence[SeriesFrameTime]) -> tuple[str, ...]:
    """Say once which series have no verified frame time, and what that means for the plot."""
    labels = [repr(entry.label) for entry in frame_times if entry.dt is None]
    if not labels:
        return ()
    if any(entry.probability for entry in frame_times):
        one = len(labels) == 1
        names = labels[0] if one else f"{', '.join(labels[:-1])} and {labels[-1]}"
        return (
            f"{names} {'has' if one else 'have'} no verified frame time, so "
            f"{'its' if one else 'their'} transition probabilities are per frame of an unknown "
            "length. Do not compare them with those of another frame time. Confirm the frame time "
            "on the Import dock, and the figure then names it.",
        )
    if len(labels) == 1:
        which, it = f"{labels[0]} has no verified frame time, so its times", "it"
    else:
        names = f"{', '.join(labels[:-1])} and {labels[-1]}"
        which, it = f"{names} have no verified frame time, so their times", "them"
    return (
        f"{which} are in frames and any rate is per frame, not per second. Confirm the frame "
        f"time on the Import dock to draw {it} in seconds.",
    )


def _corrected_refusal(spec: PlotSpec, project: str | PathLike[str]) -> str | None:
    """Return why ``spec`` may not be drawn in corrected E for ``project``, else ``None``.

    A plot outside [`EFFICIENCY_PLOTS`][] pools apparent E only. Any other is refused while
    the correction state does not allow the corrected view, with the state named (#362).
    """
    if not spec.efficiency_choice:
        return (
            f"{spec.title} cannot be drawn in corrected E: it pools apparent E only. "
            "Choose apparent E to draw it."
        )
    from tether.services.corrections import (  # noqa: PLC0415
        corrected_view_refusal,
        correction_state_name,
    )

    try:
        refusal = corrected_view_refusal(correction_state_name(project))
    except (OSError, KeyError, ValueError) as exc:
        reason = exc.args[0] if exc.args else type(exc).__name__
        refusal = f"the correction state could not be read: {reason}"
    if refusal is None:
        return None
    return f"{spec.title} cannot be drawn in corrected E: {refusal}."


@_drawn_with_matplotlib_defaults
def compose_plot(
    project: str | PathLike[str] | None,
    plot_id: str,
    series: Sequence[PlotSeries],
    *,
    model_name: str | None = None,
    states: Mapping[str, int] | None = None,
    frame_times: Mapping[str, float | None] | None = None,
    efficiency: str = "apparent",
    include_rejected: bool = False,
    settings: Mapping[str, Any] | None = None,
    intervals: bool = False,
    replicates: ReplicateAssignment | None = None,
) -> PlotOutcome:
    """Draw the plot ``plot_id`` over ``series``, or say what it needs first.

    ``settings`` are the display settings to draw with, by name (#1975); one that is not
    given takes its default ([`setting_defaults`][]). The outcome's ``settings`` holds them
    all, and the figure records them for an export under ``display``. The colors and the
    labels of the series, the limits of the axes and the smoothing change the figure only,
    never ``results``.

    ``intervals`` draws the interval of each plotted value over whole replicates, and the
    value of each replicate, on a plot of [`INTERVAL_PLOTS`][] (ADR-0180). The setting
    ``intervals`` asks for the same, so that a saved composition can (#2459). ``replicates``
    names the replicates of the movies. Without it, a series that is a version of an analysis
    set has the replicates of that version. With a biological replicate assigned, the interval is
    nested. Without one, each movie is a technical replicate, and the figure says so. The
    bootstrap band of ``population_apparent_e_histogram_ci`` resamples molecules, so it is not
    drawn on data with biological replicates: that plot then has the nested interval, also
    with ``intervals`` off.

    ``include_rejected`` draws the molecules that curation rejected too: the box "Leave
    rejected molecules out of analysis" of Analyze is off (#643). It is passed to each population
    function, to the stale-fit count and to the movies of each series, and an export
    records it ([`PlotOutcome.export_parameters`][]). The default, ``False``, leaves
    rejected molecules out, as every population function does (§7.5).

    ``efficiency`` is the FRET efficiency to draw, ``"apparent"`` (the default) or
    ``"corrected"`` (#362). Corrected E is drawn only by a plot of [`EFFICIENCY_PLOTS`][] and
    only while the project's correction state allows the corrected view
    ([`corrected_view_refusal`][tether.services.corrections.corrected_view_refusal]); otherwise
    ``missing`` gives the reason, and apparent E is never drawn in its place.

    ``frame_times`` maps each ``movie_id`` to its verified frame time in seconds, or
    ``None``; a plot with a time axis or a rate ([`TIME_PLOTS`][]) takes each series' ``dt``
    from it (#376). A series whose movies share one frame time is drawn in seconds with it;
    one with none is drawn in frames with a warning in ``warnings``; a series whose movies
    differ, or series that differ from each other, are refused with the reason in
    ``missing``. A series that reads no molecule refuses nothing (#2738).
    The setting ``rate_unit`` chooses frames for a plot of [`RATE_PLOTS`][], or
    refuses one that cannot be drawn in s⁻¹ (#941). Without ``frame_times`` every series is
    drawn in frames, and its record says no frame times were given. A plot of
    [`PER_FRAME_PLOTS`][] follows the same rule for the frame of its probabilities, whose
    numbers never change: with no verified frame time it is drawn with a warning (#2669).

    Each series is computed by the entry's population function with its selection as
    ``molecule_keys``, its ``include_stale`` passed through to a function that reads a model
    (stale fits left out by default, #375), and the function's own defaults otherwise
    (curation filter on); the results are drawn by the entry's renderer as one figure, a
    series per layer in layer-list order (ADR-0132). A plot that reads a model also counts
    each series' stale fits into ``staleness``, and the model-Gaussian overlay over a cohort
    with stale members is drawn with a warning, worked out before it is drawn, in
    ``warnings``. Returns a [`PlotOutcome`][] whose ``missing`` names
    the first missing prerequisite — an open project, a series, an idealization model, or a
    ``ValueError`` or ``KeyError`` that the population function or the renderer refused with —
    rather than a figure; a refusal after the stale counts were made still carries them in
    ``staleness``. A series of an analysis set with no molecule in ``project`` is refused too, and
    one with some in other projects is drawn with a warning (#2623). A plot that reads a model is
    refused when curation leaves a series with no molecule, and ``missing`` names the series
    (#2656). Raises `KeyError` for a ``plot_id`` that is not in [`PLOTS`][], and `ValueError` for an
    ``efficiency`` that is not one of [`EFFICIENCIES`][], a setting that [`check_settings`][]
    refuses, or a ``model_name`` beside series with their own.

    A plot that reads a model reads ``model_name`` with ``states`` for each series, or the
    ``model`` that each series names (#2225). A series with a molecule that its model does not
    hold is named with the count in ``warnings``, and no other model is read for it. The
    histogram with model Gaussians leaves such a molecule out, and with ``model_name`` its setting
    ``only_fitted`` can count it (#2638).
    """
    spec = plot_spec(plot_id)
    given = check_settings(plot_id, settings) if settings else {}
    if efficiency not in EFFICIENCIES:
        raise ValueError(f"efficiency must be one of {list(EFFICIENCIES)}, got {efficiency!r}")
    if project is None:
        return PlotOutcome(plot_id, missing="Open a project to draw a plot.")
    if not series:
        return PlotOutcome(
            plot_id, missing=f"{spec.title}: add a selection to the layer list to draw it."
        )
    options: dict[str, Any] = spec.state_defaults()
    if efficiency == "corrected":
        refusal = _corrected_refusal(spec, project)
        if refusal is not None:
            return PlotOutcome(plot_id, missing=refusal)
    if spec.efficiency_choice:
        options["efficiency"] = efficiency
    series = [_once(project, entry) for entry in series]
    options.update({k: int(v) for k, v in (states or {}).items() if k in spec.states})
    if not spec.needs_model:
        series = [replace(entry, model=None) for entry in series]
    # Whether each series reads its own model (#2225).
    own = any(entry.model is not None for entry in series)
    if own and model_name is not None:
        raise ValueError("a plot reads one model for all its series, or one for each, not both")
    # The options of each series that differ from those of the plot.
    model_options: list[dict[str, Any]] = [{} for _ in series]
    staleness: tuple[SeriesStaleness, ...] = ()
    warnings: tuple[str, ...] = ()
    fits: tuple[LayerFit, ...] = ()
    without_fit: tuple[SeriesWithoutFit, ...] = ()
    only_fitted = own or given.get("only_fitted", True)
    elsewhere: list[int | None] = []
    for entry in series:
        try:
            elsewhere.append(_elsewhere(project, entry))
        except ValueError as exc:
            missing = f"{spec.title} cannot be drawn for {entry.label!r}: {exc}"
            return PlotOutcome(plot_id, missing=missing)
    if spec.needs_model:
        refused = _refused_models(spec, series) if own else None
        if refused is not None:
            return PlotOutcome(plot_id, missing=refused)
        replaced: dict[str, None] = {}
        for entry, reads in zip(series, model_options, strict=True):
            name = _model_of(entry, model_name)
            if entry.model is not None:
                reads.update({k: v for k, v in entry.model.states if k in spec.states})
            reads["model_name"] = name
            missing = None
            if name is not None and is_replaced_active_fit(project, name, conditions=own):
                replaced[name] = None
            else:
                missing = _missing_model(spec, _models(project, conditions=own), name)
            if missing is None and spec.states:
                n_states = _model_state_count(project, str(name))
                missing = _missing_states(spec, {**options, **reads}, n_states)
            if missing is not None:
                where = f"Layer {entry.label!r}: " if own else ""
                return PlotOutcome(plot_id, missing=f"{where}{missing}")
        try:
            staleness = _staleness(project, model_name, series, include_rejected=include_rejected)
            if own:
                of_plot = {k: options[k] for k in spec.states}
                fits = _layer_fits(project, series, of_plot, include_rejected=include_rejected)
            elif spec.id == _OVERLAY:
                without_fit = _without_fit(
                    project,
                    series,
                    str(model_name),
                    include_rejected=include_rejected,
                    counted=not only_fitted,
                )
        except (ValueError, KeyError) as exc:
            reason = exc.args[0] if exc.args else type(exc).__name__
            return PlotOutcome(plot_id, missing=f"{spec.title} cannot be drawn: {reason}")
        empty = _empty_layers(project, series, include_rejected=include_rejected)
        lacking = [fit.warning() for fit in fits if fit.n_without_fit]
        if empty or any(fit.n_without_fit == fit.n_molecules for fit in fits):
            missing = f"{spec.title} cannot be drawn. {' '.join(empty + lacking)}"
            return PlotOutcome(plot_id, missing=missing, staleness=staleness)
        warnings = tuple(lacking)
        if spec.id == "population_model_gaussian_overlay":
            unfitted = (entry.warning() for entry in without_fit if entry.n_without_fit)
            warnings = (*warnings, *unfitted, *_overlay_warnings(staleness))
        warnings = (
            *warnings,
            *(
                f"{name!r} is not the active fit: another fit was selected after it."
                for name in replaced
            ),
        )
    resolved: tuple[SeriesFrameTime, ...] = ()
    per_frame_only: str | None = None
    if spec.reads_frame_times:
        try:
            resolved, refusal = _resolve_frame_times(
                spec,
                project,
                series,
                model_name if spec.needs_model else None,
                frame_times,
                include_rejected=include_rejected,
            )
        except (ValueError, KeyError) as exc:
            reason = exc.args[0] if exc.args else type(exc).__name__
            refusal = f"{spec.title} cannot be drawn: {reason}"
        if refusal is not None:
            in_seconds = refusal if spec.id in RATE_PLOTS else None
            return PlotOutcome(
                plot_id, missing=refusal, staleness=staleness, rate_refusal=in_seconds
            )
        per_frame_only = _rate_reason(spec, resolved)
        if per_frame_only is None:
            warnings = (*warnings, *_frame_warnings(resolved))
        elif given.get("rate_unit") == "s":
            return PlotOutcome(
                plot_id, missing=per_frame_only, staleness=staleness, rate_refusal=per_frame_only
            )
        else:
            warnings = (*warnings, per_frame_only)
        if given.get("rate_unit") == "frame":
            resolved = tuple(replace(entry, dt=None, per_frame=True) for entry in resolved)
    dt = resolved[0].dt if resolved else None
    intervals = intervals or given.get("intervals", False)
    lengths: list[list[int]] = []
    if spec.id == _HEATMAP:
        # An unreadable series is refused below, where the refusal names it.
        with contextlib.suppress(ValueError, KeyError):
            lengths = _trace_lengths(project, series, include_rejected=include_rejected)
        given["time_bins"] = _heatmap_frames(lengths, given.get("time_bins"))
    drawn_with = {**setting_defaults(plot_id), **given}
    if "rate_unit" in drawn_with:
        drawn_with["rate_unit"] = "frame" if dt is None else "s"
    if "intervals" in drawn_with:
        drawn_with["intervals"] = intervals
    if spec.id == _OVERLAY:
        drawn_with["only_fitted"] = only_fitted
    words = {"bins": _BIN_KEYWORDS.get(plot_id, ("",))[0]}
    options["keywords"] = {
        words.get(name, name): value
        for name, value in given.items()
        if name in ("bins", "time_bins", "density")
    }
    from tether.analysis._store import record_reads  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415

    results: list[tuple[str, Any]] = []
    molecules: list[SeriesMolecules] = []
    assigned: list[ReplicateAssignment] = []
    counted: list[SeriesReplicates] = []
    for entry, reads, n_elsewhere in zip(series, model_options, elsewhere, strict=True):
        extra: dict[str, Any] = {"include_stale": entry.include_stale} if spec.needs_model else {}
        extra.update(reads)
        if spec.id == _OVERLAY:
            extra["only_fitted"] = only_fitted
        if dt is not None:
            extra["dt"] = dt
        if include_rejected:
            extra["include_rejected"] = True
        try:
            with record_reads() as cohort:
                result = spec.compute(project, entry.selection, **{**options, **extra})
        except (ValueError, KeyError) as exc:
            reason = exc.args[0] if exc.args else type(exc).__name__
            return PlotOutcome(
                plot_id,
                missing=f"{spec.title} cannot be drawn for {entry.label!r}: {reason}",
                staleness=staleness,
            )
        results.append((entry.label, result))
        left_out = tuple(sorted(cohort.uncorrected_ids)) if efficiency == "corrected" else None
        ids = tuple(sorted(cohort.molecule_ids))
        molecules.append(
            SeriesMolecules(entry.label, ids, left_out, cohort.fingerprint, n_elsewhere)
        )
        assigned.append(_assigned_replicates(Project.open(project), entry, replicates))
        counted.append(_series_replicates(assigned[-1], entry, result, cohort, n_elsewhere))
    banded = spec.id == _MOLECULE_BAND
    found: list[tuple[ReplicateInterval, ...]] = []
    if spec.id in INTERVAL_PLOTS and (
        intervals or (banded and any(a.biological for a in assigned))
    ):
        try:
            found = [
                _replicate_intervals(
                    project,
                    entry,
                    result,
                    given_replicates,
                    _model_of(entry, model_name),
                    include_rejected=include_rejected,
                    only_fitted=only_fitted,
                )
                for entry, (_, result), given_replicates in zip(
                    series, results, assigned, strict=True
                )
            ]
        except (ValueError, KeyError) as exc:
            reason = exc.args[0] if exc.args else type(exc).__name__
            return PlotOutcome(
                plot_id,
                missing=f"The error bars of {spec.title} cannot be drawn: {reason}",
                staleness=staleness,
            )
        if not intervals and all(i.level == "technical" for given in found for i in given):
            found = []  # no movie of these series has a biological replicate: keep the band
        elif banded:
            results = [(label, result.histogram) for label, result in results]
    elif intervals:
        warnings = (*warnings, f"{spec.title} has no error bars.")
    try:
        drawn_as = {
            **({"dt": dt} if spec.time_keyword else {}),
            **({"own_states": True} if own else {}),
        }
        figure = spec.render(results, **drawn_as)
        if drawn_with.get("smooth"):
            _smooth_tdp(figure, results, drawn_with["smooth"])
        if lengths:
            _say_cut(figure, lengths, given["time_bins"], dt)
        if spec.id in _HEATMAPS:
            _say_empty(figure, results)
        _name_and_color(figure, plot_id, series, results)
        if fits:
            _plot_export()._note_fits(figure, _panel_axes(figure)[0], fits)
        if spec.per_frame:
            _plot_export()._note_frame_time(figure, dt)
        if found:
            from tether.analysis.interval_plot import draw_intervals  # noqa: PLC0415

            draw_intervals(
                figure,
                found,
                colors=[
                    entry.color or series_color(plot_id, k, len(series))
                    for k, entry in enumerate(series)
                ],
            )
        _set_limits(figure, drawn_with)
    except (ValueError, KeyError) as exc:
        reason = exc.args[0] if exc.args else type(exc).__name__
        return PlotOutcome(
            plot_id, missing=f"{spec.title} cannot be drawn: {reason}", staleness=staleness
        )
    if dt == 1.0:
        _label_seconds(figure)
    from tether.analysis import footer as template  # noqa: PLC0415

    if found:
        labels = [entry.label for entry in series]
        interval = template.replicate_interval_sentences(list(zip(labels, found, strict=True)))
    else:
        interval = template.interval_sentence(*(result for _, result in results))
    warnings += tuple(template.elsewhere_text(s.label, s.elsewhere) for s in counted if s.elsewhere)
    footer = _default_footer(
        spec,
        project,
        counted,
        interval,
        efficiency=efficiency,
        model_name=model_name,
        rate_unit=drawn_with.get("rate_unit"),
        fits=fits,
        without_fit=without_fit,
        frame_time=dt,
    )
    _plot_export().set_figure_footer(figure, footer, drawn_with["footer"])
    _plot_export()._set_display(
        figure,
        settings={k: list(v) if isinstance(v, tuple) else v for k, v in drawn_with.items()},
    )
    return PlotOutcome(
        plot_id,
        figure=figure,
        results=tuple(results),
        staleness=staleness,
        warnings=warnings,
        frame_times=resolved,
        molecules=tuple(molecules),
        include_rejected=include_rejected,
        settings=drawn_with,
        series=tuple(series),
        rate_refusal=per_frame_only,
        footer=footer,
        intervals=tuple(found),
        fits=fits,
        without_fit=without_fit,
    )


#: The plots with regions (#662), each with the words of its x axis and of its y axis, or
#: ``None`` where a region is a range of x alone.
REGION_PLOTS: Mapping[str, tuple[str, str | None]] = {
    "population_apparent_e_histogram": ("E", None),
    "population_apparent_e_histogram_ci": ("E", None),
    "population_model_gaussian_overlay": ("E", None),
    "population_time_signal_histogram2d": ("Time", "E"),
    "population_transition_density": ("E before", "E after"),
    "population_dwell_times": ("Dwell", None),
}


def plot_region(x: tuple[float, float], y: tuple[float, float] | None = None) -> PlotRegion:
    """Return the region between the two values ``x``, and between ``y`` on a 2-D plot (#662).

    It is a [`PlotRegion`][tether.analysis.region.PlotRegion]. The order of two values does not
    matter; raises `ValueError` when one of them is not finite.
    """
    from tether.analysis.region import PlotRegion  # noqa: PLC0415

    return PlotRegion(x, y)


def region_molecules(
    project: str | PathLike[str],
    outcome: PlotOutcome,
    index: int,
    region: PlotRegion,
) -> RegionMolecules | None:
    """Return the molecules behind ``region`` of series ``index`` of a drawn plot (#662).

    The molecules are those of
    [`molecules_in_region`][tether.analysis.region.molecules_in_region]. ``None`` means that
    the project does not give the data of the drawn plot any more: draw it again first. Raises
    `ValueError` for a plot that is not one of [`REGION_PLOTS`][] or was not drawn.
    """
    from tether.analysis.region import PlotChangedError, molecules_in_region  # noqa: PLC0415

    if outcome.plot_id not in REGION_PLOTS or not outcome.drawn:
        raise ValueError(f"{plot_spec(outcome.plot_id).title} has no part to select")
    entry = outcome.series[index]
    result = outcome.results[index][1]
    keys: Any = entry.selection
    options: dict[str, Any] = {}
    if outcome.staleness:
        model_name = outcome.staleness[index].model_name
        if outcome.plot_id == _OVERLAY:  # its histogram reads no model
            result = result[0]
            keys = _overlay_keys(
                project,
                model_name,
                keys,
                include_stale=entry.include_stale,
                include_rejected=outcome.include_rejected,
                only_fitted=outcome.settings["only_fitted"],
            )
        else:
            options = {"model_name": model_name, "include_stale": entry.include_stale}
    try:
        return molecules_in_region(
            project,
            result,
            region,
            molecule_keys=keys,
            include_rejected=outcome.include_rejected,
            fingerprint=outcome.molecules[index].fingerprint,
            **options,
        )
    except PlotChangedError:
        return None


def region_layer(
    project: str | PathLike[str],
    source: PlotSeries,
    found: RegionMolecules,
    name: str,
    *,
    without: bool = False,
) -> PlotSeries:
    """Return a series of the molecules behind a region, named ``name`` (#662).

    With ``without``, the series has the other molecules that the plot read from ``source``.
    Either is a frozen [`SavedSelection`][tether.analysis.saved_selection.SavedSelection], so
    a composition saves it, and it keeps the ``include_stale`` choice and the model of ``source``.

    A selection draws every row of each ``molecule_key`` in it, and that key is not unique
    (§7.10). As [`value_selections`][] does, this refuses, with `ValueError`, a selection that
    would also draw a molecule that is not one of its own, and one with no molecule.
    """
    from tether.analysis.saved_selection import SavedSelection  # noqa: PLC0415
    from tether.imaging.extract import read_molecules  # noqa: PLC0415

    chosen = found.others if without else [(m.molecule_id, m.molecule_key) for m in found.molecules]
    if not chosen:
        raise ValueError("it would have no molecules")
    ids = {molecule_id for molecule_id, _ in chosen}
    keys = tuple(dict.fromkeys(key for _, key in chosen))
    wanted = set(keys)
    rows = read_molecules(project)
    shared = {
        _text(key)
        for key, molecule_id in zip(rows["molecule_key"], rows["molecule_id"], strict=True)
        if _text(key) in wanted and _text(molecule_id) not in ids
    }
    if shared:
        raise ValueError(
            f"{len(shared)} of its molecules share a key with a molecule outside it, "
            "which would be drawn too"
        )
    selection = SavedSelection(name, str(project), keys)
    return PlotSeries(name, selection, include_stale=source.include_stale, model=source.model)
