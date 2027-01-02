# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The page of the Analyze section: a plot, its layer list and its preview (#374, PRD §7.7).

[`AnalysisSection`][] is the central page of the shell's Analyze section. It holds three
things:

* the **plot** — one entry of the plot registry ([`tether.services.plots.PLOTS`][]), one for
  each of the sixteen population plot functions, with the idealization model and the states a
  model-derived plot reads;
* the **layer list** — an ordered list of named series, each a selection of molecules
  ([ADR-0124](../adr/0124-the-plot-builder-s-composition-unit-renderer-and-staleness-and-frame-time-policies.md)).
  *Add selection* offers every molecule of the project, the one-click presets (one
  selection per condition, movie or source file) and one selection per curation decision,
  category or tag (#1973); *Remove* takes the selected series out;
* the **preview** — a Matplotlib `FigureCanvasQTAgg` holding the `Figure` that
  [`compose_plot`][tether.services.plots.compose_plot] drew with the
  [`tether.analysis.plot_export`][] renderer. The preview and an export are therefore the
  same figure (ADR-0124); there is no second, pyqtgraph drawing of it. On the screen its
  background, text and axes take the colours of the window theme (ADR-0174, #1936); the
  figure itself keeps the export's colours, so a file is black on white in every theme.

Each change of the plot, the model, a state or the layer list draws the plot again, once.

**The plot chooser** (#1974). The list of plots has three groups ([`PLOT_GROUPS`][]):
population, kinetics and quality checks. Each entry shows the plot's name and one line on
what it shows ([`PLOT_DESCRIPTIONS`][]). An entry whose needs are not met also shows the
reason in the open list, for example *"Needs an idealization"*, and it can still be chosen:
the preview then says what to do. A draw asks for the reason of the current plot only, and
the others are written as the list opens, because a reason can read the idealization model.
The PRD's code of a plot, such as B2, shows only in the entry's tooltip at the Expert detail
level ([`AnalysisSection.set_detail_level`][]). The data of each entry is the registry's
``id``, which a composition stores.

**The default layer and the population line** (#1973). A project with molecules opens with
one layer, *All molecules*, so the first plot is drawn with no further action; choosing *All
molecules* from *Add selection* while that untouched default is the only layer keeps it
rather than adding a copy. Until a project records a curation rule (#1927) the default is the
population every plot reads today, and the page names it in words: the accepted and
undecided molecules, the rejected ones left out while
*Leave rejected molecules out of analysis* is on. Under the
figure, the **population line** says for each layer how many molecules it holds, which rule
made it, and how many of them the plot draws; when the plot draws fewer, it gives each count
left out with its reason — a rejected decision, no fit in the model, a stale fit, no valid
correction, or nothing this plot can use — so N never changes between plots unexplained.
Each layer row's tooltip says the same.
*Save composition…* writes the plot, its project, the layer list and the plot parameters to
a file through the ``save-composition`` service command, and *Open composition…* reads one
back through ``open-composition`` to the same layer list (#1438,
[`tether.services.compositions`][]). A series whose project or molecules cannot be found is
named under the buttons and left out of the layer list; nothing is drawn from a guess.
Each button's tooltip and status tip, and the save dialog's title, say what a composition is:
the plot, its layer list and its settings, with no data and no image (#1980).

**Plot settings and values** (#1975). Under the layer list, the settings of the current plot
([`setting_defaults`][tether.services.plots.setting_defaults]): the bins, by number or by
width, the frames a heatmap counts (or its full length; the figure says where it was cut), the
limits of each axis, counts or density, and the smoothing of the transition-density plot. The
Simple detail level shows the bins, the frames and the limits; the Expert level shows all, and
a setting that was changed shows at both ([`AnalysisSection.set_detail_level`][]). The width of
a bin shows at the Expert level only, because the number of bins already tells it. *Reset plot
settings* gives each its default back. The selected layer's name can be edited, which the
legend shows, and a color chosen for it, which each plot of
[`COLOR_PLOTS`][tether.services.plots.COLOR_PLOTS] draws it in. Each change draws the plot
again; a composition keeps them all (version 4), and an export records them. Under the figure,
the **value line** gives what is under the pointer ([`hover_text`][]): the bin and its value on
a histogram, the time and E of a heatmap's bin with its count, and the two E bins of a
transition with their count.

**A part of the plot** (#662). On each plot of
[`REGION_PLOTS`][tether.services.plots.REGION_PLOTS], a drag over the figure selects a part of
it, or the fields under the figure do, without a mouse. **Show molecules** lists
the molecules behind it, most first. A molecule of that list opens in Curate and correct, with
the frames of the part marked on its trace and a **Back to the plot** button above it, and the
listed molecules, or all others, can be added as a layer ([`PlotDrill`][]). The selection is
drawn over the preview and is not part of the figure.
**Footer** (#946). Each plot has a footer that says what it shows
([`tether.analysis.footer`][]). Under the settings, *Footer* edits the text, hides it or puts
the default back. The edited text is the plot's setting ``footer``, so *Reset plot settings*
and a composition (version 6) treat it as they treat the others. An export's provenance file
and its data tables keep the default text too.

**Error bars over replicates** (#2459, ADR-0180). A plot of
[`INTERVAL_PLOTS`][tether.services.plots.INTERVAL_PLOTS] has this check box among its settings.
On, the plot shows the interval of each value and the value of each replicate. The data decides
the level: the biological replicates of an analysis-set version, else the movies. The line under
the title names it. With too few replicates the plot is drawn without intervals, and the figure
and the status line give the reason. It is the plot's setting ``intervals``, so *Reset plot
settings* turns it off and a composition keeps it (version 9).

**Stale fits** (#375, ADR-0124). A plot that reads an idealization model leaves out each
series' molecules whose fit is stale — whose inputs changed since the fit — by default. Each
row of the layer list then carries a badge beside the series' name, *"2 stale excluded
(inputs changed since the fit)"*, so a smaller N is never unexplained. *Include stale fits in
the selected series* is the explicit opt-out, one series at a time; the row then says
*"includes 2 stale"*, and
[`PlotOutcome.export_parameters`][tether.services.plots.PlotOutcome.export_parameters] records
the choice for that series in an export's provenance. The model-Gaussian overlay over
a series with stale members is drawn with a warning above the figure: its curves are the
model's own fit, stale molecules included. A composition file keeps each series' choice
(version 2, #1482); a version-1 file opens with every series leaving its stale fits out.

**The model of the plot** (#2149). A line above the figure names the model that the plot reads,
its number of states and the time of its fit ([`AnalysisSection.model_text`][]), so the choice
that the page made after a restart shows too. When a new fit under the same name changed the
plot, the line also gives the states and the time of the fit before. A composition file keeps
the fit it was drawn with (version 8), and *Open composition…* says when the project has
another one now.

**Rejected molecules** (#643, #1962). The plots leave them out while the box **Leave rejected
molecules out of analysis** under the layer list is on ([`AnalysisSection.rejected_box`][]). The
**Idealize project** dialog has the same box, and the shell keeps the two on one choice
([`AnalysisSection.connect_include_rejected`][]). A composition file keeps the choice (version 7,
#1894): *Open composition…* draws the population the file was saved with, both boxes follow, and
the notice names the change. An older file opens with rejected molecules left out.

**Frame time** (#376, ADR-0124). A plot with a time axis or a rate takes each series' ``dt``
from the verified frame times of its movies, read with the shell's ``_movie_frame_times``
(the #911 record), never from the ``1.0`` default. A series with no verified frame time is
drawn in frames — its axis says so — with a warning above the figure; a series whose movies
have different frame times is refused with the reason. The status line names each series'
frame time, and an export's provenance records the ``dt`` and its source.

**The unit of a rate** (#941). For a plot that draws a rate the settings have **Rates in s⁻¹**.
It is on when each series has a verified frame time, and turning it off draws the rates per
frame. Without one it is off and disabled, and its tooltip, its accessible description and the
line above the figure say why, in the words of
[`rate_refusal`][tether.services.plots.rate_refusal]. The page reads the frame times on each
draw, so a frame time confirmed on the Import dock enables it when Analyze shows again.

**Apparent or corrected E** (#362). For a plot that can pool either FRET efficiency (the
FRET-efficiency histograms, [`EFFICIENCY_PLOTS`][tether.services.plots.EFFICIENCY_PLOTS]) the
page shows the **Corrected E** checkbox: the same apparent/corrected toggle as the trace
dock's, and the shell keeps the two on one side. It is off until the correction state allows
the corrected view, from CALIBRATION_APPROVED on ([`AnalysisSection.set_corrected_refusal`][]);
the figure then pools corrected E, its axis says so, and a molecule with no valid correction
is left out and counted on the plot, never pooled as apparent E. The choice writes nothing
to the project. A composition file keeps it (version 3, #1765): *Open composition…* draws
the histogram in the efficiency it was saved in, on both views, and refuses a composition
saved in corrected E while the correction state does not allow it, naming the reason.

**Apparent E** (#933, PRD §7.2). Apart from the corrected side of the FRET-efficiency
histograms (above), no plot applies the leakage factor α or γ, and each plot that draws a
value of E ([`APPARENT_E_PLOTS`][tether.services.plots.APPARENT_E_PLOTS]) shows
the apparent-E warning above the figure while a project is open, after the corrections too,
except while a FRET-efficiency histogram is drawn in corrected E (#1784). It says the
sentence of
[`apparent_e_warning`][tether.services.notices.apparent_e_warning] that the command line
prints, with a link to the corrections guide where the command line names its file, and has
**Go to corrections**, which opens Curate and correct in the shell. The warning has no close
button and keeps no setting: it shows again on every draw of such a plot that draws
apparent E.

**Disabled controls** (#1505, FR-WORKFLOW-4). In the shell, *Add selection*, *Remove* and
*Export figure…* are gated by [`TetherShell.require`][tether.gui.shell.TetherShell.require] through
[`AnalysisSection.gate_buttons`][]: with no project open each is off and its
tooltip and accessible description say so, and *Remove* is off too while no series is
selected, saying [`NO_SERIES_TEXT`][], and *Export figure…* while no figure is drawn, saying
why there is none. A section built on its own enables them itself.

When the plot cannot be drawn the preview shows why — no project, no series, no
idealization model, a state the model does not have, or the refusal of the population
function or the renderer — and never a placeholder result. A refusal that comes after the
stale fits were counted keeps each row's badge (#1485): a series whose molecules are all
stale still says why the overlay has no fresh window for it.

**A finished curation** (#1927, ADR-0171). When **Finish curation** recorded that a movie's
undecided molecules are left out or kept, each layer that holds some of them states the rule
beside its name, for example "All molecules — accepted only; 25 undecided left out", and a
layer is drawn without the undecided molecules a finish leaves out
([`undecided_rule_series`][]). The layer list itself, and so a saved composition, keeps its
molecules.

**Dwell-time states** (#1976). The dwell-time survival plot reads one state of the model,
and the page lists each state by its apparent E level, the mean the model fitted for it, as
*"E ≈ 0.35 (state 1)"*, lowest level first; choosing one draws the same curve as that state's
index did, and a composition still saves the index. Above the figure a line gives, for each
series, the number of dwells and of molecules behind the curve — the counts of
[`population_dwell_times`][tether.analysis.dwell.population_dwell_times] — and the fit's R²
where a fit is drawn. No line says whether a fit is good: the numbers are shown, and the
user judges.

**Idealize now…** (#1978). When a plot that reads a model has layers whose molecules lack a
fit, the page says so and offers **Idealize now…**, which opens *Idealize project…*, the
dialog of Curate and correct. A project with no model shows the button under the message in
place of the figure; otherwise a line above the figure counts, for each layer, the molecules
with no fit in the chosen model. A page built without ``idealize_now`` offers nothing. The
plot that asked for a fit reads the model it wrote; when another model was chosen before, a
line above the figure names both, since the change applies to every layer of the plot.

**Export figure…** (#377, FR-PLOT). The page exports the figure that it shows, through
[`export_plot`][tether.services.exports.export_plot]: a PDF, an SVG, a PNG and the provenance
file. What it writes is a copy of the figure, made before the canvas has given it the size of
the window. So the files have the size, the layout and the colors of an export whatever the
window looks like, the same figure gives the same files again, and nothing is computed twice.
[`FigureExportDialog`][] asks for the name of the files. Its box **Also save the data (CSV)**
(#1313) adds the numbers behind the figure, and it is off each time the dialog opens.

**Lazy imports.** Qt is imported in [`AnalysisSection.__init__`][] and Matplotlib's Qt
canvas on the first draw, so importing this module costs neither. Constructing an
[`AnalysisSection`][] needs a live ``QApplication``.
"""

from __future__ import annotations

import contextlib
import html
import json
import math
import os
import pickle
import re
import weakref
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from tether.gui import theme
from tether.services.base import ServiceError
from tether.services.compositions import (
    OpenCompositionRequest,
    OpenCompositionResult,
    SaveCompositionRequest,
    SaveCompositionResult,
    fit_text,
    series_text,
)
from tether.services.exports import (
    error_text,
    export_plot,
    figure_data_files,
    figure_files,
    figure_stem,
    files_left_behind,
    left_behind_text,
)
from tether.services.notices import APPARENT_E_GUIDE, apparent_e_warning
from tether.services.plots import (
    ALL_MOLECULES,
    APPARENT_E_PLOTS,
    COLOR_PLOTS,
    COMMON_STATE_PLOTS,
    EFFICIENCY_PLOTS,
    FULL_LENGTH,
    PLOTS,
    PRESET_TITLES,
    REGION_PLOTS,
    SETTING_LIMITS,
    LayerModel,
    ModelFit,
    PlotOutcome,
    PlotSeries,
    PopulationRow,
    bin_span,
    check_settings,
    compose_plot,
    condition_fits,
    footer_height,
    idealization_models,
    is_replaced_active_fit,
    layer_proposals,
    matplotlib_defaults,
    model_fit,
    new_active_fit,
    plot_region,
    plot_spec,
    population_rows,
    region_layer,
    region_molecules,
    selected_keys,
    selection_presets,
    series_color,
    setting_defaults,
    state_levels,
    value_selections,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from os import PathLike

    from matplotlib.figure import Figure
    from pyqtgraph.Qt import QtWidgets

    from tether.analysis.plot_export import PlotExportResult
    from tether.analysis.region import PlotRegion, RegionMolecule, RegionMolecules
    from tether.analysis.saved_selection import SavedSelection
    from tether.gui.trace_dock import TraceDock

__all__ = [
    "CATEGORY_TITLE",
    "DATA_CSV_TEXT",
    "DECISION_TITLE",
    "EXPORT_FIGURE_TIP",
    "EXPORT_FIGURE_TITLE",
    "GO_TO_CORRECTIONS_TEXT",
    "HOVER_IDLE",
    "IDEALIZE_NOW_TEXT",
    "NO_SERIES_TEXT",
    "OPEN_COMPOSITION_TIP",
    "PLOT_DESCRIPTIONS",
    "PLOT_GROUPS",
    "SAVE_COMPOSITION_TIP",
    "SAVE_COMPOSITION_TITLE",
    "TAG_TITLE",
    "AnalysisSection",
    "FigureExportDialog",
    "PlotDrill",
    "SeriesPopulation",
    "hover_text",
    "undecided_rule_series",
]

#: The *Add selection* submenu of one selection per curation decision (#1973).
DECISION_TITLE = "By decision"

#: The *Add selection* submenu of one selection per category (#1973).
CATEGORY_TITLE = "By category"

#: The *Add selection* submenu of one selection per tag (#1973).
TAG_TITLE = "By tag"

#: The *Add selection* submenu of each grouping of ``value_selections`` (#1973).
_VALUE_TITLES: Mapping[str, str] = MappingProxyType(
    {"decision": DECISION_TITLE, "category": CATEGORY_TITLE, "tag": TAG_TITLE}
)

#: The ``curation_label`` code of a rejected molecule (``CurationLabel.REJECT``, §7.5).
_REJECTED = -1

#: Why a plot left molecules out beyond the counts the page can name, by plot (#1973). Each
#: is the population function's own rule for its ``n_molecules``; a plot not listed uses
#: ``_NOTHING_TO_DRAW``.
_SHORTFALL_REASONS: Mapping[str, str] = MappingProxyType(
    {
        "population_apparent_e_histogram": "have no frame with a finite E",
        "population_apparent_e_histogram_ci": "have no frame with a finite E",
        "population_model_gaussian_overlay": "have no frame with a finite E",
        "population_time_signal_histogram2d": "have no finite frame",
        "population_raw_fret_cloud": "have no finite sample",
        "population_anticorrelation_events": "are shorter than the scan window",
        "population_transition_sync_histogram2d": "have no transition of the chosen kind",
        "population_transition_density": "have no transition",
        "population_dwell_times": "have no dwell in the chosen state",
        "population_transition_prob_histogram": "have no observed step out of the from-state",
        "population_state_number": "occupy no state",
    }
)

#: The reason of a shortfall a plot does not name more precisely (#1973).
_NOTHING_TO_DRAW = "give this plot nothing to draw"

#: The plots whose population function reads only the molecules the model was fitted on: a
#: molecule with no fit in the model is left out of them (the model-Gaussian overlay's
#: histogram reads every molecule, so it is not one).
_FITTED_ONLY = frozenset(
    spec.id for spec in PLOTS if spec.needs_model and spec.id != "population_model_gaussian_overlay"
)

#: The groups of the plot chooser, in order, each with its plots by ``id`` (#1974).
PLOT_GROUPS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "Population": (
            "population_apparent_e_histogram",
            "population_apparent_e_histogram_ci",
            "per_condition_apparent_e_histograms",
            "population_model_gaussian_overlay",
            "population_time_signal_histogram2d",
            "population_state_number",
        ),
        "Kinetics": (
            "population_transition_density",
            "population_dwell_times",
            "population_transition_prob_histogram",
            "population_transition_sync_histogram2d",
            "population_successive_frame_cloud",
        ),
        "Quality checks": (
            "population_cross_correlation",
            "population_anticorrelation_events",
            "population_raw_fret_cloud",
            "population_fret_cloud_alpha_shape",
            "population_fret_cloud_state_number_elbow",
        ),
    }
)

#: One line on what each plot shows, by ``id`` (#1974).
PLOT_DESCRIPTIONS: Mapping[str, str] = MappingProxyType(
    {
        "population_apparent_e_histogram": "How often each FRET efficiency occurs, over all frames",
        "population_apparent_e_histogram_ci": (
            "The histogram with a confidence band, from resampling the molecules"
        ),
        "per_condition_apparent_e_histograms": "One histogram for each condition, on the same axes",
        "population_model_gaussian_overlay": (
            "The histogram with the curve of each state of the idealization"
        ),
        "population_time_signal_histogram2d": (
            "FRET efficiency against time, all molecules together"
        ),
        "population_state_number": "How many molecules visit one state, two states and so on",
        "population_transition_density": (
            "The FRET level before each change of state against the level after it"
        ),
        "population_dwell_times": "How long the molecules stay in one state before they leave it",
        "population_transition_prob_histogram": (
            "How likely each molecule is to go from one state to another in one frame"
        ),
        "population_transition_sync_histogram2d": (
            "FRET efficiency against time, with the traces lined up at a change of state"
        ),
        "population_successive_frame_cloud": (
            "FRET efficiency in each frame against the next frame"
        ),
        "population_cross_correlation": (
            "How the donor and acceptor signals change together, at each time lag"
        ),
        "population_anticorrelation_events": (
            "When the donor and acceptor signals of each molecule move in opposite directions"
        ),
        "population_raw_fret_cloud": "The FRET efficiency of each frame against time, as points",
        "population_fret_cloud_alpha_shape": "The outline of the raw FRET cloud",
        "population_fret_cloud_state_number_elbow": (
            "A rough hint at the number of states, from clusters of the FRET efficiency"
        ),
    }
)

#: The plots of changes between states: a model of one state gives them nothing to draw.
_TWO_STATE_PLOTS = frozenset(
    {
        "population_transition_density",
        "population_transition_prob_histogram",
        "population_transition_sync_histogram2d",
    }
)

#: Why *Remove* is off while a project is open: no series of the layer list is selected.
NO_SERIES_TEXT = "Not available: no series is selected. Select a series in the layer list first."

#: Why **Corrected E** is off before the page is told a correction state (#362).
_UNREAD_STATE_TEXT = "corrected E needs an approved correction, and no correction state is known"

#: The action of the apparent-E warning (#933): it opens Curate and correct.
GO_TO_CORRECTIONS_TEXT = "Go to corrections"

#: The action of a plot whose molecules lack a fit (#1978): it opens "Idealize project…".
IDEALIZE_NOW_TEXT = "Idealize now…"

#: The tooltip of **Idealize now…** (#1978): which molecules a fit takes.
_IDEALIZE_NOW_TIP = (
    "Open Idealize project…, which fits the accepted molecules. The dialog says what the fit takes."
)

#: The box that gives each layer a model of its own (#2225), and its tooltip.
LAYER_MODELS_TEXT = "One for each layer"
_LAYER_MODELS_TIP = (
    "Each layer reads a model of its own, such as the fit of its condition alone. Tether proposes "
    "the models, and you confirm them. A state of one model is not the same state of another."
)

#: The label of the model choice: for the whole plot, and for the selected layer (#2225).
_MODEL_LABELS = {False: "Idealization model", True: "Model of the layer"}

#: The states that a plot reads of a model until a person chooses others.
_FIRST_STATES = (("state", 0), ("init_state", 0), ("final_state", 1))

#: The words of the apparent-E warning's link to the guide (``APPARENT_E_GUIDE``).
_GUIDE_LINK_TEXT = "the corrections guide"

#: The file filter of the composition dialogs.
_COMPOSITION_FILTER = "Plot composition (*.json);;All files (*)"

#: What a composition is (#1980), said where it is saved and opened: the word alone did not
#: tell whether it saves the figure, the data or the settings.
COMPOSITION_MEANING = (
    "A composition is the plot, its layer list and its settings; it holds no data and no image."
)

#: The tooltip and status tip of *Save composition…* (#1980).
SAVE_COMPOSITION_TIP = f"Save the composition to a .json file. {COMPOSITION_MEANING}"

#: The tooltip and status tip of *Open composition…* (#1980).
OPEN_COMPOSITION_TIP = f"Open a composition from a .json file. {COMPOSITION_MEANING}"

#: The title of the save dialog (#1980): it says what is saved.
SAVE_COMPOSITION_TITLE = (
    "Save composition: the plot, its layers and its settings (no data, no image)"
)

#: The tooltip and status tip of *Export figure…* (#377).
EXPORT_FIGURE_TIP = (
    "Save the figure as PDF, SVG and PNG files, with a provenance file that says what it shows."
)

#: The title of the save dialog and of the question of *Export figure…* (#377).
EXPORT_FIGURE_TITLE = "Export figure: PDF, SVG, PNG and provenance file"

#: The file filter of *Export figure…*: one name, and each file adds its ending to it. With a
#: pattern such as ``*.pdf``, the save panel of macOS adds that ending and asks its own question
#: about that one file, whatever ``DontConfirmOverwrite`` says. ``*`` adds no ending.
_FIGURE_FILTER = "One name for the PDF, SVG and PNG files (*)"

#: The box of *Export figure…* that adds the numbers behind the figure (#1313).
DATA_CSV_TEXT = "Also save the data (CSV)"

#: The tooltip of that box.
_DATA_CSV_TIP = (
    "Save the numbers that the figure shows as CSV files beside it, for a spreadsheet or for the "
    "source data of a paper."
)

#: The path length, in characters, that the dialog of *Export figure…* shows at least (#1313).
_EXPORT_PATH_CHARACTERS = 60

#: The value line under the figure while the pointer is on no value (#1975).
HOVER_IDLE = "Point to the figure to read a value."

#: The display settings that show at the Expert detail level only, unless changed (#1975).
_EXPERT_SETTINGS = frozenset({"bin_width", "density", "smooth"})

#: The words of each row of the plot settings, in the order they show (#1975).
_SETTING_LABELS = {
    "bins": "Bins",
    "bin_width": "Bin width",
    "time_bins": "Frames shown",
    "full_length": "",
    "x_range": "X axis",
    "y_range": "Y axis",
    "density": "Density",
    "smooth": "Smoothing (bins)",
    "rate_unit": "Rates",
    "intervals": "",
}

#: The words of each plot setting that is a check box.
_CHECK_WORDS = {
    "density": "Draw a density",
    "full_length": "Full length",
    "rate_unit": "Rates in s⁻¹",
    "intervals": "Error bars over replicates",
}

#: What each row of the plot settings does: its tooltip (#1975).
_SETTING_TIPS = {
    "bins": "How many bins the plot counts its values in.",
    "bin_width": "The width of one bin. It is set by changing the number of bins.",
    "time_bins": "How many frames the heatmap counts. Automatic ends it at the frame that half "
    "of the traces reach. Later frames are left out, and the figure says so.",
    "full_length": "Count every frame, to the end of the longest trace.",
    "x_range": "The lowest and the highest x the plot shows. The data stay the same.",
    "y_range": "The lowest and the highest y the plot shows. The data stay the same.",
    "density": "Draw a probability density. When it is off, the plot draws counts.",
    "smooth": "The width of the Gaussian that smooths the plot as it is drawn. The counts and "
    "an exported data table are not smoothed.",
    "rate_unit": "Draw the rates in s⁻¹ and the times in seconds. When it is off, the rates "
    "are per frame and the times are in frames.",
    "intervals": "Draw a 95% confidence interval for each value, and the value of each replicate. "
    "The replicates are the biological ones of an analysis set, else the movies. When there are "
    "too few of them, the plot says so.",
}

#: The entry of *Add selection* that opens the Analysis set dock (#935).
ANALYSIS_SET_TEXT = "Analysis set…"

#: What the *Footer* menu does: its tooltip (#946).
_FOOTER_TIP = (
    "The text under the plot. The default text follows the plot. A text of your own stays as "
    "you wrote it."
)

#: The width, in pixels, that the dialog of *Edit footer…* opens with (#946).
_FOOTER_DIALOG_WIDTH = 560

#: The box that decides whether the plots and the project fit read the rejected molecules (#643).
#: The layer list and the **Idealize project** dialog each show it, on one choice (#1962).
REJECTED_BOX_TEXT = "Leave rejected molecules out of analysis"

#: The tooltip of that box.
REJECTED_BOX_TIP = (
    "When this is on, the Analyze plots and Idealize project leave out the molecules that you "
    "rejected."
)

#: What the notice says when an opened composition changed that box, by whether the file draws
#: the rejected molecules (#1894).
_BOX_NOTICES = {
    True: f'"{REJECTED_BOX_TEXT}" is now off: this file draws rejected molecules too.',
    False: f'"{REJECTED_BOX_TEXT}" is now on: this file leaves rejected molecules out.',
}

#: What the notice says when a layer control is used with no layer selected (#1975).
_NO_LAYER_STYLE = "Select a series in the layer list to change its name or its color."

_NO_LAYERS = "Add a selection to the layer list to choose a model for it."

#: The words of each state option's spin box.
_STATE_LABELS = {"state": "State", "init_state": "From state", "final_state": "To state"}

#: The plot whose state is chosen by its E level (#1976): the dwell-time survival curve.
_DWELL_PLOT = "population_dwell_times"

#: The least height, in pixels, of the figure on the page above its footer (#946): below it,
#: the page scrolls (#662).
_LEAST_FIGURE_HEIGHT = 200

#: The least width, in pixels, of the molecule's name in the list behind a part of a plot (#662).
_LEAST_NAME_WIDTH = 70

#: The plot whose counts are of molecules by number of states, not of values in bins.
_STATE_NUMBER_PLOT = "population_state_number"

#: The tooltip of the dwell-time state chooser (#1976).
STATE_CHOICE_TIP = (
    "Each state of the idealization model by its apparent E level, the mean the model "
    "fitted for it, lowest first. The number in brackets is the state's index."
)


def _plot_list(before_open: Callable[[], None]) -> Any:
    """Build the plot choice, which calls ``before_open`` each time its list opens (#1974).

    ``before_open`` is a bound method, held weakly so that the widget keeps no closed page.
    """
    from pyqtgraph.Qt import QtWidgets

    opening = weakref.WeakMethod(before_open)

    class _PlotList(QtWidgets.QComboBox):
        def showPopup(self) -> None:  # noqa: N802 - Qt override
            write = opening()
            if write is not None:
                write()
            super().showPopup()

    return _PlotList()


def _plot_entry_delegate(view: Any, description_role: int, reason_role: int) -> Any:
    """Build the delegate of the open plot list: the name, what it shows, and its reason."""
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    from tether.gui import theme

    margin, indent = 4, 14
    state = QtWidgets.QStyle.StateFlag
    role = QtGui.QPalette.ColorRole

    class _PlotEntry(QtWidgets.QStyledItemDelegate):
        def _lines(self, index: Any) -> list[tuple[str, Any]]:
            """Each line and its palette role (``None``: caution colour); empty for a heading."""
            description = index.data(description_role)
            if not description:
                return []
            lines = [
                (index.data(QtCore.Qt.ItemDataRole.DisplayRole), role.Text),
                (description, role.PlaceholderText),
            ]
            reason = index.data(reason_role)
            return [*lines, (reason, None)] if reason else lines

        def sizeHint(self, option: Any, index: Any) -> Any:  # noqa: N802 - Qt override
            lines = self._lines(index)
            if not lines:
                return super().sizeHint(option, index)
            metrics = option.fontMetrics
            width = max(metrics.horizontalAdvance(text) for text, _ in lines)
            return QtCore.QSize(
                width + indent + 2 * margin, len(lines) * metrics.height() + 2 * margin
            )

        def paint(self, painter: Any, option: Any, index: Any) -> None:
            lines = self._lines(index)
            if not lines:
                super().paint(painter, option, index)
                return
            row = QtWidgets.QStyleOptionViewItem(option)
            self.initStyleOption(row, index)
            row.text = ""  # the style draws the background and the selection only
            view.style().drawControl(
                QtWidgets.QStyle.ControlElement.CE_ItemViewItem, row, painter, view
            )
            selected = bool(option.state & state.State_Selected)
            painter.save()
            painter.setFont(option.font)
            height = option.fontMetrics.height()
            box = option.rect.adjusted(margin + indent, margin, -margin, 0)
            for i, (text, colour) in enumerate(lines):
                if colour is None and not selected:
                    painter.setPen(QtGui.QColor(theme.current().state("caution")))
                else:
                    shown = role.HighlightedText if selected else colour
                    painter.setPen(option.palette.color(shown))
                painter.drawText(
                    QtCore.QRect(box.left(), box.top() + i * height, box.width(), height),
                    int(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter),
                    text,
                )
            painter.restore()

    return _PlotEntry(view)


def _layer_row_delegate(view: Any) -> Any:
    """Return the delegate that keeps each row of ``view`` as wide as the list (#2410).

    The list makes a row as wide as its size hint asks, and then cuts it with no ellipsis.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

    class _LayerRow(QtWidgets.QStyledItemDelegate):
        def sizeHint(self, option: Any, index: Any) -> Any:  # noqa: N802 - Qt override
            return QtCore.QSize(0, super().sizeHint(option, index).height())

    return _LayerRow(view)


def _reset_words(model: str, missing: list[int], states: Mapping[str, int]) -> str:
    """Return the message that ``model`` lacks the ``missing`` states, and the ones used now."""
    lacking = " or ".join(f"state {value}" for value in missing)
    now = ", ".join(f"{_STATE_LABELS[state]} {value}" for state, value in states.items())
    return f"{model} does not have {lacking}. The plot now uses: {now}."


def _unique(label: str, taken: set[str]) -> str:
    """``label``, or ``label (2)``, ``label (3)``… when a series already has that name."""
    if label not in taken:
        return label
    k = 2
    while f"{label} ({k})" in taken:
        k += 1
    return f"{label} ({k})"


def _same_file(a: str | PathLike[str], b: str | PathLike[str]) -> bool:
    """Say whether ``a`` and ``b`` name one file (by path when either cannot be read)."""
    import os  # noqa: PLC0415

    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(Path(a).resolve()) == os.path.normcase(Path(b).resolve())


def _n_molecules(result: Any) -> int | None:
    """Return the N of one series' result (the histogram's, under the model Gaussians), if known."""
    if isinstance(result, tuple):
        result = result[0]
    n = getattr(result, "n_molecules", None)
    return None if n is None else int(n)


def _bin_at(edges: Any, value: float) -> int | None:
    """Return the index of the bin of ``edges`` that holds ``value``, or ``None`` outside."""
    import numpy as np  # noqa: PLC0415

    if not edges[0] <= value <= edges[-1]:
        return None
    return min(int(np.searchsorted(edges, value, side="right")) - 1, len(edges) - 2)


def _bin_value(value: float, *, density: bool) -> str:
    return f"density {value:.4g}" if density else f"{value:g} count{'' if value == 1 else 's'}"


def hover_text(outcome: PlotOutcome, axes: Any, x: float, y: float) -> str | None:
    """Return what the figure of ``outcome`` shows at ``(x, y)`` of ``axes`` (#1975).

    The values are those of the results the figure was drawn from: on a histogram the bin
    under the pointer and each series' value in it, with its share of the values in range
    for a density; on a heatmap the time, the E bin and its count; on the transition-density
    plot the bins of the initial and the final E, the count, and the smoothed value that is
    drawn. Any other plot gives the position in the words of its axes. ``None`` outside the
    bins, or on axes with no data, such as a color bar.
    """
    import numpy as np  # noqa: PLC0415

    figure = outcome.figure
    if figure is None or axes is None or axes.get_label() == "<colorbar>":
        return None
    results = list(outcome.results)
    panels = [ax for ax in figure.axes if ax.get_label() != "<colorbar>"]
    if len(panels) == len(results):  # one panel for each series
        results = [results[panels.index(axes)]]
    first = results[0][1]
    if isinstance(first, tuple):  # the histogram under the model Gaussians
        results = [(label, pair[0]) for label, pair in results]
        first = results[0][1]
    if hasattr(first, "ci_low"):
        results = [(label, band.histogram) for label, band in results]
        first = results[0][1]
    if hasattr(first, "histograms"):
        results = [(c.condition_id, c.histogram) for c in first.histograms]
        if not results:
            return None
        first = results[0][1]
    counts = getattr(first, "counts", None)
    if counts is not None and np.ndim(counts) == 1 and outcome.plot_id != _STATE_NUMBER_PLOT:
        edges = first.bin_edges if hasattr(first, "bin_edges") else first.edges
        k = _bin_at(edges, x)
        if k is None:
            return None
        what = "E" if hasattr(first, "bin_edges") else "Probability"
        parts = []
        for label, h in results:
            text = f"{label}: {_bin_value(float(h.counts[k]), density=h.density)}"
            total = float(np.sum(h.counts))
            if h.density and total > 0:
                text += f" ({h.counts[k] / total:.2%} of the values in range)"
            parts.append(text)
        return f"{what} {edges[k]:.3f} to {edges[k + 1]:.3f} · " + " · ".join(parts)
    if outcome.plot_id == "population_transition_density":
        i, j = _bin_at(first.signal_edges, x), _bin_at(first.signal_edges, y)
        if i is None or j is None:
            return None
        e = first.signal_edges
        count = float(first.counts[i, j])
        words = (
            f"density {count:.4g}"
            if first.density
            else f"{count:g} transition{'' if count == 1 else 's'}"
        )
        if outcome.settings.get("smooth"):
            drawn = float(np.asarray(axes.collections[0].get_array())[j, i])
            words += f" (drawn smoothed: {drawn:.3g})"
        return f"From E {e[i]:.3f} to {e[i + 1]:.3f}, to E {e[j]:.3f} to {e[j + 1]:.3f} · {words}"
    if counts is not None and hasattr(first, "time_edges"):
        i, j = _bin_at(first.time_edges, x), _bin_at(first.signal_edges, y)
        if i is None or j is None:
            return None
        seconds = bool(outcome.frame_times) and outcome.frame_times[0].dt is not None
        # A column of the time-vs-signal heatmap starts at its frame; one of the
        # transition-synchronized heatmap is centered on it.
        synced = hasattr(first, "sync_preframe")
        at = first.time_centers[i] if synced else first.time_edges[i]
        e = first.signal_edges
        return (
            f"{'Time' if seconds else 'Frame'} {at:.4g}{' s' if seconds else ''}"
            f"{' from the transition' if synced else ''} · E {e[j]:.3f} to {e[j + 1]:.3f} · "
            f"{_bin_value(float(counts[i, j]), density=first.density)}"
        )
    names = [name.replace("$", "") for name in (axes.get_xlabel(), axes.get_ylabel())]
    return " · ".join(
        f"{name or axis} {value:.4g}" for name, axis, value in zip(names, "xy", (x, y), strict=True)
    )


def undecided_rule_series(
    project: str | PathLike[str] | None,
    series: Sequence[PlotSeries],
    *,
    include_rejected: bool = False,
) -> tuple[list[PlotSeries], dict[str, str], dict[str, frozenset[str]]]:
    """Return the series to draw under a finished curation, their rules and the left out.

    The three parts are the series to draw, each one's rule in words, and the undecided
    molecules a finish leaves out of each.

    **Finish curation** (#1927, ADR-0171) records, for each movie, whether its undecided
    molecules are left out of plots or kept. Like the choice on rejected molecules, the rule
    applies when a layer is drawn: a series that holds undecided molecules a finish leaves
    out is drawn without them, and its layer row states the rule, for example "accepted
    only; 25 undecided left out". With no finish in force that leaves out or keeps an
    undecided molecule, the series come back as they are and no row says anything. The
    stored layers never change, so a saved composition keeps the molecules it names.
    ``include_rejected`` is the opposite of **Leave rejected molecules out of analysis**: the
    words then name the rejected molecules the layer draws as well, for example "accepted and
    rejected".
    """
    from tether.services.curation_finish import layer_rules  # noqa: PLC0415

    drawn = list(series)
    if project is None or not drawn:
        return drawn, {}, {}
    # An unreadable record raises: the plot then says why it cannot be drawn, rather than
    # drawing molecules a finish leaves out without a word.
    rules = layer_rules(project, [entry.selection for entry in drawn])
    if rules is None:
        return drawn, {}, {}
    words: dict[str, str] = {}
    left_out: dict[str, frozenset[str]] = {}
    for index, (entry, (keys, rule)) in enumerate(zip(drawn, rules, strict=True)):
        if keys is not None:
            # The selection was read to find its rule: a one-shot iterable of keys is spent,
            # so every layer draws the keys read here (without those a finish leaves out).
            drawn[index] = replace(entry, selection=keys)
        if not (rule.left_out or rule.kept):
            continue
        words[entry.label] = rule.text(undecided_join=True, include_rejected=include_rejected)
        if rule.left_out:
            left_out[entry.label] = rule.left_out
    return drawn, words, left_out


def _count(n: int, word: str) -> str:
    """Return ``1 dwell``, ``6 dwells``: a count with its noun."""
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _state_text(state: int, level: float | None) -> str:
    """Return the chooser's words for one state (#1976): its E level, then its index."""
    if level is None or level != level:  # no mean, or NaN
        return f"No E level (state {state})"
    return f"E ≈ {level:.2f} (state {state})"


def _dwell_counts(outcome: PlotOutcome) -> str | None:
    """Return the line above a dwell-time figure (#1976): dwells, molecules and R².

    ``None`` for any other plot, or when nothing was drawn. The counts are the population
    function's own (``n_dwells``, ``n_molecules``), and R² is named only where the figure
    draws a fit. Nothing here grades a fit.
    """
    if outcome.plot_id != _DWELL_PLOT or not outcome.drawn:
        return None
    parts = []
    for label, result in outcome.results:
        part = (
            f"{label}: {_count(int(result.n_dwells), 'dwell')} from "
            f"{_count(int(result.n_molecules), 'molecule')}"
        )
        fit = result.fit
        if fit is not None and fit.success:
            part = f"{part}, {fit.model} exponential fit R² = {fit.r_squared:.3f}"
        else:
            part = f"{part}, no fit drawn"
        parts.append(part)
    return "; ".join(parts) or None


def _drawn_message(outcome: PlotOutcome) -> str:
    """Return the status line after a draw: the plot, then each series with its N if known.

    A series that left out stale fits, or drew them, says so beside its N (#375), and a
    series of a time plot names its frame time, or that it is in frames (#376). So does a series
    of a plot of a probability per frame, or it says that none is verified (#2669). A series whose
    error bars were asked for and not drawn gives the reason (#2459).
    """
    badges = {entry.label: entry.badge() for entry in outcome.staleness}
    units = {entry.label: entry.words() for entry in outcome.frame_times}
    unbarred = {
        entry.label: "; ".join(
            dict.fromkeys(f"no error bars: {i.reason}" for i in given if not i.drawn)
        )
        for entry, given in zip(outcome.series, outcome.intervals, strict=False)
    }
    parts = []
    for label, result in outcome.results:
        n = _n_molecules(result)
        part = label if n is None else f"{label}: {n} molecule(s)"
        for extra in (badges.get(label), units.get(label), unbarred.get(label) or None):
            if extra is not None:
                part = f"{part}, {extra}"
        parts.append(part)
    return f"{plot_spec(outcome.plot_id).title} — {'; '.join(parts)}"


def _not_drawn_message(outcome: PlotOutcome) -> str:
    """Return the status line of a plot that could not be drawn; the page has the reason (#2210)."""
    return f"{plot_spec(outcome.plot_id).title} — not drawn, and the page says why"


def _count_n(result: Any) -> int | None:
    """Return the N of one series' result as a count, or ``None`` when it reports none."""
    try:
        return _n_molecules(result)
    except (TypeError, ValueError):
        return None


_SHARED_KEY = "not offered (a molecule in it shares its key with one outside it)"


def _value_names(rows: Iterable[PopulationRow]) -> dict[str, tuple[str, ...]]:
    """Every decision, category and tag the rows carry, in the menu's order (#1973)."""
    rows = tuple(rows)
    decisions = tuple(
        name
        for code, name in ((1, "Accepted"), (0, "Undecided"), (-1, "Rejected"))
        if any(r.decision == code for r in rows)
    )
    categories = tuple(dict.fromkeys(r.category for r in rows if r.category))
    tags = tuple(dict.fromkeys(t for r in rows for t in r.tags))
    return {"decision": decisions, "category": categories, "tag": tags}


def _n_uncorrected(result: Any) -> int:
    """Return how many molecules a series' result left out for want of a valid correction.

    A result with an overlay is a tuple whose first item is the histogram, and a histogram
    with a confidence band keeps the count on the histogram it wraps (#1973).
    """
    base = result[0] if isinstance(result, tuple) else result
    if not hasattr(base, "n_uncorrected"):
        base = getattr(base, "histogram", base)
    return int(getattr(base, "n_uncorrected", 0) or 0)


@dataclass(frozen=True)
class SeriesPopulation:
    """What one layer holds and what the plot drew of it, in counts (#1973).

    ``selected`` is how many molecules the series selects in the project, of every
    decision; ``rejected`` how many of them the plot leaves out because curation rejected
    them (``0`` while rejected molecules are drawn, ``include_rejected``); ``n`` is the
    layer's population, ``selected - rejected``. ``drawn`` is the N the plot reports for
    the series, or ``None`` when no figure was drawn or the plot reports no N; ``left_out``
    holds each further count the plot left out, with its reason, and sums to ``n - drawn``.
    ``undecided_left_out`` counts the undecided molecules a finished curation leaves out of
    the layer (#1927, ADR-0171); they are not part of ``n`` either.
    """

    label: str
    selected: int
    rejected: int
    include_rejected: bool
    drawn: int | None = None
    left_out: tuple[tuple[int, str], ...] = ()
    reports_n: bool = True
    undecided_left_out: int = 0

    @property
    def n(self) -> int:
        """The layer's population: the selected molecules the plots may read."""
        return self.selected - self.rejected - self.undecided_left_out

    def layer_text(self) -> str:
        """Say what the layer holds and by which rule, in words."""
        finished = (
            f"; {self.undecided_left_out} undecided left out (curation finished)"
            if self.undecided_left_out
            else ""
        )
        if self.include_rejected:
            return f"{self.label}: {self.n} molecule(s) of every decision, rejected too{finished}"
        text = f"{self.label}: {self.n} molecule(s), accepted and undecided"
        if self.rejected:
            text += f"; {self.rejected} rejected left out"
        return text + finished

    def plot_text(self) -> str | None:
        """Say how many of the layer the plot drew and why the rest is left out, or ``None``."""
        if self.drawn is None:
            return None if self.reports_n else "the plot reports no N"
        if self.drawn >= self.n:
            return f"the plot draws all {self.drawn}"
        reasons = "; ".join(f"{count} {reason}" for count, reason in self.left_out)
        return f"the plot draws {self.drawn} of {self.n}: {reasons}"

    def text(self) -> str:
        """Return the population line of this layer: the layer, then what the plot drew."""
        plot = self.plot_text()
        return f"{self.layer_text()}." if plot is None else f"{self.layer_text()}; {plot}."


def _shortfall(
    spec_id: str, n: int, drawn: int, known: list[tuple[int, str]]
) -> tuple[tuple[int, str], ...]:
    """Return the counts left out between ``n`` and ``drawn``, each with its reason.

    ``known`` are the counts the page can name itself (no fit, a stale fit, no valid
    correction); the rest takes the plot's own rule. Counts that do not add up to the
    shortfall are not shown as if they did: the whole shortfall then takes the plot's rule.
    """
    gap = n - drawn
    if gap <= 0:
        return ()
    named = [(count, reason) for count, reason in known if count > 0]
    rest = gap - sum(count for count, _ in named)
    if rest < 0:
        named, rest = [], gap
    if rest:
        named.append((rest, _SHORTFALL_REASONS.get(spec_id, _NOTHING_TO_DRAW)))
    return tuple(named)


@cache
def _preview_canvas() -> type:
    """Return the preview's canvas class: it draws the figure in the window theme's colours.

    Only the draw on the screen passes through ``draw``. ``Figure.savefig`` renders by itself,
    so a file never takes the theme's colours (ADR-0174). A draw that is due while the preview
    is not on the screen stays due, and Matplotlib's ``paintEvent`` does it when Qt shows the
    canvas (#2259). ``drawn`` is called after each draw, when the footer has its lines (#946).

    The writing inside the axes takes no part in the layout of the preview. In a narrow window
    it is wider than the axes, and the layout then made the axes narrower to give it room, and
    again at each draw (#662).

    A draw takes no setting of a ``matplotlibrc`` file, as an export takes none (#2652).
    """
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg  # noqa: PLC0415
    from matplotlib.backends.qt_compat import _isdeleted  # noqa: PLC0415

    class PreviewCanvas(FigureCanvasQTAgg):
        def __init__(self, figure: Figure, drawn: Callable[[], object]) -> None:
            for axes in figure.axes:
                for writing in (*axes.texts, axes.get_legend()):
                    if writing is not None:
                        writing.set_in_layout(False)
            super().__init__(figure)
            self._drawn = drawn

        def draw(self) -> None:
            with matplotlib_defaults():
                with theme.figure_colors(self.figure):
                    super().draw()
                self._drawn()

        def _draw_idle(self) -> None:
            # The timer of ``draw_idle`` also fires after Qt deleted the canvas. To ask a deleted
            # canvas anything raises, and an error out of a timer's slot can crash PySide.
            if not _isdeleted(self) and self.isVisible():
                super()._draw_idle()

        def wheelEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
            event.ignore()  # the page scrolls, also under the figure

    return PreviewCanvas


@cache
def _figure_scroll() -> type:
    """Return the scroll area of the figure's column (#662).

    A small window scrolls the column, so that the selected part of a plot and its list of
    molecules leave a readable figure. ``free`` is a widget in the column that never widens the
    window: the area scrolls sideways when the window is narrower than it. ``fit`` receives the
    width that there is for the column.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

    class FigureScroll(QtWidgets.QScrollArea):
        def __init__(self, column: Any, free: Any, fit: Callable[[int], object]) -> None:
            super().__init__()
            self._free, self._fit = free, fit
            self.setWidgetResizable(True)
            self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)  # Tab goes to what is in it
            self.setWidget(column)

        def event(self, event: Any) -> bool:
            if event.type() == QtCore.QEvent.Type.LayoutRequest:
                self.follow()
            return super().event(event)

        def resizeEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
            super().resizeEvent(event)
            self._fit(self.viewport().width())

        def follow(self) -> None:
            """Take the smallest width of the column without ``free``."""
            direct = QtCore.Qt.FindChildOption.FindDirectChildrenOnly
            shown = self.widget().findChildren(QtWidgets.QWidget, options=direct)
            # New items: the collector can free one that is read from the layout (#2749).
            items = [QtWidgets.QWidgetItem(one) for one in shown if one is not self._free]
            least = max(item.minimumSize().width() for item in items)
            if least != self.minimumWidth():
                self.setMinimumWidth(least)
            self._fit(self.viewport().width())

        def show_whole(self, widget: Any) -> None:
            """Scroll until ``widget`` shows, also when it was made visible just now."""
            self.follow()
            for layout in (widget.layout(), widget.parentWidget().layout()):
                if layout is not None:
                    layout.activate()
            self.widget().layout().activate()
            # What Qt sends after a change in the column: the area takes its new height.
            QtWidgets.QApplication.sendEvent(self, QtCore.QEvent(QtCore.QEvent.Type.LayoutRequest))
            self.ensureWidgetVisible(widget, 0, 0)

    return FigureScroll


def _notice_scroll() -> Any:
    """Return the scroll area of the notice: it asks for the height of its text (#2388).

    A window with less room than that scrolls the text, by the wheel or, after Tab, the keys. So
    a long notice is not cut, and it does not make the smallest window larger. A line around the
    text shows the keyboard focus, over its edge, so that nothing moves.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

    class NoticeScroll(QtWidgets.QScrollArea):
        def __init__(self) -> None:
            super().__init__()
            self._line = QtWidgets.QFrame(self)  # plain: in the color of the text
            self._line.setFrameShape(QtWidgets.QFrame.Shape.Box)
            self._line.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._line.hide()

        def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt override)
            return max(self.widget().heightForWidth(width), self.minimumSizeHint().height())

        def minimumSizeHint(self) -> Any:  # noqa: N802 (Qt override)
            return QtCore.QSize(0, self.fontMetrics().height())

        def event(self, event: Any) -> bool:
            kinds = QtCore.QEvent.Type
            if event.type() == kinds.LayoutRequest:  # a new text
                self.verticalScrollBar().setValue(0)
                self._allow_bar()  # the area can keep its height: then no resize follows
                self.updateGeometry()
            elif event.type() == kinds.Show:  # Qt sends no request for a text of a hidden page
                QtWidgets.QApplication.postEvent(self, QtCore.QEvent(kinds.LayoutRequest))
            elif event.type() in (kinds.FocusIn, kinds.FocusOut):
                self._line.setVisible(self.hasFocus())
            return super().event(event)

        def _allow_bar(self) -> None:
            """Allow the bar only where the text does not fit without it (#2600).

            Beside the bar the text can need one more line, and Qt would then keep the bar.
            """
            fits = self.heightForWidth(self.width()) <= self.height()
            policy = QtCore.Qt.ScrollBarPolicy
            self.setVerticalScrollBarPolicy(
                policy.ScrollBarAlwaysOff if fits else policy.ScrollBarAsNeeded
            )

        def resizeEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
            self._allow_bar()
            super().resizeEvent(event)
            self._line.setGeometry(self.viewport().geometry())  # beside the bar

        def keyPressEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
            bar, keys = self.verticalScrollBar(), QtCore.Qt.Key
            ends = {keys.Key_Home: bar.minimum(), keys.Key_End: bar.maximum()}
            if event.key() in ends:  # Qt gives the area the arrow and page keys only
                bar.setValue(ends[event.key()])
            else:
                super().keyPressEvent(event)

        def follow(self, _low: int, high: int) -> None:
            """Be a stop of Tab only while there is text to scroll."""
            policy = QtCore.Qt.FocusPolicy
            self.setFocusPolicy(policy.StrongFocus if high else policy.NoFocus)

    return NoticeScroll


def _notice_label() -> Any:
    """Return the label of the notice: it breaks a word that is wider than a line (#2618).

    ``QLabel`` breaks a line between words only, so a long file name with no space was wider than
    the notice. This label lays its text out itself. Each other line breaks where ``QLabel`` breaks
    it, and the text gets no added character: a screen reader reads the name of the file.
    """
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    class NoticeLabel(QtWidgets.QLabel):
        def _laid_out(self, width: int) -> Any:
            # Qt takes a line feed in a static text as a space, but not a line separator.
            text = QtGui.QStaticText(self.text().replace("\n", "\u2028"))
            text.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            option = QtGui.QTextOption()
            option.setWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            text.setTextOption(option)
            text.setTextWidth(width)
            text.prepare(QtGui.QTransform(), self.font())
            return text

        def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt override)
            return math.ceil(self._laid_out(width).size().height())

        def minimumSizeHint(self) -> Any:  # noqa: N802 (Qt override)
            hint = super().minimumSizeHint()
            hint.setWidth(0)  # not the width of the longest word
            return hint

        def paintEvent(self, _event: Any) -> None:  # noqa: N802 (Qt override)
            text = self._laid_out(self.width())
            spare = self.height() - math.ceil(text.size().height())
            painter = QtGui.QPainter(self)
            painter.drawStaticText(0, (spare + 1) // 2, text)  # in the middle, as QLabel does
            painter.end()

    return NoticeLabel


def _link_label() -> Any:
    """Return a label that is one stop of Tab, on its link (#2621).

    ``QLabel`` takes the focus first and marks its link only at the next Tab, so the first stop
    shows nothing.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

    class LinkLabel(QtWidgets.QLabel):
        def focusInEvent(self, event: Any) -> None:  # noqa: N802 (Qt override)
            super().focusInEvent(event)
            reason = QtCore.Qt.FocusReason
            if event.reason() in (reason.TabFocusReason, reason.BacktabFocusReason):
                # Qt looks for the link from the selected text on, so nothing may be selected.
                self.setSelection(0, 0)
                self.focusNextPrevChild(event.reason() == reason.TabFocusReason)

    return LinkLabel


class FigureExportDialog:
    """The dialog of *Export figure…*: the name of the files, and whether to add the data (#1313).

    ``proposed`` is the folder and the name that it opens with. A name typed without a folder
    goes to the folder of ``proposed``. **Export** is off while there is no name, while the
    destination is itself a folder, and while its folder does not exist. The dialog writes nothing.
    """

    def __init__(self, proposed: Path, *, parent: QtWidgets.QWidget | None = None) -> None:
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        self._folder = proposed.parent
        self._dialog = QtWidgets.QDialog(parent)
        self._dialog.setWindowTitle("Export figure")
        layout = QtWidgets.QVBoxLayout(self._dialog)
        row = QtWidgets.QHBoxLayout()
        label = QtWidgets.QLabel("&Destination")
        self._destination = QtWidgets.QLineEdit(str(proposed))
        self._destination.setAccessibleName("Destination")
        label.setBuddy(self._destination)
        self._browse_button = QtWidgets.QPushButton("Browse…")
        self._browse_button.clicked.connect(self._browse)
        for widget in (label, self._destination, self._browse_button):
            row.addWidget(widget)
        layout.addLayout(row)
        self._data_box = QtWidgets.QCheckBox(DATA_CSV_TEXT)
        self._data_box.setToolTip(_DATA_CSV_TIP)
        layout.addWidget(self._data_box)
        self._files = QtWidgets.QLabel()  # short lines, which need no wrapping
        layout.addWidget(self._files)
        choices = QtWidgets.QDialogButtonBox.StandardButton
        buttons = QtWidgets.QDialogButtonBox(choices.Ok | choices.Cancel)
        self._ok = buttons.button(choices.Ok)
        self._ok.setText("Export")
        buttons.accepted.connect(self._dialog.accept)
        buttons.rejected.connect(self._dialog.reject)
        layout.addWidget(buttons)
        self._destination.textChanged.connect(self._sync)
        self._data_box.toggled.connect(self._sync)
        self._sync()
        # Wide enough for the path, and no wider than the screen (#1970).
        self._dialog.ensurePolished()
        metrics = self._destination.fontMetrics()
        texts = (self._destination.text(), "0" * _EXPORT_PATH_CHARACTERS)
        text = max(metrics.horizontalAdvance(t) for t in texts) + 2 * metrics.averageCharWidth()
        size = self._dialog.sizeHint()
        size.setWidth(size.width() + max(0, text - self._destination.sizeHint().width()))
        self._dialog.resize(size.boundedTo((parent or self._dialog).screen().availableSize()))

    @property
    def dialog(self) -> QtWidgets.QDialog:
        """The ``QDialog``."""
        return self._dialog

    @property
    def destination(self) -> QtWidgets.QLineEdit:
        """The field with the folder and the name of the files."""
        return self._destination

    @property
    def browse_button(self) -> QtWidgets.QPushButton:
        """**Browse…**, which opens the save dialog of the system."""
        return self._browse_button

    @property
    def data_box(self) -> QtWidgets.QCheckBox:
        """**Also save the data (CSV)**."""
        return self._data_box

    @property
    def files_text(self) -> str:
        """The line that says which files **Export** writes, or why it is off."""
        return self._files.text()

    @property
    def ok_button(self) -> QtWidgets.QPushButton:
        """The **Export** button."""
        return self._ok

    def path(self) -> Path | None:
        """Return the path as it was given, or ``None`` without a name.

        Its stem ([`figure_stem`][tether.services.exports.figure_stem]) is the name of the files.
        """
        text = self._destination.text().strip()
        return None if not text or text.endswith(("/", os.sep)) else self._folder / text

    def ask(self) -> tuple[Path, bool] | None:
        """Show the dialog once; return the path and whether to add the data, or ``None``."""
        try:
            path = self.path() if self._dialog.exec() else None
            return None if path is None else (path, self._data_box.isChecked())
        finally:
            self._dialog.deleteLater()

    def _sync(self) -> None:
        path = self.path()
        refusal = ""
        if path is None:
            refusal = "Give a name for the files."
        elif os.path.isdir(path):  # the files would go beside the folder, not into it
            refusal = "This is a folder. Add a name for the files."
        elif not os.path.isdir(path.parent):  # also when it cannot be read
            refusal = "This folder does not exist."
        self._ok.setEnabled(not refusal)
        if refusal:
            text = refusal
        elif self._data_box.isChecked():
            text = "Saves PDF, SVG and PNG files, a provenance file, and the data as CSV files."
        else:
            text = "Saves PDF, SVG and PNG files, and a provenance file."
        self._files.setText(text)

    def _browse(self) -> None:
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._dialog,
            EXPORT_FIGURE_TITLE,
            str(self.path() or self._folder),
            _FIGURE_FILTER,
            # The dialog knows one of the files, so the page asks one question for all of them.
            options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite,
        )
        if path:
            self._destination.setText(path)


class AnalysisSection:
    """The Analyze section's page: plot choice, layer list and one Matplotlib preview.

    ``status`` receives a one-line message after each draw (the shell's status bar).
    ``frame_times`` reads a project's verified frame time for each ``movie_id`` (``None``
    where there is none); the default is the shell's ``_movie_frame_times`` (#376).
    ``go_to_corrections`` is what **Go to corrections** on the apparent-E warning does (the
    shell opens Curate and correct, #933); without it the warning shows no such button.
    ``idealize_now`` is what **Idealize now…** does (the shell opens "Idealize project…",
    #1978); without it the page offers no fit.
    ``open_molecule`` opens a molecule, by its ``molecule_id``, in Curate and correct and
    returns the trace dock that shows it, or ``None`` when it is not listed there, and
    ``back_to_plot`` shows this page again (#662); without them the molecules behind a part of
    a plot are listed and cannot be opened.
    Use as a context manager or call [`close`][].
    """

    def __init__(
        self,
        *,
        status: Callable[[str], None] | None = None,
        frame_times: Callable[[Path], Mapping[str, float | None]] | None = None,
        go_to_corrections: Callable[[], object] | None = None,
        idealize_now: Callable[[], object] | None = None,
        open_molecule: Callable[[str], TraceDock | None] | None = None,
        back_to_plot: Callable[[], object] | None = None,
        write_unavailable: Callable[[], str | None] | None = None,
        run_write: Callable[..., bool] | None = None,
        curator: Callable[[], str] | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

        from tether.gui import about
        from tether.gui.exports import OPEN_FOLDER

        self._status = status
        self._frame_times = frame_times
        self._go_to_corrections = go_to_corrections
        self._idealize_now = idealize_now
        # The writes of the window, for the result snapshot of a version of an analysis set (#935):
        # why none can start now, how one runs, and the person it names. No export uses them yet.
        self._write_unavailable = write_unavailable
        self._run_write = run_write
        self._curator = curator
        self._open_analysis_set: Callable[[], object] | None = None
        # Whether the project was read and holds no idealization model, and how many
        # molecules of each layer have no fit in the chosen one, at the last draw (#1978).
        self._no_model = False
        self._unfitted: dict[str, int] = {}
        # The model an **Idealize now…** fit changed the plot to, and the one before (#1978).
        self._model_change: tuple[str, str] | None = None
        # By model name: the fits that the last draw of a model's plot read, the fit that each
        # model had when it was read, and the one before of a model fitted again since (#2149).
        self._drawn_fits: dict[str, ModelFit] = {}
        self._fits_read: dict[str, ModelFit] = {}
        self._refits: dict[str, ModelFit] = {}
        # Whether each layer reads a model of its own, and the model and the states of the whole
        # plot to go back to, with the model that a composition pinned (#2225).
        self._per_layer = False
        self._shared: tuple[str | None, dict[str, int], tuple[str | None] | None]
        self._shared = (None, dict(_FIRST_STATES), None)
        # By layer name: the models that a person chose or opened, for the next time that the box is
        # checked. Then the notice about the model that a new layer got: the text, the layer and
        # the model. Then the states that a new fit reset: the layer, its model with the new
        # states, the states that the message is about, and the message.
        self._own_models: dict[str, LayerModel] = {}
        self._given: tuple[str, str, str] | None = None
        self._unsaved = ""  # the notice that a save needs a model for a layer
        self._layer_resets: list[tuple[str, LayerModel, tuple[str, ...], str]] = []
        # For the states that a plot reads: the model and its number of states at the last draw
        # (``None``: not read). Then the states that a change of the model reset (#2410).
        self._states_read: dict[tuple[str, ...], tuple[str | None, int | None]] = {}
        self._state_resets: dict[tuple[str, ...], tuple[list[int], str]] = {}
        self._guide_url = about.docs_page_url(APPARENT_E_GUIDE)
        self._project: Path | None = None
        self._series: list[PlotSeries] = []
        # The words of each layer's undecided rule at the last draw (#1927).
        self._rule_words: dict[str, str] = {}
        self._rule_left_out: dict[str, frozenset[str]] = {}
        self._outcome: PlotOutcome = PlotOutcome(PLOTS[0].id, missing="")
        # The series the outcome was drawn from: the layers under a finished curation's rule.
        self._drawn_series: tuple[PlotSeries, ...] = ()
        self._canvas: Any | None = None
        # The drawn figure as the renderer left it, for an export, and the folder of the last
        # export of this project (#377).
        self._figure_copy: bytes | None = None
        self._export_folder: Path | None = None
        self._closed = False
        # The model an opened composition names (``None``: none), held until a person
        # chooses another one, so a rebuilt model list never picks a model in its place.
        self._pinned_model: tuple[str | None] | None = None
        # The shell's requirement gates of Add selection and Remove (#1505), once handed over.
        self._gates: tuple[Any, ...] = ()
        # The apparent/corrected toggle (#362): the chosen side, why the corrected view is
        # not available (None while it is), the click callbacks and the shell's gate.
        self._efficiency = "apparent"
        self._corrected_refusal: str | None = _UNREAD_STATE_TEXT
        self._efficiency_callbacks: list[Callable[[str], object]] = []
        self._efficiency_gate: Any | None = None
        # Whether to draw the rejected molecules too: the opposite of the box (#643, #1962).
        self._include_rejected = False
        self._include_rejected_callbacks: list[Callable[[bool], object]] = []
        # The default layer a project opened with (#1973) is the only layer and untouched.
        self._default_layer = False
        # What each layer holds and what the plot drew of it, after the last draw (#1973).
        self._populations: tuple[SeriesPopulation, ...] = ()
        # The E levels of the chosen model's states (#1976), with the file stamp they were
        # read at, so a refit under the same name is read again.
        self._levels_key: tuple[Any, ...] | None = None
        self._levels: list[tuple[int, float | None]] = []
        # The display settings that were changed, by plot (#1975).
        self._settings: dict[str, dict[str, Any]] = {}
        # The user's own footer of each plot that hides it, until it shows again (#946).
        self._hidden_footers: dict[str, str] = {}
        # The Expert detail level shows the plots' codes (#1974) and every setting (#1975).
        self._expert = False

        self._widget = QtWidgets.QWidget()
        self._widget.setObjectName("analysis-section")
        row = QtWidgets.QHBoxLayout(self._widget)

        controls = QtWidgets.QWidget()
        controls.setMaximumWidth(340)
        form = QtWidgets.QVBoxLayout(controls)
        # In a small window, Qt can round the rows 1 px too tall together: the margin takes it, so
        # the line of the focus around the notice stays whole (#1962).
        form.setContentsMargins(0, 0, 0, 1)

        form.addWidget(QtWidgets.QLabel("Plot"))
        self._plot_combo = _plot_list(self._sync_plot_entries)
        self._plot_combo.setObjectName("analysis-plot")
        self._plot_combo.setAccessibleName("Plot")
        # Each entry's data is its registry id; its line and its reason have their own roles.
        self._description_role = int(QtCore.Qt.ItemDataRole.UserRole) + 1
        self._reason_role = self._description_role + 1
        entries = QtGui.QStandardItemModel(self._plot_combo)
        for group, plot_ids in PLOT_GROUPS.items():
            heading = QtGui.QStandardItem(group)
            heading.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)  # a heading cannot be chosen
            font = heading.font()
            font.setBold(True)
            heading.setFont(font)
            entries.appendRow(heading)
            for plot_id in plot_ids:
                entry = QtGui.QStandardItem(plot_spec(plot_id).title)
                entry.setEditable(False)
                entry.setData(plot_id, QtCore.Qt.ItemDataRole.UserRole)
                entry.setData(PLOT_DESCRIPTIONS[plot_id], self._description_role)
                entries.appendRow(entry)
        self._plot_combo.setModel(entries)
        self._plot_combo.setCurrentIndex(self._plot_combo.findData(PLOTS[0].id))
        self._plot_combo.setMaxVisibleItems(entries.rowCount())
        plot_view = self._plot_combo.view()
        self._plot_combo.setItemDelegate(
            _plot_entry_delegate(plot_view, self._description_role, self._reason_role)
        )
        form.addWidget(self._plot_combo)

        model_row = QtWidgets.QHBoxLayout()
        self._model_label = QtWidgets.QLabel(_MODEL_LABELS[False])
        model_row.addWidget(self._model_label, 1)
        self._layer_models_box = QtWidgets.QCheckBox(LAYER_MODELS_TEXT)
        self._layer_models_box.setObjectName("analysis-layer-models")
        self._layer_models_box.setToolTip(_LAYER_MODELS_TIP)
        self._layer_models_box.setAccessibleDescription(_LAYER_MODELS_TIP)
        model_row.addWidget(self._layer_models_box)
        form.addLayout(model_row)
        self._model_combo = QtWidgets.QComboBox()
        form.addWidget(self._model_combo)

        states = QtWidgets.QFormLayout()
        self._state_boxes: dict[str, Any] = {}
        self._state_labels: dict[str, Any] = {}
        for name, words in _STATE_LABELS.items():
            box = QtWidgets.QSpinBox()
            box.setRange(0, 99)
            label = QtWidgets.QLabel(words)
            field: Any = box
            if name == "state":
                # The dwell-time plot's state is chosen by its E level (#1976); the spin box
                # stays, hidden, as the index the plot and a composition read.
                self._state_choice = QtWidgets.QComboBox()
                self._state_choice.setObjectName("analysis-state-choice")
                self._state_choice.setToolTip(STATE_CHOICE_TIP)
                self._state_choice.setAccessibleDescription(STATE_CHOICE_TIP)
                label.setBuddy(self._state_choice)
                field = QtWidgets.QWidget()
                cell = QtWidgets.QHBoxLayout(field)
                cell.setContentsMargins(0, 0, 0, 0)
                cell.addWidget(self._state_choice, 1)
                cell.addWidget(box)
                box.setVisible(False)
            states.addRow(label, field)
            self._state_boxes[name] = box
            self._state_labels[name] = label
        form.addLayout(states)

        self._efficiency_box = QtWidgets.QCheckBox("Corrected E")
        self._efficiency_box.setObjectName("analysis-corrected-e")
        self._efficiency_box.setEnabled(False)  # until a state allows the corrected view
        self._efficiency_box.setToolTip(f"Not available: {_UNREAD_STATE_TEXT}.")
        form.addWidget(self._efficiency_box)

        form.addWidget(QtWidgets.QLabel("Layers"))
        self._layers = QtWidgets.QListWidget()
        self._layers.setObjectName("analysis-layers")
        # A row that is too long ends in an ellipsis, and its tooltip has the whole text (#2410).
        self._layers.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._layers.setItemDelegate(_layer_row_delegate(self._layers))
        form.addWidget(self._layers, 1)

        buttons = QtWidgets.QHBoxLayout()
        self._add_button = QtWidgets.QToolButton()
        self._add_button.setText("Add selection")
        self._add_button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self._add_menu = QtWidgets.QMenu(self._add_button)
        self._add_button.setMenu(self._add_menu)
        buttons.addWidget(self._add_button)
        self._remove_button = QtWidgets.QPushButton("Remove")
        buttons.addWidget(self._remove_button)
        form.addLayout(buttons)
        # For all layers, so above the controls of the selected one (#1962).
        self._rejected_box = QtWidgets.QCheckBox(REJECTED_BOX_TEXT)
        self._rejected_box.setObjectName("analysis-leave-rejected-out")
        self._rejected_box.setToolTip(REJECTED_BOX_TIP)
        self._rejected_box.setChecked(True)
        form.addWidget(self._rejected_box)
        self._stale_box = QtWidgets.QCheckBox("Include stale fits in the selected series")
        self._stale_box.setObjectName("analysis-include-stale")
        self._stale_box.setToolTip(
            "Stale fits are left out by default: their inputs changed since the fit. "
            "Including them is recorded in the export's provenance."
        )
        form.addWidget(self._stale_box)
        form.addLayout(self._build_layer_style())
        form.addWidget(self._build_settings(), 1)

        files = QtWidgets.QHBoxLayout()
        self._save_button = QtWidgets.QPushButton("Save composition…")
        self._save_button.setToolTip(SAVE_COMPOSITION_TIP)
        self._save_button.setStatusTip(SAVE_COMPOSITION_TIP)
        files.addWidget(self._save_button)
        self._open_button = QtWidgets.QPushButton("Open composition…")
        self._open_button.setToolTip(OPEN_COMPOSITION_TIP)
        self._open_button.setStatusTip(OPEN_COMPOSITION_TIP)
        files.addWidget(self._open_button)
        form.addLayout(files)
        figure_files_row = QtWidgets.QHBoxLayout()
        self._export_button = QtWidgets.QPushButton("Export figure…")
        self._export_button.setObjectName("analysis-export-figure")
        self._export_button.setToolTip(EXPORT_FIGURE_TIP)
        self._export_button.setStatusTip(EXPORT_FIGURE_TIP)
        figure_files_row.addWidget(self._export_button)
        # Shown once a figure was exported, for the folder of that figure.
        self._folder_button = QtWidgets.QPushButton(OPEN_FOLDER)
        self._folder_button.setObjectName("analysis-open-export-folder")
        self._folder_button.setVisible(False)
        figure_files_row.addWidget(self._folder_button)
        form.addLayout(figure_files_row)
        self._notice = _notice_label()()
        self._notice.setObjectName("analysis-composition-notice")
        self._notice.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._notice.setWordWrap(True)
        self._notice_area = _notice_scroll()()
        self._notice_area.setObjectName("analysis-notice-scroll")
        self._notice_area.setAccessibleName("Message")
        self._notice_area.setWidgetResizable(True)
        self._notice_area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        policy = QtWidgets.QSizePolicy(*[QtWidgets.QSizePolicy.Policy.Preferred] * 2)
        policy.setHeightForWidth(True)
        self._notice_area.setSizePolicy(policy)
        self._notice_area.follow(0, 0)
        self._notice_area.verticalScrollBar().rangeChanged.connect(self._notice_area.follow)
        self._notice_area.setWidget(self._notice)
        form.addWidget(self._notice_area)
        row.addWidget(controls)

        figure_side = QtWidgets.QWidget()
        figure_column = QtWidgets.QVBoxLayout(figure_side)
        figure_column.setContentsMargins(0, 0, 0, 0)
        # The apparent-E warning (#933): above the figure, with no way to hide it for good.
        self._apparent_warning = QtWidgets.QWidget()
        self._apparent_warning.setObjectName("analysis-apparent-e-warning")
        apparent_row = QtWidgets.QHBoxLayout(self._apparent_warning)
        apparent_row.setContentsMargins(0, 0, 0, 0)
        self._apparent_label = _link_label()()
        self._apparent_label.setObjectName("analysis-apparent-e-text")
        self._apparent_label.setWordWrap(True)
        self._apparent_label.setProperty("tetherRole", "caution")
        self._apparent_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self._apparent_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextBrowserInteraction
        )
        self._apparent_label.setText(
            f"{html.escape(apparent_e_warning(''))}"
            f'<a href="{html.escape(self._guide_url, quote=True)}">{_GUIDE_LINK_TEXT}</a>.'
        )
        # The accessible name replaces the shown text for a screen reader: it carries it.
        self._apparent_label.setAccessibleName(f"Apparent-E warning: {self._apparent_text()}")
        self._apparent_label.linkActivated.connect(lambda _url: self.open_corrections_guide())
        apparent_row.addWidget(self._apparent_label, 1)
        self._go_to_button = QtWidgets.QPushButton(GO_TO_CORRECTIONS_TEXT)
        self._go_to_button.setObjectName("analysis-go-to-corrections")
        self._go_to_button.clicked.connect(lambda _c=False: self.go_to_corrections())
        apparent_row.addWidget(self._go_to_button)
        # In the row first: a button with no parent would show as a window (#2190).
        self._go_to_button.setVisible(go_to_corrections is not None)
        self._apparent_warning.setVisible(False)
        figure_column.addWidget(self._apparent_warning)
        # The model of the plot, and whether it was fitted again (#2149).
        self._model_line = QtWidgets.QLabel()
        self._model_line.setObjectName("analysis-model-line")
        self._model_line.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._model_line.setWordWrap(True)
        self._model_line.setVisible(False)
        figure_column.addWidget(self._model_line)
        # The model the plot changed to when a fit it asked for ended (#1978).
        self._model_change_label = QtWidgets.QLabel()
        self._model_change_label.setObjectName("analysis-model-change")
        self._model_change_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._model_change_label.setWordWrap(True)
        self._model_change_label.setVisible(False)
        figure_column.addWidget(self._model_change_label)
        self._stale_warning = QtWidgets.QLabel()
        self._stale_warning.setObjectName("analysis-stale-warning")
        self._stale_warning.setWordWrap(True)
        self._stale_warning.setVisible(False)
        figure_column.addWidget(self._stale_warning)
        # The dwells and molecules behind a dwell-time curve, and its R² (#1976).
        self._dwell_counts = QtWidgets.QLabel()
        self._dwell_counts.setObjectName("analysis-dwell-counts")
        self._dwell_counts.setWordWrap(True)
        self._dwell_counts.setVisible(False)
        figure_column.addWidget(self._dwell_counts)
        # The layers' molecules with no fit in the chosen model, and the way to fit them (#1978).
        self._unfitted_row = QtWidgets.QWidget()
        self._unfitted_row.setObjectName("analysis-unfitted")
        unfitted_row = QtWidgets.QHBoxLayout(self._unfitted_row)
        unfitted_row.setContentsMargins(0, 0, 0, 0)
        self._unfitted_label = QtWidgets.QLabel()
        self._unfitted_label.setObjectName("analysis-unfitted-text")
        self._unfitted_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._unfitted_label.setWordWrap(True)
        unfitted_row.addWidget(self._unfitted_label, 1)
        self._refit_button = self._make_idealize_button("analysis-idealize-unfitted")
        unfitted_row.addWidget(self._refit_button)
        self._unfitted_row.setVisible(False)
        figure_column.addWidget(self._unfitted_row)
        self._preview = QtWidgets.QStackedWidget()
        self._empty = QtWidgets.QLabel()
        self._empty.setObjectName("analysis-empty")
        self._empty.setWordWrap(True)
        self._empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        # The message in place of a figure, with **Idealize now…** under it when the project
        # has no model for the plot to read (#1978).
        self._empty_page = QtWidgets.QWidget()
        empty_column = QtWidgets.QVBoxLayout(self._empty_page)
        empty_column.addStretch(1)
        empty_column.addWidget(self._empty)
        self._first_fit_button = self._make_idealize_button("analysis-idealize-now")
        self._first_fit_button.setVisible(False)
        empty_column.addWidget(self._first_fit_button, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        empty_column.addStretch(1)
        self._preview.addWidget(self._empty_page)
        self._canvas_host = QtWidgets.QWidget()
        self._canvas_layout = QtWidgets.QVBoxLayout(self._canvas_host)
        self._canvas_layout.setContentsMargins(0, 0, 0, 0)
        # A canvas asks for the size it has now: ask for none, or the page scrolls to keep it.
        ignored = QtWidgets.QSizePolicy.Policy.Ignored
        self._canvas_host.setSizePolicy(ignored, ignored)
        self._preview.addWidget(self._canvas_host)
        self._preview.setMinimumHeight(_LEAST_FIGURE_HEIGHT)
        figure_column.addWidget(self._preview, 1)
        # The value under the pointer (#1975).
        self._hover = QtWidgets.QLabel()
        self._hover.setObjectName("analysis-hover")
        self._hover.setWordWrap(True)
        self._hover.setVisible(False)
        figure_column.addWidget(self._hover)
        # The selected part of the plot and the molecules behind it (#662).
        self._drill = PlotDrill(self, open_molecule, back_to_plot)
        figure_column.addWidget(self._drill.widget)
        # The population line (#1973): what each layer holds and what the plot drew of it.
        self._population = QtWidgets.QLabel()
        self._population.setObjectName("analysis-population")
        self._population.setWordWrap(True)
        self._population.setVisible(False)
        figure_column.addWidget(self._population)
        self._figure_scroll = _figure_scroll()(figure_side, self._drill.widget, self._drill.fit)
        self._figure_scroll.setObjectName("analysis-figure-scroll")
        row.addWidget(self._figure_scroll, 1)

        self._plot_combo.currentIndexChanged.connect(self._on_plot_changed)
        self._model_combo.currentIndexChanged.connect(self._on_model_chosen)
        for box in self._state_boxes.values():
            box.valueChanged.connect(lambda _v: self._on_state_edited())
        self._state_choice.currentIndexChanged.connect(self._on_state_chosen)
        self._remove_button.clicked.connect(self.remove_selected)
        self._save_button.clicked.connect(lambda _c=False: self._ask_save())
        self._open_button.clicked.connect(lambda _c=False: self._ask_open())
        self._export_button.clicked.connect(lambda _c=False: self._ask_export())
        self._folder_button.clicked.connect(lambda _c=False: self._open_export_folder())
        self._layer_models_box.clicked.connect(self._on_layer_models_clicked)
        self._layers.currentRowChanged.connect(lambda _r: self._load_layer_model())
        self._layers.currentRowChanged.connect(lambda _r: self._sync_buttons())
        self._layers.currentRowChanged.connect(lambda _r: self._drill.on_layer_selected())
        self._rejected_box.toggled.connect(self._on_rejected_toggled)
        self._stale_box.clicked.connect(self._on_stale_clicked)
        self._efficiency_box.toggled.connect(self._on_efficiency_toggled)
        self._add_menu.aboutToShow.connect(self._rebuild_add_menu)

        self._sync_plot_controls()
        self._rebuild_add_menu()
        self.refresh()
        theme.subscribe(self._on_theme_changed)

    def _build_layer_style(self) -> Any:
        """Build the row that names and colors the selected layer (#1975)."""
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        row = QtWidgets.QHBoxLayout()
        self._label_edit = QtWidgets.QLineEdit()
        self._label_edit.setObjectName("analysis-layer-label")
        self._label_edit.setPlaceholderText("Name of the selected layer")
        self._label_edit.setAccessibleName("Name of the selected layer")
        self._label_edit.setToolTip("The name of the selected layer. The legend shows it.")
        self._label_edit.editingFinished.connect(self._on_label_edited)
        row.addWidget(self._label_edit, 1)
        self._color_button = QtWidgets.QToolButton()
        self._color_button.setObjectName("analysis-layer-color")
        self._color_button.setText("Color")
        self._color_button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QtWidgets.QMenu(self._color_button)
        menu.addAction("Choose color…").triggered.connect(lambda _c=False: self._ask_color())
        menu.addAction("Automatic color").triggered.connect(
            lambda _c=False: self._color_selected(None)
        )
        self._color_button.setMenu(menu)
        row.addWidget(self._color_button)
        return row

    def _build_settings(self) -> Any:
        """Build the settings of the plot: a row for each, and the button that resets them."""
        from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

        self._settings_area = QtWidgets.QScrollArea()
        self._settings_area.setObjectName("analysis-settings")
        self._settings_area.setAccessibleName("Plot settings")
        self._settings_area.setWidgetResizable(True)
        self._settings_area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._settings_area.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        inner = QtWidgets.QWidget()
        self._settings_form = QtWidgets.QFormLayout(inner)
        self._settings_form.setContentsMargins(0, 0, 0, 0)
        self._setting_fields: dict[str, Any] = {}
        self._setting_rows: dict[str, Any] = {}

        def spin(name: str, kind: Any, low: float, high: float, words: str) -> Any:
            box = kind()
            box.setRange(low, high)
            box.setKeyboardTracking(False)
            if kind is QtWidgets.QDoubleSpinBox:
                box.setDecimals(4)
                box.setStepType(QtWidgets.QAbstractSpinBox.StepType.AdaptiveDecimalStepType)
            box.setMinimumWidth(60)
            box.setAccessibleName(words)
            box.setToolTip(_SETTING_TIPS[name])
            box.valueChanged.connect(lambda _v, n=name: self._on_setting_edited(n))
            return box

        whole, real = QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox
        for name, words in _SETTING_LABELS.items():
            if name.endswith("_range"):
                field = QtWidgets.QWidget()
                pair = QtWidgets.QHBoxLayout(field)
                pair.setContentsMargins(0, 0, 0, 0)
                boxes = [spin(name, real, -1e9, 1e9, f"{words}, {end}") for end in ("low", "high")]
                pair.addWidget(boxes[0], 1)
                pair.addWidget(QtWidgets.QLabel("to"))
                pair.addWidget(boxes[1], 1)
                self._setting_fields[name] = tuple(boxes)
            elif name in _CHECK_WORDS:
                field = self._setting_fields[name] = QtWidgets.QCheckBox(_CHECK_WORDS[name])
                field.setToolTip(_SETTING_TIPS[name])
                field.toggled.connect(lambda _c, n=name: self._on_setting_edited(n))
            else:
                kind = real if name in ("bin_width", "smooth") else whole
                low = {"bins": 1, "bin_width": 0.0001}.get(name, 0)
                field = spin(name, kind, low, SETTING_LIMITS.get(name, 1e9), words)
                self._setting_fields[name] = field
            self._setting_rows[name] = field
            self._settings_form.addRow(words, field)
        self._setting_fields["smooth"].setSpecialValueText("Off")
        self._reset_button = QtWidgets.QPushButton("Reset plot settings")
        self._reset_button.setObjectName("analysis-reset-settings")
        self._reset_button.setToolTip("Give each setting of this plot its default again.")
        self._reset_button.clicked.connect(lambda _c=False: self.reset_settings())
        self._settings_form.addRow("Footer", self._build_footer_menu())
        self._settings_form.addRow(self._reset_button)
        self._settings_area.setWidget(inner)
        # A click on Footer would give this area the focus.
        self._settings_area.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
        return self._settings_area

    def _build_footer_menu(self) -> QtWidgets.QToolButton:
        """Build the menu that edits the figure's footer, hides it or restores it (#946)."""
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        self._footer_button = QtWidgets.QToolButton()
        self._footer_button.setObjectName("analysis-footer")
        self._footer_button.setAccessibleName("Footer")
        self._footer_button.setToolTip(_FOOTER_TIP)
        self._footer_button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QtWidgets.QMenu(self._footer_button)
        menu.addAction("Edit footer…").triggered.connect(lambda _c=False: self.edit_footer())
        self._show_footer = menu.addAction("Show footer")
        self._show_footer.setCheckable(True)
        self._show_footer.triggered.connect(lambda checked: self.show_footer(checked))
        menu.addAction("Default footer").triggered.connect(
            lambda _c=False: self.set_setting("footer", None)
        )
        self._footer_button.setMenu(menu)
        return self._footer_button

    def _make_idealize_button(self, name: str) -> QtWidgets.QPushButton:
        """Build an **Idealize now…** button (#1978)."""
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        button = QtWidgets.QPushButton(IDEALIZE_NOW_TEXT)
        button.setObjectName(name)
        button.setToolTip(_IDEALIZE_NOW_TIP)
        button.clicked.connect(lambda _c=False: self.idealize_now())
        return button

    # --- accessors -----------------------------------------------------------

    @property
    def widget(self) -> QtWidgets.QWidget:
        """The page widget the shell puts in the Analyze section."""
        return self._widget

    @property
    def plot_combo(self) -> QtWidgets.QComboBox:
        """The plot choice: a heading per group, and one item per registry entry (#1974).

        An entry's data is the registry's ``id``; a heading has none and cannot be chosen.
        """
        return self._plot_combo

    def plot_needs(self, plot_id: str) -> str | None:
        """Return why the plot ``plot_id`` has nothing to draw yet, or ``None`` (#1974).

        The reason the open plot list shows under the entry: no open project, or, for a plot
        that reads an idealization, none in the project, none chosen, or one of a single
        state for a plot of the changes between states. The last one reads the model.
        """
        if self._project is None:
            return "Needs an open project"
        if not plot_spec(plot_id).needs_model:
            return None
        if self._model_combo.count() == 0:
            return "Needs an idealization"
        names = self._models_read()
        if not names or None in names:
            return "Needs an idealization model, and none is chosen"
        if plot_id in COMMON_STATE_PLOTS and len(names) > 1:
            return "Needs one model for all layers"
        if plot_id in _TWO_STATE_PLOTS and any(len(self._state_levels(n)) == 1 for n in names):
            return "Needs an idealization with two states or more"
        return None

    def set_detail_level(self, level: str) -> None:
        """Follow the detail level: ``"expert"`` shows more than the other levels.

        It shows the PRD code of each plot in its tooltip (#1974), and every display setting
        in place of the common ones (#1975).
        """
        self._expert = level == "expert"
        if not self._closed:
            self._sync_plot_tip()
            self._sync_settings()

    @property
    def model_combo(self) -> QtWidgets.QComboBox:
        """The idealization model a model-derived plot reads."""
        return self._model_combo

    @property
    def state_boxes(self) -> dict[str, Any]:
        """The state spin boxes, by option name (``state``, ``init_state``, ``final_state``)."""
        return dict(self._state_boxes)

    @property
    def state_choice(self) -> QtWidgets.QComboBox:
        """The dwell-time plot's state, by E level, lowest first (#1976).

        Each item's text is the state's apparent E level and index, *"E ≈ 0.35 (state 1)"*,
        and its data the index; choosing one sets ``state_boxes["state"]``.
        """
        return self._state_choice

    @property
    def dwell_counts_text(self) -> str | None:
        """The line above a dwell-time figure: dwells, molecules and R², or ``None`` (#1976)."""
        return None if self._dwell_counts.isHidden() else self._dwell_counts.text()

    @property
    def layers(self) -> QtWidgets.QListWidget:
        """The layer list: one row per series, in drawing order."""
        return self._layers

    @property
    def add_button(self) -> QtWidgets.QToolButton:
        """*Add selection*: opens [`add_menu`][]; disabled while no project is open."""
        return self._add_button

    @property
    def add_menu(self) -> QtWidgets.QMenu:
        """The *Add selection* menu: every molecule, then the presets by grouping."""
        return self._add_menu

    @property
    def remove_button(self) -> QtWidgets.QPushButton:
        """Removes the selected series from the layer list; off while none is selected."""
        return self._remove_button

    @property
    def rejected_box(self) -> QtWidgets.QCheckBox:
        """**Leave rejected molecules out of analysis**: on by default (#643, #1962).

        It is about all layers and about the project fit. The **Idealize project** dialog has
        the same box, and the shell keeps the two on one choice.
        """
        return self._rejected_box

    @property
    def stale_box(self) -> QtWidgets.QCheckBox:
        """*Include stale fits in the selected series*: the per-series opt-out (#375).

        Shown for a plot that reads a model, and checked when the selected series draws its
        stale fits. It stays enabled (no disabled control without a declared requirement,
        #898): with no series selected, a click changes nothing and says to select one.
        """
        return self._stale_box

    @property
    def efficiency_box(self) -> QtWidgets.QCheckBox:
        """**Corrected E**, the apparent/corrected toggle (#362).

        Shown for a plot of [`EFFICIENCY_PLOTS`][tether.services.plots.EFFICIENCY_PLOTS];
        checked while the corrected side is chosen and available.
        """
        return self._efficiency_box

    @property
    def efficiency_preference(self) -> str:
        """The chosen side of the apparent/corrected toggle, available or not (#362)."""
        return self._efficiency

    @property
    def corrected_refusal(self) -> str | None:
        """Why the corrected view is not available, or ``None`` while it is (#362)."""
        return self._corrected_refusal

    @property
    def efficiency(self) -> str:
        """The FRET efficiency the current plot is drawn in: ``apparent`` or ``corrected``.

        ``corrected`` while the corrected side is chosen, the correction state allows it,
        and the plot can pool corrected E (#362).
        """
        if (
            self._efficiency == "corrected"
            and self._corrected_refusal is None
            and self.plot_id in EFFICIENCY_PLOTS
        ):
            return "corrected"
        return "apparent"

    @property
    def stale_warning_text(self) -> str | None:
        """The warning above the figure (the overlay over stale fits), or ``None``."""
        return self._stale_warning.text() if self._outcome.warnings else None

    @property
    def apparent_e_warning_text(self) -> str | None:
        """The apparent-E warning's text while it shows (#933), or ``None``.

        It shows while a project is open and the plot draws values of E
        ([`APPARENT_E_PLOTS`][tether.services.plots.APPARENT_E_PLOTS]), whether or not a
        figure could be drawn, except while the plot is drawn in corrected E
        ([`efficiency`][]; #1784).
        """
        return self._apparent_text() if self._shows_apparent_e() else None

    @property
    def go_to_corrections_button(self) -> QtWidgets.QPushButton:
        """**Go to corrections** on the apparent-E warning; shown when the page has its action."""
        return self._go_to_button

    @property
    def corrections_guide_url(self) -> str:
        """The published page of the corrections guide that the apparent-E warning links to."""
        return self._guide_url

    @property
    def save_button(self) -> QtWidgets.QPushButton:
        """*Save composition…*: without a project or a series it says which is missing."""
        return self._save_button

    @property
    def open_button(self) -> QtWidgets.QPushButton:
        """*Open composition…*: reads a composition file back to the layer list."""
        return self._open_button

    @property
    def export_button(self) -> QtWidgets.QPushButton:
        """*Export figure…*: off, with the reason, while no figure is drawn (#377)."""
        return self._export_button

    @property
    def open_folder_button(self) -> QtWidgets.QPushButton:
        """*Open folder*: hidden until a figure of the open project was exported (#377)."""
        return self._folder_button

    @property
    def notice_text(self) -> str:
        """What the last save, open or export said: the file, or what was left out or refused."""
        return self._notice.text()

    @property
    def project(self) -> Path | None:
        """The project the plots read, or ``None``."""
        return self._project

    @property
    def plot_id(self) -> str:
        """The ``id`` of the current plot (the population function's name)."""
        return str(self._plot_combo.currentData())

    @property
    def layer_models_box(self) -> QtWidgets.QCheckBox:
        """The box **One for each layer**: each layer reads a model of its own (#2225)."""
        return self._layer_models_box

    @property
    def model_name(self) -> str | None:
        """The chosen idealization model, or ``None`` when the project has none.

        When each layer has a model of its own (#2225), it is the one of the selected layer.
        """
        name = self._model_combo.currentText()
        return name or None

    @property
    def series(self) -> tuple[PlotSeries, ...]:
        """The layer list's series, in drawing order."""
        return tuple(self._series)

    @property
    def series_labels(self) -> list[str]:
        """The name of each series, in drawing order."""
        return [s.label for s in self._series]

    @property
    def outcome(self) -> PlotOutcome:
        """What the last draw made: a figure, or the reason there is none."""
        return self._outcome

    @property
    def figure(self) -> Figure | None:
        """The `Figure` on the preview canvas — the one an export writes — or ``None``.

        It has the export's colours; the canvas lends it the theme's while it draws.
        """
        return self._outcome.figure

    @property
    def canvas(self) -> Any | None:
        """The `FigureCanvasQTAgg` of the preview, or ``None`` while no figure shows."""
        return self._canvas

    @property
    def empty_text(self) -> str | None:
        """The text that shows in place of a figure, or ``None`` while a figure shows."""
        return None if self._outcome.drawn else self._empty.text()

    @property
    def idealize_button(self) -> QtWidgets.QPushButton | None:
        """The **Idealize now…** button that shows, or ``None`` while none does (#1978)."""
        if not self._first_fit_button.isHidden():
            return self._first_fit_button
        return None if self._unfitted_row.isHidden() else self._refit_button

    @property
    def unfitted_text(self) -> str | None:
        """The line that counts each layer's molecules with no fit, or ``None`` (#1978)."""
        return None if self._unfitted_row.isHidden() else self._unfitted_label.text()

    @property
    def model_text(self) -> str | None:
        """The line that names the plot's model and its fit, or ``None`` with no model (#2149)."""
        return None if self._model_line.isHidden() else self._model_line.text()

    @property
    def model_change_text(self) -> str | None:
        """The line that names the plot's new model and the one before, or ``None`` (#1978)."""
        shown = not self._model_change_label.isHidden()
        return self._model_change_label.text() if shown else None

    @property
    def populations(self) -> tuple[SeriesPopulation, ...]:
        """What each layer holds and what the last draw drew of it, in layer order (#1973)."""
        return self._populations

    @property
    def population_text(self) -> str | None:
        """The population line under the figure, or ``None`` while it does not show (#1973)."""
        return self._population.text() or None

    def scroll_to(self, widget: Any) -> None:
        """Scroll the figure's column, in a small window, until ``widget`` shows."""
        self._figure_scroll.show_whole(widget)

    @property
    def drill(self) -> PlotDrill:
        """The selected part of the plot and the molecules behind it (#662)."""
        return self._drill

    @property
    def drawn_series(self) -> tuple[PlotSeries, ...]:
        """The series the outcome was drawn from, in layer order.

        They are the layers, but for the undecided molecules a finished curation leaves out.
        """
        return self._drawn_series

    @property
    def hover_text(self) -> str:
        """The value line under the figure: what is under the pointer, or how to read it."""
        return "" if self._hover.isHidden() else self._hover.text()

    @property
    def settings(self) -> dict[str, Any]:
        """The display settings of the current plot that were changed from their defaults."""
        return dict(self._settings.get(self.plot_id, {}))

    @property
    def setting_fields(self) -> dict[str, Any]:
        """The control of each display setting, by name; a range has a low and a high box."""
        return dict(self._setting_fields)

    @property
    def shown_settings(self) -> list[str]:
        """The names of the settings that show for the plot at this detail level."""
        if self._settings_area.isHidden():
            return []
        return [n for n, f in self._setting_rows.items() if self._settings_form.isRowVisible(f)]

    @property
    def footer_button(self) -> QtWidgets.QToolButton:
        """The footer's menu: *Edit footer…*, *Show footer* and *Default footer* (#946)."""
        return self._footer_button

    @property
    def label_edit(self) -> QtWidgets.QLineEdit:
        """The name of the selected layer, as the legend shows it."""
        return self._label_edit

    @property
    def color_button(self) -> QtWidgets.QToolButton:
        """The color menu of the selected layer: *Choose color…* and *Automatic color*."""
        return self._color_button

    # --- the display settings (#1975) ----------------------------------------

    def set_setting(self, name: str, value: Any | None) -> PlotOutcome:
        """Draw the current plot with the setting ``name`` at ``value``, and return the draw.

        ``None`` gives the setting its default again. Raises `ValueError` for a setting the
        plot does not take, or a value it cannot have
        ([`check_settings`][tether.services.plots.check_settings]).
        """
        chosen = self.settings
        chosen.pop(name, None)
        if value is not None:
            chosen.update(check_settings(self.plot_id, {name: value}))
            if chosen[name] == setting_defaults(self.plot_id)[name]:
                del chosen[name]
        self._settings[self.plot_id] = chosen
        if name == "footer" and value != "":
            self._hidden_footers.pop(self.plot_id, None)
        return self.refresh()

    def reset_settings(self) -> PlotOutcome:
        """Give each display setting of the current plot its default, and draw it again."""
        self._settings.pop(self.plot_id, None)
        self._hidden_footers.pop(self.plot_id, None)
        return self.refresh()

    def edit_footer(self) -> PlotOutcome | None:
        """Ask for the text of the footer, and draw it (#946); ``None`` when it was cancelled.

        The dialog starts from the text on the figure, or from the one that was hidden. An
        empty text hides the footer, and the default text makes it follow the plot again.
        """
        default = self._outcome.footer
        shown = self.settings.get("footer") or self._hidden_footers.get(self.plot_id) or default
        text = self._ask_footer(shown)
        if text is None:
            return None
        text = text.strip()
        try:
            return self.set_setting("footer", None if text == default else text)
        except ValueError as exc:
            self._notice.setText(f"The footer was not changed: {exc}.")
            return None

    def _ask_footer(self, text: str) -> str | None:
        """Show ``text`` in a dialog, in whole lines, and return the edited text, if any."""
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        dialog = QtWidgets.QInputDialog(self._widget)
        dialog.setWindowTitle("Edit footer")
        dialog.setLabelText("The text under the plot:")
        dialog.setOption(QtWidgets.QInputDialog.InputDialogOption.UsePlainTextEditForTextInput)
        dialog.setTextValue(text)
        # Qt wraps no line here, and a footer is one long line.
        field = dialog.findChild(QtWidgets.QPlainTextEdit)
        field.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth)
        dialog.resize(_FOOTER_DIALOG_WIDTH, dialog.sizeHint().height())
        try:
            accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
            return dialog.textValue() if accepted else None
        finally:
            dialog.deleteLater()

    def show_footer(self, shown: bool) -> PlotOutcome:
        """Show or hide the footer of the plot (#946). Your own text comes back with it."""
        if shown:
            return self.set_setting("footer", self._hidden_footers.get(self.plot_id))
        own = self.settings.get("footer")
        if own:
            self._hidden_footers[self.plot_id] = own
        return self.set_setting("footer", "")

    def _on_setting_edited(self, name: str) -> None:
        """Set what a control was changed to; say in the notice why a value is refused."""
        field = self._setting_fields[name]
        value: Any
        if name == "bin_width":
            low, high = bin_span(self.plot_id) or (0.0, 1.0)
            name = "bins"
            value = min(max(1, round((high - low) / field.value())), int(SETTING_LIMITS["bins"]))
        elif name.endswith("_range"):
            # The side that was not edited keeps its exact limit: its box shows it rounded.
            limits = self._drawn_limits(name)
            value = tuple(
                kept if box.value() == round(kept, box.decimals()) else box.value()
                for box, kept in zip(field, limits, strict=True)
            )
        elif name in ("density", "intervals"):
            value = field.isChecked()
        elif name == "rate_unit":
            value = "s" if field.isChecked() else "frame"
        elif name == "full_length":
            name, value = "time_bins", FULL_LENGTH if field.isChecked() else None
        else:
            value = field.value() or (0.0 if name == "smooth" else None)
        try:
            self.set_setting(name, value)
        except ValueError:
            self._notice.setText("The low limit of an axis must be less than its high limit.")
            self._sync_settings()

    def _drawn_limits(self, name: str) -> tuple[float, float]:
        """Return the limits of the axis of ``name``: those chosen, else those drawn."""
        chosen = self.settings.get(name)
        if chosen is not None:
            return chosen
        if self.figure is None:
            return (0.0, 1.0)
        low, high = getattr(self.figure.axes[0], f"get_{name[0]}lim")()
        return (float(low), float(high))

    def _sync_settings(self) -> None:
        """Show the settings the plot takes at this detail level, each with its value."""
        ready = self._project is not None and bool(self._series)
        self._settings_area.setVisible(ready)
        if not ready:
            return
        chosen = self.settings
        footer = chosen.get("footer")
        self._footer_button.setText(
            "Default" if footer is None else "Your text" if footer else "Hidden"
        )
        self._show_footer.setChecked(footer != "")
        values = {**setting_defaults(self.plot_id), **self._outcome.settings, **chosen}
        span = bin_span(self.plot_id)
        if span is not None:
            values["bin_width"] = (span[1] - span[0]) / values["bins"]
        if "time_bins" in values:
            values["full_length"] = chosen.get("time_bins") == FULL_LENGTH
        for name, field in self._setting_fields.items():
            # "bin_width" is never in ``chosen``: a change of the bins shows in the Bins row,
            # and a row that came up under it would push the axis limits down (#2150).
            self._settings_form.setRowVisible(
                self._setting_rows[name],
                name in values and (self._expert or name not in _EXPERT_SETTINGS or name in chosen),
            )
            if name not in values:
                continue
            boxes = field if isinstance(field, tuple) else (field,)
            shown = self._drawn_limits(name) if len(boxes) == 2 else (values[name],)
            for box, value in zip(boxes, shown, strict=True):
                blocker = box.blockSignals(True)
                if name in ("density", "full_length", "intervals"):
                    box.setChecked(value)
                elif name == "rate_unit":
                    box.setChecked(value == "s" and self._outcome.rate_refusal is None)
                elif name == "time_bins":
                    # Zero stands for a length the traces give; the text says which, and how long.
                    word = "Full length" if value == FULL_LENGTH else "Automatic"
                    drawn = self._outcome.settings.get(name)
                    box.setSpecialValueText(f"{word} ({drawn})" if drawn else word)
                    box.setValue(chosen[name] if type(chosen.get(name)) is int else 0)
                else:
                    box.setValue(value)
                box.blockSignals(blocker)

    def set_label(self, index: int, label: str) -> PlotSeries:
        """Name the series at ``index`` ``label``, draw again, and return it (#1975).

        The legend, the layer list and an export use the name. Raises `ValueError` for an
        empty name; one that another series has gets `` (2)``, as a new series does.
        """
        others = {s.label for k, s in enumerate(self._series) if k != index}
        named = replace(self._series[index], label=_unique(label.strip(), others))
        own = self._own_models.pop(self._series[index].label, None)
        if own is not None:
            self._own_models[named.label] = own
        return self._restyle(index, named)

    def set_color(self, index: int, color: str | None) -> PlotSeries:
        """Draw the series at ``index`` in the ``#rrggbb`` ``color``, and return it (#1975).

        ``None`` gives it the automatic color again. A plot that is not one of
        [`COLOR_PLOTS`][tether.services.plots.COLOR_PLOTS] keeps its own colors.
        """
        return self._restyle(index, replace(self._series[index], color=color))

    def _restyle(self, index: int, series: PlotSeries) -> PlotSeries:
        self._default_layer = False
        self._series[index] = series
        self.refresh()
        return series

    def _on_label_edited(self) -> None:
        row = self._layers.currentRow()
        text = self._label_edit.text().strip()
        if not 0 <= row < len(self._series):
            if text:
                self._notice.setText(_NO_LAYER_STYLE)
        elif text and text != self._series[row].label:
            self.set_label(row, text)
            return
        self._sync_buttons()

    def _color_selected(self, color: str | None) -> None:
        row = self._layers.currentRow()
        if 0 <= row < len(self._series):
            self.set_color(row, color)
        else:
            self._notice.setText(_NO_LAYER_STYLE)

    def _ask_color(self) -> None:
        from pyqtgraph.Qt import QtGui, QtWidgets  # noqa: PLC0415

        row = self._layers.currentRow()
        if not 0 <= row < len(self._series):
            self._notice.setText(_NO_LAYER_STYLE)
            return
        series = self._series[row]
        drawn = series_color(self.plot_id, row, len(self._series))
        chosen = QtWidgets.QColorDialog.getColor(
            QtGui.QColor(series.color or drawn),
            self._widget,
            f"Color of {series.label}",
        )
        if chosen.isValid():
            self.set_color(row, chosen.name())

    # --- the project, the plot and the layer list ----------------------------

    def gate_buttons(self, require: Callable[..., Any]) -> None:
        """Hand *Add selection*, *Remove*, *Export figure…* and **Rates in s⁻¹** to the gates.

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require] (#1505).
        Each needs an open project (FR-WORKFLOW-4). *Remove* also needs a selected series, whose
        reason is [`NO_SERIES_TEXT`][], *Export figure…* a drawn figure, and **Rates in s⁻¹** a
        verified frame time (#941). From then on the gates own their enabled state, tooltip and
        accessible description.
        """
        from tether.gui.requirements import PROJECT_OPEN

        self._gates = (
            require(self._add_button, PROJECT_OPEN),
            require(self._remove_button, PROJECT_OPEN, rule=self._remove_rule),
            require(self._export_button, PROJECT_OPEN, rule=self._export_rule),
            require(self._setting_fields["rate_unit"], PROJECT_OPEN, rule=self._rate_rule),
        )

    def gate_efficiency(self, require: Callable[..., Any]) -> Any:
        """Hand **Corrected E** to the shell's requirement gate and return it (#362).

        ``require`` is [`TetherShell.require`][tether.gui.shell.TetherShell.require]. The
        checkbox needs an open project, then a correction state that allows the corrected
        view, whose reason is [`corrected_refusal`][]. From then on the gate owns its enabled
        state, tooltip and accessible description.
        """
        from tether.gui.requirements import PROJECT_OPEN

        # The gate restores the tooltip the box had when it was installed, so drop the
        # build-time "Not available" text: an enabled box then says nothing, and the rule
        # still gives the reason while it is off (#1771).
        self._efficiency_box.setToolTip("")
        self._efficiency_gate = require(
            self._efficiency_box, PROJECT_OPEN, rule=self._efficiency_rule
        )
        return self._efficiency_gate

    def _efficiency_rule(self) -> str | None:
        refusal = self._corrected_refusal
        return None if refusal is None else f"Not available: {refusal}."

    def set_efficiency(self, efficiency: str) -> None:
        """Choose the side of the apparent/corrected toggle and draw again (#362).

        A call, not a click: the efficiency callbacks are not told. ``"corrected"`` while the
        corrected view is not available is kept as the choice and takes effect once
        [`set_corrected_refusal`][] allows it. Raises `ValueError` for any other value.
        """
        if efficiency not in ("apparent", "corrected"):
            raise ValueError(f"efficiency must be 'apparent' or 'corrected', got {efficiency!r}")
        if efficiency == self._efficiency:
            return
        self._efficiency = efficiency
        self._sync_efficiency_box()
        self.refresh(announce=False)

    @property
    def include_rejected(self) -> bool:
        """Whether the plot draws the molecules that curation rejected too (#643)."""
        return self._include_rejected

    def set_include_rejected(self, include: bool) -> None:
        """Draw the rejected molecules too, or leave them out, and draw again (#643).

        A call, not a click: [`rejected_box`][] follows, and the callbacks of
        [`connect_include_rejected`][] are not told. ``False`` is the default of every
        population function (PRD §7.5). What the notice said about the box after an open is no
        longer true then, so it goes away (#1894).
        """
        include = bool(include)
        if include == self._include_rejected:
            return
        self._include_rejected = include
        self._sync_rejected_box()
        for sentence in _BOX_NOTICES.values():
            self._notice.setText(self._notice.text().replace(f"\n{sentence}", ""))
        self.refresh(announce=False)

    def connect_include_rejected(self, callback: Callable[[bool], object]) -> None:
        """Call ``callback(include)`` each time this page changes the choice (#1894, #1962).

        A click on [`rejected_box`][] and an opened composition change it here.
        [`set_include_rejected`][] calls nothing, so the shell can keep the box of the
        **Idealize project** dialog on the same choice without a loop.
        """
        self._include_rejected_callbacks.append(callback)

    def _on_rejected_toggled(self, checked: bool) -> None:
        include = not checked
        self.set_include_rejected(include)
        for callback in list(self._include_rejected_callbacks):
            callback(include)

    def _sync_rejected_box(self) -> None:
        """Check the box while the rejected molecules are left out."""
        blocker = self._rejected_box.blockSignals(True)
        self._rejected_box.setChecked(not self._include_rejected)
        self._rejected_box.blockSignals(blocker)

    def set_corrected_refusal(self, refusal: str | None) -> None:
        """Say whether the correction state allows the corrected view (#362).

        ``None`` means it does, from CALIBRATION_APPROVED on; otherwise ``refusal`` is the
        reason, **Corrected E** is off and unchecked, and the plots pool apparent E. The
        chosen side is kept. A change of what the plot draws draws it again.
        """
        before = self.efficiency
        self._corrected_refusal = refusal
        if self._efficiency_gate is not None:
            self._efficiency_gate.recheck()
        else:
            self._efficiency_box.setEnabled(refusal is None)
            self._efficiency_box.setToolTip("" if refusal is None else f"Not available: {refusal}.")
        self._sync_efficiency_box()
        if self.efficiency != before:
            self.refresh(announce=False)

    def connect_efficiency(self, callback: Callable[[str], object]) -> None:
        """Call ``callback(efficiency)`` each time a click on **Corrected E** changes the side.

        [`set_efficiency`][] calls nothing, so the shell can keep the trace dock on the same
        side without a loop.
        """
        self._efficiency_callbacks.append(callback)

    def _on_efficiency_toggled(self, checked: bool) -> None:
        efficiency = "corrected" if checked else "apparent"
        if efficiency == self._efficiency:
            return
        self.set_efficiency(efficiency)
        for callback in list(self._efficiency_callbacks):
            callback(efficiency)

    def _sync_efficiency_box(self) -> None:
        """Check **Corrected E** while the corrected side is chosen and available."""
        checked = self._efficiency == "corrected" and self._corrected_refusal is None
        blocker = self._efficiency_box.blockSignals(True)
        self._efficiency_box.setChecked(checked)
        self._efficiency_box.blockSignals(blocker)

    def _export_rule(self) -> str | None:
        """Why *Export figure…* is off while a project is open: what the plot misses, if any."""
        return None if self._outcome.drawn else f"Not available: {self._outcome.missing}"

    def _rate_rule(self) -> str | None:
        """Why **Rates in s⁻¹** is off while a project is open, or ``None`` (#941)."""
        return self._outcome.rate_refusal

    def _remove_rule(self) -> str | None:
        """Why *Remove* is off while a project is open, or ``None`` when a series is selected."""
        return None if 0 <= self._layers.currentRow() < len(self._series) else NO_SERIES_TEXT

    def set_project(self, project: str | PathLike[str] | None) -> None:
        """Read plots from ``project`` (``None``: no project) and start its layer list.

        The series of another project are taken out: a saved selection names no molecule
        outside its own project (ADR-0124), so keeping them would draw empty series. A
        project with molecules then holds one default layer, *All molecules*, and the
        current plot is drawn over it with no further action (#1973). The draw puts no
        summary in the status bar: opening a project keeps its own message there. The model
        selected is the one a new page selects for the project, whatever was open before.
        The line under the composition buttons is emptied: it told of the project before.
        """
        self._project = None if project is None else Path(project)
        self._set_per_layer(False)
        self._own_models.clear()
        self._pinned_model = None
        self._model_change = None
        self._series.clear()
        self._layers.clear()
        self._settings.clear()
        self._export_folder = None
        self._folder_button.setVisible(False)
        self._hidden_footers.clear()
        self._default_layer = False
        if self._project is not None and self._has_molecules():
            self._series.append(PlotSeries(ALL_MOLECULES, None))
            self._layers.addItem(ALL_MOLECULES)
            self._layers.setCurrentRow(0)
            self._default_layer = True
        # The models of the project before it must not decide which one is selected (#2209).
        blocker = self._model_combo.blockSignals(True)
        self._model_combo.clear()
        self._model_combo.blockSignals(blocker)
        self._reload_models(reset_states=True)
        self._rebuild_add_menu()
        self._drill.reset()
        self.refresh(announce=False)
        # Last: a limit still being typed is read when the draw hides its box, and a refusal
        # of it is about the project before (#2319).
        self._notice.clear()

    def _has_molecules(self) -> bool:
        """Whether the open project has at least one molecule (an unreadable one has none)."""
        try:
            return bool(population_rows(self._project)) if self._project is not None else False
        except Exception:  # noqa: BLE001 - an unreadable project gets no default layer
            return False

    def set_plot(self, plot_id: str) -> None:
        """Choose the plot ``plot_id``; raise `KeyError` for a name not in the registry."""
        plot_spec(plot_id)
        self._plot_combo.setCurrentIndex(self._plot_combo.findData(plot_id))

    def set_model(self, model_name: str) -> None:
        """Choose the idealization model ``model_name``; raise `KeyError` if it is not one.

        The model choices are read from the project again first, so a model a fit wrote
        since the last draw can be chosen (#1971). When each layer has a model of its own, the
        layers of the condition that the model was fitted for take it. With no such layer, the
        line above the figure says that no layer uses it (#2225).
        """
        if not self._per_layer:
            self._choose_model(model_name)
            return
        self.read_new_fit(model_name)
        of = {name: c for c, names in condition_fits(self._project).items() for name in names}
        proposals = layer_proposals(self._project, self._series)
        for row, (s, proposal) in enumerate(zip(self._series, proposals, strict=True)):
            reads = s.model is not None and s.model.name == model_name
            if model_name in of and proposal.condition_id == of[model_name] and not reads:
                self._own_models.pop(s.label, None)
                self._series[row] = replace(s, model=LayerModel(model_name, _FIRST_STATES))
        self.refresh()

    def read_new_fit(self, model_name: str) -> None:
        """Choose ``model_name``, the model that a fit from **Idealize now…** wrote (#1978).

        When it replaces another model, the next draw names both above the figure, until
        another model is chosen. When it is a new fit of the same model, the next draw says that
        (#2149). When each layer has a model of its own, no layer changes: the next draw says that
        the model can be chosen (#2225). The caller queues that draw. Raises `KeyError` as
        [`set_model`][] does.
        """
        if self._per_layer:
            self._reload_models(reset_states=False)
            if self._model_combo.findText(model_name) < 0:
                raise KeyError(f"the project has no idealization model {model_name!r}")
            self._model_change = (model_name, "")
            return
        previous = self.model_name
        self._choose_model(model_name, draw=False)
        if previous is not None and previous != model_name:
            self._model_change = (model_name, previous)

    def _choose_model(self, model_name: str, *, draw: bool = True) -> None:
        """Choose ``model_name`` from the project's models, and draw unless told not to."""
        self._reload_models(reset_states=False)
        index = self._model_combo.findText(model_name)
        if index < 0:
            raise KeyError(f"the project has no idealization model {model_name!r}")
        self._pinned_model = None
        blocker = self._model_combo.blockSignals(not draw)
        self._model_combo.setCurrentIndex(index)
        self._model_combo.blockSignals(blocker)

    # --- a model for each layer (#2225) ---------------------------------------

    def use_layer_models(self, models: Sequence[LayerModel | str | None]) -> PlotOutcome:
        """Let each layer read its own model, ``models`` in the order of the layers, and draw.

        A layer with ``None`` has no model until a person chooses one. One with only the name of
        its model starts with the first states. The model choice and the states then are those of
        the selected layer.
        """
        chosen = [LayerModel(m, _FIRST_STATES) if isinstance(m, str) else m for m in models]
        self._series = [replace(s, model=m) for s, m in zip(self._series, chosen, strict=True)]
        self._default_layer = False
        if not self._per_layer:
            self._keep_shared()
        self._set_per_layer(True)
        for name in {m.name for m in chosen if m is not None}:
            self._reset_layer_states(name)  # one chosen before can have been fitted again
        if self._layers.currentRow() < 0:
            self._layers.setCurrentRow(0)
        return self.refresh()

    def use_one_model(self) -> PlotOutcome:
        """Let all layers read one model again, the one of the plot before, and draw.

        The page keeps the models that a person chose for the next time.
        """
        self._series = [replace(series, model=None) for series in self._series]
        self._set_per_layer(False)
        return self.refresh()

    def _keep_shared(self) -> None:
        """Keep the model and the states of the whole plot, to go back to."""
        states = {n: b.value() for n, b in self._state_boxes.items()}
        self._shared = (self.model_name, states, self._pinned_model)

    def _set_per_layer(self, per_layer: bool) -> None:
        """Take one form or the other; the shared model and its states come back with theirs."""
        was, self._per_layer = self._per_layer, per_layer
        self._layer_models_box.setChecked(per_layer)
        self._model_label.setText(_MODEL_LABELS[per_layer])
        self._pinned_model = None
        if per_layer != was:
            self._model_change = None  # its words are those of the form before
        if per_layer or not was:
            return
        name, states, self._pinned_model = self._shared
        if self._pinned_model is None and name is not None and self._project is not None:
            # Another active fit can have taken its place in the meantime.
            with contextlib.suppress(Exception):  # an unreadable project lists no model
                if is_replaced_active_fit(self._project, name):
                    self._pinned_model = (name,)
        self._reload_models(reset_states=False)
        self._show_model(name, states)
        for control in (self._model_combo, self._state_choice, *self._state_boxes.values()):
            control.setEnabled(True)

    def _show_model(self, name: str | None, states: Mapping[str, int]) -> None:
        """Put a model and its states in their controls, with no draw; ``None`` shows no model."""
        blocker = self._model_combo.blockSignals(True)
        self._model_combo.setCurrentIndex(-1 if name is None else self._model_combo.findText(name))
        self._model_combo.blockSignals(blocker)
        self._show_states(states)

    def _show_states(self, states: Mapping[str, int]) -> None:
        """Put ``states`` in the state boxes, with no draw."""
        for name, value in states.items():
            blocker = self._state_boxes[name].blockSignals(True)
            self._state_boxes[name].setValue(value)
            self._state_boxes[name].blockSignals(blocker)

    def _models_read(self) -> list[str | None]:
        """Return each different model that the layers read, or the one of the whole plot."""
        if not self._per_layer:
            return [] if self.model_name is None else [self.model_name]
        return list(dict.fromkeys(s.model.name if s.model else None for s in self._series))

    def _load_layer_model(self) -> None:
        """Show the model and the states of the selected layer, when each layer has its own."""
        if not self._per_layer:
            return
        row = self._layers.currentRow()
        selected = 0 <= row < len(self._series)
        model = self._series[row].model if selected else None
        if model is None:
            self._show_model(None, dict(_FIRST_STATES))
        else:
            self._show_model(model.name, dict(model.states))
        self._model_combo.setEnabled(selected)
        for control in (self._state_choice, *self._state_boxes.values()):
            control.setEnabled(model is not None)
        self._sync_state_choice()

    def _on_state_edited(self) -> None:
        """Draw the chosen state; it is the selected layer's when each layer has its own model."""
        row = self._layers.currentRow()
        if self._per_layer and 0 <= row < len(self._series):
            series = self._series[row]
            if series.model is not None:
                states = tuple((name, box.value()) for name, box in self._state_boxes.items())
                self._keep_own(row, replace(series.model, states=states))
        self.refresh()

    def _keep_own(self, row: int, model: LayerModel) -> None:
        """Give the layer at ``row`` the ``model`` that a person chose, and remember it."""
        self._own_models[self._series[row].label] = model
        self._series[row] = replace(self._series[row], model=model)

    def _on_layer_models_clicked(self, checked: bool) -> None:
        """Propose a model for each layer and take them when confirmed, or go back to one."""
        if not checked:
            self.use_one_model()
            return
        self._layer_models_box.setChecked(False)  # until the person confirms
        if self._project is None or not self._series:
            self._notice.setText(_NO_LAYERS)
            return
        try:
            proposals = layer_proposals(self._project, self._series)
            known = idealization_models(self._project, conditions=True)
            known += [  # a layer keeps an active fit that another one replaced (#939)
                model.name
                for model in self._own_models.values()
                if model.name not in known
                and is_replaced_active_fit(self._project, model.name, conditions=True)
            ]
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, show the cause
            self._notice.setText(f"Tether cannot read the fits of the conditions: {exc}")
            return
        models: list[LayerModel | None] = []
        lines = []
        question, accept = "Use the fit of each condition for its layer?", "OK"
        for series, of in zip(self._series, proposals, strict=True):
            model = None if of.model is None else LayerModel(of.model, _FIRST_STATES)
            kept = self._own_models.get(series.label)
            if kept is not None and kept.name in known and kept != model:
                question, said = "Use these models for the layers?", f"{kept.name}, as before"
                if model is not None and model.name == kept.name:
                    said = f"{kept.name}, with the states chosen before"
                elif model is not None:
                    said += f". The fit of its condition is {model.name}."
                model = kept
            elif model is not None:
                said = model.name
            elif of.n_conditions > 1:
                said = "it holds more than one condition. Choose a model for it."
            else:
                said = "no fit of its condition alone. Choose a model for it."
            shown = of.condition or ""
            name = f" ({shown})" if shown.casefold() not in series.label.casefold() else ""
            lines.append(f"{series.label}{name}: {said}")
            models.append(model)
        if not any(models):
            question = "Tether has no model to propose. Choose a model for each layer yourself?"
            accept = "Choose models"
        lines.append("\nState 0 of one fit is not state 0 of another.")
        if self._ask_layer_models(question, "\n".join(lines), accept):
            self.use_layer_models(models)

    def _ask_layer_models(self, question: str, proposal: str, accept: str) -> bool:
        """Show the proposed model of each layer; return whether the person takes them."""
        from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

        box = QtWidgets.QMessageBox(self._widget)
        box.setWindowTitle("A model for each layer")
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setText(question)
        box.setInformativeText(proposal)
        buttons = QtWidgets.QMessageBox.StandardButton
        box.setStandardButtons(buttons.Ok | buttons.Cancel)
        box.button(buttons.Ok).setText(accept)
        box.setDefaultButton(buttons.Ok)
        return box.exec() == buttons.Ok

    def add_series(self, series: PlotSeries) -> PlotSeries:
        """Add ``series`` at the end of the layer list, draw again, and return it.

        A label that another series already has gets `` (2)``, `` (3)``… so every series
        keeps a distinct name on the figure and in the export. *All molecules* added while
        the project's untouched default layer is the only layer is that layer: it is
        selected and drawn again, and returned, rather than added a second time (#1973).
        """
        if self._default_layer and series == self._series[0]:
            self._default_layer = False
            self._layers.setCurrentRow(0)
            self.refresh()
            return self._series[0]
        added = self._append(series)
        self.refresh()
        return added

    def _append(self, series: PlotSeries) -> PlotSeries:
        """Put ``series`` at the end of the layer list, with a name of its own, and no draw."""
        self._default_layer = False
        label = _unique(series.label, {s.label for s in self._series})
        added = replace(series, label=label, model=series.model if self._per_layer else None)
        if self._notice.text() == _NO_LAYERS:
            self._notice.clear()
        if self._per_layer and added.model is None and self._project is not None:
            with contextlib.suppress(Exception):  # else the plot says that it has no model
                [proposal] = layer_proposals(self._project, [added])
                if proposal.model is not None:
                    added = replace(added, model=LayerModel(proposal.model, _FIRST_STATES))
                    said = f"Layer {label} reads model {proposal.model}, the fit of its condition."
                    self._given = (said, label, proposal.model)
                    self._notice.setText(said)
        self._series.append(added)
        self._layers.addItem(label)
        self._layers.setCurrentRow(len(self._series) - 1)
        return added

    def add_layers(self, series: Sequence[PlotSeries]) -> None:
        """Add each of ``series``, from a version of an analysis set, and draw once (#935).

        They take the place of the untouched default layer, which a project opens with: a figure
        of one version has its layers only.
        """
        if self._default_layer and series:
            self._default_layer = False
            self._series.clear()
            self._layers.clear()
        for entry in series:
            self._append(entry)
        self.refresh()

    def connect_analysis_set(self, callback: Callable[[], object]) -> None:
        """Offer **Analysis set…** in *Add selection*, which calls ``callback`` (#935)."""
        self._open_analysis_set = callback
        self._rebuild_add_menu()

    def remove_series(self, index: int) -> PlotSeries:
        """Take the series at ``index`` out of the layer list, draw again, and return it."""
        self._default_layer = False
        removed = self._series.pop(index)
        self._own_models.pop(removed.label, None)
        self._layers.takeItem(index)
        self.refresh()
        return removed

    def set_include_stale(self, index: int, include: bool) -> PlotSeries:
        """Draw the series at ``index`` with (``True``) or without its stale fits, and return it.

        The opt-out of #375: the default leaves a series' stale fits out, and keeping them
        is a choice of that one series, which an export's provenance records.
        """
        changed = replace(self._series[index], include_stale=bool(include))
        self._default_layer = False
        self._series[index] = changed
        self.refresh()
        return changed

    def remove_selected(self) -> PlotSeries | None:
        """Take the selected series out (the *Remove* button); ``None`` when none is selected."""
        row = self._layers.currentRow()
        if not 0 <= row < len(self._series):
            return None
        return self.remove_series(row)

    # --- saving and opening a composition ------------------------------------

    def save_composition(self, path: str | PathLike[str]) -> SaveCompositionResult | None:
        """Write the current composition to ``path`` (``save-composition``), replacing it.

        Returns the result, or ``None`` when the command refused or failed; the notice
        under the buttons says which.
        """
        from tether.services import run  # noqa: PLC0415

        if self._project is None:
            self._notice.setText("Open a project to save a composition.")
            return None
        if not self._series:
            self._notice.setText("Add a selection to the layer list to save a composition.")
            return None
        if self._refuse_without_models():
            return None
        spec = plot_spec(self.plot_id)
        # The draw of a newly chosen model can still be queued: then the command reads its fit.
        own = self._per_layer and spec.needs_model
        name = self.model_name if spec.needs_model and not own else None
        drawn = None if name is None else self._drawn_fits.get(name)
        request = SaveCompositionRequest(
            path=str(path),
            project=str(self._project),
            plot=spec.id,
            series=tuple(
                series_text(replace(s, model=self._saved_model(s.model, spec.states)))
                for s in self._series
            ),
            model=name,
            states=() if own else tuple(f"{n}={self._state_boxes[n].value()}" for n in spec.states),
            overwrite=True,
            efficiency=self.efficiency,
            settings=tuple(f"{k}={json.dumps(v)}" for k, v in self.settings.items()),
            include_rejected=self._include_rejected,
            fit=None if drawn is None else fit_text(drawn),
        )
        try:
            result: SaveCompositionResult = run(request)
        except ServiceError as exc:
            self._notice.setText(f"The composition was not saved: {exc}")
            return None
        self._notice.setText(f"Saved the composition to {result.path.name}.")
        return result

    def _without_models(self) -> str:
        """Return which layers need a model before a save, in a sentence; empty for none."""
        if not self._per_layer or not plot_spec(self.plot_id).needs_model:
            return ""
        lacking = ", ".join(s.label for s in self._series if s.model is None)
        if not lacking:
            return ""
        return f"Choose a model for {lacking} to save a composition with one model for each layer."

    def _refuse_without_models(self) -> bool:
        """Say which layers need a model; without it the file would have one model for all."""
        self._unsaved = self._without_models()
        if self._unsaved:
            self._notice.setText(self._unsaved)
        return bool(self._unsaved)

    def _saved_model(self, model: LayerModel | None, options: Sequence[str]) -> LayerModel | None:
        """Return a layer's model as a file keeps it: the states the plot reads, and the fit."""
        if model is None or not plot_spec(self.plot_id).needs_model:
            return None
        states = tuple((name, value) for name, value in model.states if name in options)
        return LayerModel(model.name, states, self._drawn_fits.get(model.name))

    def open_composition(self, path: str | PathLike[str]) -> OpenCompositionResult | None:
        """Read ``path`` (``open-composition``) and show its plot and layer list.

        The layer list is replaced by the series of the file, in their order and with their
        names. A series whose project or molecules cannot be found is left out and named
        in the notice; a composition of a project other than the open one changes nothing.
        A FRET-efficiency histogram is drawn in the efficiency the file keeps (#1765), and
        the efficiency callbacks are told, so the trace dock follows; a composition saved in
        corrected E is refused, with the reason, while corrected E is not available
        ([`corrected_refusal`][], or the correction state the command read), as is one that
        states a rate in s⁻¹ while that is not available (#941). A plot that
        pools apparent E only leaves the choice as it is.
        Rejected molecules are drawn or left out as the file says (#1894): [`rejected_box`][]
        follows, and the callbacks of [`connect_include_rejected`][] are told, so the box of the
        **Idealize project** dialog does too. The notice names that change, because the box
        decides the project fit too.
        When the model was fitted again since the file was saved, the plot reads the fit that the
        project has now, and the notice names the one of the file (#2149).
        A file with a model for each layer ticks [`layer_models_box`][] and selects the first
        layer (#2225).
        Returns the result, or ``None`` when the file was refused.
        """
        from tether.gui.corrected_review import refusal_words  # noqa: PLC0415
        from tether.services import run  # noqa: PLC0415

        try:
            result: OpenCompositionResult = run(OpenCompositionRequest(path=str(path)))
        except ServiceError as exc:
            self._notice.setText(f"The composition was not opened: {exc}")
            return None
        composition = result.composition
        if self._project is None or not _same_file(self._project, composition.project_path):
            lines = [
                f"{Path(path).name} reads the project {composition.project_path}; "
                "open that project first.",
            ]
            if result.missing:
                lines.append(result.message())
            self._notice.setText("\n".join(lines))
            return result
        too_large = [
            f"{name} {value}"
            for name, value in (
                *composition.states,
                *(state for s in composition.series if s.model for state in s.model.states),
            )
            if value > self._state_boxes[name].maximum()
        ]
        if too_large:
            # The spin box would clamp the value and draw another state: refuse instead.
            self._notice.setText(
                f"{Path(path).name} was not opened: the section cannot show {', '.join(too_large)}."
            )
            return None
        # Drawing a corrected composition in apparent E would show another figure than the
        # one saved, so it is refused: by the state the command read, or the section's own.
        # The same holds for one that states a rate in s⁻¹ (#941). The command names the
        # correction state; the window gives it in words (#2388).
        refusal = refusal_words(result.efficiency_refusal) or result.rate_refusal
        if refusal is not None:
            self._notice.setText(f"{Path(path).name} was not opened: {refusal}")
            return None
        if composition.efficiency == "corrected" and self._corrected_refusal is not None:
            self._notice.setText(
                f"{Path(path).name} was not opened: it is drawn in corrected E, and corrected "
                f"E is not available: {self._corrected_refusal}."
            )
            return None
        lines = [f"Opened {Path(path).name}."]
        lines.extend(f"Left out {label}: {reason}" for label, reason in result.missing)
        if result.refit is not None:
            lines.append(result.refit)
        spec = plot_spec(composition.plot)
        per_layer = any(s.model is not None for s in composition.series)
        if per_layer and not self._per_layer:
            self._keep_shared()
        self._set_per_layer(per_layer)
        # The fit of the file is told of above: the layer reads the one that the project has.
        self._series = []
        for s in result.found:
            if s.model is not None:
                states = dict(_FIRST_STATES) | dict(s.model.states)
                s = replace(s, model=LayerModel(s.model.name, tuple(states.items())))  # noqa: PLW2901
            self._series.append(s)
        self._own_models = {s.label: s.model for s in self._series if s.model is not None}
        blocked = [self._plot_combo, self._model_combo, *self._state_boxes.values()]
        previous = [w.blockSignals(True) for w in blocked]
        try:
            self._plot_combo.setCurrentIndex(self._plot_combo.findData(spec.id))
            self._sync_plot_controls()
            # A composition that names no model draws none: never the model left chosen.
            name = composition.model_name
            self._pinned_model = (name,) if spec.needs_model and not per_layer else None
            self._reload_models(reset_states=True)
            self._model_change = None  # the file chose the model of this plot
            lines.extend(
                f"The project has no idealization model {s.model.name!r} of layer {s.label!r}."
                for s in self._series
                if s.model is not None and self._model_combo.findText(s.model.name) < 0
            )
            if spec.needs_model and not per_layer:
                index = -1 if name is None else self._model_combo.findText(name)
                self._model_combo.setCurrentIndex(index)
                if name is not None and index < 0:
                    lines.append(
                        f"The project has no idealization model {composition.model_name!r}."
                    )
            for name, value in composition.states:
                self._state_boxes[name].setValue(value)
            for s in result.found:
                if s.model is not None and s.model.fit is not None:
                    with contextlib.suppress(Exception):  # the plot says why it cannot be read
                        if model_fit(self._project, s.model.name) != s.model.fit:
                            self._reset_layer_states(s.model.name)
        finally:
            for widget, was in zip(blocked, previous, strict=True):
                widget.blockSignals(was)
        self._settings[spec.id] = dict(composition.settings)
        self._hidden_footers.pop(spec.id, None)
        self._default_layer = False
        self._layers.clear()
        self._layers.addItems([s.label for s in self._series])
        if per_layer:
            self._layers.setCurrentRow(0)
        # Only a plot that can pool either efficiency keeps the choice; any other leaves it.
        changed = spec.efficiency_choice and composition.efficiency != self._efficiency
        if changed:
            self._efficiency = composition.efficiency
            self._sync_efficiency_box()
        rejected = composition.include_rejected
        toggled = rejected != self._include_rejected
        self._include_rejected = rejected
        self._sync_rejected_box()
        self.refresh()
        if changed:
            for callback in list(self._efficiency_callbacks):
                callback(composition.efficiency)
        if toggled:
            lines.append(_BOX_NOTICES[rejected])
            for notify in list(self._include_rejected_callbacks):
                notify(rejected)
        self._notice.setText("\n".join(lines))
        return result

    def _ask_save(self) -> None:
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        if self._refuse_without_models():  # before the person chooses a file
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._widget, SAVE_COMPOSITION_TITLE, "", _COMPOSITION_FILTER
        )
        if path:
            self.save_composition(path)

    def _ask_open(self) -> None:
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._widget, "Open composition", "", _COMPOSITION_FILTER
        )
        if path:
            self.open_composition(path)

    # --- the export of the figure (#377) --------------------------------------

    def export_figure(
        self,
        path: str | PathLike[str],
        *,
        data_csv: bool = False,
        created_utc: str | None = None,
    ) -> PlotExportResult | None:
        """Write the figure the page shows to files at ``path``, and replace files there.

        ``path`` is the stem of the files; the ending of one of them is taken off
        ([`figure_stem`][tether.services.exports.figure_stem]). ``data_csv`` also writes the
        numbers behind the figure as CSV files (#1313). ``created_utc`` fixes the time
        of the stamp. Returns the result, or ``None`` when nothing was written; the notice
        under the buttons says which files, or why. It also names the files of an earlier figure
        that stay ([`files_left_behind`][tether.services.exports.files_left_behind]).
        """
        if self._project is None or self._figure_copy is None:
            self._notice.setText(f"No figure was exported: {self._outcome.missing}")
            return None
        outcome = replace(self._outcome, figure=pickle.loads(self._figure_copy))
        try:
            result = export_plot(
                self._project,
                outcome,
                figure_stem(path),
                data_csv=data_csv,
                created_utc=created_utc,
            )
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, show the cause
            self._notice.setText(f"The figure was not exported: {error_text(exc)}")
            return None
        self._export_folder = result.stem.absolute().parent
        self._folder_button.setToolTip(str(self._export_folder))
        self._folder_button.setVisible(True)
        tables = ", ".join(p.name for p in result.data_paths.values())
        exported = (
            f"Exported the figure to {', '.join(p.name for p in result.paths.values())}, "
            f"with {result.provenance_path.name}." + (f" Its data: {tables}." if tables else "")
        )
        written = [*result.paths.values(), *result.data_paths.values()]
        left = files_left_behind(result.stem, written)
        self._notice.setText(f"{exported} {left_behind_text(result.stem, left)}".rstrip())
        return result

    def _ask_export(self) -> None:
        """Show [`FigureExportDialog`][], and ask once before any file is replaced."""
        from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

        if self._project is None:
            return
        words = plot_spec(self.plot_id).title.lower()
        name = f"{self._project.stem}-{re.sub(r'[^a-z0-9]+', '-', words).strip('-')}"
        folder = self._export_folder or self._project.absolute().parent
        # A child of the window, which gives each of its dialogs the help button (#1938).
        answer = FigureExportDialog(folder / name, parent=self._widget.window()).ask()
        if answer is None:
            return
        path, data_csv = answer
        stem = figure_stem(path)
        files = figure_files(stem)
        if data_csv:
            files += figure_data_files(self._outcome, stem)
        taken = [p.name for p in files if p.exists()]
        if taken:
            left = left_behind_text(stem, files_left_behind(stem, files))
            buttons = QtWidgets.QMessageBox.StandardButton
            answer = QtWidgets.QMessageBox.question(
                self._widget,
                EXPORT_FIGURE_TITLE,
                f"Replace {', '.join(taken)} in {stem.parent}?" + (f"\n\n{left}" if left else ""),
                buttons.Yes | buttons.No,
                buttons.No,
            )
            if answer != buttons.Yes:
                self._notice.setText("No figure was exported: the files there were kept.")
                return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            self.export_figure(path, data_csv=data_csv)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def _open_export_folder(self) -> None:
        from tether.gui.exports import open_export_folder  # noqa: PLC0415

        if self._export_folder is not None:
            opened, folder = open_export_folder(self._export_folder / "figure")
            if not opened:
                self._notice.setText(f"Could not open {folder}")

    # --- drawing -------------------------------------------------------------

    def refresh(self, *, announce: bool = True) -> PlotOutcome:
        """Draw the current plot over the layer list again, and return what was drawn.

        ``announce=False`` draws without a status-bar summary, so a delayed redraw behind
        another section does not replace that section's own result there.

        The model choices are read from the project again first, so a model that a fit or
        a tMAVEN return leg wrote after the project opened can be chosen, and the current
        choice is kept while the project still has it. A failure the registry does not name
        as a missing prerequisite still shows as the reason in the preview, so the
        application never stops on a plot.
        """
        if self._closed:
            return self._outcome
        read = {(s.label, s.model.name) for s in self._series if s.model is not None}
        if self._given is not None and self._given[1:] not in read:
            if self._notice.text() == self._given[0]:
                self._notice.clear()  # the layer has another name or model now, or is gone
            self._given = None
        self._reload_models(reset_states=False)
        if self._unsaved and self._unsaved != (needed := self._without_models()):
            if self._notice.text() == self._unsaved:
                self._notice.setText(needed)  # the layers that still need a model, or nothing
            self._unsaved = needed
        self._sync_plot_tip()
        spec = plot_spec(self.plot_id)
        if not self._per_layer:
            self._reset_missing_states(spec.state_defaults())
        states = {name: box.value() for name, box in self._state_boxes.items()}
        self._rule_words, self._rule_left_out = {}, {}
        if spec.needs_model:
            self._read_fit()  # before the draw, so a fit saved during it counts as a new one
        try:
            series, self._rule_words, self._rule_left_out = undecided_rule_series(
                self._project, self._series, include_rejected=self._include_rejected
            )
            self._drawn_series = tuple(series)
            outcome = compose_plot(
                self._project,
                spec.id,
                series,
                model_name=None if self._per_layer else self.model_name,
                states=states,
                frame_times=self._read_frame_times() if spec.reads_frame_times else None,
                efficiency=self.efficiency,
                include_rejected=self._include_rejected,
                settings=self.settings,
            )
            first_fit = self._needs_first_fit(spec.needs_model)
            if first_fit:
                # The button is here, so the message sends no one to another section (#1978).
                missing = (
                    f"{spec.title} needs an idealization model, and this project has none. "
                    f"Choose {IDEALIZE_NOW_TEXT} to fit the molecules."
                )
                outcome = replace(outcome, missing=missing)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, show the cause
            first_fit = False
            outcome = PlotOutcome(spec.id, missing=f"{spec.title} cannot be drawn: {exc}")
        self._first_fit_button.setVisible(first_fit)
        self._show(outcome, announce=announce)
        return outcome

    def _read_fit(self) -> None:
        """Read which fits the plot is drawn with, and note a new fit of a model (#2149)."""
        previous, self._drawn_fits = self._drawn_fits, {}
        for name in self._models_read():
            if self._project is None or name is None:
                continue
            try:
                fit = model_fit(self._project, name)
            except Exception:  # noqa: BLE001 - the plot says why the model cannot be read
                continue
            before = self._fits_read.get(name)
            if before is not None and before != fit:
                self._refits[name] = before
                if self._per_layer:
                    self._reset_layer_states(name)
                if name in previous:
                    self._model_change = None  # it told of the fit before this one
            self._drawn_fits[name] = self._fits_read[name] = fit

    def _needs_first_fit(self, needs_model: bool) -> bool:
        """Whether the plot waits for the project's first fit, which the page can offer (#1978)."""
        return (
            needs_model
            and self._idealize_now is not None
            and self._project is not None
            and bool(self._series)
            and self._no_model
        )

    def _read_frame_times(self) -> Mapping[str, float | None] | None:
        """Read the open project's verified frame time for each movie (#376)."""
        if self._project is None:
            return None
        reader = self._frame_times
        if reader is None:
            from tether.gui.shell import _movie_frame_times  # noqa: PLC0415 - one rule, #1517

            reader = _movie_frame_times
        return reader(self._project)

    def _show(self, outcome: PlotOutcome, *, announce: bool = True) -> None:
        previous = self._canvas
        self._canvas = None
        self._figure_copy = None
        if outcome.figure is not None:
            # Before the canvas, which gives the figure the size and the scale of the window.
            self._figure_copy = pickle.dumps(outcome.figure)
            self._canvas = _preview_canvas()(outcome.figure, self._fit_footer)
            self._canvas.setObjectName("analysis-canvas")
            for event in ("motion_notify_event", "axes_leave_event", "figure_leave_event"):
                self._canvas.mpl_connect(event, self._on_hover)
            self._canvas_layout.addWidget(self._canvas)
            self._preview.setCurrentWidget(self._canvas_host)
            self._canvas.draw_idle()
        else:
            self._preview.setMinimumHeight(_LEAST_FIGURE_HEIGHT)
            self._empty.setText(outcome.missing or "")
            self._preview.setCurrentWidget(self._empty_page)
        if previous is not None:
            self._canvas_layout.removeWidget(previous)
            previous.setParent(None)
            previous.deleteLater()
        self._outcome = outcome
        self._hover.setText(HOVER_IDLE)
        self._hover.setVisible(outcome.drawn)
        self._sync_settings()
        self._apparent_warning.setVisible(self._shows_apparent_e())
        self._sync_model_line()
        self._sync_model_change()
        self._sync_populations(outcome)
        self._sync_unfitted()
        # The line of the button has the numbers of the molecules with no fit already.
        said = [] if self._unfitted_row.isHidden() else [fit.warning() for fit in outcome.fits]
        warnings = [warning for warning in outcome.warnings if warning not in said]
        self._stale_warning.setText("\n".join(warnings))
        self._stale_warning.setVisible(bool(warnings))
        counts = _dwell_counts(outcome)
        self._dwell_counts.setText(counts or "")
        self._dwell_counts.setVisible(counts is not None)
        self._sync_state_choice()
        self._drill.sync()
        self._sync_layer_texts()
        self._sync_buttons()
        if announce and self._status is not None:
            if outcome.drawn:
                self._status(_drawn_message(outcome))
            elif self._project is not None:
                self._status(_not_drawn_message(outcome))

    def _fit_footer(self) -> None:
        """Give the preview the height of the footer besides the least height of the plot (#946).

        A narrow page wraps the footer into more lines, which would leave the plot no room.
        """
        if self._canvas is None:
            return
        height = footer_height(self._canvas.figure) / self._canvas.device_pixel_ratio
        least = _LEAST_FIGURE_HEIGHT + math.ceil(height)
        if least != self._preview.minimumHeight():
            self._preview.setMinimumHeight(least)

    def _on_hover(self, event: Any) -> None:
        """Write the value under the pointer in the value line; off the axes, how to read one."""
        text = None
        if event.name == "motion_notify_event" and event.inaxes is not None:
            text = hover_text(self._outcome, event.inaxes, event.xdata, event.ydata)
        self._hover.setText(text or HOVER_IDLE)

    def _on_theme_changed(self, _active: theme.Theme) -> None:
        """Draw the preview again in the new theme's colours; the plot is not made again.

        A `QLabel` keeps the link color its text was first drawn with, and setting the same
        text again does nothing. So the apparent-E warning is cleared first (#2302).
        """
        text = self._apparent_label.text()
        self._apparent_label.clear()
        self._apparent_label.setText(text)
        if self._canvas is not None:
            self._canvas.draw_idle()

    # --- the population line (#1973) -----------------------------------------

    def _sync_populations(self, outcome: PlotOutcome) -> None:
        """Count what each layer holds and what ``outcome`` drew of it, and say it."""
        self._populations = ()
        self._unfitted = {}
        text = ""
        if self._project is not None and self._series:
            try:
                self._populations = self._count_populations(outcome)
                text = "\n".join(p.text() for p in self._populations)
            except Exception as exc:  # noqa: BLE001 - the line never stops the page
                text = f"The population could not be counted: {exc}"
        self._population.setText(text)
        self._population.setVisible(bool(text))

    def _count_populations(self, outcome: PlotOutcome) -> tuple[SeriesPopulation, ...]:
        """Return one [`SeriesPopulation`][] per layer, in layer order, for ``outcome``."""
        assert self._project is not None
        spec = plot_spec(outcome.plot_id)
        names = {s.label: s.model.name if s.model else None for s in self._series}
        if not self._per_layer or not spec.needs_model:
            names = dict.fromkeys(names, self.model_name)
        fitted = outcome.drawn and spec.id in _FITTED_ONLY and None not in names.values()
        rows_of = {
            name: self._layer_rows(name if spec.needs_model else None, strict=fitted)
            for name in dict.fromkeys(names.values())
        }
        drawn_n = dict(outcome.results)
        stale = {entry.label: entry.excluded for entry in outcome.staleness}
        out: list[SeriesPopulation] = []
        keys = selected_keys(self._project, [series.selection for series in self._series])
        for series, wanted in zip(self._series, keys, strict=True):
            rows = rows_of[names[series.label]]
            chosen = [r for r in rows if wanted is None or r.molecule_key in wanted]
            # The undecided molecules a finished curation leaves out of the layer (#1927).
            finished = self._rule_left_out.get(series.label, frozenset())
            rejected = 0 if self._include_rejected else sum(r.decision == _REJECTED for r in chosen)
            kept = [
                r
                for r in chosen
                if (self._include_rejected or r.decision != _REJECTED)
                and r.molecule_key not in finished
            ]
            self._unfitted[series.label] = sum(r.fitted is False for r in kept)
            population = SeriesPopulation(
                series.label,
                len(chosen),
                rejected,
                self._include_rejected,
                undecided_left_out=sum(
                    r.molecule_key in finished and r.decision == 0 for r in chosen
                ),
            )
            if outcome.drawn and series.label in drawn_n:
                result = drawn_n[series.label]
                drawn = _count_n(result)
                if drawn is None:
                    population = replace(population, reports_n=False)
                else:
                    known: list[tuple[int, str]] = []
                    if fitted:
                        known.append(
                            (
                                self._unfitted[series.label],
                                "have no fit in its model"  # the lines above name it
                                if self._per_layer
                                else f"have no fit in the model {names[series.label]!r}",
                            )
                        )
                    known.append((stale.get(series.label, 0), "have a stale fit (left out)"))
                    known.append((_n_uncorrected(result), "have no valid correction"))
                    population = replace(
                        population,
                        drawn=drawn,
                        left_out=_shortfall(spec.id, population.n, drawn, known),
                    )
            out.append(population)
        return tuple(out)

    def _layer_rows(self, model: str | None, *, strict: bool) -> tuple[PopulationRow, ...]:
        """Read the project's rows, each with whether ``model`` fitted it.

        A model that cannot be read raises when ``strict``, the counts of a drawn plot
        needing it; otherwise the rows come without it, so the layers are still counted.
        """
        assert self._project is not None
        try:
            return population_rows(self._project, model)
        except Exception:  # noqa: BLE001 - read again below, which raises its own failure
            if strict or model is None:
                raise
            return population_rows(self._project)

    # --- the offer of a fit (#1978) -------------------------------------------

    def idealize_now(self) -> None:
        """Do what **Idealize now…** does: the action the page was given, if any."""
        if self._idealize_now is not None:
            self._idealize_now()

    def _sync_model_line(self) -> None:
        """Name the model and the fit of the plot, and say when that model was fitted again.

        The second sentence stays until another model is chosen, or a project or a composition is
        opened.
        """
        names = self._models_read()
        self._refits = {n: before for n, before in self._refits.items() if n in names}
        told = {n: f"{n}: {fit.text()}." for n, fit in self._drawn_fits.items() if n in names}
        for name, before in self._refits.items():
            if name in told:
                told[name] += f" It was fitted again. Before: {before.text()}."
        lines = [f"Model {text}" for text in told.values()]
        if self._per_layer:
            layers: dict[str | None, list[str]] = {}  # the ones that read the same model
            for s in self._series:
                layers.setdefault(s.model and s.model.name, []).append(s.label)
            lines = [
                f"Layer{'s' if len(labels) > 1 else ''} {', '.join(labels)}: "
                + ("no model is chosen." if name is None else f"model {told[name]}")
                for name, labels in layers.items()
                if name is None or name in told
            ]
        shown = plot_spec(self.plot_id).needs_model and bool(lines)
        self._model_line.setText("\n".join(lines) if shown else "")
        self._model_line.setVisible(shown)

    def _sync_model_change(self) -> None:
        """Say which model the plot changed to and which states it reset, while both hold."""
        if self._model_change is not None and self._per_layer == (
            self._model_change[0] in self._models_read()
        ):
            self._model_change = None  # another model was chosen since
        change = self._model_change if plot_spec(self.plot_id).needs_model else None
        lines = []
        if change is not None and self._per_layer:
            lines.append(f"The project has a new fit, model {change[0]}. No layer uses it.")
        elif change is not None:
            lines.append(f"Plot now uses model {change[0]} (previously {change[1]}).")
        states = plot_spec(self.plot_id).states
        read = {(s.label, s.model) for s in self._series}
        self._layer_resets = [reset for reset in self._layer_resets if reset[:2] in read]
        lines += [words for *_, key, words in self._layer_resets if key == states]
        if states in self._state_resets and not self._per_layer:
            values, words = self._state_resets[states]
            if [self._state_boxes[name].value() for name in states] == values:
                lines.append(words)
            else:
                del self._state_resets[states]  # another state was chosen since
        self._model_change_label.setText("\n".join(lines))
        self._model_change_label.setVisible(bool(lines))

    def _sync_unfitted(self) -> None:
        """Count each layer's molecules with no fit in the model, and offer to fit them."""
        lacking = [f"{label}: {n} molecule(s)" for label, n in self._unfitted.items() if n]
        shown = bool(lacking) and self._idealize_now is not None
        model = "the model of the layer" if self._per_layer else f"the model {self.model_name!r}"
        self._unfitted_label.setText(f"No fit in {model} — {'; '.join(lacking)}." if shown else "")
        self._unfitted_row.setVisible(shown)

    # --- the apparent-E warning (#933) ----------------------------------------

    def _shows_apparent_e(self) -> bool:
        """Whether the apparent-E warning shows: a project is open, the plot draws apparent E.

        A FRET-efficiency histogram drawn on the corrected side draws corrected E (#1784).
        """
        return (
            self._project is not None
            and self.plot_id in APPARENT_E_PLOTS
            and self.efficiency != "corrected"
        )

    @staticmethod
    def _apparent_text() -> str:
        """Return the warning as plain text: the shared notice, the link named by its words."""
        return f"{apparent_e_warning(_GUIDE_LINK_TEXT)}."

    def go_to_corrections(self) -> None:
        """Do what **Go to corrections** does: the action the page was given, if any."""
        if self._go_to_corrections is not None:
            self._go_to_corrections()

    def open_corrections_guide(self) -> bool:
        """Open the corrections guide in the web browser; say in the status bar if it opened."""
        from tether.gui import about  # noqa: PLC0415

        opened = about.open_external(self._guide_url)
        if self._status is not None:
            url = self._guide_url
            self._status(f"Opened {url}" if opened else f"Could not open {url}")
        return opened

    # --- controls ------------------------------------------------------------

    def _on_plot_changed(self, _index: int) -> None:
        self._sync_plot_controls()
        self.refresh()

    def _sync_plot_entry(self, row: int) -> None:
        """Write the reason and the tooltip of one entry of the plot list (#1974)."""
        from pyqtgraph.Qt import QtCore  # noqa: PLC0415

        combo = self._plot_combo
        plot_id = combo.itemData(row)
        if plot_id is None:  # a group's heading
            return
        reason = self.plot_needs(plot_id)
        lines = [f"{PLOT_DESCRIPTIONS[plot_id]}.", *([f"{reason}."] if reason else [])]
        combo.setItemData(row, reason, self._reason_role)
        combo.setItemData(row, " ".join(lines), QtCore.Qt.ItemDataRole.AccessibleDescriptionRole)
        code = plot_spec(plot_id).code
        if self._expert and code is not None:
            lines.append(f"PRD code: {code}.")
        combo.setItemData(row, "\n".join(lines), QtCore.Qt.ItemDataRole.ToolTipRole)

    def _sync_plot_tip(self) -> None:
        """Give the closed plot list the tooltip of the current plot (#1974).

        It runs on every draw, so it asks for the current plot only: the reasons of the
        others can read the model, and are written when the list opens.
        """
        from pyqtgraph.Qt import QtCore  # noqa: PLC0415

        combo = self._plot_combo
        self._sync_plot_entry(combo.currentIndex())
        combo.setToolTip(combo.currentData(QtCore.Qt.ItemDataRole.ToolTipRole))

    def _sync_plot_entries(self) -> None:
        """Write the reason and the tooltip of every entry, as the plot list opens (#1974)."""
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        combo = self._plot_combo
        for row in range(combo.count()):
            self._sync_plot_entry(row)
        # The open list is as wide as its longest line, not as the narrow control.
        view = combo.view()
        bar = view.style().pixelMetric(QtWidgets.QStyle.PixelMetric.PM_ScrollBarExtent)
        view.setMinimumWidth(view.sizeHintForColumn(0) + bar + 2 * view.frameWidth())

    def _sync_plot_controls(self) -> None:
        """Show the model choice and the state boxes only for a plot that reads them."""
        spec = plot_spec(self.plot_id)
        self._model_label.setVisible(spec.needs_model)
        self._model_combo.setVisible(spec.needs_model)
        self._layer_models_box.setVisible(spec.needs_model)
        self._stale_box.setVisible(spec.needs_model)
        self._efficiency_box.setVisible(spec.efficiency_choice)
        defaults = spec.state_defaults()
        for name, box in self._state_boxes.items():
            shown = name in defaults
            if name == "state":
                # Chosen by its E level (#1976): the index box itself stays hidden.
                self._state_choice.setVisible(shown)
            else:
                box.setVisible(shown)
            self._state_labels[name].setVisible(shown)

    def _state_levels(self, model: str | None = None) -> list[tuple[int, float | None]]:
        """Return each state of ``model``, or of the chosen one, by its E level, lowest first.

        The levels are the model's means (``/idealization/{model}/mean``), the values the
        dwell-time figure names as each state's apparent E level. A state with no level
        comes last. Read again when the project file changes; empty with no project or
        model, or when the model cannot be read (the plot then says why).
        """
        import os  # noqa: PLC0415

        model = model or self.model_name
        if self._project is None or model is None:
            self._levels_key, self._levels = None, []
            return self._levels
        try:
            stat = os.stat(self._project)
            key: tuple[Any, ...] = (str(self._project), model, stat.st_mtime_ns, stat.st_size)
            if key == self._levels_key:
                return self._levels
            levels = list(enumerate(state_levels(self._project, model)))
        except Exception:  # noqa: BLE001 - an unreadable model lists no state
            self._levels_key, self._levels = None, []
            return self._levels

        def order(item: tuple[int, float | None]) -> tuple[bool, float, int]:
            state, level = item
            if level is None or level != level:  # no level: after every known one
                return (True, 0.0, state)
            return (False, level, state)

        self._levels_key, self._levels = key, sorted(levels, key=order)
        return self._levels

    def _reset_missing_states(self, defaults: Mapping[str, int]) -> None:
        """Give the plot its starting states when its model changed to one without a chosen state.

        ``defaults`` holds the states that the plot reads. The model changed when it has another
        name or another number of states than at the last draw of these states (#2410). So a
        state that a person or an opened composition gives to the same model is not changed: the
        preview says why it cannot be drawn. A model without the starting states changes nothing.
        """
        if not defaults:
            return
        # A composition can name a model that the project does not have yet.
        name = self.model_name if self._pinned_model is None else self._pinned_model[0]
        key = tuple(defaults)
        n_states = len(self._state_levels())
        if not n_states:  # not read, so the next draw compares with what the last one read
            self._states_read.setdefault(key, (name, None))
            return
        before = self._states_read.get(key)
        self._states_read[key] = (name, n_states)
        if before in (None, (name, None), (name, n_states)):
            return
        self._state_resets.pop(key, None)
        chosen = {self._state_boxes[state].value() for state in defaults}
        missing = sorted(value for value in chosen if value >= n_states)
        if not missing or max(defaults.values()) >= n_states:
            return
        for state, value in defaults.items():
            blocker = self._state_boxes[state].blockSignals(True)
            self._state_boxes[state].setValue(value)
            self._state_boxes[state].blockSignals(blocker)
        words = _reset_words(f"Model {name}", missing, defaults)
        self._state_resets[key] = (list(defaults.values()), words)

    def _reset_layer_states(self, model: str) -> None:
        """Give the layers of ``model``, which was fitted again, states that the new fit has.

        As in [`_reset_missing_states`][], a fit without the starting states changes nothing.
        """
        n_states = len(self._state_levels(model))
        for row, series in enumerate(self._series):
            if series.model is None or series.model.name != model:
                continue
            states, said = dict(_FIRST_STATES) | dict(series.model.states), []
            for key in (("state",), ("init_state", "final_state")):
                missing = sorted({states[name] for name in key if states[name] >= n_states})
                start = {name: value for name, value in _FIRST_STATES if name in key}
                if missing and max(start.values()) < n_states:
                    states |= start
                    words = _reset_words(f"Layer {series.label}: model {model}", missing, start)
                    said.append((key, words))
            own = replace(series.model, states=tuple(states.items()))
            self._series[row] = replace(series, model=own)
            if series.label in self._own_models:
                self._own_models[series.label] = own
            self._layer_resets += [(series.label, own, key, words) for key, words in said]
        self._load_layer_model()

    def _sync_state_choice(self) -> None:
        """Fill the E-level chooser from the model, and select the state the plot reads."""
        combo = self._state_choice
        levels = self._state_levels() if self.plot_id == _DWELL_PLOT else []
        items = [(_state_text(state, level), state) for state, level in levels]
        listed = [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]
        blocker = combo.blockSignals(True)
        try:
            if items != listed:
                combo.clear()
                for text, state in items:
                    combo.addItem(text, state)
            # A state the model does not have selects nothing: the preview says why.
            combo.setCurrentIndex(combo.findData(self._state_boxes["state"].value()))
        finally:
            combo.blockSignals(blocker)

    def _on_state_chosen(self, index: int) -> None:
        """Draw the state chosen by its E level: its index goes to the state box (#1976)."""
        if index < 0:
            return
        self._state_boxes["state"].setValue(int(self._state_choice.itemData(index)))

    def _sync_buttons(self) -> None:
        row = self._layers.currentRow()
        selected = 0 <= row < len(self._series)
        if self._gates:
            for gate in self._gates:
                gate.recheck()
        else:
            self._add_button.setEnabled(self._project is not None)
            self._remove_button.setEnabled(selected)
            self._export_button.setEnabled(self._outcome.drawn)
            box, refusal = self._setting_fields["rate_unit"], self._rate_rule()
            box.setEnabled(refusal is None)
            box.setToolTip(refusal or _SETTING_TIPS["rate_unit"])
            box.setAccessibleDescription(refusal or "")
        blocker = self._stale_box.blockSignals(True)
        self._stale_box.setChecked(selected and self._series[row].include_stale)
        self._stale_box.blockSignals(blocker)
        self._label_edit.setText(self._series[row].label if selected else "")
        self._color_button.setToolTip(
            "The color of the selected layer."
            if self.plot_id in COLOR_PLOTS
            else "The color of the selected layer. This plot has colors of its own; the plots "
            "that draw each layer in one color use it."
        )

    def _sync_layer_texts(self) -> None:
        """Write each layer row: the name, the rule of a finished curation, the stale badge.

        The row's tooltip is the layer's population line (#1973). When the row says more than
        the name, the whole row is above that line, because the list can cut its end (#2410).
        """
        badges = {entry.label: entry.badge() for entry in self._outcome.staleness}
        from pyqtgraph.Qt import QtGui  # noqa: PLC0415

        lines = {p.label: p.text() for p in self._populations}
        for row, series in enumerate(self._series):
            item = self._layers.item(row)
            if item is None:
                continue
            # The rule of a finished curation, then the stale badge (#1927, #375).
            extras = [self._rule_words.get(series.label), badges.get(series.label)]
            if self._per_layer and plot_spec(self.plot_id).needs_model:
                extras.insert(0, series.model.name if series.model else "no model")
            text = " — ".join([series.label, *(e for e in extras if e is not None)])
            item.setText(text)
            tip = [text] if text != series.label else []
            item.setToolTip("\n".join([*tip, *filter(None, [lines.get(series.label)])]))
            swatch = QtGui.QIcon()
            if series.color is not None:
                pixmap = QtGui.QPixmap(12, 12)
                pixmap.fill(QtGui.QColor(series.color))
                swatch = QtGui.QIcon(pixmap)
                # Without its own pixmap, a selected row tints the color with the highlight.
                swatch.addPixmap(pixmap, QtGui.QIcon.Mode.Selected)
            item.setIcon(swatch)

    def _on_stale_clicked(self, checked: bool) -> None:
        row = self._layers.currentRow()
        if 0 <= row < len(self._series):
            self.set_include_stale(row, checked)
            return
        blocker = self._stale_box.blockSignals(True)
        self._stale_box.setChecked(False)
        self._stale_box.blockSignals(blocker)
        self._notice.setText("Select a series in the layer list to include its stale fits.")

    def _on_model_chosen(self, _index: int) -> None:
        """Release the opened composition's model, because a person chose another one, and draw.

        The release comes first, so the draw takes a replaced active fit out of the list (#939).
        When each layer has its own model, the choice is the selected layer's. It starts with the
        first states of that model, because the states before are those of another one (#2225).
        """
        self._pinned_model = None
        row, name = self._layers.currentRow(), self.model_name
        if self._per_layer and 0 <= row < len(self._series) and name is not None:
            self._keep_own(row, LayerModel(name, _FIRST_STATES))
        self.refresh()

    def _reload_models(self, *, reset_states: bool) -> None:
        models: list[str] = []
        self._no_model = False
        pinned = None if self._pinned_model is None else self._pinned_model[0]
        if self._project is not None:
            try:
                models = (
                    idealization_models(self._project, conditions=True)
                    if self._per_layer
                    else idealization_models(self._project)
                )
                self._no_model = not models
                models += [  # a layer keeps an active fit that another one replaced (#939)
                    name
                    for name in (self._models_read() if self._per_layer else ())
                    if name not in (None, *models)
                    and is_replaced_active_fit(self._project, name, conditions=True)
                ]
                missing = pinned if pinned is not None and pinned not in models else None
                if missing is not None and is_replaced_active_fit(self._project, missing):
                    models.append(missing)  # an opened composition keeps its own fit (#939)
            except Exception:  # noqa: BLE001 - an unreadable project lists no model
                models = []
        current = self._model_combo.currentText()
        listed = [self._model_combo.itemText(i) for i in range(self._model_combo.count())]
        new = new_active_fit(models, listed) if listed else None
        if models != listed:
            blocker = self._model_combo.blockSignals(True)
            try:
                self._model_combo.clear()
                self._model_combo.addItems(models)
                if self._pinned_model is not None:
                    # An opened composition's model: chosen when the project has it, and
                    # otherwise no model, even when a model was added since (#1465 review).
                    index = models.index(pinned) if pinned in models else -1
                    self._model_combo.setCurrentIndex(index)
                elif new is not None and not self._per_layer:
                    # The active fit drives the plots, so an open plot follows a selection.
                    self._model_combo.setCurrentIndex(models.index(new))
                    if current:
                        self._model_change = (new, current)
                elif current in models:
                    self._model_combo.setCurrentIndex(models.index(current))
                elif listed:
                    # A list that held models had a choice, or none on purpose (a composition
                    # that names no model): never let Qt pick the first model in its place.
                    self._model_combo.setCurrentIndex(-1)
            finally:
                self._model_combo.blockSignals(blocker)
        self._load_layer_model()
        if not reset_states:
            return
        self._states_read.clear()
        self._state_resets.clear()
        self._layer_resets.clear()
        self._fits_read.clear()
        self._refits.clear()
        self._show_states(dict(_FIRST_STATES))

    def _rebuild_add_menu(self) -> None:
        """Fill *Add selection* from the open project (on each opening, so it is current)."""
        self._fill_add_menu()
        if self._open_analysis_set is not None and self._project is not None:
            self._add_menu.addSeparator()
            opens = self._add_menu.addAction(ANALYSIS_SET_TEXT)
            opens.triggered.connect(lambda: self._open_analysis_set())

    def _fill_add_menu(self) -> None:
        menu = self._add_menu
        menu.clear()
        if self._project is None:
            menu.addAction("Open a project first").setEnabled(False)
            return
        everything = menu.addAction(ALL_MOLECULES)
        everything.triggered.connect(lambda: self.add_series(PlotSeries(ALL_MOLECULES, None)))
        try:
            presets = selection_presets(self._project)
        except Exception as exc:  # noqa: BLE001 - the presets are optional; say why
            menu.addAction(f"Presets unavailable: {exc}").setEnabled(False)
            return
        for by, title in PRESET_TITLES.items():
            self._add_group(menu.addMenu(title), presets.get(by, ()))
        try:
            groups = value_selections(self._project)
            names = _value_names(population_rows(self._project))
        except Exception as exc:  # noqa: BLE001 - optional like the presets; say why
            menu.addAction(f"Decisions, categories and tags unavailable: {exc}").setEnabled(False)
            return
        for by, title in _VALUE_TITLES.items():
            self._add_group(menu.addMenu(title), groups.get(by, ()), names[by])

    def _add_group(
        self,
        sub: Any,
        selections: tuple[SavedSelection, ...],
        names: tuple[str, ...] | None = None,
    ) -> None:
        """Fill one *Add selection* submenu: one action per selection, named with its N.

        ``names`` lists every value of the grouping; one with no selection is shown
        disabled, with the reason the service left it out (a shared ``molecule_key``).
        """
        offered = {s.name: s for s in selections}
        if names is None:
            names = tuple(offered)
        if not names:
            sub.addAction("(none)").setEnabled(False)
        for name in names:
            selection = offered.get(name)
            if selection is None:
                sub.addAction(f"{name}: {_SHARED_KEY}").setEnabled(False)
                continue
            text = selection.name.replace("&", "&&")  # a menu reads a lone "&" as a mnemonic
            action = sub.addAction(f"{text} ({selection.n_molecules})")
            action.triggered.connect(
                lambda _checked=False, s=selection: self.add_series(PlotSeries(s.name, s))
            )

    # --- lifecycle -----------------------------------------------------------

    def close(self) -> None:
        """Release the preview and close the page (idempotent)."""
        if self._closed:
            return
        self._closed = True
        theme.unsubscribe(self._on_theme_changed)
        self._efficiency_callbacks.clear()
        self._include_rejected_callbacks.clear()
        self._drill.close()
        if self._canvas is not None:
            self._canvas_layout.removeWidget(self._canvas)
            self._canvas.setParent(None)
            self._canvas.deleteLater()
            self._canvas = None
        self._widget.close()

    def __enter__(self) -> AnalysisSection:
        """Return the page, for a ``with`` block."""
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        """Close the page at the end of a ``with`` block."""
        self.close()


# --- from a part of the plot to its molecules (#662) -----------------------------------------

#: The button that lists the molecules behind the selected part of the plot.
SHOW_MOLECULES_TEXT = "Show molecules"

#: The button above the trace that shows the plot again.
BACK_TO_PLOT_TEXT = "Back to the plot"

#: How to select a part of the plot: the tooltip of its fields.
_REGION_TIP = (
    "The selected part of the plot. Drag over the figure to select it, or enter its ends here."
)

#: The shortest drag, in pixels of the figure, that selects a part of the plot.
_SHORTEST_DRAG = 4

#: The opacity (0 to 255) of a selected part of the plot and of a marked event on a trace.
_REGION_ALPHA = 70


def _region_words(outcome: PlotOutcome) -> tuple[str, str | None]:
    """Return the names of the two ranges of a region, a time with its unit."""
    x, y = REGION_PLOTS[outcome.plot_id]
    if outcome.frame_times:
        x += " (frames)" if outcome.frame_times[0].dt is None else " (s)"
    return x, y


def _region_text(outcome: PlotOutcome, region: PlotRegion, *, digits: int = 4) -> str:
    """Say a region in words, for example ``E before 0.153 to 0.257, E after 0.594 to 0.777``."""
    ranges = zip(_region_words(outcome), (region.x, region.y), strict=True)
    return ", ".join(
        f"{word} {at[0]:.{digits}g} to {at[1]:.{digits}g}" for word, at in ranges if at is not None
    )


@cache
def _region_overlay() -> type:
    """Return the class of the widget over the canvas that draws the selected part.

    It lies over the canvas and draws nothing in the figure, so an export never has it.
    """
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    class RegionOverlay(QtWidgets.QWidget):
        def __init__(self, canvas: Any) -> None:
            super().__init__(canvas)
            self.setObjectName("analysis-region")
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.boxes: list[tuple[Any, PlotRegion]] = []
            self.follow()
            self.show()

        def follow(self, _event: Any = None) -> None:
            """Cover the canvas and draw again: it was resized, or its axes moved."""
            self.setGeometry(self.parentWidget().rect())
            self.update()

        def rects(self) -> list[Any]:
            """Each selected part, cut to its axes, in the pixels of this widget."""
            ratio = self.parentWidget().device_pixel_ratio
            out = []
            for axes, region in self.boxes:
                box = axes.bbox
                low, high = axes.get_ylim() if region.y is None else region.y
                (x0, y0), (x1, y1) = axes.transData.transform(
                    [(region.x[0], low), (region.x[1], high)]
                )
                if region.y is None:
                    y0, y1 = box.y0, box.y1
                left, right = max(min(x0, x1), box.x0), min(max(x0, x1), box.x1)
                bottom, top = max(min(y0, y1), box.y0), min(max(y0, y1), box.y1)
                if left <= right and bottom <= top:
                    out.append(
                        QtCore.QRectF(
                            left / ratio,
                            self.height() - top / ratio,
                            (right - left) / ratio,
                            (top - bottom) / ratio,
                        )
                    )
            return out

        def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
            painter = QtGui.QPainter(self)
            colour = theme.current().state("info")
            rects = self.rects()
            painter.setBrush(QtGui.QColor(*theme.rgba(colour, _REGION_ALPHA)))
            # A line in the background color under the colored one: the edge shows on a heatmap.
            for name, width in ((theme.current().color("plot-background"), 3.5), (colour, 2)):
                painter.setPen(QtGui.QPen(QtGui.QColor(name), width))
                painter.drawRects(rects)
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.end()

    return RegionOverlay


@cache
def _event_band() -> type:
    """Return the class of the plot item that marks ranges of frames on a trace."""
    import pyqtgraph as pg  # noqa: PLC0415
    from pyqtgraph.Qt import QtCore, QtGui  # noqa: PLC0415

    class EventBand(pg.GraphicsObject):
        def __init__(self) -> None:
            super().__init__()
            self.spans: list[tuple[float, float]] = []  # on the time axis
            self.setZValue(-15)  # behind the curves, before the shade outside the window
            self.setToolTip("Frames of the selected part of the plot")

        def set_spans(self, spans: list[tuple[float, float]]) -> None:
            self.spans = spans
            self.setVisible(bool(spans))
            self.update()

        def viewRangeChanged(self) -> None:  # noqa: N802 - pyqtgraph override
            self.prepareGeometryChange()

        def boundingRect(self) -> Any:  # noqa: N802 - Qt override
            view = self.viewRect()  # None while the item is in no plot
            return QtCore.QRectF() if view is None else QtCore.QRectF(view)

        def paint(self, painter: Any, *_: Any) -> None:
            view = self.boundingRect()
            pixel = self.pixelSize()
            colour = theme.current().state("info")
            fill = QtGui.QColor(*theme.rgba(colour, _REGION_ALPHA))
            for start, stop in self.spans:
                if stop < view.left() or start > view.right():
                    continue
                # Never thinner than two pixels, so that one frame of a long trace shows.
                width = max(stop - start, 2 * pixel[0])
                painter.fillRect(QtCore.QRectF(start, view.top(), width, view.height()), fill)
                # A solid line at both ends of the axis tells the mark by more than its tint.
                for edge in (view.top(), view.bottom() - 4 * pixel[1]):
                    painter.fillRect(
                        QtCore.QRectF(start, edge, width, 4 * pixel[1]), QtGui.QColor(colour)
                    )

    return EventBand


class _TraceMarks:
    """The marks on the trace of a molecule opened from a plot, and the way back (#662).

    It adds one band to each time panel of the trace dock and a bar above them. The marks
    follow the time axis, and go when the dock shows another molecule; the bar stays until the
    plot is shown again, so that the way back is there after a look at the next molecules.
    """

    def __init__(self, dock: TraceDock, back: Callable[[], object]) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

        self.dock = dock
        self._donor: Any | None = None  # the donor array of the marked trace, its identity
        self._events: tuple[tuple[int, int], ...] = ()
        self._text = ""
        self.bands = tuple(_event_band()() for _ in range(2))
        for plot, band in zip((dock.intensity_plot, dock.fret_plot), self.bands, strict=True):
            plot.addItem(band, ignoreBounds=True)
        self.bar = QtWidgets.QWidget()
        self.bar.setObjectName("trace-plot-selection")
        row = QtWidgets.QHBoxLayout(self.bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.label = QtWidgets.QLabel()
        self.label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        row.addWidget(self.label, 1)
        self.back_button = QtWidgets.QPushButton(BACK_TO_PLOT_TEXT)
        self.back_button.setObjectName("trace-back-to-plot")
        self.back_button.setToolTip("Show the plot in Analyze again, with its selected part.")
        self.back_button.clicked.connect(lambda _c=False: back())
        row.addWidget(self.back_button)
        dock.widget.layout().insertWidget(0, self.bar)
        # Each draw of the trace sets this curve: a new molecule, a new time axis, an empty dock.
        dock.fret_curve.sigPlotChanged.connect(self._sync)

    def mark(self, events: tuple[tuple[int, int], ...], text: str) -> None:
        """Mark ``events``, in frames of the stored trace, on the trace the dock shows."""
        trace = self.dock.trace
        self._donor = None if trace is None else trace.donor
        self._events, self._text = events, text
        self.bar.setVisible(True)
        self._sync()

    def clear(self) -> None:
        """Take the marks and the bar away."""
        self._donor, self._events = None, ()
        self.bar.setVisible(False)
        self._sync()

    def _sync(self, *_: Any) -> None:
        trace = self.dock.trace
        if trace is None or trace.donor is not self._donor:
            spans = []
            self.label.setText("This molecule was not opened from the plot.")
        else:
            seconds = self.dock.time_mode == "seconds" and trace.frame_time is not None
            step = float(trace.frame_time) if seconds else 1.0
            # A frame is centred on its time, as the bounds of the analysis window take it.
            at = trace.frame_offset + 0.5
            spans = [((start - at) * step, (stop - at) * step) for start, stop in self._events]
            self.label.setText(self._text)
        for band in self.bands:
            band.set_spans(spans)

    def close(self) -> None:
        """Take everything out of the dock."""
        self.dock.fret_curve.sigPlotChanged.disconnect(self._sync)
        for plot, band in zip(
            (self.dock.intensity_plot, self.dock.fret_plot), self.bands, strict=True
        ):
            plot.removeItem(band)
        self.bar.setParent(None)
        self.bar.deleteLater()


class PlotDrill:
    """The selected part of the plot, the molecules behind it, and the way to their traces.

    The part is a [`PlotRegion`][tether.analysis.region.PlotRegion] of the layer that is
    selected in the layer list, or of the first one. A drag over the panel of a layer selects
    that layer. The list is the one of
    [`region_molecules`][tether.services.plots.region_molecules] and is made again with each
    draw of the plot, so it always describes the plot on the page.
    """

    def __init__(
        self,
        section: AnalysisSection,
        open_molecule: Callable[[str], TraceDock | None] | None,
        back_to_plot: Callable[[], object] | None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtGui, QtWidgets  # noqa: PLC0415

        self._section = weakref.proxy(section)
        self._open_molecule = open_molecule
        self._back_to_plot = back_to_plot
        self._plot_id: str | None = None
        self._region: PlotRegion | None = None  # as asked for, before it is widened to bins
        self._layer: str | None = None  # the label of the layer the list is of
        self._found: RegionMolecules | None = None
        self._given: list[float] = []  # the exact values behind the rounded fields
        self._relisting = False
        self._held = False  # whether a closed list keeps its place on the page
        self._opened: str | None = None  # the molecule_id opened last: the list keeps it chosen
        self._drag: tuple[Any, tuple[float, float]] | None = None
        self._overlay: Any | None = None
        self._marks: _TraceMarks | None = None

        self.widget = QtWidgets.QWidget()
        self.widget.setObjectName("analysis-drill")
        column = QtWidgets.QVBoxLayout(self.widget)
        column.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        fields = QtWidgets.QGridLayout()
        self._words: list[Any] = []
        self.fields: list[Any] = []
        for axis in range(2):
            word = QtWidgets.QLabel()
            self._words.append(word)
            fields.addWidget(word, axis, 0)
            for end in range(2):
                box = QtWidgets.QDoubleSpinBox()
                box.setObjectName(f"analysis-region-{'xy'[axis]}-{('low', 'high')[end]}")
                box.setRange(-1e9, 1e9)
                box.setDecimals(4)
                box.setStepType(QtWidgets.QAbstractSpinBox.StepType.AdaptiveDecimalStepType)
                box.setKeyboardTracking(False)
                box.setAccessibleName(f"{'XY'[axis]}, {('low', 'high')[end]} end of the selection")
                box.setMinimumWidth(68)  # the page must not widen the window (1280 px screens)
                box.setToolTip(_REGION_TIP)
                box.valueChanged.connect(lambda _v: self._on_field_edited())
                self.fields.append(box)
                fields.addWidget(box, axis, 1 + 2 * end)
            to = QtWidgets.QLabel("to")
            self._words.append(to)
            fields.addWidget(to, axis, 2)
        row.addLayout(fields)
        self._field_row, self._field_grid = row, fields
        self.show_button = self._button(
            "analysis-show-molecules", SHOW_MOLECULES_TEXT, self.list_molecules
        )
        self.show_button.setToolTip("List the molecules behind the selected part of the plot.")
        self.clear_button = self._button("analysis-clear-region", "Clear", self.clear)
        self.clear_button.setToolTip("Select no part of the plot.")
        self._field_buttons = QtWidgets.QVBoxLayout()
        self._field_buttons.addWidget(self.show_button)
        self._field_buttons.addWidget(self.clear_button)
        row.addLayout(self._field_buttons)
        row.addStretch(1)
        column.addLayout(row)
        self.summary = QtWidgets.QLabel()
        self.summary.setObjectName("analysis-region-summary")
        self.summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        column.addWidget(self.summary)

        self.results = QtWidgets.QWidget()
        listed = self._list_row = QtWidgets.QHBoxLayout(self.results)
        listed.setContentsMargins(0, 0, 0, 0)
        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setObjectName("analysis-region-molecules")
        self.table.setAccessibleName("Molecules in the selection")
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.verticalHeader().setVisible(False)
        # A long name is cut in the middle, so that the numbers beside it always show.
        self.table.setTextElideMode(QtCore.Qt.TextElideMode.ElideMiddle)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().height() + 6)
        self.table.setFixedHeight(140)  # the figure keeps the room; the list scrolls
        self.table.setMaximumWidth(420)
        self.table.itemActivated.connect(lambda _item: self.open_selected())
        # Qt on macOS activates a row with Command+O and a double click, not with Enter.
        for key in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self.table)
            shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(self.open_selected)
        listed.addWidget(self.table, 1)
        actions = QtWidgets.QVBoxLayout()
        self.open_button = self._button("analysis-open-trace", "Open trace", self.open_selected)
        self.open_button.setToolTip(
            "Open the selected molecule in Curate and correct, with its frames of the selected "
            "part marked. A double click on the molecule, or Enter, does the same."
        )
        self.only_button = self._button(
            "analysis-layer-of-region", "Add as layer", lambda: self.add_layer(without=False)
        )
        self.only_button.setToolTip("Add a layer of the molecules in this list.")
        self.others_button = self._button(
            "analysis-layer-without-region",
            "Add layer without them",
            lambda: self.add_layer(without=True),
        )
        self.others_button.setToolTip(
            "Add a layer of the other molecules that the plot draws of this layer."
        )
        for button in (self.open_button, self.only_button, self.others_button):
            actions.addWidget(button)
        actions.addStretch(1)
        listed.addLayout(actions)
        listed.addStretch(1)
        column.addWidget(self.results)
        # In the page first: a button with no parent would show as a window (#2190).
        self.open_button.setVisible(open_molecule is not None)
        self.widget.setVisible(False)

    @staticmethod
    def _button(name: str, text: str, act: Callable[[], object]) -> Any:
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        button = QtWidgets.QPushButton(text)
        button.setObjectName(name)
        button.clicked.connect(lambda _c=False: act())
        return button

    def fit(self, width: int) -> None:
        """Put the buttons beside the fields and the list, or below them when ``width`` is small.

        So the smallest window shows the whole of both (#662).
        """
        from pyqtgraph.Qt import QtWidgets  # noqa: PLC0415

        across = QtWidgets.QBoxLayout.Direction.LeftToRight
        down = QtWidgets.QBoxLayout.Direction.TopToBottom
        beside = {}
        # A new item: the collector can free one that is read from the layout (#2749).
        for row, first, button in (
            (self._field_row, self._field_grid, self.show_button),
            (self._list_row, QtWidgets.QWidgetItem(self.table), self.others_button),
        ):
            needed = first.minimumSize().width() + row.spacing() + button.sizeHint().width()
            beside[row] = width >= needed
            row.setDirection(across if beside[row] else down)
        self._field_buttons.setDirection(down if beside[self._field_row] else across)

    # --- what is shown -------------------------------------------------------

    @property
    def region(self) -> PlotRegion | None:
        """The selected part: as listed, widened to whole bins, else as it was asked for."""
        return self._region if self._found is None else self._found.region

    @property
    def found(self) -> RegionMolecules | None:
        """The listed molecules, or ``None`` while no list shows."""
        return self._found

    @property
    def marks(self) -> _TraceMarks | None:
        """The marks on the trace dock, once a molecule was opened."""
        return self._marks

    @property
    def overlay(self) -> Any | None:
        """The widget over the canvas that draws the selected part, while a figure shows."""
        return self._overlay

    def _index(self) -> int:
        """Return the layer of the selected part: the listed one, the selected one or the first."""
        labels = [entry.label for entry in self._section.drawn_series]
        if self._layer in labels:
            return labels.index(self._layer)
        return min(max(self._section.layers.currentRow(), 0), len(labels) - 1)

    def _panels(self) -> list[Any]:
        """Return the axes that show the selected part: the layer's panel, or all of a 1-D plot."""
        outcome = self._section.outcome
        axes = [ax for ax in outcome.figure.axes if ax.get_label() != "<colorbar>"]
        return axes if REGION_PLOTS[outcome.plot_id][1] is None else [axes[self._index()]]

    def sync(self) -> None:
        """Follow a new draw of the plot: keep the selected part, and list its molecules again."""
        outcome, canvas = self._section.outcome, self._section.canvas
        self._drag = self._overlay = None  # the overlay went with the old canvas
        if outcome.plot_id != self._plot_id:
            self._plot_id = outcome.plot_id
            self._region = self._layer = self._found = None
            self._hold(False)
        if self._region is None and self._marks is not None:
            self._marks.clear()
        shown = outcome.drawn and outcome.plot_id in REGION_PLOTS
        self.widget.setVisible(shown)
        if not shown:
            self._found = None
            return
        self._overlay = _region_overlay()(canvas)
        for event, act in {
            "resize_event": self._overlay.follow,
            "draw_event": self._overlay.follow,
            "button_press_event": self._on_press,
            "motion_notify_event": self._on_move,
            "button_release_event": self._on_release,
        }.items():
            canvas.mpl_connect(event, act)
        if self._layer is not None:
            if self._layer in [entry.label for entry in self._section.drawn_series]:
                self._relist()
                return
            self._layer = self._found = None
        self._sync_widgets()

    def on_layer_selected(self) -> None:
        """Move a selected part whose molecules are not listed to the layer selected now."""
        if self._overlay is not None and self._found is None:
            self._sync_widgets()

    def reset(self) -> None:
        """Forget the selected part: another project is opened, or none."""
        self._plot_id = None
        if self._marks is not None:
            self._marks.clear()

    def _sync_widgets(self, note: str | None = None) -> None:
        """Write the fields, the summary and the list from what is selected and found."""
        from pyqtgraph.Qt import QtCore, QtWidgets  # noqa: PLC0415

        outcome, region = self._section.outcome, self.region
        words = _region_words(outcome)
        axes = self._panels()[0]
        given = [sorted(axes.get_xlim()), sorted(axes.get_ylim())]
        if outcome.plot_id == _DWELL_PLOT and outcome.settings.get("x_range") is None:
            # A survival curve ends one frame before its longest dwell, and so can its axis.
            longest = [r.dwell_lengths.max(initial=0) * r.dt for _, r in outcome.results]
            given[0][1] = max(given[0][1], *longest)
        if region is not None:
            given = [region.x, region.y or given[1]]
        self._given = [float(value) for ends in given for value in ends]
        for axis, word in enumerate(words):
            for widget in (*self._words[2 * axis : 2 * axis + 2], *self.fields[2 * axis :][:2]):
                widget.setVisible(word is not None)
            self._words[2 * axis].setText(word or "")
            for end, box in enumerate(self.fields[2 * axis : 2 * axis + 2]):
                box.setAccessibleName(f"{word}, {('low', 'high')[end]} end of the selection")
                blocker = box.blockSignals(True)
                box.setValue(given[axis][end])
                box.blockSignals(blocker)
        self._overlay.boxes = [] if region is None else [(ax, region) for ax in self._panels()]
        self._overlay.follow()
        self.clear_button.setVisible(region is not None)

        found = self._found
        if found is not None and note is None:
            what = _count(found.total, found.unit)
            note = f"{_region_text(outcome, found.region)}, {self._layer}: " + (
                f"{what} from {_count(len(found.molecules), 'molecule')}."
                if found.molecules
                else f"no {found.unit}, so no molecule."
            )
        if note or not self._held:
            self.summary.setText(note or "")
        self.summary.setVisible(bool(note))
        molecules = () if found is None else found.molecules
        self.results.setVisible(bool(molecules))
        self.table.clearContents()
        self.table.setRowCount(len(molecules))
        if found is None:
            return
        self.table.setHorizontalHeaderLabels(
            ["Molecule", f"{found.unit.capitalize()}s", "Share of selection"]
        )
        right = QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        for row, m in enumerate(molecules):
            for column, text in enumerate(
                (_molecule_text(m), str(m.count), f"{m.count / found.total:.1%}")
            ):
                item = QtWidgets.QTableWidgetItem(text)
                if column:
                    item.setTextAlignment(right)
                else:
                    item.setToolTip(text)
                self.table.setItem(row, column, item)
        # The least width that shows the numbers whole, and a part of the name.
        header = self.table.horizontalHeader()
        numbers = sum(
            max(self.table.sizeHintForColumn(column), header.sectionSizeHint(column))
            for column in (1, 2)
        )
        bar = self.table.verticalScrollBar().sizeHint().width()
        self.table.setMinimumWidth(min(_LEAST_NAME_WIDTH + numbers + bar, 420))
        if molecules:
            ids = [m.molecule_id for m in molecules]
            self.table.setCurrentCell(ids.index(self._opened) if self._opened in ids else 0, 0)

    # --- the selected part ---------------------------------------------------

    def select(self, region: PlotRegion | None) -> None:
        """Select ``region`` of the plot (``None``: nothing); its molecules are not listed yet.

        A list that shows closes, and its place stays empty, so that the plot under the pointer
        does not move.
        """
        self._hold(region is not None and (self._held or not self.results.isHidden()))
        self._region = region
        self._layer = self._found = None
        self._sync_widgets()

    def _hold(self, held: bool) -> None:
        """Keep the place of the list and of the line above it while they are hidden, or not."""
        self._held = held
        for widget in (self.summary, self.results):
            policy = widget.sizePolicy()
            policy.setRetainSizeWhenHidden(held)
            widget.setSizePolicy(policy)

    def clear(self) -> None:
        """Select no part of the plot, and take the marks off the trace."""
        if self._marks is not None:
            self._marks.clear()
        self.select(None)

    def _on_field_edited(self) -> None:
        """Select the part the fields give; an end that was not edited keeps its exact value."""
        values = [
            exact if abs(box.value() - exact) < 6e-5 else box.value()
            for box, exact in zip(self.fields, self._given, strict=True)
        ]
        two = REGION_PLOTS[self._section.outcome.plot_id][1] is not None
        self.select(plot_region(tuple(values[:2]), tuple(values[2:]) if two else None))

    @staticmethod
    def _point(axes: Any, x: float, y: float) -> tuple[float, float]:
        """Return the values at pixel ``x``, ``y`` of the figure, or the nearest on ``axes``."""
        box = axes.bbox
        at = (min(max(x, box.x0), box.x1), min(max(y, box.y0), box.y1))
        x, y = axes.transData.inverted().transform(at)
        return float(x), float(y)

    def _on_press(self, event: Any) -> None:
        if event.button != 1 or event.inaxes is None or event.inaxes.get_label() == "<colorbar>":
            return
        self._drag = (event.inaxes, (event.x, event.y))

    def _dragged(self, event: Any) -> PlotRegion | None:
        """Return the part between the press and the pointer; ``None`` for a click."""
        assert self._drag is not None
        axes, start = self._drag
        two = REGION_PLOTS[self._section.outcome.plot_id][1] is not None
        far = [abs(event.x - start[0]) >= _SHORTEST_DRAG, abs(event.y - start[1]) >= _SHORTEST_DRAG]
        if not (far[0] or (two and far[1])):
            return None
        (x0, y0), (x1, y1) = (self._point(axes, *start), self._point(axes, event.x, event.y))
        return plot_region((x0, x1), (y0, y1) if two else None)

    def _on_move(self, event: Any) -> None:
        if self._drag is None or self._overlay is None:
            return
        region = self._dragged(event)
        self._overlay.boxes = [] if region is None else [(self._drag[0], region)]
        self._overlay.update()

    def _on_release(self, event: Any) -> None:
        if self._drag is None or event.button != 1:
            return
        region = self._dragged(event)
        axes, self._drag = self._drag[0], None
        if region is None:  # a click selects nothing and keeps what is selected
            self._sync_widgets(self.summary.text() or None)
            return
        outcome = self._section.outcome
        if REGION_PLOTS[outcome.plot_id][1] is not None:
            panels = [ax for ax in outcome.figure.axes if ax.get_label() != "<colorbar>"]
            self._section.layers.setCurrentRow(panels.index(axes))
        self.select(region)

    # --- the molecules -------------------------------------------------------

    def list_molecules(self) -> None:
        """List the molecules behind the selected part, or behind all that the axes show.

        They are those of the layer that is selected now. When the project changed since the
        plot was drawn, the plot is drawn again first.
        """
        if self._region is None:
            self._on_field_edited()
        self._layer = None
        self._hold(False)
        self._relist()
        self._section.scroll_to(self.summary if self.results.isHidden() else self.results)

    def _relist(self) -> None:
        section, index = self._section, self._index()
        self._layer, self._found = section.drawn_series[index].label, None
        try:
            self._found = region_molecules(section.project, section.outcome, index, self._region)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, log the cause
            self._sync_widgets()
            self._refuse(
                "Tether cannot list the molecules",
                "it could not read them from the project",
                "make sure that the project file is still in its folder, then press "
                f"{SHOW_MOLECULES_TEXT} again",
                exc,
            )
            return
        if self._found is not None:
            self._sync_widgets()
        elif self._relisting:
            self._layer = None
            self._sync_widgets()
            self._refuse(
                "Tether cannot list the molecules",
                "the project changed again while Tether drew the plot",
                f"wait until the other work on the project ends, then press {SHOW_MOLECULES_TEXT}",
            )
        else:  # the project changed since the plot was drawn
            self._relisting = True
            try:
                section.refresh()  # it calls sync, which lists the molecules again
            finally:
                self._relisting = False

    def open_selected(self) -> bool:
        """Open the selected molecule in Curate and correct, with its events marked."""
        row = self.table.currentRow()
        if self._found is None or self._open_molecule is None or self._back_to_plot is None:
            return False
        if not 0 <= row < len(self._found.molecules):
            return False
        found, molecule = self._found, self._found.molecules[row]
        name, layer = _molecule_text(molecule), self._layer
        text = (
            f"{name}: {_count(molecule.count, found.unit)} in the selected part of the plot "
            f"({_region_text(self._section.outcome, found.region)}, {layer}), marked below."
        )
        dock = self._open_molecule(molecule.molecule_id)
        if dock is None:
            self._refuse(
                f"Tether cannot open the trace of {name}",
                "this molecule is not in the molecule list of Curate and correct",
                # To open the project again resets the page: its layers and its settings go.
                "press Save composition… to keep the layers and the settings. Open this project "
                "again with File → Open project…, and press Open composition…. Then select this "
                f"part again and press {SHOW_MOLECULES_TEXT}",
            )
            return False
        if self._marks is None:
            self._marks = _TraceMarks(dock, self._back_to_plot)
        self._marks.mark(molecule.events, text)
        self._opened = molecule.molecule_id
        return True

    def add_layer(self, *, without: bool) -> PlotSeries | None:
        """Add a layer of the listed molecules, or of the others the plot read of this layer."""
        section, found = self._section, self._found
        if found is None or self._layer is None:
            return None
        name = _region_text(section.outcome, found.region, digits=3)
        if without:
            name = f"Without {name}"
        source = section.drawn_series[self._index()]
        try:
            added = region_layer(section.project, source, found, name, without=without)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, log the cause
            button = (self.others_button if without else self.only_button).text()
            if without and not found.others:
                why = "the list has all the molecules that the plot draws of this layer"
                todo = f"select a smaller part, press {SHOW_MOLECULES_TEXT}, then press {button}"
            elif isinstance(exc, ValueError):  # the one other refusal of region_layer
                why = (
                    "the project holds a second copy of a molecule of this layer, and the layer "
                    "would draw that copy too"
                )
                todo = (
                    "select a part that has both copies or none of them, press "
                    f"{SHOW_MOLECULES_TEXT}, then press {button}"
                )
            else:
                why = "it could not read the molecules from the project"
                todo = (
                    "make sure that the project file is still in its folder, then press "
                    f"{button} again"
                )
            self._refuse("Tether cannot make the layer", why, todo, exc)
            return None
        return section.add_series(added)

    def _refuse(self, what: str, why: str, todo: str, error: Exception | None = None) -> None:
        """Say on the line above the list what was refused; the text of ``error`` is logged."""
        from tether.gui.messages import Place, RefusalMessage, show_refusal  # noqa: PLC0415

        details = () if error is None else (f"{type(error).__name__}: {error_text(error)}",)
        show_refusal(RefusalMessage(what, why, todo, details), Place.INLINE, self.summary)
        self.summary.setVisible(True)

    def close(self) -> None:
        """Take the marks out of the trace dock."""
        if self._marks is not None:
            self._marks.close()
            self._marks = None


def _molecule_text(molecule: RegionMolecule) -> str:
    """Return the name that the molecule list of Curate and correct shows for ``molecule``."""
    return f"mol-{molecule.row}"
