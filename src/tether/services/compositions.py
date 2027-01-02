# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Save a plot composition to a file and open it again (#1438, FR-PLOT, PRD §7.7).

A *composition* is what the Analyze section draws: one plot of the plot registry
([`tether.services.plots.PLOTS`][]), the project it reads, its layer list and the
parameters of the plot. [`PlotComposition`][] is that record, and it holds no data: each
series is its label and its frozen
[`SavedSelection`][tether.analysis.saved_selection.SavedSelection] in the versioned JSON
form of ADR-0124 (or ``null`` for every molecule of the project), so the file names
molecules and never holds a trace.

Two service commands use it, each with a command-line route (the parity rule, ADR-0100):

* ``save-composition`` ([`SaveCompositionRequest`][]) writes a composition file. A series
  of the request is either the JSON text of one saved series (what the application sends)
  or a preset — ``all``, ``condition=VALUE``, ``movie=VALUE`` or ``source_file=VALUE`` —
  that the command freezes against the project when it runs (what the command line sends).
  A preset with the prefix ``stale:``, such as ``stale:all``, includes its stale fits.
* ``open-composition`` ([`OpenCompositionRequest`][]) reads one back and checks each series
  against its project. A series whose project or molecules cannot be found is named in
  [`OpenCompositionResult.missing`][] with what is missing, and is never drawn from a guess.

Version 2 (#1482) keeps each series' choice to include its stale fits, ``include_stale``;
a version-1 file still opens, every series leaving its stale fits out. A save writes the
lowest version that holds the composition (#1649): version 1 when no series includes its
stale fits, so a Tether that reads only version 1 still opens it, and version 2 otherwise.
Version 3 (#1765) keeps the FRET efficiency a FRET-efficiency histogram is drawn in,
``efficiency`` (apparent or corrected E, #362), among the parameters; a save writes it only
for a composition drawn in corrected E, and a file of version 1 or 2 reads as apparent E.
Version 4 (#1975) keeps the display settings of the plot, ``settings`` (bins, axis limits,
smoothing: [`setting_defaults`][tether.services.plots.setting_defaults]), among the
parameters and each series' ``color``; a save writes it only for a composition that has one
of them, and a file of an older version reads as the defaults.
Version 5 (#941) adds the setting ``rate_unit``: a rate in s⁻¹ (``"s"``) or per frame
(``"frame"``). A save writes it only for a composition that states the unit.
Version 6 (#946) adds the setting ``footer``, the text under the plot; a save writes it only
for a composition whose footer the user edited or hid.
Version 7 (#1894) keeps whether rejected molecules are drawn, ``include_rejected`` (the
opposite of the box **Leave rejected molecules out of analysis**), among the parameters; a save
writes it only for a composition that draws them, and a file of an older version reads as leaving
them out.
Version 8 (#2149) keeps which fit of its model the plot was drawn with, ``fit``
([`ModelFit`][tether.services.plots.ModelFit]: the number of states and the time of the fit),
among the parameters. A save writes it for each composition of a plot that reads a model the
project has. When the project holds another fit under that name now, ``open-composition`` says
so ([`OpenCompositionResult.refit`][]) and the composition opens. A file of an older version
does not name its fit, so nothing is said.
Version 9 (#2459) adds the setting ``intervals``, the error bars over replicates; a save writes
it only for a composition that draws them, and a file of an older version reads as without them.
Version 10 (#2225) keeps one model for each series: ``model`` of a series entry
([`LayerModel`][tether.services.plots.LayerModel]) names the model that this series reads, the
states it draws of it and its fit. The parameters then name no model, no state and no fit. A save
writes it only for such a composition, and a file of an older version has one model for all series.
Version 11 (#2638) adds the setting ``only_fitted`` of the histogram with model Gaussians: the
histogram counts only the molecules that the model holds. A save writes it for each new composition
of that plot with one model for all series. A file of an older version was drawn with a histogram of
every molecule, so it reads as ``only_fitted`` off, and a save of it keeps an older version.
``open-composition`` says why a composition drawn in corrected E cannot be drawn so now
([`OpenCompositionResult.efficiency_refusal`][]), and why one that states a rate in s⁻¹ cannot
([`OpenCompositionResult.rate_refusal`][]), and the application refuses to open it.
``save-composition`` refuses to write a composition that states a rate in s⁻¹ while the frame
time of its movies is not verified.
A file of any other format version is refused. This module imports no Qt module, and the
core loads only when a command runs.
"""

from __future__ import annotations

import dataclasses
import errno
import json
import os
import secrets
import stat
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar

from tether.services.base import CommandFailed, Request, RequestRefused
from tether.services.plots import (
    ALL_MOLECULES,
    EFFICIENCIES,
    LayerModel,
    ModelFit,
    PlotSeries,
    PlotSpec,
    check_settings,
    model_fit,
    plot_spec,
    rate_refusal,
    setting_defaults,
)

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no advisory locks, no reservation route
    fcntl = None  # type: ignore[assignment]

__all__ = [
    "COMPOSITION_FORMAT",
    "COMPOSITION_VERSION",
    "OpenCompositionRequest",
    "OpenCompositionResult",
    "PlotComposition",
    "SaveCompositionRequest",
    "SaveCompositionResult",
    "fit_text",
    "missing_series",
    "read_composition",
    "run_open",
    "run_save",
    "series_text",
]

#: The ``format`` key of a composition file: what kind of file it is.
COMPOSITION_FORMAT = "tether-plot-composition"
#: The newest format version of a composition file this Tether writes. Version 2 (#1482)
#: adds each series' ``include_stale``, version 3 (#1765) the parameter ``efficiency``,
#: version 4 (#1975) the parameter ``settings`` and each series' ``color``, version 5 (#941)
#: the setting ``rate_unit``, version 6 (#946) the setting ``footer``, version 7 (#1894) the
#: parameter ``include_rejected``, version 8 (#2149) the parameter ``fit``, version 9 (#2459)
#: the setting ``intervals``, version 10 (#2225) each series' ``model``, and version 11 (#2638) the
#: setting ``only_fitted``; [`PlotComposition.from_dict`][] reads 1 to 11. A save writes the lowest
#: version that holds the composition (#1649).
COMPOSITION_VERSION = 11
#: The format versions this Tether reads.
_READ_VERSIONS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)
#: The first format version that has each setting newer than version 4.
_SETTING_VERSIONS = {"rate_unit": 5, "footer": 6, "intervals": 9, "only_fitted": 11}
#: The keys of one series entry, by format version.
_SERIES_KEYS = {
    1: frozenset({"label", "selection"}),
    2: frozenset({"label", "selection", "include_stale"}),
    3: frozenset({"label", "selection", "include_stale"}),
    4: frozenset({"label", "selection", "include_stale", "color"}),
    5: frozenset({"label", "selection", "include_stale", "color"}),
    6: frozenset({"label", "selection", "include_stale", "color"}),
    7: frozenset({"label", "selection", "include_stale", "color"}),
    8: frozenset({"label", "selection", "include_stale", "color"}),
    9: frozenset({"label", "selection", "include_stale", "color"}),
    10: frozenset({"label", "selection", "include_stale", "color", "model"}),
    11: frozenset({"label", "selection", "include_stale", "color", "model"}),
}

_TOP_KEYS = frozenset({"format", "version", "plot", "project_path", "series", "parameters"})
#: The keys of ``parameters``, by format version.
_PARAMETER_KEYS = {
    1: frozenset({"model_name", "states"}),
    2: frozenset({"model_name", "states"}),
    3: frozenset({"model_name", "states", "efficiency"}),
    4: frozenset({"model_name", "states", "efficiency", "settings"}),
    5: frozenset({"model_name", "states", "efficiency", "settings"}),
    6: frozenset({"model_name", "states", "efficiency", "settings"}),
    7: frozenset({"model_name", "states", "efficiency", "settings", "include_rejected"}),
    8: frozenset({"model_name", "states", "efficiency", "settings", "include_rejected", "fit"}),
    9: frozenset({"model_name", "states", "efficiency", "settings", "include_rejected", "fit"}),
    10: frozenset({"model_name", "states", "efficiency", "settings", "include_rejected", "fit"}),
    11: frozenset({"model_name", "states", "efficiency", "settings", "include_rejected", "fit"}),
}
_FIT_KEYS = frozenset({"n_states", "created_utc"})
_MODEL_KEYS = frozenset({"name", "states", "fit"})
_PRESET_BYS = ("condition", "movie", "source_file")
#: The prefix of a preset series that includes its stale fits (``stale:all``, #1482).
_STALE_PREFIX = "stale:"
#: How many missing molecule keys a message lists before it says how many more there are.
_KEYS_SHOWN = 5


def _resolved(path: str) -> str:
    return os.fspath(Path(path).resolve())


@dataclasses.dataclass(frozen=True)
class PlotComposition:
    """One plot of the Analyze section, as a file holds it: no data, only what it draws.

    ``plot`` is the ``id`` of a registry entry, ``project_path`` the project it reads,
    ``series`` the layer list in drawing order, ``model_name`` the idealization model a
    model-derived plot reads (or ``None``) and ``states`` the state options of the plot as
    sorted ``(name, value)`` pairs. ``efficiency`` is the FRET efficiency the plot is drawn
    in, ``"apparent"`` or ``"corrected"`` (#362, #1765); only a plot of
    [`EFFICIENCY_PLOTS`][tether.services.plots.EFFICIENCY_PLOTS] is drawn in corrected E.
    ``settings`` holds the display settings that are not the plot's defaults, as sorted
    ``(name, value)`` pairs (#1975). For the histogram with model Gaussians over one model for all
    series, it always states ``only_fitted``, and a record that does not give it gets ``True``
    (#2638). ``include_rejected`` says whether the plot draws the
    molecules that curation rejected too (#1894); ``False``, the default of every population
    function, leaves them out. ``fit`` says which fit of ``model_name`` the plot was drawn with
    (#2149), and is ``None`` when that is not known. It is of ``project_path``: leave it out of a
    composition that is taken to another project. Series labels are distinct, as the section
    keeps them. When each series has a ``model`` of its own (#2225), ``model_name``, ``states`` and
    ``fit`` are empty.
    """

    plot: str
    project_path: str
    series: tuple[PlotSeries, ...]
    model_name: str | None = None
    states: tuple[tuple[str, int], ...] = ()
    efficiency: str = "apparent"
    settings: tuple[tuple[str, Any], ...] = ()
    include_rejected: bool = False
    fit: ModelFit | None = None

    def __post_init__(self) -> None:
        """Refuse an unknown plot, a repeated label or a setting the plot cannot draw.

        Resolves the path and sorts the states.
        """
        spec = plot_spec(self.plot)  # KeyError for a plot that is not in the registry
        if self.efficiency not in EFFICIENCIES:
            raise ValueError(
                f"the efficiency is one of {', '.join(EFFICIENCIES)}, not {self.efficiency!r}"
            )
        if self.efficiency == "corrected" and not spec.efficiency_choice:
            raise ValueError(f"{spec.title} pools apparent E only; it is not drawn in corrected E")
        if self.fit is not None and self.model_name is None:
            raise ValueError("a composition that names no model has no fit")
        own = [s.model for s in self.series if s.model is not None]
        if own and (len(own) < len(self.series) or self.model_name is not None or self.states):
            raise ValueError("a composition has one model for all series, or one for each series")
        if own and not spec.needs_model:
            raise ValueError(f"{spec.title} reads no model")
        labels = [s.label for s in self.series]
        repeated = sorted({label for label in labels if labels.count(label) > 1})
        if repeated:
            raise ValueError(f"a composition names each series once; repeated: {repeated}")
        states = _checked_states(spec, self.states)
        series = tuple(
            s
            if s.model is None
            else replace(s, model=replace(s.model, states=_checked_states(spec, s.model.states)))
            for s in self.series
        )
        object.__setattr__(self, "project_path", _resolved(self.project_path))
        object.__setattr__(self, "series", series)
        object.__setattr__(self, "states", states)
        settings = check_settings(self.plot, dict(self.settings))
        if settings.get("intervals") is False:
            del settings["intervals"]  # the default, which an older format version cannot state
        if _says_only_fitted(self.plot, series):
            settings.setdefault("only_fitted", True)
        else:
            settings.pop("only_fitted", None)  # a series reads only the molecules of its own model
        object.__setattr__(self, "settings", tuple(sorted(settings.items())))

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-ready form; [`from_dict`][] reads it back to an equal record.

        The form is of the lowest format version that holds the record (#1649): version 11 when
        its histogram counts only the molecules of the fit (#2638); otherwise version 10 when
        each series has its own model (#2225); otherwise version 9 when it draws error bars
        over replicates (#2459); otherwise version 8, with the parameter
        ``fit``, when it names the fit of its model (#2149); otherwise version 7,
        with ``include_rejected``, when it draws rejected molecules (#1894); otherwise
        version 6 when the footer is not the default one (#946); otherwise version 5 when it
        states the unit of a rate (#941); otherwise version 4, with the parameter ``settings`` and
        the ``color`` of each series, when the plot has a setting or a series a color (#1975);
        otherwise version 3, with the parameter ``efficiency``, for a plot drawn in corrected E
        (#1765); otherwise version 2 when a series includes its stale fits, and version 1, with
        no ``include_stale`` in any series entry, when none does.
        """
        settings = dict(self.settings)
        if settings.get("only_fitted") is False:
            del settings["only_fitted"]  # what each version before 11 means, and cannot state
        if "only_fitted" in settings:
            version = 11
        elif any(s.model is not None for s in self.series):
            version = 10
        elif "intervals" in settings:
            version = 9
        elif self.fit is not None:
            version = 8
        elif self.include_rejected:
            version = 7
        elif "footer" in settings:
            version = 6
        elif "rate_unit" in settings:
            version = 5
        elif settings or any(s.color is not None for s in self.series):
            version = 4
        elif self.efficiency != "apparent":
            version = 3
        elif any(s.include_stale for s in self.series):
            version = 2
        else:
            version = 1
        parameters: dict[str, Any] = {"model_name": self.model_name, "states": dict(self.states)}
        if version >= 3:
            parameters["efficiency"] = self.efficiency
        if version >= 4:
            parameters["settings"] = {
                k: list(v) if isinstance(v, tuple) else v for k, v in settings.items()
            }
        if version >= 7:
            parameters["include_rejected"] = self.include_rejected
        if version >= 8:
            parameters["fit"] = None if self.fit is None else dataclasses.asdict(self.fit)
        return {
            "format": COMPOSITION_FORMAT,
            "version": version,
            "plot": self.plot,
            "project_path": self.project_path,
            "series": [_series_dict(s, version) for s in self.series],
            "parameters": parameters,
        }

    def to_text(self) -> str:
        """Return the text of a composition file (indented JSON, sorted keys)."""
        return json.dumps(self.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"

    @classmethod
    def from_dict(cls, data: Any) -> PlotComposition:
        """Read the form [`to_dict`][] wrote.

        Raises
        ------
        ValueError
            The form is not a composition, is of another format version, has a key this
            version does not know, or a field is missing or of the wrong type.
        """
        if not isinstance(data, Mapping) or data.get("format") != COMPOSITION_FORMAT:
            raise ValueError("the file is not a Tether plot composition")
        version = data.get("version")
        if type(version) is not int or version not in _READ_VERSIONS:
            raise ValueError(
                f"plot composition version {version!r} is not supported "
                f"(this Tether reads versions {', '.join(map(str, _READ_VERSIONS))})"
            )
        unknown = sorted(set(data) - _TOP_KEYS)
        if unknown:
            raise ValueError(f"a version {version} composition has no key {unknown}")
        try:
            parameters = data["parameters"]
            series = data["series"]
            if not isinstance(parameters, Mapping) or not isinstance(series, list):
                raise ValueError("'parameters' must be an object and 'series' a list")
            extra = sorted(set(parameters) - _PARAMETER_KEYS[version])
            if extra:
                raise ValueError(f"a version {version} composition has no parameter {extra}")
            efficiency = parameters["efficiency"] if version >= 3 else "apparent"
            if not isinstance(efficiency, str):
                raise ValueError("the parameter 'efficiency' must be a string")
            settings = parameters["settings"] if version >= 4 else {}
            if not isinstance(settings, Mapping):
                raise ValueError("the parameter 'settings' must be an object")
            for name, first in _SETTING_VERSIONS.items():
                if version < first and name in settings:
                    raise ValueError(f"a version {version} composition has no setting {name!r}")
            include_rejected = parameters["include_rejected"] if version >= 7 else False
            if type(include_rejected) is not bool:
                raise ValueError("the parameter 'include_rejected' must be true or false")
            fit = _fit_from(parameters["fit"]) if version >= 8 else None
            states = _states_from(parameters.get("states") or {})
            model = parameters.get("model_name")
            if model is not None and not isinstance(model, str):
                raise ValueError("the parameter 'model_name' must be a string or null")
            plot = str(data["plot"])
            project_path = str(data["project_path"])
        except KeyError as exc:
            raise ValueError(f"the composition is missing {exc.args[0]!r}") from None
        try:
            drawn = tuple(_series_from(entry, version) for entry in series)
            if "only_fitted" not in settings and _says_only_fitted(plot, drawn):
                if version >= 11:
                    raise ValueError("the composition is missing the setting 'only_fitted'")
                settings = {**settings, "only_fitted": False}
            return cls(
                plot=plot,
                project_path=project_path,
                series=drawn,
                model_name=model,
                states=states,
                efficiency=efficiency,
                settings=tuple(settings.items()),
                include_rejected=include_rejected,
                fit=fit,
            )
        except KeyError as exc:  # an unknown plot id
            raise ValueError(exc.args[0]) from None

    @classmethod
    def from_text(cls, text: str) -> PlotComposition:
        """Read the text of a composition file; raise `ValueError` if it is not one."""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"the file is not valid JSON: {exc}") from None
        return cls.from_dict(data)


def _says_only_fitted(plot: str, series: Sequence[PlotSeries]) -> bool:
    """Whether a composition says if its histogram counts the molecules with no fit (#2638)."""
    return all(s.model is None for s in series) and "only_fitted" in setting_defaults(plot)


def _checked_states(
    spec: PlotSpec, states: Sequence[tuple[str, int]]
) -> tuple[tuple[str, int], ...]:
    """Return the state options of ``spec`` in order; refuse a wrong, repeated or negative one."""
    names = [name for name, _ in states]
    unknown = sorted(name for name in names if name not in spec.states)
    if unknown:
        raise ValueError(f"{spec.title} takes no state option {unknown}")
    twice = sorted({name for name in names if names.count(name) > 1})
    if twice:
        raise ValueError(f"each state option is given once; repeated: {twice}")
    negative = sorted(name for name, value in states if int(value) < 0)
    if negative:
        raise ValueError(f"a state is 0 or more; {negative} is not")
    return tuple(sorted((str(k), int(v)) for k, v in states))


def _states_from(states: Any) -> tuple[tuple[str, int], ...]:
    """Read ``states`` of a file: an object that maps each option to an integer."""
    if not isinstance(states, Mapping) or not all(type(v) is int for v in states.values()):
        raise ValueError("'states' must map each option to an integer")
    return tuple(states.items())


def _model_from(entry: Any) -> LayerModel | None:
    """Read ``model`` of a series entry: an object with the keys of a model, or null (#2225)."""
    if entry is None:
        return None
    if not isinstance(entry, Mapping) or set(entry) != _MODEL_KEYS:
        raise ValueError("its 'model' must be null, or an object with 'name', 'states' and 'fit'")
    if not isinstance(entry["name"], str) or not entry["name"]:
        raise ValueError("the 'name' of its model must be a text")
    return LayerModel(entry["name"], _states_from(entry["states"]), _fit_from(entry["fit"]))


def _fit_from(entry: Any) -> ModelFit | None:
    """Read the parameter ``fit`` of a file: an object with the keys of a fit, or null."""
    if entry is None:
        return None
    if not isinstance(entry, Mapping) or set(entry) != _FIT_KEYS:
        raise ValueError("'fit' must be null, or an object with 'n_states' and 'created_utc' only")
    n_states, created = entry["n_states"], entry["created_utc"]
    if n_states is not None and (type(n_states) is not int or n_states < 1):
        raise ValueError("the 'n_states' of a fit must be an integer of 1 or more, or null")
    if not isinstance(created, str):
        raise ValueError("the 'created_utc' of a fit must be a string")
    return ModelFit(n_states, created)


def fit_text(fit: ModelFit) -> str:
    """Return the JSON text of ``fit``, as [`SaveCompositionRequest.fit`][] takes it."""
    return json.dumps(dataclasses.asdict(fit), sort_keys=True, separators=(",", ":"))


def _fit_now(project: str, plot: str, model_name: str | None) -> ModelFit | None:
    """Return the fit that ``plot`` reads of ``model_name`` in ``project`` now, or ``None``.

    There is none for a plot that reads no model, a model that the project does not have, and a
    project that cannot be read.
    """
    if model_name is None or not plot_spec(plot).needs_model:
        return None
    try:
        return model_fit(project, model_name)
    except (KeyError, OSError):
        return None


def _series_dict(series: PlotSeries, version: int = COMPOSITION_VERSION) -> dict[str, Any]:
    """Return one series entry of a file of ``version``, with the keys that version has."""
    selection = series.selection
    if selection is not None and not hasattr(selection, "to_dict"):
        raise TypeError(f"series {series.label!r}: its selection cannot be saved")
    entry: dict[str, Any] = {
        "label": series.label,
        "selection": None if selection is None else selection.to_dict(),
    }
    if version >= 2:
        entry["include_stale"] = bool(series.include_stale)
    if version >= 4:
        entry["color"] = series.color
    if version >= 10:
        model = series.model
        entry["model"] = model and {**dataclasses.asdict(model), "states": dict(model.states)}
    return entry


def _series_from(entry: Any, version: int = COMPOSITION_VERSION) -> PlotSeries:
    """Read one series entry of a file of ``version``, which has that version's keys only."""
    from tether.analysis.saved_selection import SavedSelection  # noqa: PLC0415

    keys = _SERIES_KEYS[version]
    if not isinstance(entry, Mapping) or set(entry) != keys:
        names = sorted(keys, key=["label", "selection", "include_stale", "color", "model"].index)
        listed = f"{', '.join(map(repr, names[:-1]))} and {names[-1]!r}"
        raise ValueError(f"each series must be an object with {listed} only")
    include_stale = entry.get("include_stale", False)
    if type(include_stale) is not bool:
        raise ValueError(f"series {entry['label']!r}: 'include_stale' must be true or false")
    selection = entry["selection"]
    if selection is not None and not isinstance(selection, Mapping):
        raise ValueError(f"series {entry['label']!r}: 'selection' must be an object or null")
    try:
        saved = None if selection is None else SavedSelection.from_dict(selection)
    except (TypeError, AttributeError) as exc:  # a nested field of the wrong shape
        raise ValueError(
            f"series {entry['label']!r}: its selection cannot be read: {exc}"
        ) from None
    try:
        model = _model_from(entry.get("model"))
    except ValueError as exc:
        raise ValueError(f"series {entry['label']!r}: {exc}") from None
    return PlotSeries(
        entry["label"], saved, include_stale=include_stale, color=entry.get("color"), model=model
    )


def series_text(series: PlotSeries) -> str:
    """Return the JSON text of one series: an item of [`SaveCompositionRequest.series`][]."""
    return json.dumps(_series_dict(series), sort_keys=True, separators=(",", ":"))


# --- save-composition -----------------------------------------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class SaveCompositionRequest(Request):
    """Write the composition of ``plot`` over ``series`` of ``project`` to ``path``.

    Each item of ``series`` is the JSON text of one series ([`series_text`][]) or a preset:
    ``all`` (every molecule) or ``condition=VALUE``, ``movie=VALUE`` or
    ``source_file=VALUE``, frozen against ``project`` when the command runs; a preset with
    the prefix ``stale:``, such as ``stale:all``, includes its stale fits (#1482). ``states``
    holds ``NAME=VALUE`` items. ``efficiency`` is the FRET efficiency the plot is drawn in,
    ``"apparent"`` (the default, as a request without it reads) or ``"corrected"`` (#1765).
    ``settings`` holds the display settings as ``NAME=JSON`` items, such as ``bins=50`` or
    ``x_range=[0,1]`` (#1975); the application sends them, and the command line has an option
    for ``rate_unit`` only (#941). ``rate_unit="s"`` is refused while a rate in s⁻¹ is not
    available for the series ([`rate_refusal`][tether.services.plots.rate_refusal]).
    ``include_rejected`` draws the rejected molecules too (#1894); the application sends it, and
    the command line has no option for it.
    ``fit`` is the JSON text of the fit that the plot was drawn with ([`fit_text`][]), which the
    application sends (#2149). Without it, the command records the fit that the project holds
    under ``model`` when it runs.
    With a model for each series (#2225), the text of each series names its model, ``model`` and
    ``states`` are left out, and a model with no ``fit`` gets the one that the project holds.
    An existing ``path`` is replaced only with ``overwrite``, including one that appears
    while the command runs (#1470).
    """

    COMMAND: ClassVar[str] = "save-composition"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("path", "project")

    path: str
    project: str
    plot: str
    series: tuple[str, ...]
    model: str | None = None
    states: tuple[str, ...] = ()
    overwrite: bool = False
    efficiency: str = "apparent"
    settings: tuple[str, ...] = ()
    include_rejected: bool = False
    fit: str | None = None


@dataclasses.dataclass(frozen=True)
class SaveCompositionResult:
    """The outcome of ``save-composition``: the file written and the record it holds."""

    path: Path
    composition: PlotComposition


def _preset(project: str, spec: str) -> PlotSeries:
    from tether.analysis.saved_selection import preset_selections  # noqa: PLC0415

    include_stale = spec.startswith(_STALE_PREFIX)
    spec = spec.removeprefix(_STALE_PREFIX)
    if spec == "all":
        return PlotSeries(ALL_MOLECULES, None, include_stale=include_stale)
    by, sep, value = spec.partition("=")
    if not sep or by not in _PRESET_BYS:
        raise RequestRefused(
            f"series {spec!r} is not a preset: give all, or condition=, movie= or "
            "source_file= and a value, each with stale: before it to include stale fits"
        )
    for selection in preset_selections(project, by):
        if selection.filter.group == (by, value):
            return PlotSeries(selection.name, selection, include_stale=include_stale)
    raise RequestRefused(f"series {spec!r}: the project has no {by.replace('_', ' ')} {value!r}")


def _states(items: Sequence[str]) -> tuple[tuple[str, int], ...]:
    states = []
    for item in items:
        name, _, value = item.partition("=")
        if not name or not value.strip().lstrip("-").isdigit():
            raise RequestRefused(f"state {item!r} is not NAME=INTEGER")
        states.append((name, int(value)))
    return tuple(states)


def _settings(items: Sequence[str]) -> tuple[tuple[str, Any], ...]:
    settings: dict[str, Any] = {}
    for item in items:
        name, _, value = item.partition("=")
        try:
            settings[name] = json.loads(value)
        except json.JSONDecodeError:
            raise RequestRefused(f"setting {item!r} is not NAME=JSON") from None
    return tuple(settings.items())


def _is_composition_file(path: Path) -> bool:
    """Say whether ``path`` holds a composition, so a save never replaces another file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # a binary file, such as a project, is a UnicodeDecodeError
        return False
    return isinstance(data, Mapping) and data.get("format") == COMPOSITION_FORMAT


def _is_empty_file(path: Path) -> bool:
    """Say whether ``path`` is an empty regular file, such as a reservation `_create_new` left.

    It holds nothing to lose, so ``--force`` may replace it like a composition.
    """
    try:
        entry = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(entry.st_mode) and entry.st_size == 0


class _Exists(Exception):
    """The destination appeared after the check, so a save without ``overwrite`` stops."""


class _Busy(Exception):
    """The destination is an empty reservation that a running save still holds (#1543)."""


class _Unchecked(Exception):
    """The destination is an empty file whose lock this process cannot check (#1543)."""


#: The errors of ``flock`` that mean the file system has no such locks, so a save goes
#: on without the guard (`_lock`); any other error is raised.
_NO_LOCKS = frozenset(
    code
    for code in (
        getattr(errno, name, None) for name in ("ENOLCK", "EOPNOTSUPP", "ENOTSUP", "ENOSYS")
    )
    if code is not None
)

#: How many times a forced save looks at the destination again after an entry appears
#: there between its look and its publish (`_replace_unless_reserved`).
_GUARD_ATTEMPTS = 3


def _lock(fd: int) -> bool:
    """Take an exclusive advisory lock on ``fd`` without waiting; say whether no save holds it.

    The lock is what tells a live reservation from an abandoned one: the save that made
    it holds the lock until its replace is done, and the kernel releases it when that
    process ends, however it ends. Where there are no such locks (Windows, or a file
    system that refuses them: `_NO_LOCKS`) no lock is taken and the answer is ``True``,
    as before #1543. Any other error is raised rather than read as "no locks", so a
    lock the call could not take is never mistaken for one nobody holds (Codex on
    PR #1552: on NFS, where ``flock`` is a byte-range lock, a read-only descriptor
    gets ``EBADF``).
    """
    if fcntl is None:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:  # another descriptor holds it
        return False
    except OSError as exc:
        if exc.errno in _NO_LOCKS:  # no lock support on this file system
            return True
        raise
    return True


def _open_to_lock(path: Path) -> int:
    """Open ``path`` without following a link, writable where possible, to lock it.

    Where ``flock`` is emulated with byte-range locks (NFS on Linux), an exclusive lock
    needs a descriptor open for writing. Opening for writing changes nothing in the
    file (no truncation); read-only is the fallback for a file this process may not
    write, where the lock works on a local file system.
    """
    flags = os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(path, os.O_WRONLY | flags)
    except PermissionError:
        return os.open(path, os.O_RDONLY | flags)


def _temporary(path: Path) -> tuple[int, Path]:
    """Create a unique temporary file beside ``path``, exclusively, and return it open.

    Like `tempfile.mkstemp`, but with the mode an ordinary new file gets: it asks for
    0666 and the kernel applies the process umask (and any default ACL), where
    ``mkstemp`` asks for 0600. Every route publishes this inode, so this is the mode
    of the saved composition (#1543).
    """
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
    for name in ("O_NOFOLLOW", "O_BINARY", "O_NOINHERIT"):
        flags |= getattr(os, name, 0)
    for _ in range(100):
        tmp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
        try:
            return os.open(tmp, flags, 0o666), tmp
        except FileExistsError:
            continue
    raise FileExistsError(errno.EEXIST, "no unused temporary name", os.fspath(path.parent))


# Windows ``os.rename`` never replaces an existing name (it raises FileExistsError);
# on POSIX it does, so there a file system without hard links reserves the name first.
_RENAME_REFUSES_EXISTING = os.name == "nt"


def _discard(tmp: Path) -> None:
    """Remove the temporary name after a publish; a failure here never fails the save.

    The composition is at its destination already, so an error is not reported: one
    retry runs, and a name both attempts leave is a stray dot file, never a half file.
    """
    for _ in range(2):
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            continue
        return


def _publish_new(tmp: Path, path: Path) -> bool:
    """Give the written file the name ``path``, failing if that name already exists.

    Returns once ``path`` holds the composition, and says whether ``tmp`` is still a
    name of it: only a hard link leaves one. Removing it is the caller's separate
    step, so a failure there is not a failed publish (#1523); a route that moved the
    name leaves nothing to remove, and a name another writer reuses is never touched.
    """
    try:
        os.link(tmp, path)  # exclusive: a hard link never replaces an entry
    except FileExistsError:
        raise _Exists from None
    except OSError:  # a file system without hard links
        if _RENAME_REFUSES_EXISTING:
            try:
                os.rename(tmp, path)  # atomic, and never replaces an entry
            except FileExistsError:
                raise _Exists from None
            return False
        _create_new(tmp, path)
        return False
    return True


def _create_new(tmp: Path, path: Path) -> None:
    """Reserve ``path`` with an exclusive, empty create, then replace it with ``tmp``.

    Nothing that another writer created is replaced: the exclusive create fails on an
    existing name (`_Exists`), and the replace runs only while ``path`` is still this
    call's own reservation. The text is never written in place, so a save killed at
    any point leaves either the whole composition or an empty file at ``path``, never
    a half file; ``--force`` replaces an empty file (`_is_empty_file`).

    The reservation is locked (`_lock`) from just after its create until the replace
    is done, and a forced save replaces an empty file only once it holds that lock
    itself (`_replace_unless_reserved`), so a forced save never replaces a reservation
    a running save still holds (#1543). If a forced save takes the lock first, in the
    moment between the create and the lock, this save finds its reservation gone and
    fails instead: either way one of the two saves reports the conflict. Where there
    are no advisory locks the guard is absent, and a forced save landing between the
    check and the replace below is lost to this save's replace.

    A save that fails after the reservation leaves it in place rather than remove it:
    no removal by name can rule out a file swapped in after its check, and losing
    another writer's file is worse than an empty one (#1523). A swap between the
    reservation check and the replace is the window `_write` states.
    """
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        raise _Exists from None
    try:
        if not _lock(fd):  # a forced save has it, and is replacing it now
            raise OSError(f"{path.name} is being replaced by another save")
        reserved = os.fstat(fd)
        if fcntl is None:  # no lock to hold, and Windows never replaces a file held open
            os.close(fd)
            fd = -1
        if not os.path.samestat(reserved, os.lstat(path)):
            raise OSError(f"{path.name} was replaced while the save reserved it")
        os.replace(tmp, path)  # atomic, and the entry it replaces is this reservation
    finally:
        if fd >= 0:
            os.close(fd)  # releases the lock, after the replace


def _replace_unless_reserved(tmp: Path, path: Path) -> bool:
    """Replace ``path`` with ``tmp``, unless it is a reservation a running save holds.

    An empty regular file at ``path`` is replaced only while this call holds its lock
    (`_lock`); a lock another save holds is `_Busy`, and ``path`` is left as it is. An
    empty file this process cannot open at all is `_Unchecked`, and left as well, since
    its lock cannot be checked. Anything else is replaced as before. Where ``path`` is
    absent, the publish is exclusive (`_publish_new`), so a reservation that appears
    after the look is never replaced: the next attempt looks at it through the guard
    (CodeRabbit on PR #1552).
    Windows has no such locks, and keeps no descriptor open on ``path`` (that would make
    the replace fail there).

    Returns whether ``tmp`` is still a name of the published file: only a hard-link
    publish leaves one, for the caller to remove (`_discard`).
    """
    if fcntl is None:
        os.replace(tmp, path)
        return False
    for _ in range(_GUARD_ATTEMPTS):
        try:
            fd = _open_to_lock(path)
        except FileNotFoundError:
            try:
                return _publish_new(tmp, path)
            except _Exists:  # an entry appeared after the look: guard it like any other
                continue
        except OSError:
            if _is_empty_file(path):
                # An empty file this process may neither read nor write, such as another
                # user's reservation: its lock cannot be checked, so fail closed (Codex on
                # PR #1552) rather than replace a save that may still be running.
                raise _Unchecked from None
            os.replace(tmp, path)  # a link or another entry: none to guard, as before
            return False
        try:
            held = os.fstat(fd)
            if stat.S_ISREG(held.st_mode) and held.st_size == 0 and not _lock(fd):
                raise _Busy
            os.replace(tmp, path)
        finally:
            os.close(fd)
        return False
    raise _Busy  # entries keep appearing and going: other saves are writing the name


def _write(path: Path, text: str, *, overwrite: bool) -> None:
    """Write ``text`` to ``path`` through a sibling temporary file, so no half file stays.

    Without ``overwrite`` the publish itself is exclusive, so a file that appears at
    ``path`` after the caller's check is never replaced (`_Exists`). Before the publish,
    the temporary name is checked to still be the file this call wrote, so a swapped
    entry is never published. A failed save leaves no temporary file, and no route
    writes ``path`` in place, so not even a killed save leaves a half file there; on a
    POSIX file system without hard links it may leave an empty file (`_create_new`).
    Once ``path`` holds the composition the save succeeds, whatever happens when the
    temporary name is then removed (`_discard`); only a hard link leaves that name, and
    a route that moved it removes nothing afterwards.

    Known limit: the publish resolves the temporary name again after its check, so an
    entry swapped in that window is still published. Closing it needs a publish bound
    to the descriptor (``linkat`` with ``AT_EMPTY_PATH`` on Linux), which is
    platform-specific and which the standard library does not expose (#1523).

    The saved file has the mode an ordinary new file gets under the caller's umask
    (`_temporary`). With ``overwrite``, an empty file a running save still reserves is
    never replaced (`_Busy`, `_replace_unless_reserved`).
    """
    # A unique file, created exclusively: never a fixed name that a link could point
    # elsewhere, or that a second save to the same path would share.
    fd, tmp = _temporary(path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            written = os.fstat(f.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    try:
        entry = os.lstat(tmp)
    except FileNotFoundError:
        entry = None
    if entry is None or not os.path.samestat(written, entry):
        # Not the file this call wrote: publish nothing, and leave that entry alone.
        raise OSError(f"its temporary file {tmp.name} was replaced before the save published it")
    try:
        publish = _replace_unless_reserved if overwrite else _publish_new
        linked = publish(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if linked:
        _discard(tmp)


def run_save(request: SaveCompositionRequest) -> SaveCompositionResult:
    """Freeze the series, check the record and write the file; refuse before any write.

    The file gets the mode an ordinary new file gets under the process umask. With
    ``overwrite``, an empty file is replaced like a composition (it may be what a killed
    save left), but not while a running save still reserves it: that save is writing
    the name now, so this one is refused and the destination left to it (#1543).
    """
    path = Path(request.path)
    if not Path(request.project).exists():
        raise RequestRefused(f"the project {request.project} cannot be found")
    if path.exists():
        if os.path.samefile(path, request.project):  # both exist
            raise RequestRefused(f"{request.path} is the project the composition reads")
        if not request.overwrite:
            raise RequestRefused(f"{request.path} exists; give --force to replace it")
        if not (_is_composition_file(path) or _is_empty_file(path)):
            raise RequestRefused(
                f"{request.path} is not a plot composition; only a composition file is replaced"
            )
    series = []
    try:
        for item in request.series:
            if item.lstrip().startswith("{"):
                entry = json.loads(item)
                # An item without 'include_stale' is the version-1 shape: stale fits left out.
                # One with 'color' is the version-4 shape (#1975), one with 'model' that of 10.
                keys = set(entry) if isinstance(entry, Mapping) else set()
                newest = {"model": 10, "color": 4, "include_stale": 2}
                shape = next((v for key, v in newest.items() if key in keys), 1)
                one = _series_from(entry, shape)
                if one.model is not None and one.model.fit is None:
                    fit = _fit_now(request.project, request.plot, one.model.name)
                    one = replace(one, model=replace(one.model, fit=fit))
                series.append(one)
            else:
                series.append(_preset(request.project, item))
        composition = PlotComposition(
            plot=request.plot,
            project_path=request.project,
            series=tuple(series),
            model_name=request.model,
            states=_states(request.states),
            efficiency=request.efficiency,
            settings=_settings(request.settings),
            include_rejected=request.include_rejected,
            fit=_fit_now(request.project, request.plot, request.model)
            if request.fit is None
            else _fit_from(json.loads(request.fit)),
        )
    except RequestRefused:
        raise
    except KeyError as exc:  # an unknown plot id
        raise RequestRefused(exc.args[0]) from None
    except (ValueError, TypeError, OSError) as exc:
        raise RequestRefused(str(exc)) from exc
    refusal = _rate_refusal(composition)
    if refusal is not None:
        raise RequestRefused(refusal)
    try:
        _write(path, composition.to_text(), overwrite=request.overwrite)
    except _Exists:
        raise RequestRefused(f"{request.path} exists; give --force to replace it") from None
    except _Busy:
        raise RequestRefused(
            f"{request.path} is being written by another save; try again when it is done"
        ) from None
    except _Unchecked:
        raise RequestRefused(
            f"{request.path} is an empty file that this process cannot open, so whether "
            "another save is still writing it cannot be checked; it is not replaced"
        ) from None
    except OSError as exc:
        raise CommandFailed(f"cannot write {request.path}: {exc}") from exc
    return SaveCompositionResult(path=path, composition=composition)


# --- open-composition -----------------------------------------------------------------


@dataclasses.dataclass(frozen=True, kw_only=True)
class OpenCompositionRequest(Request):
    """Read the composition file ``path`` and check each series against its project."""

    COMMAND: ClassVar[str] = "open-composition"
    VERSION: ClassVar[int] = 1
    PATH_FIELDS: ClassVar[tuple[str, ...]] = ("path",)

    path: str


@dataclasses.dataclass(frozen=True)
class OpenCompositionResult:
    """The outcome of ``open-composition``: the record, and each series that cannot be drawn.

    ``missing`` holds ``(label, reason)`` for each series whose project or molecules cannot
    be found, in layer-list order; [`found`][] is the rest, the series that can be drawn.
    ``efficiency_refusal`` says why a composition drawn in corrected E cannot be drawn in
    corrected E now, such as a correction state that no longer allows it (#1765), and is
    ``None`` for one drawn in apparent E or one that can be drawn as it was saved.
    ``rate_refusal`` is the same for one that states a rate in s⁻¹ (#941). ``refit`` says that
    the project holds another fit of the model than the one the composition was drawn with, and
    names the one of the file (#2149), and the layer when each has its own model (#2225). It is
    ``None`` when the fit is the same, when the project does not have the model, and for a file
    that does not name its fit.
    """

    path: Path
    composition: PlotComposition
    missing: tuple[tuple[str, str], ...] = ()
    efficiency_refusal: str | None = None
    rate_refusal: str | None = None
    refit: str | None = None

    @property
    def found(self) -> tuple[PlotSeries, ...]:
        """The series that can be drawn, in layer-list order."""
        gone = {label for label, _ in self.missing}
        return tuple(s for s in self.composition.series if s.label not in gone)

    def message(self) -> str:
        """One line per series that cannot be drawn, naming what is missing."""
        return "\n".join(f"{label}: {reason}" for label, reason in self.missing)

    def problem(self) -> str | None:
        """Return what cannot be drawn as it was saved, as one text, or ``None`` (#2654)."""
        said = [f"{label}: {reason}" for label, reason in self.missing]
        said += [r for r in (self.efficiency_refusal, self.rate_refusal) if r is not None]
        return "; ".join(said) or None


def _project_keys(project: str) -> frozenset[str] | str:
    """Return the molecule keys of ``project``, or the reason it cannot be read."""
    from tether.imaging.extract import read_molecules  # noqa: PLC0415

    if not Path(project).exists():
        return f"the project {project} cannot be found"
    try:
        # Every row of /molecules, with no condition filter: a saved selection can name an
        # unconditioned molecule, which a condition query leaves out.
        column = read_molecules(project)["molecule_key"]
        return frozenset(k.decode() if isinstance(k, bytes) else str(k) for k in column)
    except (OSError, ValueError, KeyError) as exc:
        return f"the project {project} cannot be read: {exc}"


def missing_series(composition: PlotComposition) -> tuple[tuple[str, str], ...]:
    """Return ``(label, reason)`` for each series that its project cannot give now (a read)."""
    keys = _project_keys(composition.project_path)
    missing: list[tuple[str, str]] = []
    for series in composition.series:
        if isinstance(keys, str):
            missing.append((series.label, keys))
            continue
        selection = series.selection
        if selection is None:
            continue
        if not selection.is_in(composition.project_path):
            missing.append(
                (series.label, f"its molecules are of the project {selection.project_path}")
            )
            continue
        absent = [k for k in selection.molecule_keys if k not in keys]
        if absent:
            shown = ", ".join(absent[:_KEYS_SHOWN])
            more = f" and {len(absent) - _KEYS_SHOWN} more" if len(absent) > _KEYS_SHOWN else ""
            missing.append(
                (
                    series.label,
                    f"{len(absent)} of its {selection.n_molecules} molecules are not in "
                    f"{composition.project_path}: {shown}{more}",
                )
            )
    return tuple(missing)


def _efficiency_refusal(composition: PlotComposition) -> str | None:
    """Say why ``composition`` cannot be drawn in the efficiency it was saved in, or ``None``.

    Apparent E needs nothing. Corrected E needs a correction state of its project that
    allows the corrected view, read now; a project that cannot be found is already named in
    ``missing``, and its correction state is not read.
    """
    if composition.efficiency != "corrected" or not Path(composition.project_path).exists():
        return None
    from tether.services.plots import _corrected_refusal  # noqa: PLC0415

    return _corrected_refusal(plot_spec(composition.plot), composition.project_path)


def _rate_refusal(composition: PlotComposition, missing: Sequence[str] = ()) -> str | None:
    """Say why ``composition`` cannot be drawn with the rate in s⁻¹ it states, or ``None`` (#941).

    One that states no unit, or rates per frame, needs nothing. A series labelled in
    ``missing`` is left out: it is named already and is not drawn.
    """
    series = [s for s in composition.series if s.label not in missing]
    if dict(composition.settings).get("rate_unit") != "s" or not series:
        return None
    return rate_refusal(
        composition.project_path,
        composition.plot,
        series,
        model_name=composition.model_name,
        include_rejected=composition.include_rejected,
    )


def read_composition(path: str | os.PathLike[str]) -> PlotComposition:
    """Read the composition file ``path``, and no project; refuse a file that is not one."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RequestRefused(f"cannot read {path}: {exc}") from exc
    try:
        return PlotComposition.from_text(text)
    except (ValueError, TypeError) as exc:
        raise RequestRefused(f"{path}: {exc}") from exc


def _refit(composition: PlotComposition) -> str | None:
    """Say that the project holds another fit than ``composition`` was drawn with (#2149)."""
    own = [(f" of layer {s.label!r}", s.model) for s in composition.series if s.model is not None]
    shared = LayerModel(composition.model_name or "", fit=composition.fit)
    said = []
    for of_layer, model in own or [("", shared)]:
        drawn = model.fit
        now = _fit_now(composition.project_path, composition.plot, model.name or None)
        if drawn is not None and now is not None and now != drawn:
            said.append(
                f"The file was saved with another fit of model {model.name}{of_layer}: "
                f"{drawn.text()}."
            )
    return " ".join(said) or None


def run_open(request: OpenCompositionRequest) -> OpenCompositionResult:
    """Read the file and name each series that cannot be drawn; refuse a file it cannot read."""
    composition = read_composition(request.path)
    missing = missing_series(composition)
    return OpenCompositionResult(
        path=Path(request.path),
        composition=composition,
        missing=missing,
        efficiency_refusal=_efficiency_refusal(composition),
        rate_refusal=_rate_refusal(composition, [label for label, _reason in missing]),
        refit=_refit(composition),
    )
