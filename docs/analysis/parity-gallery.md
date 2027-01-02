---
description: "What each of the seven tMAVEN analysis plots shows, and how the Tether plot differs from it. This page is about the plots, not numerical accuracy."
---

# Seven-plot parity gallery

**Who this page is for.** Anyone who used tMAVEN's analysis plots and wants to know which Tether
plot matches each one, and how the two differ. It assumes you know the tMAVEN plot types. It does
not assume you know Tether's code.

This page is about the plots, **not** about numerical accuracy. It says which plots exist in the
[analysis stage](../pipeline.md#analyze) and how they correspond. For the accuracy evidence, see
[Validation & benchmarks](../validation.md). That page has the validation oracles, the frozen
tolerances and the external benchmark.

## At a glance

Tether matches **exactly seven tMAVEN plot types**. The first six are in the **Plot** list of the
[**Analyze** section](../how-to/analyze.md#the-plots-of-the-list). The seventh is the trace panel,
where you curate.

- [A1, population histogram](#a1-1-d-population-histogram): how often each FRET efficiency occurs.
  In **Analyze**, it is **FRET-efficiency histogram**. With the model curves, it is
  **FRET-efficiency histogram with model Gaussians**.
- [A2, time-vs-signal histogram](#a2-2-d-time-vs-signal-histogram-synchronized-fret-heatmap): how
  the FRET efficiency changes with time. In **Analyze**, it is **Time-vs-signal heatmap**. Its
  post-synchronized form, A2b, is **Transition-synchronized heatmap**.
- [B1, transition density plot](#b1-transition-density-plot-tdp): which changes of state occur. In
  **Analyze**, it is **Transition-density plot**.
- [B2, survival and dwell times](#b2-survival-dwell-time-distribution): how long the molecules stay
  in a state. In **Analyze**, it is **Dwell-time survival**.
- [B3, transition probabilities](#b3-transition-probability-histogram): how likely each molecule is
  to change state. In **Analyze**, it is **Transition-probability histogram**.
- [C1, number of states](#c1-vbfret-state-number-distribution): how many states each molecule
  visits. In **Analyze**, it is **State-number distribution**.
- [D1, per-trace viewer](#d1-per-trace-viewer-tether-curation-trace-dock): the signals of one
  molecule.

Groups B and C need an idealization model. A2b needs one too, because it reads the [Viterbi
paths](../glossary.md#viterbi-path-state-path) of the model. A1, A2 and D1 draw without a model,
but the model curves of A1 and the state path of D1 need one.

The smFRET, [ND-Normalized and ND-Raw](../glossary.md#nd-normalized-nd-raw) signal modes are
variants of a plot type, not separate types.
[Post-synchronization](../glossary.md#post-synchronization) is a variant too. The
[Glossary](../glossary.md) defines the terms of this page.

You can still use each other tMAVEN plot through the [standalone-tMAVEN
hand-off](../idealize/standalone-tmaven-handoff.md). Tether does not reimplement it. Tether also
has plots with no tMAVEN counterpart, such as the raw FRET cloud and the donor–acceptor
cross-correlation. They make no parity claim, so they are not on this page.

## How Tether compares the plots with tMAVEN

A plot matches its tMAVEN counterpart in one of two ways:

- **Port.** Tether makes the same calculation as tMAVEN, so the values must be equal. A1, A2, B1
  and B2 are ports. The values that D1 plots are compared in the same way.
- **Re-derivation.** Tether stores one consensus model for all molecules. tMAVEN's B3 and C1 read
  an independent model of each trace. So Tether calculates these two plots from the stored Viterbi
  paths. These cases are called out per plot as *re-derivations*, not *ports*.

Two kinds of test check the match:

- On Linux, macOS and Windows, several tests compare Tether with a copy of a tMAVEN routine.
- A live test runs tMAVEN itself, at one pinned commit, on a committed dataset of 281 molecules and
  its consensus model. It compares the arrays behind each plot with Tether and with each copy.

A re-derivation must stay inside a measured limit. So must A2b, when Tether's own rows are compared
with the plot of the tMAVEN application. The limits are frozen in
[`plot_parity_limits.json`](https://github.com/bioedca/tether/blob/main/schema/plot_parity_limits.json).
Each limit is a total-variation distance: 0 means that two plots are identical, and 1 means that
they do not overlap.

The section [Source files and tests](#source-files-and-tests) names the file and the test behind
each plot.

## What the plots have in common

Tether leaves out two kinds of molecules by default. tMAVEN has no counterpart of either filter.

- **Stale molecules.** The inputs of the fit, such as the trace of the molecule, changed after the
  fit. Each plot that reads a model leaves them out, unless you set `include_stale=True`.
- **Rejected molecules.** Plots A1 to C1 leave them out, unless you set `include_rejected=True`.

[**Export figure…**](../how-to/analyze.md#export-the-figure) writes the figure that **Analyze**
shows, as PDF, SVG and PNG files. The provenance file beside them records the parameters of the
plot. A script can write the same files for A1 to C1, as [Draw a FRET
histogram](../how-to/analyze.md#2-make-and-save-all-three-plots) shows. This export does not
include D1.

---

## A1 — 1-D population histogram

**What it shows.** How often each FRET efficiency occurs in a population of molecules. The
histogram pools the frames in the analysis window of each selected molecule. The FRET efficiency is
apparent E, the proximity ratio `A/(D+A)`. You can draw the idealized model over the histogram: a
dashed Gaussian for each state, and their sum as a solid line. The figure gives the number of
molecules, *N* ([McCann 2010](#mccann2010), [Verma 2024](#verma2024)).

**How it differs from tMAVEN.** The histogram and the model curves are ports. These things differ:

- The signal axis is always a FRET efficiency. tMAVEN can also put normalized or raw intensity on
  it, with other limits.
- The *y* axis is linear. tMAVEN can also draw it on a log10 scale.
- Tether refuses to draw model curves for a model with no spread for each state, such as a
  threshold or k-means model. It does not make up a spread.
- Tether adds a confidence band from a bootstrap over the molecules, the BOBA-FRET method ([König
  2013](#konig2013)).
- Tether adds one histogram for each condition on shared axes.
- Tether adds an option that gives each molecule equal weight. The default gives each frame equal
  weight, as tMAVEN does.

**Settings.** The defaults are those of tMAVEN: 151 bins from −0.25 to 1.25, as a probability
density. You can also draw counts. The range is fixed, so values below 0 and above 1 stay visible.
A frame with a total of zero has no E. Tether leaves that frame out, and does not clip or replace
its value.

**Model curves.** The curves have 1001 points. They come from the means, the variances and the
fractions that are stored with the model. Tether does not fit the pooled E again.

**Corrected E.** The histogram can also pool corrected E. It then leaves out each molecule with no
valid correction, and counts those molecules.

**How closely it agrees.** On the 281 molecules, the 151-bin density histogram is equal to the
tMAVEN histogram. The dashed curves and the solid sum match tMAVEN to a relative tolerance of
1e-13. They are equal to rounding, and not bit for bit. Tether calculates the curves in one array
operation, and this moves a value by at most 1.44e-14 relative.

---

## A2 — 2-D time-vs-signal histogram (synchronized FRET heatmap)

**What it shows.** How the FRET efficiency of a population changes with time. The *x* axis is the
time, the *y* axis is apparent E, and the color gives the number of frames. It has two forms:

- **Raw.** Each molecule starts at the start of its analysis window.
- **Post-synchronized (A2b).** Each selected change of state is moved to the same column. Changes
  at different times then add up. The plot shows how the population comes to a transition and
  leaves it, on average ([Verma 2024](#verma2024), [McCann 2010](#mccann2010)).

**How it differs from tMAVEN.** Both forms are ports. These things differ:

- The *y* axis is always apparent E, and Tether does not clip it. Tether does not port tMAVEN's raw
  and normalized intensity axes.
- **The edge of an analysis window is not a change of state.** The tMAVEN application stores state
  0 outside each analysis window. So it synchronizes on these edges as if they were jumps. It also
  drops the last frame of a trailing dwell, because it sees the end of the analysis window as a
  jump. Tether does neither. The state 0 comes from how the application stores the model, and not
  from the method.
- **Tether keeps the last frame of the movie.** tMAVEN stops a trailing single-dwell window before
  the last frame of the movie. So it drops the final frame of an analysis window that runs to the
  end of the movie. Tether keeps that frame.
- Tether leaves out a frame index outside the trace. It never wraps it to the other end.

[ADR-0085](../adr/0085-a-trailing-dwell-keeps-the-last-window-frame.md) records the choices about
the edges of the analysis window and the end of the movie. Both differences are deliberate.

**Settings.** The defaults are those of tMAVEN:

- The heatmap has 100 time bins of 1 frame.
- It has 61 signal bins from −0.2 to 1.2. This is not the same as the 151 bins of A1, on purpose.
- In A2b, the change of state is at column 50, which is time zero. Times before it are negative.
  A2b has one more column, so it has 101.

`intensity_quantity` selects the trace layer that apparent E comes from: `"corrected"`, the
background-subtracted layer, or `"raw"`. A frame with no value, or outside the range, is left out.
The later frames do not move. **Analyze** ends the heatmap earlier when [fewer than half of the
molecules](../how-to/analyze.md#change-how-a-plot-looks-and-read-its-values) reach the later
frames.

**The post-synchronization window.** With `single_dwell=True`, the default, A2b uses the one dwell
before the change of state and the one dwell after it. With `single_dwell=False`, it uses a fixed
number of frames on each side. `from_state` and `to_state` select the transitions, and `-1` means
any state.

**How closely it agrees.**

- The raw heatmap is equal to that of tMAVEN. tMAVEN's array has one more time row, which is always
  empty.
- On tMAVEN's own rows, A2b is equal to the tMAVEN routine and to the plot of the application. This
  is true for both window shapes and for each of the five state selections of the test.
- On Tether's own rows, A2b is also equal to the tMAVEN routine. A trailing single-dwell window
  keeps the final frame of the analysis window in both, when photobleaching ends that window early.
  A dwell that ends at a jump stops before the frame of the jump in both.
- On Tether's own rows, A2b differs from the plot of the application, because of the edges of the
  analysis window. The largest frozen limit is a total-variation distance of 0.068.
- The frame at the end of the movie changes nothing on the 281 molecules. It never lands inside the
  time columns there.

---

## B1 — Transition density plot (TDP)

**What it shows.** Which changes of state occur, and how often. It is a 2-D histogram of the
idealized FRET efficiency before each change of state against the efficiency after it. Counts away
from the diagonal are transitions. The diagonal is no net change ([McKinney 2006](#mckinney2006)).

**How it differs from tMAVEN.** The counts are a port. These things differ:

- Tether always plots the **idealized** levels: the mean of each state. By default, tMAVEN plots
  the **raw** signal at the frames of each transition. Tether matches tMAVEN with that option off.
- Tether keeps the counts with no smoothing. In both tools, the smoothing and the log scale change
  only the picture.
- The smoothed view of Tether puts its spline knots at the bin centers, as the published script
  `checkTDP.py` does. In tMAVEN, there is one knot for each bin, from edge to edge.
- By default, tMAVEN does not interpolate (`hist_interp_res = 0`). In Tether, `interp_res=0` gives
  that view on the grid of bin centers.

**Settings.** The defaults are those of tMAVEN: 101 bins on each axis, from −0.25 to 1.25. The two
values of a transition are 2 frames apart (`nskip`). Only a frame where the state changes counts,
and a gap in the trace is never a transition. With `density=True`, the plot gives a probability
density. A plot with no transition in range stays at zero.

**Color scale.** The scale is logarithmic by default. An empty bin gets the lowest color of the
color map. For the counts, that color is one decade below the smallest bin that is not empty. So
the rarest transition stays visible.

**Smoothed view.** Tether takes the three steps of the script `checkTDP.py` of Campos-Chavez et al.
2024 ([doi:10.1038/s41467-024-50885-x](https://doi.org/10.1038/s41467-024-50885-x)):

1. A Gaussian filter of 1 bin on each axis.
2. A bicubic spline to 800 × 800 points, with negative values set to 0.
3. A division by the maximum.

These are the steps of the Python function. **Analyze** has [its own smoothing
setting](../how-to/analyze.md#change-how-a-plot-looks-and-read-its-values).

**How closely it agrees.** With no smoothing, the counts are equal to those of tMAVEN for `nskip`
of 1, 2 and 3. The smoothed view is equal to the array of the published `checkTDP.py`, on the seven
TDP sheets of the 2024 Source Data. A weekly test checks this. With `interp_res=0`, the smoothed
view is equal to a copy of the tMAVEN routine.

---

## B2 — Survival / dwell-time distribution

**What it shows.** How long the molecules stay in each state before they leave it. The curve is the
survival function `S(τ) = P(dwell > τ)`: the fraction of visits to the state that last longer than
τ. The decay constants *k* of the curve are the rates at which molecules leave the state.

Dwell-time distributions routinely need single-exponential, multi-exponential or stretched forms
([Lee 2012](#lee2012)). Survival analysis gives the exponentially distributed lifetimes directly
([Schrangl 2024](#schrangl2024)).

**How it differs from tMAVEN.** The dwells, the curves and the fits are ports. These things differ:

- Tether adds two-sided Student-*t* confidence intervals to the standard errors. It also returns
  the residuals with the fit. tMAVEN calculates the residuals when it draws the plot.
- A fit that fails gives empty values and a flag. It does not stop the analysis.
- In a double or triple fit, tMAVEN sorts the rates but not their errors. Tether keeps each error
  with its own rate.
- Tether gives a mean dwell time. tMAVEN 0.3.0 does not.
- tMAVEN can also draw a decay that comes from the transition matrix.

**Settings.** The fit is a single exponential by default. You can also choose a double, a triple or
a stretched one. These four forms have 2, 4, 6 and 3 parameters. Both tools use the same bounded
least-squares fit, and take the standard errors from its covariance.

In a script, the time per frame is 1 by default, so the rates are per frame. **Analyze** sets [the
unit of the rates](../how-to/analyze.md#rates-in-s1-or-per-frame) itself. After a fit, the
residuals show under the curve. A script can also get the dwell times as a density histogram of 51
bins.

**Which dwells count.** Tether counts the dwells in the same way as the tMAVEN routine:

- The last dwell of each molecule is always left out, because its end was not observed.
- In Tether, the first dwell is left out by default, because its start was not observed.
  `include_first=True` keeps it. Its end is observed only when no gap comes between it and the next
  state.
- A frame with no state ([`NO_STATE`](../glossary.md#no_state)) is removed first. So two parts of
  one state on the two sides of a gap become one dwell. Its length is the sum of the observed
  frames, and the frames of the gap do not count. See [How a `NO_STATE` gap changes the
  dwells](../reference/exports.md#how-a-no_state-gap-changes-the-dwells).

**How closely it agrees.**

- The dwells are equal to those of tMAVEN, value for value, with and without the first dwell. The
  survival curves are equal too. Each curve starts at `S(0) = 1`.
- The single, double and stretched fits give the same rates, amplitudes, β and R² as tMAVEN, to the
  tolerance of the optimizer. Both tools make the same call, but it can stop at a slightly
  different point on other builds of NumPy and SciPy. The values were bit-equal on one computer.
  They differed by up to 3.9e-6 relative on another. The test allows 1e-5, which is also the bound
  of Tether's own tests of the multi-exponential fits.
- The standard errors match those of tMAVEN, within a bound measured on Linux, macOS and Windows.
  The test first pairs each tMAVEN error with its own parameter
  ([ADR-0097](../adr/0097-the-2024-t-box-source-data-is-an-advisory-analysis-reference.md)).
- The triple fit is compared only when the test and tMAVEN use the same NumPy and SciPy. On
  different builds, this six-parameter fit can stop in another local minimum.
- The mean dwell time of the double and triple fits is compared with the same formula on tMAVEN's
  paired values.

---

## B3 — Transition-probability histogram

**What it shows.** How likely each molecule is to go from one state to another in one step. You
choose an ordered pair of states. The plot is a histogram of the one-step transition probability
`P(init → fin)`, with one value for each molecule. So it shows how the transitions of that pair are
**distributed across the molecules**, and not one consensus number ([McKinney 2006](#mckinney2006),
[van de Meent 2014](#vandemeent2014)). A smooth curve, a Gaussian kernel density estimate (KDE),
can be drawn over it.

**How it differs from tMAVEN.** This plot is a *re-derivation*, not a *port*. In tMAVEN, each trace
has an independent model, and the probability comes from the transition matrix of that model. The
program matches the states to the composite model by the nearest mean.

Tether stores one consensus model with one shared matrix, which gives one number for each pair. So
Tether estimates the probability of each molecule from its own Viterbi path. The two methods answer
different questions, and the two plots are not equal.

**How Tether calculates a value.** Tether counts the frames in `init` whose next frame is observed.
The probability is the fraction of these frames whose next frame is in `fin`. This is the
maximum-likelihood estimate.

A frame before a gap does not count. A molecule that is never in `init` with an observed next frame
has no value, and Tether leaves it out. In the same way, tMAVEN leaves out a value that is not
finite.

**Settings.** The defaults are those of tMAVEN: 25 bins from −0.05 to 1.05. The KDE has a bandwidth
of 0.25 and 100 points. You can draw a density or counts, and turn the KDE off. The pair can also
be a state with itself. There is no KDE for fewer than two values, or when all values are the same.

**How closely it agrees.** The live test compares six pairs of states on the 281 molecules. For
tMAVEN, each trace has its own "vb GMM + vb HMM" fit. Tether reads the consensus model. The
total-variation distance of the histogram and of the KDE stays inside its frozen limit for each
pair.

The measured distances are 0.29 to 0.94. They are large because the two methods answer different
questions.

---

## C1 — vbFRET state-number distribution

**What it shows.** How many different FRET states each molecule visits. It is a bar chart: the *x*
axis is the number of states, and the *y* axis is the number of molecules. So it shows how much the
molecules differ in their number of states ([Bronson 2009](#bronson2009) for the vbFRET
model-selection method, [van de Meent 2014](#vandemeent2014)).

**How it differs from tMAVEN.** This plot is a *re-derivation*, not a *port*. The tMAVEN plot
counts the states in an independent vbFRET model of each trace. Tether fits one consensus model and
stores the Viterbi path of each molecule. So Tether counts the different states that each path
visits. A state that a molecule visits twice counts once.

**Settings.** The first bar is 1 state, as in tMAVEN. tMAVEN's last bar is 10 states by default.
Tether's last bar is the highest count in the data, unless you set `states_high`. When your limits
leave a molecule out, the result says how many it left out. A molecule with no state at all does
not count, as tMAVEN counts only traces that have a model.

**How closely it agrees.** In tMAVEN 0.3.0, no fit stores the list that this plot reads. So on a
real model, tMAVEN draws no bars. The live test gives tMAVEN the state counts of its own fit of
each trace. The 281 molecules then divide as follows:

| States | 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| tMAVEN, a model of each trace | 1 | 175 | 75 | 30 |
| Tether, the consensus paths | 0 | 129 | 118 | 34 |

The total-variation distance is 0.167, which is inside its frozen limit.

---

## D1 — Per-trace viewer (Tether curation trace dock)

**What it shows.** The signals of one molecule against time: the donor, the acceptor and the total
intensity, and under them the FRET efficiency. A histogram at the right of each plot shows how
often each value occurs. The idealized state path is drawn over the FRET efficiency. In Tether,
this viewer is the trace panel where you [curate the traces](../how-to/curate-traces.md).

**How it differs from tMAVEN.** D1 is a new design of the tMAVEN viewer, and **not a port**. It
follows the layout and the conventions of tMAVEN, and it is not pixel-identical. This is a design
decision, not a gap. These differences are permanent:

- The FRET panel shows apparent E. Under an approved correction, **Corrected E** shows corrected E
  ([McCann 2010](#mccann2010), [Hellenkamp 2018](#hellenkamp2018)). tMAVEN shows its relative
  intensity there.
- Each histogram at the right has 40 bins. In tMAVEN, the number of bins is the square root of the
  number of frames in the analysis window, rounded down.
- tMAVEN draws the frames before, in and after the analysis window with opacities of 0.25, 0.9 and
  0.25. Tether puts a gray shade over the frames outside the analysis window. A dotted line marks
  the first-bleach frame of each channel.
- Tether adds the total intensity, and a switch between seconds and frames.
- Tether adds a plot of the donor–acceptor cross-correlation of the trace.

**Intensity modes.** The **Intensity** box has the three modes of tMAVEN: **Relative**,
**Normalized** and **ND-Raw**. They follow the definitions of tMAVEN.

**Axes and colors.** The FRET axis goes from 0 to 1. A frame with a total of zero has no apparent
E, so the curve has a gap there. By default, the donor is green, the acceptor is magenta, the FRET
efficiency is blue and the total is neutral. These colors are safe for color-blind readers. **View
→ Trace colors** also has the colors of tMAVEN: a green donor, a red acceptor and blue FRET.

**State path.** The path is a step line over the frames of the analysis window. Tether removes it
when you select another molecule, so a path never shows on the wrong trace.

**Cross-correlation.** This plot is under the other two, and tMAVEN has no counterpart. It goes
from −50 to +50 frames of lag, in seconds or in frames. It does not move with the time axis of the
traces. A trace that is too short for that axis shows a note in its place.

**How closely it agrees.** The live test compares the values behind the plot for all 281 molecules.
The time axis, the intensities, the apparent E and the idealized level are equal to those of
tMAVEN, except at 4 frames. The total is 0 at these frames. Tether shows no value there, and tMAVEN
divides by `total + 1e-300`.

Other tests check the layout, the labels and the colors.

---

## Calculate the plots in Python

Each of the plots A1 to C1 has a function that reads a project. `"vbconhmm"` is the name of the
model. The functions return the arrays behind the plots, and the
[API reference](../api/analysis.md) describes each one:

```python
from tether.analysis.dwell import population_dwell_times
from tether.analysis.histogram import (
    population_apparent_e_histogram,
    population_model_gaussian_overlay,
    population_time_signal_histogram2d,
    population_transition_sync_histogram2d,
)
from tether.analysis.state_number import population_state_number
from tether.analysis.tdp import population_transition_density
from tether.analysis.transition_prob import population_transition_prob_histogram

a1 = population_apparent_e_histogram(project)  # 151 bins over [-0.25, 1.25]
a1_model = population_model_gaussian_overlay(project, "vbconhmm")  # one curve per state + sum
a2 = population_time_signal_histogram2d(project)  # 100 x 61 over [-0.2, 1.2]
a2b = population_transition_sync_histogram2d(project, "vbconhmm", from_state=-1, to_state=-1)
b1 = population_transition_density(project, "vbconhmm")  # fresh molecules only, nskip=2
b2 = population_dwell_times(project, "vbconhmm", model="double")  # one analysis per state
b3 = population_transition_prob_histogram(project, "vbconhmm", init_state=0, final_state=1)
c1 = population_state_number(project, "vbconhmm")  # bars over the number of visited states
```

---

## References

Verified via [Consensus](https://consensus.app) during authoring:

- <a id="mckinney2006"></a>**[McKinney 2006]** McKinney, Joo & Ha. [*Analysis of single-molecule FRET trajectories using hidden Markov modeling.*](https://consensus.app/papers/details/3b073d160e935835b598eb6ac72bda7b/?utm_source=claude_code) Biophysical Journal. The paper that introduced the transition density plot (B1) alongside HMM idealization and BIC state counting.
- <a id="bronson2009"></a>**[Bronson 2009]** Bronson, Fei, Hofman, Gonzalez & Wiggins. [*Learning rates and states from biophysical time series: a Bayesian approach to model selection and single-molecule FRET data.*](https://consensus.app/papers/details/677d6975832a53f79a756d5511808c50/?utm_source=claude_code) Biophysical Journal. vbFRET — variational-Bayes model selection for the number of conformational states (C1).
- <a id="vandemeent2014"></a>**[van de Meent 2014]** van de Meent, Bronson, Wiggins & Gonzalez. [*Empirical Bayes methods enable advanced population-level analyses of single-molecule FRET experiments.*](https://consensus.app/papers/details/94863e6d77fa5458a6c4d0f9b231781f/?utm_source=claude_code) Biophysical Journal. ebFRET — the empirical-Bayes consensus population model underlying the shared transition matrix (B3, C1).
- <a id="lee2012"></a>**[Lee 2012]** Lee et al. [*Kinetics of the triplex-duplex transition in DNA.*](https://consensus.app/papers/details/a63aced3819b56c9a1a94b7a537deee5/?utm_source=claude_code) Biophysical Journal. smFRET dwell-time distributions fit with single- and double-exponential functions (B2).
- <a id="schrangl2024"></a>**[Schrangl 2024]** Schrangl et al. [*Advanced Quantification of Receptor–Ligand Interaction Lifetimes via Single-Molecule FRET Microscopy.*](https://consensus.app/papers/details/8e9bd690a9c85179b36f4936cd631a13/?utm_source=claude_code) Biomolecules. Survival analysis for exponentially-distributed interaction lifetimes (B2).

- <a id="mccann2010"></a>**[McCann 2010]** McCann JJ, Choi UB, Zheng L, Weninger K, Bowen ME. [*Optimizing methods to recover absolute FRET efficiency from immobilized single molecules.*](https://doi.org/10.1016/j.bpj.2010.04.063) *Biophysical Journal* 99(3):961–970 (2010). The accurate-FRET reference for the apparent-FRET / proximity-ratio distinction (A1, D1) and for the population-median γ aggregation window.
- <a id="verma2024"></a>**[Verma 2024]** Verma AR, Ray KK, Bodick M, Kinz-Thompson CD, Gonzalez RL Jr. [*Increasing the accuracy of single-molecule data analysis using tMAVEN.*](https://doi.org/10.1016/j.bpj.2024.01.022) *Biophysical Journal* 123(17):2765–2780 (2024). tMAVEN — the embedded idealization sidecar whose plot definitions this gallery is asserted against.
- <a id="konig2013"></a>**[König 2013]** König SLB, Hadzic MCAS, Fiorini E, Börner R, Kowerko D, Blanckenhorn WU, Sigel RKO. [*BOBA FRET: bootstrap-based analysis of single-molecule FRET data.*](https://doi.org/10.1371/journal.pone.0084157) *PLoS ONE* 8(12):e84157 (2013). BOBA-FRET — the molecule-level bootstrap confidence band on the pooled histogram (A1).
- <a id="hellenkamp2018"></a>**[Hellenkamp 2018]** Hellenkamp B, Schmid S, Doroshenko O, et al. [*Precision and accuracy of single-molecule FRET measurements — a multi-laboratory benchmark study.*](https://doi.org/10.1038/s41592-018-0085-0) *Nature Methods* 15(9):669–676 (2018). The multi-laboratory accurate-FRET benchmark behind the α/δ/γ correction convention (D1).

## Source files and tests

This table is for a reader who wants to check a plot against the code. The tMAVEN files are at the
pinned commit `10f4230`. tMAVEN registers the first six plots in
[`analysisplots.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/analysis_plots/analysisplots.py).
The live test of all seven plots is
[`test_analysis_plots_sidecar.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_plots_sidecar.py).

| Plot | tMAVEN source file | Tether module | Tests |
|---|---|---|---|
| **A1** | [`data_hist1d.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/analysis_plots/data_hist1d.py) | [`tether.analysis.histogram`](../api/analysis.md#tether.analysis.histogram) | [`test_analysis_histogram.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_histogram.py)<br>[`test_analysis_histogram_overlay.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_histogram_overlay.py) |
| **A2, A2b** | [`data_hist2d.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/analysis_plots/data_hist2d.py) | [`tether.analysis.histogram`](../api/analysis.md#tether.analysis.histogram) | [`test_analysis_histogram2d.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_histogram2d.py)<br>[`test_analysis_histogram_postsync.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_histogram_postsync.py) |
| **B1** | [`data_tdp.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/analysis_plots/data_tdp.py) | [`tether.analysis.tdp`](../api/analysis.md#tether.analysis.tdp) | [`test_analysis_tdp.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_tdp.py)<br>[`test_campos_chavez_2024.py`](https://github.com/bioedca/tether/blob/main/tests/test_campos_chavez_2024.py) |
| **B2** | [`survival_dwell.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/analysis_plots/survival_dwell.py)<br>[`dwells.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/modeler/dwells.py)<br>[`exponentials.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/modeler/fxns/exponentials.py) | [`tether.analysis.dwell`](../api/analysis.md#tether.analysis.dwell) | [`test_analysis_dwell.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_dwell.py) |
| **B3** | [`tm_hist.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/analysis_plots/tm_hist.py) | [`tether.analysis.transition_prob`](../api/analysis.md#tether.analysis.transition_prob) | [`test_analysis_transition_prob.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_transition_prob.py) |
| **C1** | [`model_vbstates.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/controllers/analysis_plots/model_vbstates.py) | [`tether.analysis.state_number`](../api/analysis.md#tether.analysis.state_number) | [`test_analysis_state_number.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_state_number.py) |
| **D1** | [`multi_plot.py`](https://github.com/GonzalezBiophysicsLab/tmaven/blob/10f4230b6d13c6d2ad67b05d801696b4a40eff4a/tmaven/trace_plot/multi_plot.py) | [`tether.gui.trace_dock`](../api/gui.md#tether.gui.trace_dock) | [`test_trace_dock.py`](https://github.com/bioedca/tether/blob/main/tests/test_trace_dock.py)<br>[`test_fret_efficiency.py`](https://github.com/bioedca/tether/blob/main/tests/test_fret_efficiency.py) |
| **Export of A1 to C1** | none | [`tether.analysis.plot_export`](../api/analysis.md#tether.analysis.plot_export) | [`test_plot_export.py`](https://github.com/bioedca/tether/blob/main/tests/test_plot_export.py) |
