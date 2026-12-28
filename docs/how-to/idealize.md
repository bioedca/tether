---
description: "Fit a hidden Markov model to the traces of a project to get the FRET states and the state of each molecule at each frame."
---

# Idealize traces into FRET states

## Who this page is for

You have a `.tether` project of extracted traces, ideally curated and corrected already. You
want Tether to fit a hidden Markov model to them. The model is a small set of FRET states. For
each molecule, it also gives the state the molecule is in at every frame. The
transition-density and dwell-time analyses read that fit.

## Before you start

- The project file, here called `movie.tether`.
- The tMAVEN sidecar, the separate environment every fit runs in. An installer sets it up
  for you, and nothing more is needed. From a source checkout, build it with
  [Guided sidecar setup](../idealize/standalone-tmaven-handoff.md#guided-sidecar-setup). Then
  set `TETHER_SIDECAR_PYTHON` to the interpreter it prints, or choose that interpreter with
  **Locate…** in the application. If a fit says that it cannot find the sidecar, see
  [Idealization cannot find the sidecar
  interpreter](../troubleshooting.md#idealization-cannot-find-the-sidecar-interpreter).
- For a fit from the command line instead of the application, a terminal where the `tether`
  command runs ([Command line](../cli.md#launching-tether-after-an-installer-install)).
- For a Python script instead, the Python that came with Tether. At the default install
  locations, it is `~/tether/envs/tether/bin/python` on Linux and
  `~/Tether/envs/tether/bin/python` on macOS. On Windows, it is
  `$env:USERPROFILE\Tether\envs\tether\python.exe`. Close the project in the desktop
  application before you run a script on it.
- Your curation done. The application fits the molecules you accepted. The command line fits
  every molecule you did not reject. So [curate the traces](curate-traces.md) first.
- Your corrections done. Changing α or γ after a fit makes it stale, so
  [correct the dataset](apply-corrections.md) first.

## Choose a method

- **For a population analysis:** fit the whole project with the **consensus VB-HMM**. That is
  one shared model across all molecules. This is Tether's default and what `tether batch` runs.
  The application offers it first.
  Use it unless you have a reason not to.
- **For per-molecule state selection under a shared prior:** fit the whole project with
  **ebFRET** instead. It learns a shared prior across the molecules while it chooses states
  molecule by molecule. It varies more from run to run than the consensus model.
- **To fit by hand in tMAVEN's own application window:** use **Process → Hand to tMAVEN…**.
  Fit and edit there. Then bring the result back with **Process → Import return leg…**.
  [Standalone-tMAVEN hand-off](../idealize/standalone-tmaven-handoff.md) covers it.

## Fit the whole project in the application

1. Open the project with `tether-gui movie.tether`.
2. In the **Curate and correct** section, press **I**, or choose **Process → Idealize
   project…**. The **Idealize project** dialog opens. The **Analyze** section has an
   **Idealize** menu for it too.
3. Choose the **Method**: **consensus VB-HMM (vbconhmm)** or **ebFRET (ebhmm)**.
4. Choose the **State count**: **Automatic** tries one to four states and keeps the count with
   the largest ELBO. **Fixed** uses the count you type.
5. Choose the **Molecules**: **Accepted molecules** by default. A project with several
   conditions has three choices
   ([Fit each condition separately](#fit-each-condition-separately)). A line below says what the
   fit takes, for example `Fitted: accepted only; 25 undecided left out.`. Undecided
   molecules join the fit only when you
   [finished the curation](curate-traces.md#6-finish-the-curation-of-a-movie) of their movie
   with **Keep them**. Clear **Leave rejected molecules out of analysis** to fit the rejected
   molecules too. The **Analyze** section has the same box, and the two always agree.
6. Click **Run**. The status bar reads `Idealizing project` and the method.

The fit runs in the background, and the dialog stays open. It shows the stage of the fit, the
count of the fits, and the time since the fit started. For example, `Fitting state count 2 of
4` and `Elapsed 0:42`. **Automatic** runs one fit for each state count it tries.

You can close the dialog while the fit runs. Press **I** to open it again. You can still browse
the molecules, but every change to the project waits for the fit. The right end of the status
bar shows the progress too. **Cancel**, in the dialog or in the status bar, stops the fit
before its model is written. The project is then unchanged.

When the fit is done, the dialog shows a summary. It gives the molecules fitted, the model and
its number of states. It also gives the molecules skipped and why. For example:

```text
Fitted 2 molecules with consensus VB-HMM. Model vbconhmm: 2 states (chosen by the largest ELBO).
Skipped: 1 rejected and left out of analysis, 3 not accepted yet.
```

Undecided molecules that a finished curation leaves out are counted as
`undecided and left out by a finished curation`.

**Show in Analyze** opens the Analyze section, where the plots read the new model. After a
cancelled or failed fit, the dialog says so and names the models the project keeps. The status
bar gives the method, the state count and the molecule count:

```text
Idealized the project with consensus VB-HMM: 2 states, 2 molecules fitted (model vbconhmm)
```

A fit of the whole project is stored under the name of its method, `vbconhmm` or `ebhmm`. It
replaces a model of the same name, and the dialog says so before you start. A stepped line is drawn over
the blue efficiency trace of the selected molecule, if the fit included it. Select another
fitted molecule to see its line. The line is black in
the light theme and white in the dark theme
([Application window themes and trace colors](../reference/gui-theme.md#trace-colors)).

### Fit each condition separately

When the project holds two conditions or more, **Molecules** has three choices:

- **All conditions, one shared model**: one fit of all the accepted molecules. All the conditions
  share the states and the kinetics of that model.
- **One condition**: a fit of the accepted molecules of the **Condition** you choose. **Model
  name** holds the name of the new model, which you can change.
- **Fit each condition separately**: one fit for each condition, one after another. Each condition
  gets its own states and kinetics, and a model of its own.

The third choice shows a table with one row for each condition. Clear the check box of a condition
to leave it out. The row gives the molecules that are eligible, rejected and undecided. The
eligible molecules are those that the fit takes now. The table follows the curation while the
dialog is open.

A condition with no eligible molecule is off, and its row says so. A line below the table counts
the molecules that have no condition. No condition fit takes them.

The **Method** and the **State count** apply to each condition. With **Automatic**, each condition
gets the state count that its own molecules support best.

**The names.** A model gets the label of its condition and the method as its name, for example
`WT_vbconhmm`. So it does not replace the fit of the whole project. You can change each name in the
**Output model** column. **Run** stays off while a name is empty, not allowed, or the same in two
rows.

**When a model has the name already,** the dialog says so and gives two choices:

- **Keep both**: the new model gets the next free number, for example `WT_vbconhmm_2`. This is the
  first choice.
- **Replace existing condition fits**: the new model takes the place of the earlier one. You can
  choose it only when each earlier model is a fit of the same condition with the same method.

While the fits run, the dialog shows the condition and the state count, for example `Condition 2 of
3: fitting K = 3 of 4`.

**When you cancel,** the condition that runs is not saved. The models saved before it stay in the
project. The dialog and the status bar say which conditions are saved and which are not:

```text
Idealize project cancelled: saved WT; not saved M1 (cancelled), C (not started)
```

**The result.** A run of **Fit each condition separately** ends with a table. It gives the state of
each condition, the molecules fitted, the number of states (K) and the model. A failed condition
shows its reason, and the other conditions still run. **Retry failed** runs only the failed
conditions again. Select a row and click **Show in Analyze** to open the model of that row.

From the command line, the same fits are
[`tether idealize --each-condition`](../cli.md#fit-each-condition-separately). They fit every
molecule that is not rejected, so their models can differ from those of the dialog.

### If the dialog cannot find the sidecar

The dialog says that Tether cannot find the sidecar, and **Run** stays off. Then:

1. Click **Locate…**.
2. Choose the Python file of the sidecar environment. After an install, the environment is the
   `envs/sidecar` folder in the install folder. Its Python is `python.exe` in that folder on
   Windows and `bin/python` on Linux and macOS.

Tether checks the file before it uses it. A file that cannot be the sidecar's Python is
refused, and the dialog says why. When the file passes, **Run** turns on. Tether stores the
file on this computer and uses it for the next fits, also after a restart. The **Install
guide** link opens [Install Tether](../install.md).

A file can pass this check and still not start as the sidecar. An example is the Python of an
environment without tMAVEN. The fit then fails, and the project is unchanged. While a chosen
file is in use, the dialog names it and keeps **Locate…**, so you can choose another one.
**Use the default** forgets the chosen file, and Tether looks for the sidecar where it looks by
default again. If a fit still cannot start the sidecar,
see [Idealization cannot find the sidecar
interpreter](../troubleshooting.md#idealization-cannot-find-the-sidecar-interpreter).

The fit is the same as `tether idealize` with the same choices. A fit from the dialog stores
the same model as `idealize_molecules` with the same arguments.

### See the fit in the Jobs panel

The **Jobs** button is at the right end of the status bar. It reads `1 running` while the fit
runs. A fit, a preview, an extraction and an export are each a job.

Click **Jobs** to open the **Jobs** panel. When the button has the focus, **Space** opens it
too. The panel gives each job of the session, newest first:

- its name
- its progress, for example `2 of 4`
- the time since it started
- its result line

**Cancel** in the panel does the same as **Cancel** in the status bar. A job that cannot stop
has no **Cancel**.

When a job ends, the button reads `● finished` until you open the panel. The status bar also
gives one line on how the job ended. **Go to result** of a finished fit opens the **Curate and
correct** section. The panel keeps the jobs until you close Tether.

A section shows the project that is open now. So after you open another project, **Go to
result** of an earlier project's fit is not available. Its tooltip names the project of the
result. Open that project again to use it.

## Fit the whole project from the command line

1. Close the project in the desktop application.
2. Run this command:

```console
tether idealize movie.tether
```

It fits every molecule that is not rejected and stores the result as the `vbconhmm` model.
Tether tries one to four states and keeps the count the data support best. The command
prints the method and the state count it kept. It also prints the ELBO of each state count
it tried and the number of molecules it fitted. To fix the count yourself, add `--nstates`
([`nstates`](../reference/parameters.md#param-idealize-nstates)):

```console
tether idealize movie.tether --nstates 2
```

For ebFRET, add `--method ebhmm`
([`model_type`](../reference/parameters.md#param-model-type)). It is stored as the `ebhmm`
model, beside any consensus fit:

```console
tether idealize movie.tether --method ebhmm
```

A fit refuses to replace a model of the same name that is already in the project. To fit
again, add `--overwrite`. Add `--seed` and a number to make the fit repeatable. The same
project, options and seed then give the same model.

[`tether idealize`](../cli.md#tether-idealize)
lists every option and the exit codes. Code `3` means the sidecar could not start. The
project is then not changed.

The command is the same fit as `idealize_molecules` in Python. To fit from a script, save
this as `idealize.py` beside the project. Run it with Tether's Python:

```python
from tether.project.idealize import idealize_molecules

stored = idealize_molecules("movie.tether")
print(f"{stored.model_name}: {stored.nstates} states over {len(stored.molecule_keys)} molecules")
print("state levels:", stored.means)
```

The options are arguments there: `nstates=2`, `model_type="ebhmm"`, `overwrite=True` and
`seed=1`.

A large project can take a long time, and the first fit of a session is slow. A fit can be
stopped for running too long. Then see
[Idealization times out, or is restarted repeatedly](../troubleshooting.md#idealization-times-out-or-is-restarted-repeatedly)
([`timeout`](../reference/parameters.md#param-sidecar-timeout)).

## Check that it worked

1. The status bar, the command or the script gives the model name and its state count. It also gives how
   many molecules the model covers. The molecule count should match the molecules you accepted
   (in the application) or did not reject (from the command line).
2. The state levels are the FRET efficiencies of the states. They should sit where the plateaus
   in your traces sit.
3. With `tether batch`, read the end-of-run summary. An `idealize` stage reported `deferred`
   means that it never ran, because no sidecar was found. See
   [The batch finished "ok" but nothing was idealized](../troubleshooting.md#the-batch-finished-ok-but-nothing-was-idealized).

## After you change the project

You may have changed α or γ since the fit, for example when you ran the corrections again.
Then the affected molecules are now *stale*. The transition and dwell-time analyses leave them
out. Fit the same molecules again.

In the application, open **Idealize project…** and choose the method of the model. Select
**Refit stale only** and click **Run**. It refits each model of that method that has a stale
molecule, also the models of single conditions. The dialog names these models before you start. It
also says when no molecule is stale. From the command line:

```console
tether idealize movie.tether --stale-only
```

For each model, the command prints how many molecules were stale and how many current. It
refits each model that has a stale molecule, with the settings stored in the model. It
refits all the molecules of that model. A consensus or ebFRET model is one fit over all of
them. A model with no stale molecule is left as it is. From Python, the same refit of one
model is `reidealize`:

```python
from tether.project.idealize import reidealize

reidealize("movie.tether", "vbconhmm")
```

This works for a model fitted in Tether. A model you imported through the
[standalone-tMAVEN hand-off](../idealize/standalone-tmaven-handoff.md) cannot be refitted this
way. For such a model, hand the molecules to tMAVEN again and import the new fit.

You may have rejected or un-rejected molecules since the fit. Then `--stale-only` and
`reidealize` are not enough, because they keep the molecules the model was first fitted on.
Run the fit you made in [Fit the whole project in the application](#fit-the-whole-project-in-the-application) or [from the command line](#fit-the-whole-project-from-the-command-line) again. Use the same
settings, and add `--overwrite` (or `overwrite=True`).

A call without the same settings falls
back to the defaults. So it fits a different model. Or it replaces the `vbconhmm` model and
leaves the one you fitted untouched:

```python
stored = idealize_molecules("movie.tether", overwrite=True)  # the default consensus fit
stored = idealize_molecules("movie.tether", nstates=2, overwrite=True)  # if you fixed the count
stored = idealize_molecules("movie.tether", model_type="ebhmm", overwrite=True)  # an ebFRET fit
```

## Next

[Draw a FRET histogram, a TDP and dwell-time survival plots](analyze.md).
