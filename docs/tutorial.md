---
description: "Take a small sample movie through Tether from extraction to an exported table in about fifteen minutes, with no data of your own."
---

# Your first analysis

**Who this page is for.** Someone who has just installed Tether by following
[Install Tether](install.md). They want to see it work once, start to finish, before they try
their own data.

You will take one small sample movie to one finished result. The result is a
project with three molecules looked at and sorted. It also has one idealization model, one
population histogram and one exported table. It takes about fifteen minutes and needs no data of your own.

Each step shows what you should see when it worked. If what you see differs, stop there. Read
[Troubleshooting](troubleshooting.md) before you go on.

## 1. Start Tether

1. Choose **Tether** from your Start menu or your applications menu.
2. If a bar at the top of the window asks about new releases, click either answer. The answer
   changes nothing in this tutorial.

The application window opens with no project loaded. This tutorial needs no terminal.

If you find no **Tether** entry in the menu, see
[step 5 of the install guide](install.md#5-check-that-tether-runs). It tells how to start the
application on each system.

## 2. Open the sample movie

1. Choose **Help → Open sample data**. The first page of the window has the same action.
2. Tether asks where to put the movie. It proposes the folder `Tether sample` in your documents
   folder. Click **Copy and open**.

Tether copies `tutorial_movie.tif` into that folder. It then shows the section **Prepare**, with
the movie chosen. The status bar says where the copy is. This needs no network. The folder
`Tether sample` is your tutorial folder: this page puts all its files there.

The file is 157,674 bytes. It is a short synthetic movie in the same layout as a real
dual-view acquisition. It has 24 frames of 40 × 80 pixels. The donor channel is in the left
half and the acceptor channel is in the right half. Each half holds three molecules.

The movie shows no real sample. Tether's own script
[`scripts/make_tutorial_movie.py`](https://github.com/bioedca/tether/blob/main/scripts/make_tutorial_movie.py)
made it. You can reuse it under the same license as Tether, GPL-3.0-or-later.

### If you have no such action

Only a Tether that an installer put on your computer has the movie. If you run Tether from a
source checkout, or the **Help** menu has no **Open sample data**, download the movie:

1. Make a new, empty folder, for example `Tether sample` in your documents folder. This is your
   tutorial folder.
2. Download [tutorial_movie.tif](tutorial/data/tutorial_movie.tif) into it.
3. Choose **View → Section → Prepare**. You can also click **Prepare** on the section bar, or
   press Ctrl+1 (Cmd+1 on macOS).
4. Click **Choose…** beside **Movie**, and choose `tutorial_movie.tif` in your tutorial folder.

## 3. Extract the molecules

### Check the movie

1. Read the line under **Movie**. It says
   `tutorial_movie.tif: 24 frames, 80 × 40 px, 16-bit, frame time not given`.
2. In **Condition**, type `Tutorial`.
3. Leave **Frame time (s)** empty. The sample movie has no frame time, so Tether counts in
   frames.
4. Keep every value under **Options**. The donor is in the left half, and **Donor half** is
   `left` by default.

### Preview the extraction

Click **Preview**. Tether runs each stage of the extraction and writes nothing. When it ends,
the status bar reads:

```text
Preview of tutorial_movie.tif completed
```

Every stage in the table reads `ok`. The **Preview result** panel under the table shows these
counts:

- **Donor spots**: 3.
- **Acceptor spots**: 3.
- **Control-point pairs**: 3. Tether matched each donor spot to its acceptor spot.
- **Molecules**: 3 on both lines.

The two **Molecules** lines are the two rules for what counts as a molecule. The rule in use
keeps a donor spot only where Tether found an acceptor spot too. The other rule keeps every
donor spot. Here both give the same three
([choose the rule](how-to/extract-traces.md#3-set-the-registration-and-the-options)).

<!-- Screenshot: the Prepare section after the preview of the sample movie. -->

### Write the project

1. Click **Extract…**. A dialog asks for the name of the new project.
2. Go to your tutorial folder.
3. Give the name `tutorial.tether`, and save.

It finishes in a few seconds. The **Extraction result** panel then shows below the
**Preview result** panel. Scroll down to it. Its first line starts with:

```text
Extracted 3 molecule(s) into tutorial.tether. Condition Tutorial; frame time not given:
```

The rest of the line says what a missing frame time means. The next line says how well the two
halves of the movie line up:

```text
Registration: a native fit from the movie's own spots, with a residual of 0.000 px, within the 0.5 px gate. The two halves line up.
```

The third line checks that the donor and acceptor halves are not swapped:

```text
Donor side, inconclusive: not enough bleach events to check the donor side (0 found, 15 needed).
```

The check needs at least 15 bleach events in which one channel drops and the other clearly
rises. On three molecules, it says that it cannot tell. That is expected here. You can skip the
**Next check** that the panel then gives.

Tether wrote the intensity traces of the three molecules into the new project file,
`tutorial.tether`, next to the movie. That one file is where everything from here on is saved.

To do this step from a terminal or a script, see the
[Command line](cli.md#tether-extract) reference.

## 4. Open the project

1. In the **Extraction result** panel, click **Open in Curate**. Tether opens the project in the
   section **Curate and correct**.
2. If **Dismiss** shows at the right end of the status bar, click it. It clears a reminder that
   the movie has no frame time.

The status bar then says that the ranker has no model. That is expected. This tutorial does not
use the ranker.

To open the project again on another day, choose **File → Open project…** and choose
`tutorial.tether`.

The list on the left holds three molecules, `mol-0`, `mol-1` and `mol-2`, with `mol-0`
selected. The **Decision** column shows the state of each molecule, `Undecided` for now. The
large panel shows the trace of the selected molecule. On top are the donor intensity in green,
the acceptor intensity in magenta and their total in gray. Underneath is its
apparent FRET efficiency in blue.

<!-- Screenshot: the Curate and correct section with mol-0 selected. -->

These are the default **Color-blind safe** trace colors. You may have selected
**View → Trace colors → Classic green and red** before. If so, Tether keeps that choice, and
your acceptor trace is red. Wherever this tutorial says magenta, read red. In that menu, the
selected set has a check mark.
[Select the trace colors](reference/gui-theme.md#select-the-trace-colors) tells how to change it.

To give the whole window another light or dark theme, use **Edit → Preferences…**.

On some systems, Tether cannot show the movie panel, for example where OpenGL is not
available. Then the window has no **Movie** panel on the right. **View → Messages** gives the
reason after `movie panel unavailable:`. Then skip the movie part of step 5.

## 5. Look at each trace

1. Press the **Right arrow** (or **Down arrow**) to move to the next molecule.
2. Press the **Left arrow** (or **Up arrow**) to go back.

You can also click a name in the list. The status bar names the molecule you are on, for
example:

```text
Molecule mol-1 (2/3)
```

Look at all three:

- **`mol-0`**: green and magenta stay level for the first half. Then they **both jump up
  together** and stay up. The blue trace sits near 0.5 the whole time.
- **`mol-1`**: magenta starts high and green low. Halfway through, they **swap**. The blue
  trace steps down once, from about 0.75 to about 0.25.
- **`mol-2`**: green and magenta swap places three times. So the blue trace steps between about
  0.25 and about 0.75 four times in all.

In `mol-1` and `mol-2`, the green and magenta traces mirror each other. When one goes up, the
other goes down. That is what a change in FRET looks like. In `mol-0`, they move the same way
at the same moment. That is a change in brightness, not in FRET. So this is the molecule that
you will set aside.

### See where a molecule sits in the movie

The **Movie** panel on the right shows the sample movie. A green dot marks each donor spot, and a
magenta dot marks each acceptor spot. Tether keeps each trace tied to its spot, both ways.

1. Select `mol-1`.
2. Press **Enter**.

The panel puts the donor spot of `mol-1` in its center. The status bar reads:

```text
Jumped to mol-1 in movie tutorial_movie.tif
```

Now click inside the ring of another green dot. The list selects that molecule, and the large
panel shows its trace.

[Curate traces](how-to/curate-traces.md#go-from-a-trace-to-its-spot) tells more about the movie
panel.

## 6. Reject one molecule and accept two

1. Go back to `mol-0`.
2. Press **Backspace** to reject it.

The status bar confirms it with the name the list shows. Tether then shows the next molecule by
itself. So the same line also names `mol-1`, which is now selected:

```text
Rejected mol-0; Molecule mol-1 (2/3)
```

Press **Space** to accept `mol-1`. Tether moves on to `mol-2`:

```text
Accepted mol-1; Molecule mol-2 (3/3)
```

Press **Space** again to accept `mol-2`. It is the last molecule, so it stays selected:

```text
Accepted mol-2; end of the list reached
```

**View → Messages** also keeps the 64-character ID of each molecule, in a line such as
`Molecule mol-0 has the key …`. Quote that ID if you ask for help about one molecule.

Each decision is saved into `tutorial.tether` as you make it. There is no separate save step.
To see every key that Tether uses, choose **Help → Keyboard shortcuts…** at any time.

## 7. Idealize the project

This step uses the separate tMAVEN environment that the installer sets up for you. If you run
Tether from a source checkout instead of an installer, set that environment up first.
[Standalone-tMAVEN hand-off](idealize/standalone-tmaven-handoff.md#guided-sidecar-setup) tells
you how.

1. With `mol-2` still selected, press **I**. You can also choose **Process → Idealize
   project…**. The **Idealize project** dialog opens.
2. Keep its choices: the method **consensus VB-HMM (vbconhmm)**, the state count
   **Automatic**, and the molecules **Accepted molecules (2)**.
3. Click **Run**. The status bar shows that the fit has started:

```text
Idealizing project (consensus VB-HMM)…
```

The first fit after Tether starts takes longer than later ones, while the fitting engine warms
up. The dialog shows the stage of the fit and the time since it started. The application window
stays usable meanwhile, and **Cancel** in the dialog stops the fit with the project unchanged.
When the fit is done, the dialog shows a summary of the fit, and the status bar reads:

```text
Idealized the project with consensus VB-HMM: 2 states, 2 molecules fitted (model vbconhmm)
```

A stepped line is then drawn over the blue trace of `mol-2`. It jumps between a low level near
0.25 and a high level near 0.75. It jumps at the same places as the blue trace. The line is
black in the light theme and white in the dark theme
([Application window themes and trace colors](reference/gui-theme.md#trace-colors)).

## 8. Draw the population histogram

1. Choose **View → Section → Analyze**. You can also click **Analyze** on the section bar, or
   press Ctrl+3 (Cmd+3 on macOS).
2. Keep the plot **FRET-efficiency histogram**, the first one in the **Plot** list.
3. Click **Add selection**, then **All molecules**.

The series **All molecules** shows in the **Layers** list, the histogram shows beside it, and the
status bar reads:

```text
FRET-efficiency histogram — All molecules: 2 molecule(s)
```

There are two molecules, because the histogram leaves out the one that you rejected. Together
they have 48 frames, because each of the two molecules has 24. The histogram has two peaks, one
near 0.25 and one near 0.75. These are the two FRET levels that you saw in the traces.

To go back to the traces, choose **View → Section → Curate and correct**.

## 9. Export the molecule table

The project stays open in the application for this step.

1. Choose **File → Export → Molecule table (CSV)…**.
2. The **Destination** box proposes `tutorial.csv`, in your tutorial folder, beside the
   project. Keep it. To choose another place, click **Browse…**.
3. Clear **Include rejected molecules**, so the table leaves out the molecule that you
   rejected.
4. Click **Export**.

The status bar reads:

```text
Exported 2 molecule(s) -> tutorial.csv
```

Your folder now holds two new files:

- `tutorial.csv`, a table with one row for each of the two molecules that you accepted.
- `tutorial.csv.provenance.json`, a record of how Tether made the table.

Open `tutorial.csv` in a spreadsheet. Its `curation_label` column reads `accept` on both rows.
Its `mean_apparent_e` column holds the average FRET efficiency of each molecule.
[Exports](reference/exports.md#molecule-table-columns) describes every column.

## You are done

You took one movie through every stage Tether has: extraction, curation, idealization, a
population histogram and an export. To do the same with your own movies, follow the how-to
guides. They take each stage in turn on your own data, with the options that this tutorial left
out:

- [Extract traces](how-to/extract-traces.md).
- [Curate them](how-to/curate-traces.md).
- [Correct for leakage and gamma](how-to/apply-corrections.md).
- [Idealize them](how-to/idealize.md).
- [Draw a histogram, TDP and dwell plots](how-to/analyze.md).
- [Export the results](how-to/export-results.md).

Other pages tell you more:

- [Does Tether fit my data?](compatibility.md) says which movies Tether reads.
- [How Tether works](pipeline.md) explains each stage you just used.
- [Command line](cli.md) covers `tether extract` options and `tether batch` for many movies
  at once.
- [Exports](reference/exports.md) covers the other files Tether can write.
