---
description: "Draw a FRET-efficiency histogram, a transition-density plot and dwell-time survival curves from an idealized project, and save each as a figure."
---

# Draw a FRET histogram, a TDP and dwell-time survival plots

## Who this page is for

You have a `.tether` project whose molecules have been curated and idealized, as in
[Idealize traces into FRET states](idealize.md). You want the three population plots that most
smFRET papers report, each saved as a figure:

- A FRET-efficiency histogram.
- A transition-density plot (TDP).
- A dwell-time survival curve for each state.

The [Seven-plot parity gallery](../analysis/parity-gallery.md) shows what each plot shows, and
how it matches its tMAVEN counterpart. This page tells you how to make them.

## Before you start

- The project file, here called `movie.tether`, closed in the desktop application.
- The name of the fitted model. A whole-project fit or a `tether batch` run stores it as
  `vbconhmm`, and an ebFRET fit as `ebhmm`. The histogram needs no model.
- The molecules of one experimental condition. Each plot pools every molecule that the
  analysis admits, whatever its condition. So a plot of one condition needs a project or a
  `molecule_keys` selection with only the molecules of that condition.
- A project can hold more than one condition. Every molecule gets the provisional condition
  parsed from the filename of its movie. So make sure that each movie holds molecules of one
  condition only.
- One folder for each project. Run the script for each project in its own folder. Then
  the figures of one project do not overwrite those of another.
- Your movie's frame time in seconds. Dwell times and rates come out **per frame** unless
  you supply it.
- The Python that came with Tether. At the default install locations, it is
  `~/tether/envs/tether/bin/python` on Linux and `~/Tether/envs/tether/bin/python` on macOS.
  On Windows, it is `$env:USERPROFILE\Tether\envs\tether\python.exe`. You need
  it for the script only. The application window [exports a figure](#export-the-figure) without it.

## 1. Look at the plots in the application window

The **Analyze** section draws each population plot of Tether. It has three parts:

- **Plot** — the list of plots, in [three groups](#the-plots-of-the-list). A plot that reads a
  fit, such as the TDP, also shows the **Idealization model** to read. The dwell times and the
  transition probabilities also show the states.

  An [active fit](../reference/tether-format.md#active-fits) of an analysis set is first in the
  list of models. Its name there starts with `scan_candidates/`. The active fit of one condition
  is in the list only when [each layer has its own model](#a-model-for-each-layer). A stale active
  fit is last, and the plot leaves out its molecules.

  When you select another active fit, an open plot changes to it. A composition that you opened
  keeps the fit that it was saved with. When that fit is not the active one, a line above the
  figure says so.
- **Layers** — the series of the plot. A project opens with one series, **All molecules**.
  **Add selection** adds **All molecules**, or one series for each condition, movie or source
  file of the project. It also adds one series for each decision (**Accepted**,
  **Undecided**, **Rejected**), each category and each tag. A value is not offered when a
  molecule in it shares its key with a molecule outside it. **Remove** takes out the selected
  series. Each series has its own color on the figure.

  The name of a series that you add by condition is the construct. When two conditions have the
  same construct, the name also gives the other fields, such as the ligand. A composition from an
  earlier Tether keeps the name that it has, such as `cond-353fd5a76531`.
- **Plot settings** — the bins, the limits of the axes and the other settings of the plot. See
  [Change how a plot looks](#change-how-a-plot-looks-and-read-its-values).
- The figure. It is the same figure that an export writes. Its background and text take the
  colors of the window theme. In a dark theme, the error bars over replicates are also less
  transparent. An exported file always has black text on white.
  Under the figure, the population line says what each series holds and how many of its
  molecules the plot draws.

1. Open the project with `tether-gui movie.tether`.
2. Choose **View → Section → Analyze**.
3. In **Plot**, keep **FRET-efficiency histogram**, the first plot.

The histogram of **All molecules** shows. You do not add a series first. The population line
under the figure says which molecules the series holds, for example:

```text
All molecules: 398 molecule(s), accepted and undecided; the plot draws all 398.
```

A plot can draw fewer molecules than its series holds. For example, a plot that reads a fit
leaves out the molecules that have no fit. The population line then gives each count that the
plot left out, and the reason:

```text
All molecules: 398 molecule(s), accepted and undecided; the plot draws 373 of 398: 25 have no fit in the model 'vbconhmm'.
```

Point to a series in **Layers** to see its population line as a tooltip. The status bar also
names the plot and the count of each series. If a plot cannot be drawn, the status bar says so,
and the page gives the reason.

Rejected molecules are left out, and the population line says how many. To draw them too, clear
**Leave rejected molecules out of analysis** under the layer list. The box is on when the window
opens. The next project fit follows it too, and the
[**Idealize project** dialog](idealize.md#fit-the-whole-project-in-the-application) has the same box.

Curation can leave no molecule in a layer. A plot that reads a model then draws nothing, and the
page names the layer.

Choose **Transition-density plot** or **Dwell-time survival** in **Plot** to see the other two
plots over the same series. If the project has no fit yet, the section says so in place of the
figure. To save the plot as a figure, [export it](#export-the-figure). **View → Section → Curate and correct** takes you back to the traces.

### The plots of the list

**Plot** groups the plots, and says under each name what the plot shows. A plot that cannot
draw yet also shows the reason there, before you choose it. For example,
`Needs an idealization` means that the project has no fit.

Population:

- **FRET-efficiency histogram**: How often each FRET efficiency occurs, over all frames.
- **FRET-efficiency histogram with bootstrap band**: The histogram with a confidence band, from
  resampling the molecules.
- **Per-condition FRET-efficiency histograms**: One histogram for each condition, on the same
  axes.
- **FRET-efficiency histogram with model Gaussians**: The histogram with the curve of each
  state of the idealization. It needs a fit.
- **Time-vs-signal heatmap**: FRET efficiency against time, all molecules together.
- **State-number distribution**: How many molecules visit one state, two states and so on. It
  needs a fit. With one layer, the number of molecules, `N`, is under the title.

Kinetics:

- **Transition-density plot**: The FRET level before each change of state against the level
  after it. It needs a fit.
- **Dwell-time survival**: How long the molecules stay in one state before they leave it. It
  needs a fit.
- **Transition-probability histogram**: How likely each molecule is to go from one state to
  another in one frame. It needs a fit.
- **Transition-synchronized heatmap**: FRET efficiency against time, with the traces lined up
  at a change of state. It needs a fit.
- **Successive-frame FRET cloud (E at frame i vs i + 1)**: FRET efficiency in each frame
  against the next frame.

Quality checks:

- **Donor–acceptor cross-correlation**: How the donor and acceptor signals change together, at
  each time lag.
- **Donor–acceptor anticorrelation events**: When the donor and acceptor signals of each
  molecule move in opposite directions.
- **Raw FRET cloud**: The FRET efficiency of each frame against time, as points.
- **FRET-cloud support (alpha shape)**: The outline of the raw FRET cloud.
- **State-number hint (k-vs-RMSE elbow)**: A rough hint at the number of states, from clusters
  of the FRET efficiency.

A plot of the changes between states needs a fit with two states or more. These are the
transition-density plot, the transition-probability histogram and the transition-synchronized
heatmap.

Some plots have a code in Tether's requirements, such as B2. To see the code, choose
**Expert** in **Edit → Preferences…**, then point to the plot in the list.

### Change how a plot looks, and read its values

Point to the figure to read a value. The line under the figure gives what is under the pointer:

- On a FRET-efficiency histogram: the limits of the bin, and each series' value in it.
- On a heatmap: the time or the frame, the E bin and the count.
- On the transition-density plot: the bins of the initial and the final E, and the number of
  transitions.
- On any other plot: the position on the two axes.

The settings are under **Layers**. Each change draws the plot again:

- **Bins** sets how many bins the plot has.
- **Frames shown** sets how many frames the time-vs-signal heatmap counts. **Automatic** ends it
  at the last frame that half of the molecules reach. **Full length** counts every frame.
- **X axis** and **Y axis** set the lowest and the highest value the plot shows.
- **Reset plot settings** gives each setting its default again.

At the Expert detail level there are three more. **Bin width** sets the bins by their width.
**Draw a density** changes between a probability density and counts. **Smoothing (bins)** smooths
the transition-density plot. If you change the density or the smoothing, that setting also shows
at the Simple level.

The transition-density plot is smoothed when you open it, because a few hundred transitions fill
only a few pixels. The plot says so, for example `Smoothed for display (σ = 2 bins)`. This is a
display choice. The line under the figure still gives the number of transitions. A panel that is
too small for its text does not show the text. Set **Smoothing (bins)** to **Off** to see the
counts as they are.

When you open the heatmap, it leaves out the later frames, which fewer than half of the molecules
reach. The plot says where it stops and how many traces continue, for example
`Cut at 10 s: 10 of 30 traces go on, the longest to 16 s`. So the end of the plot is not the end
of the signal. Select **Full length** to see every frame. All the series of one heatmap have the
same time range, so you can compare conditions.

N counts each molecule that has a signal, and only those molecules set where the heatmap stops.
A heatmap with nothing to count says `No data` and has no colors.

To change how a series looks, select it in **Layers**:

1. Type its name in the box under the list. The legend shows the name.
2. Choose **Color → Choose color…**. **Automatic color** gives its first color back.

A heatmap, a cloud and the per-condition histograms have colors of their own. They do not use
the color of the series.

The name, the color, the limits and the smoothing never change the numbers behind the plot. The
other settings do. A different number of bins counts the same values again. The frames of a
heatmap that the plot leaves out are also not in an exported data table. An export records every
setting.

### See the molecules behind a part of a plot

You can select a part of a plot, see which molecules it comes from, and look at their traces:

1. Drag over the figure to select a part of it. Or type its limits in the fields under the
   figure.
2. Choose **Show molecules**. The list shows each molecule with data in that part, the
   molecule with the most data first.
3. Double-click a molecule, or select it and press **Enter** or choose **Open trace**.
   **Curate and correct** opens on that molecule. The frames of the selected part are marked on its trace.
4. Choose **Back to the plot** above the trace. The same part is still selected.

The line above the list gives the total of the part. It is the sum of the counts in the list:

```text
E 0.3957 to 0.7036, All molecules: 2631 frames from 28 molecules.
```

What you select, and what the list counts, depends on the plot:

- On a FRET-efficiency histogram, a range of E. The list counts frames. This is also true of the
  histogram with the bootstrap band and of the histogram with model Gaussians.
- On the time-vs-signal heatmap, a range of time and a range of E. The list counts frames.
- On the transition-density plot, a range of E before the change of state and a range of E
  after it. The list counts transitions. The trace has a mark on the frame before each one and
  on the next two frames. The plot takes the E after the change from the second of them.
- On the dwell-time plot, a range of dwell times. The list counts the dwells of the state that
  the plot shows. Dwells that start or end outside the trace are not in the plot, so they are
  not in the list.

The other plots have no parts to select. A part always holds whole bins, so its limits can move
a little when the list shows. The counts are those before smoothing. If you select no part,
**Show molecules** lists the molecules of all that the axes show.

The list is of one series. Select the series in **Layers** first. When a plot has one panel for
each series, a drag over a panel selects its series. **Clear** removes the selection. The selected part is
never in an exported figure.

The list can become a series of its own:

- **Add as layer** adds a series of the molecules in the list.
- **Add layer without them** adds a series of the other molecules that the plot reads from the
  same series.

A [composition](#save-the-composition-and-open-it-again) saves such a series with its molecules.
Tether does not add the series when a molecule in it shares its key with a molecule outside it.
A message then says so.

### The footer of the figure

Under each plot, a footer says what the figure shows, so that you can publish it as it is. It
gives the FRET efficiency, the replicates, the error bars, the state model and the Tether version.
For dwell times, it also gives the unit of the rates. For transition probabilities, it gives the
frame time.
For example:

```text
The plot shows apparent E. Technical replicates only: 3 movies, 212 molecules. No error bars or
intervals are drawn. Tether 1.0.0.
```

Read the replicate level before you publish a figure:

- **Technical replicates only** means that the movies are the only replicates. Tether says this
  for each series until an analysis set gives its movies a biological replicate.
- **Nested in biological replicates** means that each molecule is in a movie that has a biological
  replicate.

To change the footer, open the menu beside **Footer**, under the other settings of the plot:

- **Edit footer…** lets you write your own text. The default text follows the plot. Your own text
  stays as you wrote it, so read it again after you change the plot.
- **Show footer** hides the footer, and shows it again with the same text.
- **Default footer** puts the default text back.

An export always keeps the default text in its provenance file. The data tables that a script writes
have it too. The [exports reference](../reference/exports.md#the-footer-of-a-figure)
lists each part of the footer.

### Undecided molecules after a finished curation

Undecided molecules are drawn, as accepted ones are, until you
[finish the curation](curate-traces.md#6-finish-the-curation-of-a-movie) of their movie. A
finish can leave them out. Then no layer draws them, and each layer that holds them says so in
**Layers**, for example:

```text
All molecules — accepted only; 25 undecided left out
```

A finish that keeps them reads `accepted and undecided; 25 undecided kept`. The layer itself does
not change, so a saved composition still names its molecules. A later decision on a molecule of
the movie returns the movie to curation. Its undecided molecules are then drawn again.

### Fit the molecules a plot needs

A plot that reads a fit cannot draw a project with no fit. The section then shows **Idealize
now…** under its message. A project can also have a fit that lacks some molecules of a series. A
line above the figure then counts them, with the same button, for example:

```text
No fit in the model 'vbconhmm' — All molecules: 25 molecule(s).
```

**Idealize now…** opens the [**Idealize project** dialog](idealize.md#fit-the-whole-project-in-the-application).
**Idealize → Idealize project…** in the menu bar of this section opens it too. When a fit from
**Idealize now…** ends, the plot reads the new model and draws again. A fit takes the accepted
molecules, so the line can still count undecided ones after it.

The new model applies to every series of the plot. If the plot read another model before, a line
above the figure names both, for example:

```text
Plot now uses model ebhmm (previously vbconhmm).
```

Above it, another line always names the model of the plot. It gives the number of states and the
local time of the fit. So you can also see which model Tether chose when you opened the project.
For a model that you imported, it is the time of the import. A new fit under the same name
replaces the one before. The line then says so and gives the earlier fit, for example:

```text
Model vbconhmm: 2 states, fit of 2026-12-02 09:05 CET. It was fitted again. Before: 3 states, fit of 2026-12-01 11:15 CET.
```

A figure that you saved before the fit shows the earlier model. The counts of the two figures can
be equal. Look at the model before you compare them. Both messages stay until you choose another
model in **Idealization model**. A fit from a menu does not change the model of the plot.

### A model for each layer

You can [fit each condition separately](idealize.md#fit-each-condition-separately). Each layer can
then read the fit of its own condition.

1. Add one layer for each condition.
2. Check **One for each layer**, beside **Idealization model**. A question shows the model that
   Tether proposes for each layer. Tether finds the fit by the condition that it records, never by
   its name. The active fit of the condition is first, then the newest fit.
3. Choose **OK** to use these models. **Cancel** changes nothing.
4. To change the model or the state of one layer, select the layer. **Model of the layer** and the
   states then show the choices of that layer. A new model starts with its first states.

A layer has no proposal when its molecules are of two conditions or more. It also has none when its
condition has no fit of its own. The plot then names that layer, and draws after you choose a
model for it. A layer that you add later gets the fit of its condition in the same way.

The line above the figure names the model of each layer. The figure gives the number of states of
each fit and their levels under the title. Layers with the same fit share a line there. A long
model name is shortened in it. The footer and the provenance file give each name in full.

A model can lack some molecules of its layer. The plot leaves these out, and gives their number
beside the model. It never reads another model for them.

A state of one fit is not the same state of another fit, also when the levels are equal. So use
one model for all layers when a comparison needs common states. **State-number distribution**
needs them, so Tether does not draw it for layers with different models. Clear **One for each
layer** to go back to the model that all layers read before. Check it again, and Tether proposes
the models that you chose before.

A new fit does not change the model of a layer. **Show in Analyze** gives a fit of one condition to
the layers of that condition. For another layer, select the layer and choose the new model. If you
fit a model again and it has fewer states, its layers return to its first states. A line then
names each layer.

### The states of the dwell-time plot

**Dwell-time survival** draws one state of the fit. **State** lists each state by its E
level, the lowest first, for example `E ≈ 0.35 (state 1)`. The level is the mean that the fit
found for the state, in apparent E. The number in brackets is the state's index, which the
figure title and a saved composition use. If a new model lacks the chosen
state, the plot returns to its first states and a line says so.

A line above the figure counts the dwells and the molecules behind each series' curve. Where a
fit is drawn, it also gives the R² of the fit, for example:

```text
All molecules: 6 dwells from 3 molecules, single exponential fit R² = 0.182
```

The line does not say whether a fit is good. It gives the numbers, and you judge the fit.

### Rates in s⁻¹ or per frame

The figure of **Dwell-time survival** gives the rate `k` of the fit with its unit. The unit is s⁻¹
only when the frame time of each movie of the plot is verified. A frame time is verified when it
comes from the movie file, or when you confirm it.

Without a verified frame time, the times are in frames and the rates are **per frame**. Then
**Rates in s⁻¹**, in the plot settings, is off and you cannot select it. Its tooltip and the line
above the figure say why. To get rates in s⁻¹:

1. Open **Prepare**. On the **Import** dock, select the movie in the frame-time table under
   **Open project**.
2. Give the frame time if there is none, then select **Confirm frame time**. You can also use
   [`tether metadata`](../cli.md#tether-metadata).
3. Do this for each movie of the plot.
4. Open **Analyze** again. **Rates in s⁻¹** is now on.

The [footer of the figure](#the-footer-of-the-figure) names the unit too.

Clear **Rates in s⁻¹** to see the rates per frame when the frame time is verified. A saved
composition keeps this choice.

A plot of movies with different frame times is refused, in both units. Draw each frame time in its
own plot. Molecules with no linked movie have no frame time. Tether refuses to mix them with
molecules that have a verified one.

### Transition probabilities are per frame

**Transition-probability histogram** draws, for each molecule, the probability to go from one
state to another in one frame. So the value depends on the frame time.

For example, a molecule has the states 0, 0, 1, 1, 0 in frames of 50 ms. Then P(0 → 1) is 0.5.
Sampled every 100 ms, the same molecule has the states 0, 1, 0. Then P(0 → 1) is 1. So two values
at different frame times can differ with no difference in the kinetics.

The plot needs one frame time for all its molecules. It follows these rules:

- **One verified frame time.** The plot is drawn. The line under the title, the footer and the
  provenance file give the frame time.
- **Different frame times.** The plot is refused, and the reason names each frame time. This
  applies to two layers, and to the movies of one layer. Molecules with a verified frame time
  beside molecules without one are refused too. Draw each frame time in its own plot.
- **No verified frame time.** The plot is drawn, with a warning above it. The frames then have an
  unknown length, so do not compare the values with those of another movie.
  [Confirm the frame time](#rates-in-s1-or-per-frame) to remove the warning.

The frame time never changes a value of the plot. Tether does not convert the probabilities to
rates.

### Stale fits

A fit is *stale* for a molecule when the molecule's inputs changed after the fit. A new α or γ
does that, and so does a new extraction. A plot that reads a fit leaves the stale molecules of
each series out. Each series that left molecules out says how many beside its name in
**Layers**, for example:

```text
All molecules — 3 stale excluded (inputs changed since the fit)
```

The status bar says it beside the series' count too. You can draw the stale molecules of one
series anyway. Select the series and check **Include stale fits in the selected series**. The
row then says `includes 3 stale`.

The choice is per series. An export of the figure records it for each series in its provenance
file. The keys are `include_stale`, `stale_excluded` and `stale_included`, so a figure drawn
over stale fits says so. A saved [composition](#save-the-composition-and-open-it-again) keeps
the choice too, so the series opens again with its stale molecules drawn. A composition saved
before Tether kept it (format version 1) opens with every series leaving its stale molecules out.

The **FRET-efficiency histogram with model Gaussians** draws the model's own curves. They
come from the fit of every molecule the model was fitted on, the stale ones too. So when a
series has stale molecules, a warning above the figure says so. The histogram under the curves
leaves the stale molecules out unless you check the box.

The same histogram also leaves out the
[molecules that have no fit](#the-molecules-under-the-model-gaussians).

A series can be all stale, with its box unchecked. Then the plot cannot be drawn, and the
section says why. The series still says how many it left out in **Layers**.

The better fix is to [fit the stale molecules again](idealize.md#after-you-change-the-project).

### The molecules under the model Gaussians

**FRET-efficiency histogram with model Gaussians** draws the curves of a fit over a histogram. A
series can hold molecules that the fit does not have, for example molecules that you accepted after
the fit. The histogram leaves them out, as the other plots of a fit do. A line above the figure then
gives their number, for example:

```text
Layer 'All molecules': 4 of its 6 molecule(s) have no fit in the model 'vbconhmm'. The histogram leaves them out.
```

The footer and the provenance file give the number too. In the provenance file, the keys of each
series are `without_fit_excluded` and `without_fit_included`. To get these molecules into the plot,
[fit them](#fit-the-molecules-a-plot-needs).

The curve has the name `Stored fit; not refit to displayed layer.` in the legend. It always describes
all the molecules of the fit, and a series can hold only some of them. For example, one fit has the
molecules of WT and Mutant, and the plot has the series WT only. The histogram then shows WT, and the
curve shows the two together. To compare a series with a fit of its own molecules,
[use a model for each layer](#a-model-for-each-layer).

A composition that you saved before Tether left these molecules out keeps its numbers. Its histogram
counts them, and the line above the figure and the footer say so. To leave them out of such a plot,
choose **Reset plot settings**. This also resets the other settings of the plot.

### Export the figure

1. Click **Export figure…** under **Layers** and the plot settings. The button is off while the
   section shows no figure, and its tooltip gives the reason.
2. In **Destination**, give a folder and a name, or click **Browse…** to choose them. Tether
   proposes a name from the project and the plot. It starts in the folder of the project, or of
   your last figure.
3. To get the numbers behind the figure too, check **Also save the data (CSV)**. The box is off
   each time the dialog opens.
4. Click **Export**. If files with that name exist, Tether names them all and asks before it
   replaces them. On macOS, the save dialog of **Browse…** also asks if the name that you give
   has an ending.
5. Give each figure its own name. Tether deletes nothing, so the CSV files of an earlier figure
   with the same name can stay. The new provenance file does not describe them. Tether names these
   files in the question and after the export.

A name such as `movie-dwell-time-survival` gives four files:

- `movie-dwell-time-survival.pdf` and `.svg`, for a paper or a drawing program.
- `movie-dwell-time-survival.png`, for a slide.
- `movie-dwell-time-survival.provenance.json`, which records what the figure shows. For each
  series it gives the parameters of the plot. A plot that reads a fit also records the model and
  the choice about stale fits. A plot with a time axis records the frame time and its source. The
  transition-probability histogram records them too, and says that its probability is per frame.

The files hold the plot, the series, the colors and the limits that you see. Their size does not
follow the window: a figure of one panel is 6.4 × 4.8 inches. A very long footer makes it higher.
A `matplotlibrc` file on the computer changes neither the files nor the figure in the window.
Each file has the [footer](#the-footer-of-the-figure) under the plot. The last line gives the kind
of plot and the time.

With **Also save the data (CSV)** checked, the CSV files are in the same folder as the figure:

- `movie-dwell-time-survival.csv` holds the points that the plot shows.
- Some plots have more tables, each in its own file. This plot adds
  `movie-dwell-time-survival.model.csv` for the fitted curve and
  `movie-dwell-time-survival.fit.csv` for the rates.

The message under the button names each CSV file, and the provenance file lists them. Each CSV file
starts with `#` lines that name the project, the provenance file and the unit of each column.
[The numbers behind a figure](../reference/exports.md#the-numbers-behind-a-figure) describes the
columns.

Tether writes all the files or none. A large heatmap can take some
seconds. **Open folder** shows the files.

The export reads the figure and writes nothing to the project, so it stores no result snapshot
there.

### Save the composition and open it again

A *composition* is the plot, its idealization model and states, its settings, and its layer
list. Save it to come back to the same plot later.

- **Save composition…** writes the composition to a `.json` file. The file names the project
  and the plot. It names each series with its molecules, and the model and the states, also when
  each layer has its own. It
  holds no trace data. A later change of the project does not change it.
- **Open composition…** reads a file back. The plot, the model, the states and the settings are as
  you saved them. The layer list has the same series in the same order. Each series keeps its
  name and its color. A selection keeps the molecules it held when you saved it. **All molecules** has no fixed
  list. It is every molecule of the project when you open the file, also one added later.

A FRET-efficiency histogram saved with **Corrected E** checked opens in corrected E, on the
trace dock too. When the correction state does not allow corrected E, the file is not opened
and the section says why.

The file also keeps whether the plot draws rejected molecules. When you open it, Tether sets
**Leave rejected molecules out of analysis** to match. The section then says that the box
changed. The next project fit follows the box too. A file from before Tether kept this choice
opens with rejected molecules left out.

The file keeps the number of states and the time of the fit too. After a new fit of the model, the
plot uses the new fit. So it can differ from the plot that you saved. The section then
names the fit of the file under the buttons. The line above the figure names the new one. A file
from before Tether kept the fit opens with no such message.

Open the project of the composition first. When the file reads another project, the section
says so and changes nothing. A series can name molecules that are no longer in the project.
The section then names the series and what is missing under the buttons. It leaves that
series out and never draws it from a guess. A file of an unknown format version is refused
with a message.

A composition with a setting or a color you chose has format version 4. A composition that states
the unit of its rates has format version 5. One with a footer that is not the default has format
version 6. One that draws rejected molecules has format version 7.

Each composition of a plot that reads an idealization model has format version 8. One with error
bars over replicates has format version 9. One with a model for each layer has format version 10.
A new one of the histogram with model Gaussians, with one model for all layers, has format version 11.

An older Tether refuses a version that it does not know.

The command line has the same two actions:
[`tether save-composition`](../cli.md#tether-save-composition) and
[`tether open-composition`](../cli.md#tether-open-composition).

### Draw a saved composition from the command line

[`tether plot`](../cli.md#tether-plot) draws a composition file without the application. It writes
the figure that **Export figure…** writes, with the same provenance file. For example,
`tether plot dwell.json -o dwell.pdf` writes `dwell.pdf` and `dwell.provenance.json`.

To make the same figure for another project, name that project before the output:
`tether plot dwell.json day2.tether -o day2.pdf`. Each selection is then its filter, run in that
project. A selection that is only a list of molecules, such as a selected part of a plot, has no
filter. Tether refuses to draw it for another project.

To draw a frozen version of an analysis set, add `--set` and the name of the set. A layer that you
added by condition is then that condition of the set. If the condition is in a condition group, give
the layer the name of the group first. Tether also stores a
[result snapshot](../reference/exports.md#a-figure-with-its-result-snapshot) in the project.

## 2. Make and save all three plots

1. Save the script below as `plots.py` beside the project.
2. Set `dt` to your frame time.
3. If your fit is an ebFRET fit, set `model_name` to `ebhmm`.
4. Run the script with Tether's Python.

Each analysis takes its settings from one dictionary. The same dictionary goes into the
provenance file of the figure. So the record names every setting that made the plot.
`molecule_keys=None` means every molecule that the analysis admits. To analyze only some
molecules, put their keys there. Then the record names them too:

```python
from tether.analysis.dwell import population_dwell_times
from tether.analysis.histogram import population_apparent_e_histogram_ci
from tether.analysis.plot_export import (
    export_figure,
    render_dwell_survival,
    render_histogram1d,
    render_transition_density,
)
from tether.analysis.tdp import population_transition_density

project = "movie.tether"
model_name = "vbconhmm"
dt = 0.1  # seconds per frame: replace with your movie's frame time

hist_settings = dict(
    molecule_keys=None,
    intensity_quantity="corrected",
    bins=151,
    value_range=(-0.25, 1.25),
    density=True,
    per_molecule_equal_weight=False,
    include_rejected=False,
    n_resamples=1000,
    ci_level=0.95,
    seed=0,
)
tdp_settings = dict(
    molecule_keys=None,
    nskip=2,
    signal_bins=101,
    signal_range=(-0.25, 1.25),
    density=False,
    include_rejected=False,
    include_stale=False,
)
dwell_settings = dict(
    molecule_keys=None,
    dt=dt,
    include_first=False,
    model="single",
    ci_level=0.95,
    include_rejected=False,
    include_stale=False,
)

hist = population_apparent_e_histogram_ci(project, **hist_settings)
export_figure(
    render_histogram1d(hist),
    "histogram",
    tether_export="plot:a1",
    source=project,
    parameters=hist_settings,
)
print(f"histogram: {hist.histogram.n_molecules} molecules, {hist.histogram.n_samples} frames")

tdp = population_transition_density(project, model_name, **tdp_settings)
export_figure(
    render_transition_density(tdp),
    "tdp",
    tether_export="plot:b1",
    source=project,
    parameters={"model_name": model_name, **tdp_settings},
)
print(f"TDP: {tdp.n_transitions} transitions from {tdp.n_molecules} molecules")

dwells = population_dwell_times(project, model_name, **dwell_settings)
for state, analysis in dwells.items():
    export_figure(
        render_dwell_survival(analysis),
        f"dwell-state-{state}",
        tether_export="plot:b2",
        source=project,
        parameters={"model_name": model_name, "state": state, **dwell_settings},
    )
    if analysis.fit is not None and analysis.fit.success:
        rates = ", ".join(
            f"{rate:.3g} ± {ci:.2g}" for rate, ci in zip(analysis.fit.rates, analysis.fit.rate_ci)
        )
        print(f"state {state} (E = {analysis.level:.2f}): k = {rates} per second")
```

Each plot is written three times, as `histogram.pdf`, `histogram.svg` and `histogram.png`.
Beside them, `histogram.provenance.json` records what made the plot. The same is true of
`tdp.*` and of one `dwell-state-N.*` set per state.

The TDP uses a log color scale, so a rare transition stays visible next to a frequent one.
The `tdp.provenance.json` file records the scale. To get a linear scale, call
`render_transition_density(tdp, color_scale="linear")`.
The histogram carries a shaded 95% confidence band, drawn from 1000 bootstrap resamples of
the molecules. The resampling is seeded, so the band is the same every time the script runs
([`n_resamples`](../reference/parameters.md#param-n-resamples),
[`ci_level`](../reference/parameters.md#param-bootstrap-ci-level),
[`seed`](../reference/parameters.md#param-bootstrap-seed)).

The band shows technical variation only. For an interval over replicates, see
[Add error bars over replicates](#5-add-error-bars-over-replicates).

[Plot export](../reference/exports.md#4-plot-export-pdf-svg-png) describes the files.
To also save the numbers each figure shows, add `data_csv=True` to an `export_figure` call. It
writes the same files as **Also save the data (CSV)** in the application.
`histogram.csv` then holds the bins, the counts and the confidence band. A dwell plot adds
`dwell-state-N.model.csv` for its fitted curve and `dwell-state-N.fit.csv` for its rates.
[The numbers behind a figure](../reference/exports.md#the-numbers-behind-a-figure) lists every
column and its unit.

## 3. Check the result

1. The molecule count printed for the TDP can be **smaller** than that of the histogram. The
   reason is that the TDP counts only molecules that change state at least once. The TDP and
   the dwell times also leave out stale molecules. Those are molecules whose inputs changed
   after they were fitted, such as a new α or γ. If you corrected the project after you
   idealized it, [fit them again](idealize.md#after-you-change-the-project).
2. The TDP and the dwell times need a fit with an ordered state path. A Gaussian mixture has no such
   path, so Tether refuses both and gives the reason.
   [What each fit can be used for](../reference/exports.md#what-each-fit-can-be-used-for) lists
   each model.
3. A state can be missing from the dwell-time results. A state gets a curve only if at least
   one of its dwells both started and ended inside a trace. So a state that molecules stay in
   until the trace ends has no curve.
4. The dwell-time axis reads seconds when `dt` is anything other than 1, and frames at
    `dt = 1` ([`dt`](../reference/parameters.md#param-dt)). With a frame time of exactly
    1 second, the axis still says frames, but the numbers are the same. The printed rates are
    per second either way.

    One `dt` applies to every molecule. So it is right only when all the molecules come from
    movies recorded at that frame time. If your project holds movies recorded at different
    frame times, do these steps once for each frame time:

    1. Set `dt` to that frame time.
    2. Put the molecules of the movies with that frame time as `molecule_keys` in
       `dwell_settings`.
    3. Give the dwell files of this run names of their own. For example, use
       `f"dwell-100ms-state-{state}"` in place of `f"dwell-state-{state}"`. A run that
       reuses a name overwrites the files that the earlier run wrote.
    4. Run the script.

5. The script prints one rate for each state whose fit succeeded, from the
   single-exponential fit. After the `±` comes the half-width of its 95% confidence interval
   ([dwell-fit `ci_level`](../reference/parameters.md#param-dwell-model)). A state whose fit
   fails still gets its plot, but no rate. Too few dwells is one cause. For a two-exponential
   fit, set `model="double"` in `dwell_settings`. The script then prints both rates, slower
   first ([dwell-fit `model`](../reference/parameters.md#param-dwell-model)).
   `analysis.fit.mean_dwell_time()` gives one number for such a fit. It is the mean dwell
   time `(A1/k1 + A2/k2) / (A1 + A2)` and its propagated error. For rates fitted by another
   program, call `tether.analysis.mean_dwell_time`. First put each error beside its own
   parameter. tMAVEN sorts the rates and amplitudes, but not their errors.

The histogram here is of **apparent** efficiency, from the background-subtracted traces. To
report a γ-corrected efficiency instead, see
[Where the corrected efficiency appears](apply-corrections.md#where-the-corrected-efficiency-appears).

## 4. Fit Gaussians to the histogram

To report the population of each FRET state from the histogram, fit one Gaussian for each
state. Give one starting mean for each state. Add these lines to the end of `plots.py`:

```python
from tether.analysis.gaussian_fit import fit_gaussians

fit = fit_gaussians(hist.histogram, (0.0, 0.33))
if fit.success:
    for mean, fraction, error in zip(fit.means, fit.fractions, fit.fraction_stderr):
        print(f"E = {mean:.3f}: fraction {fraction:.4f} ± {error:.4f}")
```

The Gaussians come back in order of mean, whatever the order of the starting means. Each
fraction is the area of its Gaussian divided by the sum of the areas. The `±` is one standard
error of the fit. The area is `A·√(2π)·σ`, the area under the whole Gaussian.

To use the area inside the histogram range instead, pass `area="bin_sum"`. That area is the sum
of the Gaussian over the bin centres. The analysis of Fig. 5c in Campos-Chavez et al. 2024 uses
it. The two areas differ when a Gaussian goes past an end of the range.

The error is the precision of the least-squares fit to the bins. It does not include the
differences between molecules, because the frames of one molecule are not independent of each
other. [ADR-0120](../adr/0120-a-sum-of-gaussians-fit-of-a-fret-histogram-and-its-two-area-definitions.md)
has the method and how it reproduces the published numbers.

## 5. Add error bars over replicates

Molecules of one movie are not independent samples. An error bar for a publication usually counts
the biological replicates. A movie is a technical replicate. A biological replicate is a group of
movies that you name, for example the movies of one preparation.

### In the application

1. In **Analyze**, choose one of these plots: a FRET-efficiency histogram, dwell-time survival, the
   transition-probability histogram or the state-number distribution. The histogram can have the
   bootstrap band or the model Gaussians too. The other plots have no error bars.
2. In the settings of the plot, select **Error bars over replicates**.
3. Read the line under the title. It names the level of the intervals, or says why there are none.
   [Read the error bars](#read-the-error-bars) explains it.

The data decides the level. A layer that is a version of an analysis set uses the biological
replicates of that version. In every other layer, each movie is a technical replicate.

An interval needs at least 3 replicates. With fewer, Tether draws the plot without intervals. The
status line at the bottom of the window then gives the reason too.

The box belongs to the plot, and it is off by default. **Reset plot settings** turns it off again.
A [composition](#save-the-composition-and-open-it-again) keeps it, and **Export figure…** writes the
figure with its error bars.

### In a script

A script can name the biological replicates itself, with no analysis set. Add these lines to the end
of `plots.py`, and run it. It prints the `movie_id` of each movie:

```python
from tether.services.movies import read_movie_names

for movie_id, name in read_movie_names(project).items():
    print(movie_id, name)
```

Then give each movie the name of its biological replicate, by `movie_id`. This example adds the
error bars to the dwell-time plot of state 0:

```python
from tether.analysis.interval_plot import draw_intervals
from tether.analysis.replicates import population_intervals

replicates = {
    "movie-id-1": "preparation 1",
    "movie-id-2": "preparation 1",
    "movie-id-3": "preparation 2",
    "movie-id-4": "preparation 3",
}
intervals = population_intervals(
    project, dwells[0], model_name=model_name, assignment=replicates
)
figure = render_dwell_survival([("All molecules", dwells[0])])
draw_intervals(figure, [intervals])
export_figure(
    figure,
    "dwell-error-bars",
    tether_export="plot:b2",
    source=project,
    parameters={"model_name": model_name, "state": 0, **dwell_settings},
    data_csv=True,
)
```

You can also give `population_intervals` a FRET-efficiency histogram, a state-number distribution or
a transition-probability histogram. From the model Gaussians it gives the share of the frames and
the mean E of each state. Pass the same `molecule_keys` that made the result.

### Read the error bars

The figure has a band around the plotted values, which is a pointwise 95% confidence interval. On a
state-number distribution, each bar has an error bar in place of the band. Each value has its own
interval, so the band is not a statement about all values together. One thin line for each
replicate, or one point beside an error bar, shows how the replicates differ. A line under the title
says what the interval is:

- `Pointwise 95% CI, 3 biological replicates (nested)`: The interval counts the biological replicates.
- `Pointwise 95% CI, 6 movies (technical variation only)`: No movie has a biological replicate, so the
  interval counts the movies. It does not show how a new preparation would differ.
- `No error bars: 2 biological replicates, and 3 are needed`: There are too few replicates for an
  interval.
- `No error bars: 1 movie with no biological replicate`: Give that movie a replicate too, or leave
  its molecules out.

Each interval resamples whole replicates, not molecules. Read an interval with these limits:

- The interval of a share near zero is too narrow, and so is one near 100%. In a test, the true
  share was 2%. The 95% interval held it in only 81% to 86% of the data sets.
- An empty bin has an interval of zero width. It means "not observed" in these data. It does not
  show that the state is absent. The table `intervals` of the export marks such a value with
  `observed` = 0.
- An error bar can have no visible length. This does not show that the value is certain.

[ADR-0180](../adr/0180-an-interval-resamples-whole-replicates-and-uses-student-s-t.md) has the
method, its literature and its measured coverage.

## Next

[Export the results for a figure or another tool](export-results.md).
