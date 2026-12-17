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
with the reason; nothing is averaged or defaulted. The ``dt`` each series used and where it
came from travel into an export's provenance ([`SeriesFrameTime.record`][]).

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

A plot whose prerequisites are missing — no series, no idealization model, a state the
model does not have — is not drawn: [`compose_plot`][] returns a [`PlotOutcome`][] whose
``missing`` names what is missing, and the section shows that text in place of a figure. It
never draws a placeholder result (PRD §7.7).

Like a status read ([`tether.services.status`][]), drawing a plot writes nothing, so it is a
plain function here and not a registered service command. It imports no Qt module, and it
imports the core and Matplotlib only when it runs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from os import PathLike

    from matplotlib.figure import Figure

    from tether.analysis.saved_selection import SavedSelection
    from tether.analysis.selection import MoleculeSelection

__all__ = [
    "ALL_MOLECULES",
    "APPARENT_E_PLOTS",
    "EFFICIENCIES",
    "EFFICIENCY_PLOTS",
    "PLOTS",
    "PRESET_TITLES",
    "STALE_REASON",
    "TIME_PLOTS",
    "PlotOutcome",
    "PlotSeries",
    "PlotSpec",
    "PopulationRow",
    "SeriesFrameTime",
    "SeriesStaleness",
    "compose_plot",
    "idealization_models",
    "plot_spec",
    "population_rows",
    "selection_presets",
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
    words the section lists. ``needs_model`` says the plot reads an ``/idealization`` model;
    ``states`` names the state options it takes (``state`` for the dwell times,
    ``init_state`` and ``final_state`` for the transition probabilities). ``time_keyword``
    is the population function's frame-time keyword (``dt`` or ``time_dt``) when the plot
    has a time axis or a rate, else ``None`` (#376). ``efficiency_choice`` says the plot can
    be drawn in corrected E as well as apparent E (#362); every other plot pools apparent E
    only.
    """

    id: str
    title: str
    needs_model: bool
    compute: Callable[..., Any] = field(repr=False, compare=False)
    render: Callable[..., Figure] = field(repr=False, compare=False)
    states: tuple[str, ...] = ()
    time_keyword: str | None = None
    efficiency_choice: bool = False

    def state_defaults(self) -> dict[str, int]:
        """Return the state options of this plot with the value the section starts from."""
        return {name: _STATE_DEFAULTS[name] for name in self.states}


@dataclass(frozen=True)
class PlotSeries:
    """One entry of the layer list: a name and the molecules it draws.

    ``selection`` is passed as the ``molecule_keys`` of the population function (ADR-0109):
    ``None`` is every molecule of the project, and a
    [`SavedSelection`][tether.analysis.saved_selection.SavedSelection] or an analysis-set
    version (#934) names its own. ``include_stale`` is the explicit opt-out of a plot that
    reads a model: ``False`` (the default) leaves the series' stale fits out, ``True`` keeps
    them, and an export records which (ADR-0124).
    """

    label: str
    selection: MoleculeSelection | None = None
    include_stale: bool = False

    def __post_init__(self) -> None:
        """Refuse an empty label: the renderer names each series by it."""
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("a series needs a non-empty label")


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
    sorted. ``given`` is ``False`` when the caller passed no frame times at all.
    """

    label: str
    dt: float | None
    movie_ids: tuple[str, ...]
    given: bool = True

    @property
    def source(self) -> str:
        """Where ``dt`` came from, in the words an export's provenance records."""
        if self.dt is not None:
            return "verified frame time of the series' movies (#911 record)"
        if not self.given:
            return "no frame times were given; drawn in frames"
        if not self.movie_ids:
            return "no movie is linked to the series' molecules; drawn in frames"
        return "the series' movies have no verified frame time; drawn in frames"

    def record(self) -> dict[str, Any]:
        """Return the provenance record: the ``dt`` used, its unit, its source and the movies."""
        return {
            "dt": self.dt,
            "time_unit": "s" if self.dt is not None else "frame",
            "source": self.source,
            "movie_ids": list(self.movie_ids),
        }


@dataclass(frozen=True)
class PlotOutcome:
    """What [`compose_plot`][] made: a figure, or the reason there is none.

    Exactly one of ``figure`` and ``missing`` is set. ``results`` holds the result of the
    population function for each series, in layer-list order, when a figure was drawn.
    ``staleness`` holds one [`SeriesStaleness`][] per series, in the same order, when the
    plot reads a model, and is empty otherwise; it is kept when the population function or
    the renderer refuses after the counts were made, so each series still shows what it left
    out (#1485). ``warnings`` holds what the section shows with the figure: the
    model-Gaussian overlay drawn over a cohort with stale members, and a time plot drawn in
    frames for want of a verified frame time. ``frame_times`` holds one [`SeriesFrameTime`][]
    per series, in the same order, when the plot is one of [`TIME_PLOTS`][], and is empty
    otherwise.
    """

    plot_id: str
    figure: Figure | None = None
    missing: str | None = None
    results: tuple[tuple[str, Any], ...] = ()
    staleness: tuple[SeriesStaleness, ...] = ()
    warnings: tuple[str, ...] = ()
    frame_times: tuple[SeriesFrameTime, ...] = ()
    include_rejected: bool = False

    @property
    def drawn(self) -> bool:
        """Whether a figure was drawn."""
        return self.figure is not None

    def export_parameters(self) -> dict[str, Any]:
        """Return the ``parameters`` an export of this figure records (PRD §7.9, ADR-0124).

        For a plot that reads a model: the ``model_name`` and, under ``series``, one record
        per drawn series in figure order with its ``include_stale`` choice and how many
        stale molecules it left out and drew ([`SeriesStaleness.record`][]), so a figure
        drawn over stale fits says so in its provenance file. For a plot with a time axis
        or a rate ([`TIME_PLOTS`][]), each series record also carries ``frame_time``: the
        ``dt`` it was drawn with, its unit and its source ([`SeriesFrameTime.record`][],
        #376). A plot drawn with rejected molecules records ``include_rejected: true``
        (#643); the default, rejected left out, records nothing. Empty for any other plot.
        Pass it as the ``parameters`` of
        [`export_figure`][tether.analysis.plot_export.export_figure].
        """
        rejected: dict[str, Any] = {"include_rejected": True} if self.include_rejected else {}
        if not self.staleness and not self.frame_times:
            return rejected
        count = max(len(self.staleness), len(self.frame_times))
        series: list[dict[str, Any]] = [{} for _ in range(count)]
        for record, entry in zip(series, self.staleness, strict=False):
            record.update(entry.record())
        for record, frame_time in zip(series, self.frame_times, strict=False):
            record["frame_time"] = frame_time.record()
        parameters: dict[str, Any] = {"series": series}
        if self.staleness:
            parameters = {"model_name": self.staleness[0].model_name, **parameters}
        return {**parameters, **rejected}


def _analysis() -> Any:
    import tether.analysis as analysis  # noqa: PLC0415 - the core loads only when a plot runs

    return analysis


def _plot_export() -> Any:
    from tether.analysis import plot_export  # noqa: PLC0415 - Matplotlib loads only here

    return plot_export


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
        **_: Any,
    ) -> Any:
        return getattr(_analysis(), name)(
            project,
            molecule_keys=selection,
            include_rejected=include_rejected,
            **_time(time_keyword, dt),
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
        **_: Any,
    ) -> Any:
        return getattr(_analysis(), name)(
            project,
            molecule_keys=selection,
            efficiency=efficiency,
            include_rejected=include_rejected,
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
        **_: Any,
    ) -> Any:
        return getattr(_analysis(), name)(
            project,
            model_name,
            molecule_keys=selection,
            include_stale=include_stale,
            include_rejected=include_rejected,
            **_time(time_keyword, dt),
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


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _gaussian_overlay(
    project: Any,
    selection: Any,
    *,
    model_name: str,
    include_stale: bool,
    include_rejected: bool = False,
    **_: Any,
) -> Any:
    analysis = _analysis()
    keys = selection if include_stale else _without_stale(project, model_name, selection)
    histogram = analysis.population_apparent_e_histogram(
        project, molecule_keys=keys, include_rejected=include_rejected
    )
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


def _render_gaussian_overlay(series: list[tuple[str, Any]], **_: Any) -> Figure:
    histograms = [(label, pair[0]) for label, pair in series]
    overlays = [pair[1] for _, pair in series]
    return _plot_export().render_histogram1d(histograms, overlay=overlays)


def _spec(
    name: str,
    title: str,
    renderer: str,
    *,
    model: bool = False,
    states: tuple[str, ...] = (),
    time: str | None = None,
    efficiency: bool = False,
) -> PlotSpec:
    if efficiency:
        compute = _call_efficiency(name)
    else:
        compute = _call_model(name, time) if model else _call(name, time)
    return PlotSpec(name, title, model, compute, _render(renderer), states, time, efficiency)


#: The sixteen population plots, in the order the section lists them: the trace views
#: first, then the plots that read an ``/idealization`` model.
PLOTS: tuple[PlotSpec, ...] = (
    _spec(
        "population_apparent_e_histogram",
        "FRET-efficiency histogram (A1)",
        "render_histogram1d",
        efficiency=True,
    ),
    _spec(
        "population_apparent_e_histogram_ci",
        "FRET-efficiency histogram with bootstrap band (A1)",
        "render_histogram1d",
        efficiency=True,
    ),
    _spec(
        "per_condition_apparent_e_histograms",
        "Per-condition FRET-efficiency histograms (A1)",
        "render_per_condition_histograms",
    ),
    _spec(
        "population_time_signal_histogram2d",
        "Time-vs-signal heatmap (A2)",
        "render_histogram2d",
        time="time_dt",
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
        "FRET-efficiency histogram with model Gaussians (A1)",
        True,
        _gaussian_overlay,
        _render_gaussian_overlay,
    ),
    _spec(
        "population_transition_sync_histogram2d",
        "Transition-synchronized heatmap (A2b)",
        "render_transition_sync_histogram2d",
        model=True,
        time="time_dt",
    ),
    _spec(
        "population_transition_density",
        "Transition-density plot (B1)",
        "render_transition_density",
        model=True,
    ),
    PlotSpec(
        "population_dwell_times",
        "Dwell-time survival (B2)",
        True,
        _dwell,
        _render("render_dwell_survival"),
        ("state",),
        "dt",
    ),
    PlotSpec(
        "population_transition_prob_histogram",
        "Transition-probability histogram (B3)",
        True,
        _transition_prob,
        _render("render_transition_prob"),
        ("init_state", "final_state"),
    ),
    _spec(
        "population_state_number",
        "State-number distribution (C1)",
        "render_state_number",
        model=True,
    ),
)

_BY_ID: dict[str, PlotSpec] = {spec.id: spec for spec in PLOTS}

#: The plots with a time axis or a rate, which take their ``dt`` from the movies (#376).
TIME_PLOTS: frozenset[str] = frozenset(spec.id for spec in PLOTS if spec.time_keyword)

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


def plot_spec(plot_id: str) -> PlotSpec:
    """Return the registry entry ``plot_id``; raise `KeyError` for a name that is not one."""
    try:
        return _BY_ID[plot_id]
    except KeyError:
        raise KeyError(f"no plot {plot_id!r} in the plot registry") from None


def idealization_models(project: str | PathLike[str]) -> list[str]:
    """Return the names of the models under ``/idealization`` of ``project``, sorted."""
    from tether.project.idealize import list_idealizations  # noqa: PLC0415

    return list_idealizations(project)


def state_levels(project: str | PathLike[str], model_name: str) -> list[float | None]:
    """Return the level of each state of the model ``model_name``, by state index (#1976).

    The levels are the model's means (``/idealization/{model_name}/mean``), the apparent-E
    level the dwell-time figure names for each state. A model that stores no means gives
    ``None`` for each of its states. Raise `KeyError` when the project has no such model.
    """
    from tether.project.idealize import read_idealization  # noqa: PLC0415

    stored = read_idealization(project, model_name)
    if stored.means is None:
        return [None] * int(stored.nstates)
    return [float(m) for m in stored.means]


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
    from tether.project.idealize import read_idealization  # noqa: PLC0415

    return len(read_idealization(project, model_name).means)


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


def _staleness(
    project: str | PathLike[str],
    model_name: str,
    series: Sequence[PlotSeries],
    *,
    include_rejected: bool = False,
) -> tuple[SeriesStaleness, ...]:
    """Count the stale fits of each series in ``model_name`` (the badge, ADR-0124).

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
    stale = set(proj.stale_idealization_keys(model_name))
    counts: list[SeriesStaleness] = []
    accepted: list[str] | None = None
    for entry in series:
        if not stale:
            counts.append(SeriesStaleness(entry.label, model_name, entry.include_stale, 0))
            continue
        if accepted is None:
            molecules = read_molecules(proj.path)
            keep = curation_filter_mask(molecules, include_rejected=include_rejected)
            accepted = [_text(k) for k in molecules["molecule_key"][keep]]
        keys = resolve_selection(entry.selection, proj)
        chosen = None if keys is None else set(keys)
        n_stale = sum(1 for k in accepted if k in stale and (chosen is None or k in chosen))
        counts.append(SeriesStaleness(entry.label, model_name, entry.include_stale, n_stale))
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
    import) names none.
    """
    import numpy as np  # noqa: PLC0415

    from tether.analysis._store import fresh_selection  # noqa: PLC0415
    from tether.analysis.selection import resolve_selection  # noqa: PLC0415
    from tether.imaging.extract import read_molecules  # noqa: PLC0415
    from tether.project.core import Project  # noqa: PLC0415
    from tether.project.labels import curation_filter_mask  # noqa: PLC0415

    proj = Project.open(project)
    molecules = read_molecules(proj.path)
    keep = curation_filter_mask(molecules, include_rejected=include_rejected)
    if model_name is not None:
        from tether.project.idealize import read_idealization  # noqa: PLC0415

        fitted = {_text(m) for m in read_idealization(proj, model_name).molecule_ids}
        keep = keep & np.array([_text(m) in fitted for m in molecules["molecule_id"]], dtype=bool)
    keys = [_text(k) for k in molecules["molecule_key"][keep]]
    movies = [_text(m) for m in molecules["movie_id"][keep]]
    out: list[tuple[str, ...]] = []
    for entry in series:
        if model_name is not None:
            chosen = fresh_selection(proj, model_name, entry.selection, entry.include_stale)
        else:
            chosen = resolve_selection(entry.selection, proj)
        wanted = None if chosen is None else set(chosen)
        out.append(
            tuple(
                sorted(
                    {m for k, m in zip(keys, movies, strict=True) if wanted is None or k in wanted}
                    - {""}
                )
            )
        )
    return out


def _seconds(dt: float | None) -> str:
    return "no verified frame time" if dt is None else f"{dt:g} s per frame"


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
    different), or series whose frame times differ from each other, since one figure has
    one time axis. Nothing is averaged and no default is put in its place (#376).
    """
    if frame_times is None:
        return tuple(SeriesFrameTime(e.label, None, (), given=False) for e in series), None
    resolved: list[SeriesFrameTime] = []
    movies = _series_movies(project, series, model_name, include_rejected=include_rejected)
    for entry, movie_ids in zip(series, movies, strict=True):
        values = {movie: frame_times.get(movie) for movie in movie_ids}
        distinct = set(values.values())
        if len(distinct) > 1:
            listed = ", ".join(f"{m}: {_seconds(v)}" for m, v in values.items())
            return tuple(resolved), (
                f"{spec.title} cannot be drawn for {entry.label!r}: its molecules come from "
                f"movies with different frame times ({listed}). Times and rates are not "
                "averaged across frame times; make one selection for each frame time."
            )
        dt = distinct.pop() if distinct else None
        resolved.append(SeriesFrameTime(entry.label, dt, movie_ids))
    if len({entry.dt for entry in resolved}) > 1:
        listed = ", ".join(f"{e.label!r}: {_seconds(e.dt)}" for e in resolved)
        return tuple(resolved), (
            f"{spec.title} cannot be drawn: its series have different frame times ({listed}), "
            "and one figure has one time axis. Draw each frame time in its own plot."
        )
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
    export writes.
    """
    for ax in figure.axes:
        label = _SECONDS_LABELS.get(ax.get_xlabel())
        if label is not None:
            ax.set_xlabel(label)


def _frame_warnings(frame_times: Sequence[SeriesFrameTime]) -> tuple[str, ...]:
    """Say which series of a time plot are drawn in frames, for want of a frame time."""
    return tuple(
        f"{entry.label!r} has no verified frame time, so its times are in frames and any "
        "rate is per frame, not per second. Confirm the frame time on the Import dock to "
        "draw it in seconds."
        for entry in frame_times
        if entry.dt is None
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
) -> PlotOutcome:
    """Draw the plot ``plot_id`` over ``series``, or say what it needs first.

    ``include_rejected`` draws the molecules that curation rejected too: the Curate
    section's "Exclude rejected" toggle turned off (#643). It is passed to each population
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
    ``missing``. Without ``frame_times`` every series is drawn in frames, and its record says
    no frame times were given.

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
    ``staleness``. Raises `KeyError` for a ``plot_id`` that is not in [`PLOTS`][], and
    `ValueError` for an ``efficiency`` that is not one of [`EFFICIENCIES`][].
    """
    spec = plot_spec(plot_id)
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
    staleness: tuple[SeriesStaleness, ...] = ()
    warnings: tuple[str, ...] = ()
    if spec.needs_model:
        missing = _missing_model(spec, idealization_models(project), model_name)
        if missing is not None:
            return PlotOutcome(plot_id, missing=missing)
        options["model_name"] = model_name
        if spec.states:
            missing = _missing_states(spec, options, _model_state_count(project, model_name))
            if missing is not None:
                return PlotOutcome(plot_id, missing=missing)
        try:
            staleness = _staleness(project, model_name, series, include_rejected=include_rejected)
        except (ValueError, KeyError) as exc:
            reason = exc.args[0] if exc.args else type(exc).__name__
            return PlotOutcome(plot_id, missing=f"{spec.title} cannot be drawn: {reason}")
        if spec.id == "population_model_gaussian_overlay":
            warnings = _overlay_warnings(staleness)
    resolved: tuple[SeriesFrameTime, ...] = ()
    if spec.time_keyword is not None:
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
            return PlotOutcome(plot_id, missing=refusal, staleness=staleness)
        warnings = (*warnings, *_frame_warnings(resolved))
    dt = resolved[0].dt if resolved else None
    results: list[tuple[str, Any]] = []
    for entry in series:
        extra: dict[str, Any] = {"include_stale": entry.include_stale} if spec.needs_model else {}
        if dt is not None:
            extra["dt"] = dt
        if include_rejected:
            extra["include_rejected"] = True
        try:
            results.append(
                (entry.label, spec.compute(project, entry.selection, **options, **extra))
            )
        except (ValueError, KeyError) as exc:
            reason = exc.args[0] if exc.args else type(exc).__name__
            return PlotOutcome(
                plot_id,
                missing=f"{spec.title} cannot be drawn for {entry.label!r}: {reason}",
                staleness=staleness,
            )
    try:
        figure = spec.render(results, **({"dt": dt} if spec.time_keyword else {}))
    except (ValueError, KeyError) as exc:
        reason = exc.args[0] if exc.args else type(exc).__name__
        return PlotOutcome(
            plot_id, missing=f"{spec.title} cannot be drawn: {reason}", staleness=staleness
        )
    if dt == 1.0:
        _label_seconds(figure)
    return PlotOutcome(
        plot_id,
        figure=figure,
        results=tuple(results),
        staleness=staleness,
        warnings=warnings,
        frame_times=resolved,
        include_rejected=include_rejected,
    )
