<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0124 — The plot builder's composition unit, its one renderer, and its staleness and frame-time policies

- **Status:** accepted; its rule that the preview has the colors of the export is superseded by
  [ADR-0174](0174-the-analyze-preview-is-drawn-in-the-colors-of-the-window-theme-and-an-export-is-not.md)
- **Date:** 2026-11-16
- **Deciders:** bioedca (the acceptance criteria of #373, approved 2026-11-13; the plan change
  of 2026-11-14 that makes a version of an analysis set the composition unit, cards C4 and C5,
  approved again on 2026-11-14)
- **PRD anchor:** §7.7 FR-PLOT (composed plots), §7.9 FR-EXPORT, §4.1 (no PyQt in the base stack)
- **Milestone:** M17
- **Issue:** [#373](https://github.com/bioedca/tether/issues/373)

## Context and problem statement

FR-PLOT (PRD §7.7) has the application compose one plot from parts of one or more projects,
save the composition, open it again and export it. Before the builder (#374, #375, #376, #377)
can be written, four things have to be fixed:

1. **The composition unit.** What one entry of the layer list is, what it stores, and how it
   names its molecules.
2. **The renderer.** The preview and the export must be the same figure (FR-PLOT: "the exported
   figure is the figure that the user saw"). The export already renders with Matplotlib
   (`tether.analysis.plot_export`, [ADR-0044](0044-matplotlib-base-plot-export-backend.md)); the
   application's histogram dock draws with pyqtgraph.
3. **The staleness default.** A series can hold molecules whose idealization is stale
   ([ADR-0103](0103-the-project-dependency-graph-and-the-stale-rules.md)).
4. **The frame time.** Every time axis and every rate is in frames unless a `dt` is passed, and
   the default `dt = 1.0` silently mis-units a published number
   ([parameters](../reference/parameters.md#param-dt)).

The plan change of 2026-11-14 (#890) answered the first in outline: the composition unit is a
version of an analysis set (#934). [ADR-0109](0109-one-selection-argument-and-one-return-shape-on-the-population-functions.md)
then fixed the seam that version plugs into — the `MoleculeSelection` protocol that every
population function accepts as `molecule_keys` — and left the set itself to #934, which is not
built yet.

## Decision drivers

- **What is exported is what was seen.** One figure object, one renderer.
- **No PyQt in the base stack** (§4.1). `environment.yml` pins `matplotlib-base`, not
  `matplotlib`, on purpose: *"it ships the headless file backends (Agg/PDF/SVG) with NO Qt/Tk
  GUI toolkit, so it does NOT pull PyQt into the PySide6 base stack (keeping the §4.1 no-PyQt5
  invariant intact)"*. **Adding full `matplotlib` is therefore not an available fallback**: the
  pin is a deliberate lock decision ([ADR-0044](0044-matplotlib-base-plot-export-backend.md)),
  and the builder may not reverse it.
- **Never silent.** A molecule that is not plotted is counted on the series; molecules of two
  projects never pool unless an analysis set says so; a series in frames says it is in frames.
- **Reuse, don't re-implement.** The condition, movie and source-file grouping already exists on
  `ConditionQueryResult` (`by_condition`, `by_movie`, `by_source_file`).

## Considered options

**Composition unit.**

- **A. A series is a named `MoleculeSelection`.** A version of an analysis set (#934) is the
  series that spans projects; a `SavedSelection` — `(name, project_path, molecule_keys,
  filter)` — is the one-project series the builder can make now. Both are passed to the
  population functions through the one `molecule_keys` argument.
- **B. A condition is the unit.** Too coarse: a series of one movie or one source file, or of a
  tagged subset, could not be made; and it does not span projects.
- **C. A bare list of `molecule_key`.** No name, no N, no record of what produced it, and it
  would select the same keys in any project it is handed.

**Renderer.**

- **(i) Matplotlib in the preview through `FigureCanvasQTAgg`**, the same `Figure` that
  `plot_export` writes to PDF, SVG and PNG.
- **(ii) pyqtgraph in the preview, Matplotlib for the export.** Two renderers; the exported
  figure is a second drawing of the same data and can differ (ticks, bin edges drawn, fonts).
- **(iii) Full `matplotlib`.** Ruled out by the driver above. One finding is recorded here
  because it dates the reason the pin gives, not the pin: on 2026-11-16,
  `micromamba repoquery depends -c conda-forge "matplotlib=3.11.0=py312*"` lists `pyside6`, not
  a PyQt package, as the Qt binding conda-forge's `matplotlib` adds to `matplotlib-base` (also
  `tornado`). Full `matplotlib` would therefore no longer pull PyQt5 into the base stack. The pin
  stays all the same: the spike below shows `matplotlib-base` is enough, so the builder needs no
  lock change, and changing a lock is a decision of its own.

## Decision outcome

Chosen: **A** and **(i)**.

### The composition unit

- A **series** is one entry of the layer list. Its molecules are a `MoleculeSelection`
  (ADR-0109): a version of an analysis set (#934), one condition group inside one, or a
  `SavedSelection` of one project.
- `tether.analysis.saved_selection.SavedSelection` is Qt-free and holds `name`,
  `project_path` (resolved), `molecule_keys` and the `SelectionFilter` that produced it
  (the `query_molecules` arguments, plus the `(grouping, value)` of a preset). It serializes to
  a versioned JSON form (`SAVED_SELECTION_VERSION = 1`), so a composition survives a restart.
- **Its membership is frozen when it is made**, as an analysis-set version's is (#934: "a
  change of the membership makes a new version"). Editing a tag later never changes what a
  saved selection plots. The filter is kept beside the keys so the builder can show where the
  molecules came from and run it again as a *new* selection: `SelectionFilter.run` runs the
  query and then reapplies a preset's group, so a preset's filter on an unchanged project gives
  back exactly that preset.
- In any project other than its own, a `SavedSelection` names **no** molecule
  (`molecule_keys_in` returns an empty tuple), so the same keys in a copy of the project are
  never pooled by accident. Pooling across projects, re-linking a moved project and the
  checksum that decides it is the same project are #934's.
- The one-click presets (`preset_selections(project, by)`, `by` one of `condition`, `movie`,
  `source_file`) run `query_molecules` once and split it with the result's own `by_condition`,
  `by_movie` or `by_source_file`, in first-seen order; each selection is named by its group
  value and records it. An empty group value (the movie of a movie-less molecule from an
  analysis-only import) is named `(no movie)` and keeps the empty value in its group.
- **A preset by condition has a readable name (amended 2027-01-02, #2640).** Its name is the label
  that `tether.project.conditions.condition_labels` gives in that project, which is different for
  each condition. Its group keeps the id of the condition, and the id alone finds the molecules. So
  the menu, the layer and the figure name the construct. The name is frozen with the selection: a
  later correction of the condition does not change it.

  The form of the file does not change, so `SAVED_SELECTION_VERSION` and the version of the
  composition file stay as they are. A file from before this amendment opens with the ids that it
  holds as names. `save-composition` still takes the id, and the series that it saves has the label.

  A frozen version of an analysis set has the id in the label of a series of a condition. So
  `tether plot --set` finds the series of such a layer by the id in its group, in a file from before
  and in one from after. When there is none, it takes the series that has the name of the layer, as
  before. A condition group can have the same name as a condition. The name that Tether gave the
  layer, also with `(2)` after it for a second layer, is not a choice of a person. So it finds a series
  only if the series holds the condition in the project that the figure reads.

### The renderer: one, Matplotlib

The preview is a `FigureCanvasQTAgg` holding the `Figure` a `plot_export.render_*` function
returns, and the export writes that same `Figure`. pyqtgraph stays where it is (the trace and
histogram docks) and is not the plot builder's renderer.

**What the export writes (amended 2026-12-24, #377).** A canvas gives its `Figure` the size of the
window, and each draw moves the layout a little. So the builder keeps a copy of the `Figure`,
made with `pickle` after the renderer returned it and before the canvas takes it, and the export
writes that copy. The copy is not a second drawing: it holds the same artists, data and records,
and nothing is computed again. The files then do not depend on the window, and an export of the
same figure at the same `created_utc` gives the same bytes.

**Spike, run 2026-11-16 in the locked base environment** (Linux x86-64, conda-forge, versions as
`conda-lock.yml` pins them: Python 3.12.13, `pyside6` 6.11.1, `qt6-main` 6.11.1,
`matplotlib-base` 3.11.0, `qtpy` 2.4.3), with `QT_QPA_PLATFORM=offscreen`:

```python
import PySide6
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
```

Result: **it passes.** The import succeeds; `matplotlib.backends.qt_compat.QT_API` is
`PySide6`; a `FigureCanvasQTAgg` holding a histogram `Figure` draws at 300×200 under a
`QApplication`; the same `Figure` saves to PDF and SVG; and `PyQt5`, `PyQt6` and `PySide2` are
neither installed nor loaded. The Qt backends are pure-Python modules that `matplotlib-base`
ships; what `matplotlib` adds over it is the dependency on a Qt binding. `qt_compat` (3.11.0)
binds to a Qt module already imported, else to `QT_API`, else to the first binding it finds,
and in the base stack PySide6 is the only one. The spike is kept as a test,
`tests/test_analysis_saved_selection.py::test_the_renderer_spike_binds_matplotlib_base_to_pyside6`,
so the three-OS matrix re-runs it on every change.

**If it ever fails** (a lock bump that drops the Qt backends, or a platform where the canvas
does not draw), **the builder's export is blocked** on the build or platform where it fails,
and stays blocked until a new ADR picks a renderer that keeps FR-PLOT's guarantee that the
exported figure is the figure the user saw. Option (ii) is **not** a fallback: a pyqtgraph
preview beside a Matplotlib export is two drawings of the same data, and labelling the preview
as a preview does not make the export the figure that was seen, so shipping it would ship a
builder that breaks the requirement. Blocked means the builder says why it cannot export and
writes no figure, rather than writing one that was never on screen. On the three CI platforms,
the spike test imports `FigureCanvasQTAgg` and checks that it selects PySide6. A missing Qt
backend fails the test when PySide6 is present. Without PySide6, the test skips. A canvas that
imports but cannot draw can still pass this test. (Amended 2026-11-17 by
[#1192](https://github.com/bioedca/tether/issues/1192): as first accepted, this paragraph
named (ii) as the fallback, with the preview labelled, while also saying (ii) breaks "what is
exported is what was seen".)

### The staleness default: exclude, badge, stamped opt-out

What "stale" means is [ADR-0103](0103-the-project-dependency-graph-and-the-stale-rules.md)'s:
a fit is left out of the TDP, dwell and plot results unless the user asks to include stale fits.
For the builder (#375 implements it):

- **Exclude** by default: every model-derived series is drawn with `include_stale=False`, the
  default of the six population functions that read `/idealization` (ADR-0109).
- **Badge**: a series that excluded stale molecules shows how many it excluded beside its N, so
  a smaller N is never unexplained.
- **Stamped opt-out**: the user may turn `include_stale` on for one series; the export's
  provenance records the value for that series, so a figure drawn over stale fits says so.

**The model-Gaussian overlay.** Before #369, `population_model_gaussian_overlay` had **no**
staleness lever, **no** `molecule_keys` and **no** `include_rejected`: it drew the model's
Gaussians whatever the cohort, the hazard [parameters](../reference/parameters.md) describes in
its `include_stale` row. The other entry point with a missing lever was
`per_condition_apparent_e_histograms`, which selected by condition, key, category and tag but
not by molecule. #369 gave both the one `molecule_keys` argument, and gave the overlay
`include_rejected` and `include_stale`. The overlay's curves are still the model's own fitted
means, variances and populations, which no selection changes (ADR-0042, ADR-0109): the levers
decide only *whether* it is drawn. So **the builder warns before it draws the overlay over a
cohort with stale members** — the curves include the fit of molecules the series excluded or,
with the opt-out, of molecules whose traces have changed since.

### The frame-time policy

The builder takes `dt` from `/movies.frame_time` of the movies its series read, never from the
`1.0` default (#376 implements it):

- A series whose movies share one frame time is drawn in seconds with that `dt`.
- A series whose movies have **different** frame times is **refused** with the reason, never
  resampled or averaged — the FR-PLOT rule for series whose grids differ.
- A series with **no** frame time (`frame_time` is zero when the source movie declared none) is
  drawn on a **frame-index axis whose label says so**, and its rates are per frame.
- The `dt` used is recorded in the export's provenance for each series.
- **Only a verified frame time permits rates in s⁻¹ (amended 2026-12-24, #941).** "Frame time" in
  this policy is the verified one of the #911 record: the file's own, or a user's after the separate
  confirmation. Without it a plot that draws a rate (the dwell-time survival) is drawn per frame,
  each label says so, and the control for s⁻¹ is off with the reason. The setting `rate_unit` is
  `"s"` or `"frame"`. A plot that asks for `"s"` where it is not available is refused, and the
  application and the command line give one message. `"frame"` draws rates per frame although the
  frame time is verified. Neither lifts the refusal of a mix. Molecules with no linked movie (an
  analysis-only import) have no frame time, so beside molecules of a verified movie they are a mix.
- **A transition probability is per frame, so its plot needs one frame time too (amended 2027-01-01,
  #2669).** The transition-probability histogram has no time axis and no rate, and until this
  amendment it read no frame time. Each of its values is the probability that a frame in one state is
  followed by a frame in another, so it depends on the frame time:
    - *Why.* For a Markov process with the rate matrix `Q`, sampled every `Δt`, the matrix of the
      transition probabilities is `A = exp(QΔt)` ([The and Timmer 2006][the-2006]). Andrec, Levy and
      Talaga state the same dependence on `Δt` for the two-state model of a single molecule
      ([2003][andrec-2003]). With both rates at 1 s⁻¹, P(0 → 1) is 0.048 per frame of 50 ms and 0.091
      per frame of 100 ms. So a difference between two frame times is no evidence of a difference in
      the kinetics, and the values are not compared.
    - *Different frame times* are refused with the reason, as for a plot with a time axis: between
      layers, between the movies of one layer, and a verified frame time beside one that is not.
      A layer that reads no molecule has no value to compare, so it refuses nothing.
    - *No verified frame time*: the plot is drawn with a warning of its own, which says that the
      probabilities are per frame of an unknown length. A caller that passes no frame times gets the
      same. This is the rule above for a series with no frame time. The maintainer chose both rules on
      2027-01-01.
    - *What says it.* The axis and the title say "per frame". The line under the title and the footer
      give the frame time, or say that it is not verified. The `frame_time` record of each series holds
      `dt`, its source and the movies, and `"probability_unit": "per frame"` in place of `time_unit`.
    - The estimator and its numbers do not change, and no probability is converted to a rate. The plot
      is in `PER_FRAME_PLOTS` of `tether.services.plots`, not in `TIME_PLOTS`. The composition file
      does not change.

[the-2006]: https://doi.org/10.1098/rsif.2005.0078
[andrec-2003]: https://doi.org/10.1021/jp035514+

### The composition file (amended 2026-11-26, #1438)

The builder's save and open (#1438) need a file form of a whole composition, which the record
above does not fix. It is this:

- A composition file is one JSON object with exactly six keys: `format`
  (`"tether-plot-composition"`), `version` (an integer, `1` to `11`), `plot` (the `id` of a registry
  entry), `project_path` (the resolved project the plot reads), `series` and `parameters`. It
  holds no trace data. `series` is the layer list in drawing order; each entry is `label` and
  `selection`: the `SavedSelection` form above, or `null` for every molecule of the project.
  `parameters` is `model_name` and `states` (each state option the plot takes, by name).
- A reader refuses another `version`, an unknown key and a repeated label, with a message. A
  later field (#375's staleness choice, #376's frame time) is added with a new version, not
  read past.
- **Version 2 (amended 2026-11-29, #1482)** keeps #375's staleness choice: each `series` entry
  is `label`, `selection` and `include_stale` (a boolean, `false` leaving the series' stale fits
  out). Tether reads versions 1 and 2, and a save writes the lowest version that holds the
  composition (amended 2026-11-30, #1649): version 1, with no `include_stale` in any entry,
  when no series includes its stale fits, so a Tether that reads only version 1 still opens
  it, and version 2 otherwise. A version-1 entry has no `include_stale` and reads as `false`,
  the safe default, so a file saved before the choice was kept opens as it was drawn by
  default. Each version refuses a series key it does not have: a
  version-1 entry with `include_stale`, or a version-2 entry without it or with another key. On
  the command line a preset series takes the prefix `stale:` (`stale:all`) to include its stale
  fits.
- **Version 3 (amended 2026-12-08, #1765)** keeps #362's apparent/corrected E choice:
  `parameters` gains `efficiency`, `"apparent"` or `"corrected"`, and only a plot that can pool
  either efficiency (the FRET-efficiency histograms) takes `"corrected"`. Its series entries are
  those of version 2. A save still writes the lowest version that holds the composition: version
  3 only for a composition drawn in corrected E, and version 1 or 2 as above otherwise. A file of
  version 1 or 2 reads as apparent E, the efficiency it was drawn in. Each version refuses a
  parameter it does not have: `efficiency` in version 1 or 2, or a version-3 file without it.
  Opening a composition saved in corrected E reads the project's correction state; while that
  state does not allow the corrected view, `open-composition` says why and the builder refuses
  to open it, never drawing apparent E in its place. On the command line the option is
  `--efficiency`.
- **Version 4 (amended 2026-12-22, #1975)** keeps the display settings and the layer colors:
  `parameters` gains `settings`, an object with the settings the user changed from their defaults
  (`bins`, `time_bins`, `x_range`, `y_range`, `density` and `smooth`, those the plot takes), and
  each `series` entry gains `color`, `#rrggbb` or `null` for the renderer's own. A save writes
  version 4 only for a composition with a changed setting or a chosen color. A file of version 1
  to 3 has neither and reads as the defaults, which are the reader's own: a composition does not
  record a default it was drawn with. A setting the plot does not take, or a value out of its
  range, refuses the file. The command line has no option for a setting or a color; it opens and
  lists such a file.
- **Version 5 (amended 2026-12-24, #941)** adds the setting `rate_unit`, `"s"` or `"frame"`, to
  `settings`. A save writes version 5 only for a composition that states it, and version 1 to 4 as
  above otherwise. A file with no `rate_unit` is drawn in s⁻¹ where that is available, else per
  frame. A version-4 file with `rate_unit` is refused. On the command line the option is
  `--rate-unit`. `save-composition` refuses `"s"` where it is not available, and
  `open-composition` says why a file that states it cannot be drawn so.
- **Version 6 (amended 2026-12-24, #946)** keeps the footer of the figure: `settings` gains
  `footer`, the text that the user put under the plot, or `""` for a hidden footer. A save writes
  version 6 only for a composition whose footer is not the default one, and the lower version as
  above otherwise. The default text is never in the file: the reader makes it again from the
  project. A file of version 1 to 5 with a `footer` setting is refused.
- **Version 7 (amended 2026-12-27, #1894)** keeps whether rejected molecules are drawn:
  `parameters` gains `include_rejected`, `true` or `false`, the opposite of the **Exclude
  rejected** box (#643). A save writes version 7 only for a composition that draws rejected
  molecules, and the lower version as above otherwise. A file of version 1 to 6 has no such field.
  It reads as `false`, the default of every population function, also when the box was off at the
  save, because the file does not say so. A file of version 1 to 6 with the field, or a version-7
  file without it, is refused. Opening a composition draws the population that the file states,
  and the application sets **Exclude rejected** to match and says so. The box is one choice for
  the plots and the project fit, so the next fit follows it too. `save-composition` has no
  option for the choice on the command line, and `open-composition` prints it.
- **Version 8 (amended 2026-12-28, #2149)** keeps which fit of its model the plot was drawn with,
  because a new fit under the same name replaces the one before: `parameters` gains `fit`, an
  object with `n_states` and `created_utc`, or `null` when the fit is not known. `n_states` is the
  number of states that the molecules share, or `null` when each trace has its own states
  ([ADR-0110](0110-idealization-parity-gaps-per-trace-transition-matrix-refreeze-and-bound-lock.md)).
  `created_utc` is the time that the project stores with the model. A save writes version 8 for
  each composition of a plot that reads a model the project has, so a Tether that reads only
  version 1 to 7 refuses those files. The lower version stays for every other composition, as
  above. A file of version 1 to 7 has no such field: it opens as before, and nothing is said about
  its fit. A file of version 1 to 7 with the field, or a version-8 file without it, is refused.
  When the project holds another fit under the name, the composition opens and draws that fit,
  and the application names the fit of the file beside the one it draws. The fit is a fact about
  one project: a composition that is taken to another project leaves it out.
- **Version 9 (amended 2026-12-29, #2459)** keeps the error bars over replicates of
  [ADR-0180](0180-an-interval-resamples-whole-replicates-and-uses-student-s-t.md): `settings` gains
  `intervals`, `true` or `false`, for the plots that have such an interval. It says only that the
  intervals are drawn. The level is not in the file, because the data decides it at each draw. A save
  writes version 9 only for a composition with the setting on, and the lower version as above
  otherwise. Version 9 has the parameters of version 8, so it states `include_rejected`, and `fit` as
  an object or as `null` when the fit is not known. A file of version 1 to 8 reads as off, and one
  with the setting is refused. The command line has no option for it.
- **Version 10 (amended 2026-12-30, #2225)** keeps one model for each layer. After a separate fit of
  each condition, one plot can read a different fit for each series. Each `series` entry gains
  `model`: `null`, or an object with `name`, `states` and `fit`. `states` holds the state options of
  the plot for this series, and `fit` is that of version 8 for this model. A composition has one of two
  forms. Each series states its model, and `model_name` is `null`, `states` is empty and `fit` is
  `null` in `parameters`. Or no series states one, and `parameters` holds the one shared model, as
  before. A file with a mix is refused. A save writes version 10 only for the first form, and the
  lower version as above otherwise. A file of version 1 to 9 has no `model` in a series entry and
  opens as before, with one shared model; one with the key is refused, as is a version-10 file without
  it. The parameters of version 10 are those of version 9. State 1 of one fit and state 1 of another
  fit are not the same state, so each series states its own, and no rule matches the states of two
  fits. A plot that needs common states, the state-number distribution, is refused for series with
  different models. A model that lacks a molecule of its series does not draw it, and no other model
  is read in its place. A composition that is taken to another project leaves the `fit` of each series
  out. The command line has no option for this form, but `open-composition` and `tether plot` read it.
- **Version 11 (amended 2027-01-01, #2638)** keeps which molecules the histogram with model Gaussians
  counts: `settings` gains `only_fitted`, `true` or `false`, for that plot alone. Until this version,
  the histogram counted every molecule of a series, also one that the model does not hold, and nothing
  said so. The maintainer chose on 2027-01-01 that old plots keep their numbers and that new plots
  leave these molecules out ([ADR-0042](0042-a1-model-gaussian-overlay.md)).
    - A save writes version 11, with `true`, for each new composition of that plot with one model for
      all series, also when each molecule has a fit. An older Tether refuses the file, because it
      would draw the other histogram. A version-11 file of that form without the setting is refused.
    - A file of version 1 to 10 has no such setting, and it reads as `false`. A save of it keeps the
      lowest of those versions that holds it, so an older Tether still opens it. A file of version 1 to
      10 with the setting is refused.
    - With `true` and with `false`, a warning, the footer and the provenance file give the number of
      these molecules, and say whether the histogram counts them.
    - A composition with a model for each series has no such setting. A series never counts a molecule
      that its own model lacks (version 10).
    - The parameters and the series entries are those of version 10. The command line has no option for
      the setting. In the application, **Reset plot settings** sets it to `true`.
- Opening checks each series against the project: a series whose project cannot be found, or
  that names a molecule the project does not have, is named with what is missing and is left
  out of the layer list. It is never drawn from a guess. The builder reads one project, so a
  composition of a project other than the open one changes nothing.
- Saving and opening are the `save-composition` and `open-composition` service commands
  (`tether.services.compositions`), each with a command-line route (ADR-0100).

### Consequences

- Good: the builder has one type to put in a layer list, today, and #934's version drops into the
  same slot without a change to the population functions or to the builder's loop.
- Good: one renderer; the export path that already writes stamped PDF/SVG/PNG is the preview.
- Good: the base lock is unchanged; no new dependency.
- Trade-off: a `SavedSelection` does not follow its project when the file moves (it is matched by
  resolved path). Re-linking by checksum belongs to the analysis set (#934); a one-project
  selection is re-made with its recorded filter.
- Trade-off: the Matplotlib canvas is slower than pyqtgraph to redraw. The builder redraws on a
  change of the layer list, not per mouse event, so this is accepted; the trace and histogram
  docks keep pyqtgraph.
- Follow-ups: #374 (builder and save), #375 (levers and the staleness badge), #376 (frame time),
  #377 (export), #934 (analysis sets).

## More information

- Code: `src/tether/analysis/saved_selection.py`; tests:
  `tests/test_analysis_saved_selection.py` (run without a `QApplication`). The composition file:
  `src/tether/services/compositions.py`; tests: `tests/test_services_compositions.py` and
  `tests/test_analysis_section.py`.
- Related: [ADR-0044](0044-matplotlib-base-plot-export-backend.md) (the Matplotlib export and
  `matplotlib-base`), [ADR-0042](0042-a1-model-gaussian-overlay.md) (the overlay is the model's
  own Gaussians), [ADR-0103](0103-the-project-dependency-graph-and-the-stale-rules.md) (stale),
  [ADR-0109](0109-one-selection-argument-and-one-return-shape-on-the-population-functions.md)
  (the selection seam), #369, #890, #934.
- Evidence of the amendment of 2027-01-01 (#2669), read on that day as excerpts of the full texts in
  Scite, and checked in PubMed, with no retraction or correction: Y.-K. The and J. Timmer,
  *J. R. Soc. Interface* 3, 87–97 (2006), and M. Andrec, R. M. Levy and D. S. Talaga, *J. Phys. Chem.
  A* 107, 7454–7464 (2003).
- Number: `claim.py reserve-adr` cannot create its reservation ref from the cloud container that
  wrote this record (HTTP 403), so the number was taken as the next one free after checking
  `main` and every open pull request on 2026-11-16.
