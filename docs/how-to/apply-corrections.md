---
description: "Take a project from apparent E to corrected E: review and approve the leakage factor alpha and the gamma factor in the application."
---

# Correct a dataset for leakage (α) and gamma (γ)

## Who this page is for

You have a `.tether` project of extracted traces, curated or not. You want corrected E: the FRET
efficiency corrected for the leakage factor α and the detection-correction factor γ. This page
takes the project from apparent E to corrected E. Most of the steps run in the desktop
application.

## Before you start

- The project file, here called `movie.tether`.
- The desktop application. After an installer install, it starts with `tether-gui`. Open the
  project as in [Curate traces](curate-traces.md#1-open-the-project).
- Estimated factors. A project made with `tether batch` has them, with the default settings. A
  project made with `tether extract` has none yet. The application does not estimate α or γ, so
  first run the script in [Estimate the factors with a script](#estimate-the-factors-with-a-script).
- Molecules whose **acceptor bleaches before their donor**. Each needs a good stretch of
  signal on each side of that moment. Tether measures α on the frames after the acceptor
  bleaches and before the donor does. It measures γ on the step where the acceptor bleaches.
  With the default settings, each factor needs at least 10 such molecules. For α, the stretch
  between the two bleaches must be at least 20 frames long. For γ, the stretch before the
  acceptor bleaches must be longer than 20 frames. So must the stretch after it.
- Molecules whose [condition](../glossary.md#condition) is right. Tether estimates α and γ
  **for each condition in the project**. The α of a condition comes only from its own
  molecules. So does its γ median. A molecule with no own γ takes the median of its own
  condition.
- The right conditions. One sample on one optical setup can still give two conditions. An
  example is two laser powers. Each condition gets its own factors. Tether gives every
  molecule the provisional condition parsed from the filename of its movie. That key has no
  buffer, temperature or laser power. So two conditions that differ only there share one α.
- Movies you checked. Tether does not check the sample. Make sure that each movie holds
  molecules of one condition only. Confirm the condition of each movie.
- Enough molecules in **each** condition. The minimum of 10 applies to each condition on its
  own. A condition with fewer stays at apparent E, while the others are corrected.
- One project file is one experiment. A condition recorded on three days, in three project
  files, gets three estimates, one in each file. Tether does not pool them
  ([which molecules each factor rests on](../reproducibility.md#which-molecules-each-factor-was-estimated-on)).
- No rejected molecules you distrust. The α and γ steps read every molecule in the project,
  whatever its curation label. So a trace you rejected still enters both estimates when its
  bleach steps pass the checks above. If you rejected traces as contaminants or artifacts,
  [leave them out first](#leave-out-the-molecules-you-rejected).
- The donor half was right at extraction. Swapped channels make both factors meaningless. See
  step 5 of [Extract traces from a dual-view movie](extract-traces.md#5-check-that-it-worked).
- Run this **before** you idealize. Changing α or γ after a fit makes that fit stale. The
  transition and dwell-time analyses leave stale molecules out until you fit again.

### Leave out the molecules you rejected

Make a project of every molecule you did not reject, and correct that one instead:

```python
from tether.project.export import export_subset_tether

export_subset_tether("movie.tether", "accepted.tether")
```

The new project carries the background-subtracted traces that these steps read
([Export a subset project](export-results.md#export-a-subset-project)). Use
`accepted.tether` in place of `movie.tether` on the rest of this page. Also use it in the
steps after this page. A project imported for analysis only has no image crops and cannot be exported
this way.

## From apparent E to corrected E

Tether shows apparent E until a correction is approved. Apparent E is the FRET efficiency with no
correction for α or γ ([apparent E](../glossary.md#apparent-e)).

### What an apparent-E result can and cannot be used for

You can curate, idealize and plot on apparent E. It shows when a molecule changes FRET, and in
which direction. Apparent E is not corrected for bleedthrough (α) or γ. So its values cannot be
compared between setups. Only [corrected E](../glossary.md#corrected-e-accurate-fret) is the
accurate FRET efficiency.

The Analyze section shows a warning above each plot of apparent E. You cannot hide the warning
for good. Its **Go to corrections** button opens Curate and correct, and its link opens this page. The commands that read apparent E print the same warning on
stderr ([The apparent-E warning](../cli.md#the-apparent-e-warning)). What to write about either E
in a paper is on [Citing Tether](../citing.md#reporting-a-tether-analysis) and
[Reproducibility](../reproducibility.md#which-e-a-figure-used).

### The steps in order

Each step moves the project's correction state on. `tether status` prints the name of the state.
The window says the same in words, for example on the **Corrected review** panel of Curate and
correct:

- APPARENT_REVIEW: no correction factors yet, so E is apparent
- BLEEDTHROUGH_REQUIRED: the leakage factor α waits for your confirmation
- GAMMA_REVIEW: the γ evidence waits for your review
- CALIBRATION_BLOCKED: blocked, because no usable bleach step or no valid factor is known
- CALIBRATION_APPROVED: the factors are approved but not applied
- CORRECTED_REVIEW: the traces in corrected E wait for your review
- ANALYSIS_READY: ready, so corrected analysis is allowed
- CALIBRATION_STALE: out of date, because the calibration evidence changed

In APPARENT_REVIEW, [finish the initial curation](#before-step-1-finish-the-initial-curation)
first. The steps are:

1. [Run the correction pass](#1-run-the-correction-pass-in-the-application) in the application,
   and read its result.
2. If the pass corrected nothing for a condition, [answer the
   banner](#2-if-the-desktop-application-says-corrections-unavailable).
3. If you measured α or γ elsewhere, [give your own
   values](#3-if-a-factor-was-withheld-or-you-measured-it-elsewhere).
4. [Confirm α and approve γ](#4-confirm-and-approve-the-factors-in-the-application) on the
   **Factor review** dock. The state is then CALIBRATION_APPROVED, and **Corrected E** turns on.
5. [Apply the approved version](#5-apply-the-approved-version). The state is then
   CORRECTED_REVIEW.
6. [Review the traces in corrected E and finish the
   review](#6-review-the-traces-in-corrected-e-and-finish-the-review). The state is then
   ANALYSIS_READY.

## Before step 1: finish the initial curation

A project with no stored α or γ starts in APPARENT_REVIEW. A project that you made with
**Extract…** or `tether extract` is one. There, the correction pass and the approval are off.

!!! warning "This step cannot be undone"
    It covers the whole project, also the movies that you extract into it later. Curate your
    molecules first.

1. In **Curate and correct**, choose **Process → Review factors**.
2. On the **Bleedthrough** page, click **Finish initial curation**.
3. If molecules are undecided, Tether asks first and gives their number. To go on, click
   **Finish initial curation**. To change nothing, click **Cancel**. The undecided molecules stay
   undecided.

The state is then BLEEDTHROUGH_REQUIRED, and the button goes away. The project records who
finished the initial curation and when. **Finish curation…** in the **Curation** menu is another
step. It finishes one movie, and it does not change the correction state.

You do not need this step in a project that has α or γ already. `tether batch` and
[the script](#estimate-the-factors-with-a-script) make such projects.

To do it from the command line, close the application first:

```console
tether correct finish-initial-curation movie.tether --by ana
```

With undecided molecules, the command refuses and gives their number. Add `--allow-undecided`
to finish all the same.

## 1. Run the correction pass in the application

The correction pass records the correction method of each molecule. It reads the α and γ that
each molecule already carries. Run it after the factors are estimated, or after you change them:

1. Open the project in the desktop application.
2. Go to the **Curate and correct** section.
3. Choose **Process → Run correction pass…**.
4. To keep every molecule at apparent E on purpose, select **Apparent E only**.
5. Select **OK**.

The step runs in the background. While it runs, you cannot idealize or edit the project.
When it ends, a window shows each count of the result. It also shows the correction state
of the project. The window shows the result of this project only. So it closes
when you close the project or open another one.

This menu item does not estimate α or γ. It does not take a value of your own either. For
those, use [the script](#estimate-the-factors-with-a-script) and step 3, or step 2 when the
correction failed.

Two results look alike but are different:

- **Corrections unavailable** shows when no molecule has both factors. Every molecule stays
  at apparent E, and no factor is applied.
  [Check that the correction can be trusted](#check-that-the-correction-can-be-trusted) says what
  to check.
- **Apparent E by choice** shows when you selected **Apparent E only**. This is not a
  failure.

The menu item is available only in some correction states. Before Tether stores the first
α or γ, the state is APPARENT_REVIEW, and the item is off. The item is also off after an
approval. Those states are CALIBRATION_APPROVED, CORRECTED_REVIEW and ANALYSIS_READY. There,
a new pass would change the corrected traces behind the approval or the review.

The item is off, too, when the project holds a factor that you supplied in step 2 or step 3.
A pass from the menu would mark those molecules as estimated. Run step 3 again instead.

Hold the pointer over the item to see the reason.

## 2. If the desktop application says corrections unavailable

!!! warning "Corrections unavailable"
    A condition none of whose molecules has both factors stays at apparent E. The desktop
    application then shows a banner in the Browser of **Curate and correct**. The banner starts
    with `Corrections unavailable` and says what stays at apparent E. Those molecules carry
    `apparent-E (corrections unavailable)` as their `correction_method`.

The banner shows after a correction pass, and when you open such a project. It does not block
the window, and apparent-E analysis stays possible.

The banner shows in the correction states BLEEDTHROUGH_REQUIRED and GAMMA_REVIEW. It also
shows in CALIBRATION_BLOCKED. It does not show in CALIBRATION_STALE, where the factors must
be calculated again first.

The banner offers two ways out, and a way to decline both:

- **Load a donor-only sample…** adds the movies of a donor-only sample to the Import list of
  **Prepare**. Each file name needs the marker `Cy3_only`, set off by underscores or spaces,
  as in `WCBN_Cy3_only_001.tif`. A movie without it is not added, and the message names it.
  Rename a movie only if it is of a donor-only sample, then load it again.
- **Enter α and γ…** applies values of your own to one condition, as step 3 does. It offers
  only the conditions whose correction failed.
- **Keep apparent E** hides the banner. Nothing is written, and the project stays as it is.

Extract a donor-only sample into a project of its own. Use
[donor-anchored colocalization](../glossary.md#donor-anchored-colocalization), because its
molecules have no acceptor. Tether does not estimate α from that sample. Measure α on it
yourself, then enter it as below, with the sample as its source.

To enter α and γ:

1. Select **Enter α and γ…**.
2. Choose the condition. The list holds only the conditions that stay at apparent E for want
   of a factor. The first one is chosen for you.
3. Type γ. It must be a finite number above 0.
4. Type α. Leave it empty only when every molecule of the condition already has one. In the
   correction state BLEEDTHROUGH_REQUIRED, α is required even then.
5. Type the source, for example the sample or the calibration that you measured them on.
6. Select **Apply**.

A value that Tether refuses stays in the window, with the reason. Nothing is written then. Once
applied, the molecules of that condition are marked `manual`. The project records the values,
their source and your user name with its correction state.

That state is GAMMA_REVIEW afterwards. While another condition still stays at apparent E, the
state is CALIBRATION_BLOCKED instead, and the banner names that condition. Enter its values too.
If the correction itself fails, no molecule changes, and the banner offers the entry again.

A condition that you kept at apparent E on purpose is not a failure. The banner does not offer
it, and entering values for another condition leaves it at apparent E. A corrected condition is
not offered either. To replace the factors of a condition that did not fail, use step 3. When
no condition failed, **Enter α and γ…** is off. Hold the pointer over it to see the reason.

## 3. If a factor was withheld, or you measured it elsewhere

You may have α and γ from your own calibration of the same setup. Then give Tether those
values instead
([`alpha_override` / `gamma_override`](../reference/parameters.md#param-alpha-gamma-override)).

A molecule is corrected only when it has both factors. A withheld α means that γ was never
estimated. So in that case, supply both. A value you supply applies to one condition: name it
with `condition_id`. The other conditions keep their estimated factors.

Replace the two numbers, and the condition, with your own. Close the project in the application
first, and run the script with [Tether's Python](#estimate-the-factors-with-a-script):

```python
from tether.project.correct import compute_corrected_fret

result = compute_corrected_fret(
    "movie.tether", alpha_override=0.1, gamma_override=1.2, condition_id="my-condition"
)
print(f"{result.n_manual} molecules corrected with the values you supplied")
```

The `condition_id` is the one that [the script](#run-the-four-steps-in-order) prints. A project
with one condition may leave it out. In a project with several, a value with no `condition_id` is refused. So a factor
measured on one sample never reaches another. A value you supplied earlier for another
condition stays as it was.

Molecules corrected this way are marked `manual` in `correction_method`. So a reader of the
project can tell a supplied factor from an estimated one.

## 4. Confirm and approve the factors in the application

The **Factor review** dock of **Curate and correct** is a tab beside the Browser. Choose
**Process → Review factors** to bring it to the front. It has three pages, and each shows
the evidence for one decision. The list at its top picks the page. The page of the project's
correction state opens by itself.

**Bleedthrough** lists each condition with the α its leakage step estimated. It also shows the
latest version of the factor, with its source. To confirm a factor:

1. Select the condition in the table. The form takes its latest value, or its estimate.
2. Type α, choose its source and type the reference, for example the donor-only project.
3. Select **Confirm factor**.

The button stays off until α is in range and the source has a reference. The text below it
says what is missing. Once every condition has a confirmed factor, the state is GAMMA_REVIEW.

Confirm the α that the molecules of the condition carry. The form takes that value from the
estimate. **Approve** stays off while a confirmed α differs from the α of its molecules.

**Gamma** lists each molecule that γ was measured on. A row shows its bleach step and the
frames before and after it. It also shows the molecule's own γ. Select a row to see its
trace, with the two windows marked.

To leave a step out of γ, type the reason and select **Exclude**. **Include** takes it back.
The estimate of each condition above the table is computed again after each choice.
If the choice was stored but the project's state could not change, the text below the buttons
says so. Select **Include** again then.

Two molecules can share a molecule key. A choice is stored by that key, so it holds for both.
Tether names the rows and asks before it writes.

**Approve** freezes the factors as a correction version. It is off until each condition has a
confirmed α and a valid γ. The text below it names what is missing. Too many exclusions
withhold γ. The project then moves to CALIBRATION_BLOCKED.

**Blocked** gives the reason and the two ways out. One is new evidence: a donor-only sample, or
a step included again. The other is a value of your own with its source, as in step 2.

Confirm factor and Approve each write the page's report first. It is a JSON file and a PNG
image, in the folder `movie-reports` beside the project. The project records both files as
the evidence of your choice. **Save report…** writes the same report where you choose.
A factor that is confirmed already with the same values stores nothing and writes no report.

After **Approve**, the status bar reads `Approved the correction factors as version` and the
version number. The state is then CALIBRATION_APPROVED. The **Corrected E** checkbox turns on
([Where the corrected efficiency appears](#where-the-corrected-efficiency-appears)).

## 5. Apply the approved version

Applying the version writes its frozen α and γ to the molecules.

1. In **Curate and correct**, find the **Corrected review** panel on the left.
2. Click **Apply version**.

The status bar then reads `Correction version` with its number, `applied to`, and the number of
molecules. The state is then CORRECTED_REVIEW. If the panel is hidden, right-click the menu bar and
select **Corrected review**.

**Apply version** stays off in any state other than CALIBRATION_APPROVED. Hold the pointer over
it to see why. A molecule added after the approval is not in the version. It stays at apparent E.

### If the panel warns that the version has stale evidence

A movie extracted again after the approval changes the evidence that the version froze. The
panel then shows a warning below **Apply version**. It names the version and what changed.

You can still apply the version. Applying is the only way out of CALIBRATION_APPROVED.
But **Finish review** will refuse it in step 6. The way back has four steps:

1. Click **Apply version** to apply the stale version.
2. Click **Mark stale** on the same panel. The state is then CALIBRATION_STALE.
3. Click **Calculate again**. The state is then GAMMA_REVIEW, or BLEEDTHROUGH_REQUIRED without a confirmed α.
4. Approve a new version in step 4, and apply it.

After step 1, the panel warns again and names the next button. **Mark stale** stays off while
nothing that the review depends on is stale. **Calculate again** stays off outside
CALIBRATION_STALE. Hold the pointer over a button to see why it is off. If the approval says a
condition needs a γ, run the correction pass again first.

The command line sends steps 2 and 3 too: `tether calibration-changed` and
`tether calculate-again` ([Command line](../cli.md#tether-calibration-changed)).

## 6. Review the traces in corrected E and finish the review

1. Open the project in the desktop application, and go to **Curate and correct**.
2. Select **Corrected E** above the trace plots.
3. Go through the traces. Check the bleach boundaries and the analysis windows of each one
   ([Curate traces](curate-traces.md#set-the-analysis-window)).
4. On the **Corrected review** panel on the left, click **Finish review**.

The status bar then starts with `Review finished: snapshot`. It ends with
`corrected analysis is allowed`. The panel names the review snapshot, with its correction version
and who finished it. If the panel is hidden, right-click the menu bar and select
**Corrected review**.

**Finish review** stays off until the review can be finished. Hold the pointer over it to see why.
It needs the state CORRECTED_REVIEW and an applied version that still makes the corrected E. So
a correction pass run after the version was applied refuses it too.

To finish from the command line instead, close the application first:

```console
tether finish-review movie.tether --by ana
```

A later edit of a label, a category or an analysis window returns the project to
CORRECTED_REVIEW. The snapshot stays stored, and you finish the review again.

## Run the steps from the command line

Each step above has a command too. Use the commands to correct projects with a script, or
without the application window. Each command that changes the project takes its writer lock.
So close the project in the application first. `tether correct report` takes no lock.
[Command line](../cli.md#tether-correct) gives each option and exit code.

These commands do steps 1 to 6 for a project with one condition:

```console
tether correct show movie.tether
tether correct run movie.tether
tether correct bleedthrough movie.tether my-condition --alpha 0.1 --source donor-only-sample --reference donly.tether --by ana
tether correct approve movie.tether --by ana
tether correct apply movie.tether --by ana
tether finish-review movie.tether --by ana
```

Give `--alpha` the α that the molecules carry. `tether correct run` prints it for each
condition, with every digit. Give the actual source and reference of that α too. To use another
α, replace it first, as step 3 does. Otherwise `tether correct approve` refuses.

The first command changes nothing. It prints the correction state, and why each action is off.
Run it again after each step to see what comes next.

The pass exits with code 3 when a factor was withheld for some molecules. It exits with code 5
when no molecule has both factors. Then enter your own values, as step 2 does:

```console
tether correct override movie.tether my-condition --gamma 1.2 --alpha 0.1 --source "calibration of 2026-11-30"
```

To leave a molecule out of γ, as **Exclude** does, give its molecule key and the reason. The
JSON form of the first command gives each key.

```console
tether correct contributor movie.tether MOLECULE_KEY --exclude "two bleach steps" --by ana
```

The bleedthrough and approve commands write the report of their page first, as the application
does. To save a report yourself, as **Save report…** does, name the page:

```console
tether correct report movie.tether gamma
```

## Where the corrected efficiency appears

Tether stores α and γ on each molecule. It does not rewrite your traces.

Once the correction is approved, the **Corrected E** checkbox turns on in two places. One is
at the top of the trace panel, and the other is beside the FRET-efficiency histogram on
Analyze. One choice drives both. Each axis then reads *corrected E*, computed from the α and γ
of each molecule. The choice changes only what is drawn. Nothing is written to the project, and each
start of the application shows apparent E.

- A molecule with no valid α and γ is never drawn in corrected E. The trace panel shows its
  apparent E, with a note on the FRET plot. The histogram leaves it out and says how many.
- In corrected E the trace panel hides the idealized path. Its states were fitted on apparent E.
- A histogram figure exported with `export_figure` names its E on its axis and as `efficiency`
  in its provenance file.
- Before the approval, and in CALIBRATION_STALE, the checkbox is off. Its tooltip gives the
  correction state.
- If Tether cannot read the stored α and γ again, the trace panel's checkbox stays off. Its
  tooltip says so. It turns on again after the next read that succeeds. The box on Analyze is
  not affected.

The other population plots, the idealization and the `mean_apparent_e` column of the molecule
table all stay on apparent E. To compute a corrected efficiency outside these views, work frame
by frame. Use the background-subtracted D and A and each molecule's own α and γ, and summarize
only after that. Corrected E is not linear in apparent E. So the factors applied to `mean_apparent_e`,
`median_apparent_e` or a state mean do not give the corrected mean.
[Reading the exports elsewhere](../reference/exports.md#reading-the-exports-elsewhere) gives the
formula.

[Which E a figure used](../reproducibility.md#which-e-a-figure-used) says how to check which E a
figure shows.

## Estimate the factors with a script

The application does not estimate α or γ. A project made with `tether batch` has them already. For
a project made with `tether extract`, run the script on this section. Use the same script to run
the estimates again with settings of your own.

Run it with the Python that came with Tether. At the default install locations, it is
`~/tether/envs/tether/bin/python` on Linux and `~/Tether/envs/tether/bin/python` on macOS. On
Windows, it is `$env:USERPROFILE\Tether\envs\tether\python.exe`. Close the project in the
desktop application first.

Running photobleach detection a second time updates the bleach frames. It sets the analysis
window only of a molecule whose analysis window still spans the whole trace. An example is a
molecule with no bleach found the first time. So an analysis window that the first pass
shortened stays as it was. New α and γ settings take full effect.

### Run the four steps in order

1. Save this script as `correct.py` in the folder that holds the project.
2. Run it with Tether's Python.

```python
from tether.project.correct import compute_corrected_fret
from tether.project.gamma import compute_gamma
from tether.project.leakage import compute_leakage_alpha
from tether.project.photobleach import compute_photobleach

project = "movie.tether"

bleach = compute_photobleach(project)
print(f"{bleach.n_acceptor_bleached} of {bleach.n_molecules} acceptors bleach")

alpha = compute_leakage_alpha(project)
for c in alpha.conditions:
    print(f"{c.condition_id}: alpha = {c.alpha} from {c.n_qualifying} molecules")

if alpha.applied:
    gamma = compute_gamma(project)
    for c in gamma.conditions:
        print(f"{c.condition_id}: gamma = {c.gamma} from {c.n_qualifying} molecules")
        print(f"  {c.n_step_clean} of {c.n_step_evaluated} bleach steps clean")
        if c.few_clean_steps:
            print("  warning: gamma rests on few clean bleach steps")

result = compute_corrected_fret(project)
for c in result.conditions:
    print(f"{c.condition_id}: {c.n_corrected} corrected, {c.n_apparent} left at apparent E")
```

The order matters. Photobleach detection finds the frames that the other steps read. Tether
measures γ on leakage-corrected traces. So γ runs only when at least one condition has an
α. A condition whose α was withheld gets no γ either. Each line names its condition.

The last step decides, molecule by molecule, whether both factors are there. It records the outcome.

### Check that the correction can be trusted

Read the printed lines:

1. `alpha = None` means that α was **withheld** for that condition. Fewer than 10 of its
   molecules gave a usable estimate. Then its γ is skipped, and its molecules stay at
   apparent E. Tether does this on purpose. It does not guess a factor from too few traces,
   and it does not borrow one from another condition.
2. `gamma = None` means γ was withheld for the same reason.
3. The molecule counts after `from` are the molecules each factor rests on. A factor built on
   the bare minimum of 10 is a weaker basis than one built on hundreds.
4. `warning: gamma rests on few clean bleach steps` is a reason to check γ. On a clean step the
   donor rises as the acceptor drops. Here fewer than 65 % of the measured steps did. Noise
   alone can make many steps read clean by chance, so this γ may rest largely on noise. It may
   also be sound, because a step whose donor did not rise never enters γ. The γ is still
   stored. Check it, or use a γ measured another way
   ([step 3](#3-if-a-factor-was-withheld-or-you-measured-it-elsewhere)). `tether batch`
   writes the same warning in its log. The project records it as `few_clean_steps` in
   `/settings/gamma`
   ([`min_clean_step_fraction`](../reference/parameters.md#correction-factors),
   [ADR-0134](../adr/0134-a-gamma-from-few-clean-acceptor-bleach-steps-is-reported-with-a-warning.md)).
5. `0 corrected` means no molecule of that condition carries a correction.

Then look at the molecules themselves:

1. Export the molecule table, as in
   [Export results for a figure or another tool](export-results.md).
2. Read its `alpha`, `gamma` and `correction_method` columns
   ([molecule-table columns](../reference/exports.md#molecule-table-columns)).

`correction_method` reads `corrected` where both factors were applied. It reads
`apparent-E (corrections unavailable)` where one was missing.

The molecules of one condition share its α. When a condition's γ was computed, a molecule whose own bleach step qualified
keeps its own γ. Every other molecule of the condition takes the condition's median. When γ
was withheld, no molecule of that condition carries one. The project records each
condition's factors and counts under `conditions` in `/settings/leakage`, `/settings/gamma`
and `/settings/correction` ([reproducibility](../reproducibility.md#which-molecules-each-factor-was-estimated-on)).

The project records the settings that the α, γ and correction steps used. Photobleach
detection records none of its own.

You may run the steps again, and α may be withheld this time, for one condition or for all.
Then that condition's γ is cleared. The α step also removes the γ settings of the earlier run.
They describe a γ that a molecule no longer carries. Run the γ step again for the conditions
that kept their α. [Analysis parameters](../reference/parameters.md#correction-factors) lists
the settings, with what each one changes.

Then [run the correction pass](#1-run-the-correction-pass-in-the-application) in the
application, or go on to [step 4](#4-confirm-and-approve-the-factors-in-the-application).

## Next

[Idealize the traces](idealize.md).
