---
description: "Look at each extracted trace in the Tether application window and mark the molecule accepted or rejected for your analysis."
---

# Curate traces by accepting and rejecting molecules

## Who this page is for

You have a `.tether` project with extracted traces. They come from
[Extract traces from a dual-view movie](extract-traces.md) or from a
[Deep-LASI import](../io/legacy-import.md). You want to decide which molecules go into your
analysis. You will look at each trace in the desktop application and mark it accepted or
rejected.

## Before you start

- The project file, here called `movie.tether`.
- The desktop application. After an installer install, it starts with `tether-gui`. See
  [Launching Tether after an installer install](../cli.md#launching-tether-after-an-installer-install).
- No other Tether application window, script or batch run has the same project open. Only one writer may
  change a project at a time, and a second application window opens it read-only. See
  [The project is locked by another user or
  machine](../troubleshooting.md#the-project-is-locked-by-another-user-or-machine).

## 1. Open the project

```bash
tether-gui movie.tether
```

On Windows and Linux, you can also start Tether from the Start menu or applications menu. The
application window then shows the start page. To open the project, do one of these:

- Click **Open project…** on the start page.
- Click the project under **Recent projects** on the start page.
- Choose **File → Open project…**.
- Drop the `.tether` file on the application window.

A dropped file of a different type does not open, and the status bar says why.

**File → Open recent** lists the last ten projects you opened on this computer. A project
whose file was moved or deleted shows grayed out, with its path. **Recent projects** on the
start page shows the same list. If you have not opened a project yet, it says so.

The start page also has these entries:

- **New project from a movie** opens the **Prepare** section and asks for the movies
  ([Import movies](import-movies.md)).
- **Import existing analysis** opens the Deep-LASI wizard of **Import → Deep-LASI bundle…**.

The **File** menu has the same two entries at any time: **New project from a movie…** and
**Import existing analysis…**.

Each entry has one line under it that says what it does. Press Tab to move to an entry.
Press Enter or Space to select it.

While no project is open, the start page fills the section and its panels do not show. They come
back, as you arranged them, when a project opens. **File → Close project** hides them again.

When the project opens, the status bar at the bottom of the application window names it and its molecule
count:

```text
Opened movie.tether — 412 molecule(s)
```

If that line ends in `(read-only)` after the file name, another writer holds the project.
Then nothing you mark will be saved. Close the other writer and open the project again.

The **Movie** box above the list names each movie of the project by its file name. The
**Movie** panel on the right shows the chosen movie. A green dot marks each donor spot. A
magenta dot marks each acceptor spot, or a red dot with the classic set of
**View → Trace colors**. The ring around each dot is the integration aperture, at the radius
the extraction used. To show another movie, choose it in the **Movie** box.

Above the movie, **Contrast** sets the brightness shown as white: slide it to the left to see
dim spots. **Fit to view** shows the whole movie again after you zoom or pan. The time slider
under the movie moves through the frames.

The viewer inside the panel is napari. At the Simple detail level, the spots and rings cannot be
moved, deleted or recolored from the panel. At the Expert detail level, **Layer controls** shows
its layer list and its layer controls. There the layers can be edited as in napari.

Tether looks for each movie file at the path recorded when the traces were extracted. A
relative path is looked up in the project's folder first. A movie whose file was moved or
deleted shows grayed out, with `(file missing)`. A movie file whose size or modification time
changed since extraction shows grayed out, with `(file changed since extraction)`. The status
line then ends with, for example, `1 of 1 movie(s) not shown`.

Tether does not download a movie that is only in the cloud, such as a OneDrive file. Such a
movie shows `(file not on this disk)`. Make the file available on this computer, then open the
project again. A project imported without spot coordinates has no movie panel.

A project extracted from a movie pair keeps the donor and the acceptor in two files. The movie
panel cannot show a pair yet. Such a movie shows grayed out and names the acceptor file, for
example `(movie pair with cam2_acceptor.tif: the view of a pair is not available yet)`.
Tether never shows the donor file as if it held both channels.

A [round-trip reconstruction](../io/legacy-import.md#round-trip-reconstruction) of a
Deep-LASI export does not record where each channel sits in the frame. Its movie shows
without dots, marked `(spot positions not recorded)`.

A project you opened before on this computer opens at the molecule you last had selected in it.

## 2. Move from trace to trace

The list on the left holds every molecule. The large panel shows the selected one. On top are
the donor (green), the acceptor (magenta) and their total (gray). Underneath is its apparent
FRET efficiency (blue).

Once the project's correction is approved, you can select **Corrected E** above the plots.
The FRET plot then draws corrected E, and its axis says which E it shows. A molecule with no
valid correction stays in apparent E, with a note on the FRET plot. Click the box with the
mouse: it takes no keyboard focus, so Space still accepts the molecule. See
[Where the corrected efficiency appears](apply-corrections.md#where-the-corrected-efficiency-appears).

Readers with a red-green color-vision deficiency can tell these colors apart. For a
red acceptor, select **View → Trace colors → Classic green and red**. See
[Trace colors](../reference/gui-theme.md#select-the-trace-colors).

The bottom panel shows the donor–acceptor cross-correlation of the trace. While the total
intensity stays about constant, a change in FRET raises one channel and lowers the other.
The cross-correlation at lag 0 is then below zero. A change in the total intensity can make
it positive even when FRET changes too.

The lag axis uses the unit of the time axis, seconds or frames. It spans 50 frames either
side of 0. A trace shorter than 51 frames shows a note in that panel instead of a curve.
So does a trace with a missing value or a constant channel.

The **Intensity** box above the panel chooses what the top plot draws:

- **ND-Raw**, the default, draws the intensities and their total.
- **Relative** draws each channel's share of the total intensity. The two shares add up to 1.
- **Normalized** scales each channel to run from 0 to 1 inside the analysis window.

The FRET plot does not change with it. Click the box with the mouse: it takes no keyboard
focus, so the arrow keys still move between molecules.

Gray shading covers the frames outside the analysis window, on both time plots. A dotted line
in the donor or acceptor color marks where that channel first bleaches. These frames come from
the project's photobleach detection. A molecule it has not run on shows no dotted line.

The calibration window is the part of the trace whose bleach step is the gamma evidence. A
hatched band with solid edges marks it on the top plot, and the legend names it
**Calibration window**. It is not the analysis window, which has dashed lines on the FRET plot.
When the calibration window is the whole trace, no band shows and the legend reads
**Calibration window: whole trace**. To hide the band, clear the **Calibration band** box at the
right end of the legend. The application remembers this choice on this computer.

The cross-correlation plot below the FRET plot shows how the donor and acceptor change
together. A histogram beside each time plot counts its values. To hide one of these plots, click
**View options** at the right end of the legend and clear its box. The boxes are
**Cross-correlation**, **Intensity histogram** and **E histogram**. The time plots then use the
space that it leaves, and Tether does not compute the hidden plot. The application remembers
this choice on this computer.

Press **G** to hide or show the grid of the plots.

The mouse wheel zooms a plot and a drag pans it. To see the whole trace again, click
**Reset view** above the plots. The Home key and **Curation → Reset trace view** do the same.

The intensity and FRET plots go back to the whole trace, and the FRET axis to 0 to 1. The
cross-correlation plot and the histograms go back to their full range. A new molecule also
shows its whole trace, unless the **Keep zoom** box is on. While the two time plots show
different time ranges, the intensity plot shows its own time values too.

After [Idealize project](idealize.md), the fitted path of the selected molecule is a wide
stepped line drawn over the FRET trace. The E histogram beside it has a line at each state
level that the path visits. Each fitted molecule that you select shows its own path, also after
you close the project and open it again. When no stored model fitted the molecule, no line is
drawn, and the status bar says why.

The FRET plot names the model of the line at its top left, for example
`Idealized path: vbconhmm`. When several stored models fitted the molecule, the line is from the
model that was written last. So two molecules can show lines from different models.

A newer fit can leave a molecule out, for example because you rejected it. The line is then still
from the older fit, and the plot says so:
`Idealized path: WT_vbconhmm (older fit; WT_vbconhmm_2 left this molecule out)`. Only a newer fit of
the whole project, or of the condition of the molecule, gives this note.

A newer fit of the whole project always gives the note when all molecules have the same condition.
The same is true when no molecule has a condition. In any other project, the fit must have molecules
of more than one condition. One of these must be the condition of the molecule.

Press the S key, or choose **Curation → Show idealized path**, to
hide or show the path and its lines. This changes the view only. The path stays in the project.

1. Press **Right arrow** or **Down arrow** for the next molecule.
2. Press **Left arrow** or **Up arrow** for the previous one.
3. Or click a name in the list.

A table of the **Factor review** dock is different while it has the focus. There,
**Up arrow** and **Down arrow** choose a row of the table. **Left arrow** and
**Right arrow** still change the molecule. **Process → Review factors** opens the dock and moves
the focus to the list of its pages. **Up arrow** and
**Down arrow** then choose a page, and **Space** opens the list. The molecule stays the same.

The lists **Condition** and **Source** on the page **Bleedthrough** keep the same keys while one
of them has the focus. **Up arrow** and **Down arrow** choose an entry, and **Space** opens the
list. The molecule stays the same and gets no label.

### See the state of each molecule

The list is a table. Each row is one molecule. The **Name** column always shows. The
**Decision** column shows the state: `Accepted`, `Rejected` or `Undecided`.

A mark before the name also shows the state. The mark for accepted is a filled circle. The mark for rejected is a filled square. The mark
for undecided is a ring. The shape and the words tell the states apart, so you do not need
to see the colors.

The **Category** column shows the category of the molecule, for example `bound`. When an
idealization of the molecule exists, the decision ends with `idealized`. When its trace or
its analysis window changed after the fit, the decision ends with `idealized, stale`. Refit
the stale models to make them current.

### Choose the columns of the list

The table can show these columns:

- **Name**: the name of the molecule.
- **Decision**: the state, and the marks of the molecule.
- **Category**: the category.
- **Tags**: the tags, in the order they were added.
- **Mean E**: the mean apparent E, A / (D + A), in the analysis window.
- **Total intensity**: the mean of D + A in the analysis window.
- **Window**: the length of the analysis window, in frames.
- **Bleach frame**: the first frame of the trace where the donor or the acceptor bleaches.
- **States**: the number of states that the molecule's idealized path visits. It fills in
  when a fit from **Idealize project** ends.
- **Score**: the ranker's score, from 0 to 1.

A cell is empty when its value does not exist. For example, a score is empty before the
ranker runs. A bleach frame is empty before photobleach detection runs. An empty cell is
never a zero. Tether reads these values from the traces of the open project. It reads no
file to show them.

To show or hide a column, click **Columns** above the list, or right-click the header of the
table. Then select the column. Drag the edge of a column header to change its width. Tether
keeps the columns and their widths on this computer, for the next time you start it.

### Sort the list

Click the header of a column to sort the list by that column. Click it again to sort in the
other direction. Text sorts from A to Z first, and numbers from low to high first. Empty
cells are always last. Molecules with the same value keep their order.

You can also sort with the keyboard. Press **Tab** until the list has the focus. Then use the
arrow keys with Shift:

- Shift+Right and Shift+Left sort by the next or the previous column that the list shows.
  After the last column comes the first one again.
- Shift+Up sorts that column from A to Z, or from low to high. Shift+Down sorts it in
  the other direction.

A sort changes only what the list shows. It does not change the ranker's order. It writes
nothing to the project, and it does not change the recommended molecules. While a column
sorts the list, a line above the list names the order, for example
`Order: sorted by Mean E, high to low`. To see the ranker's order again, click
**Ranker order** on that line.

The arrow keys and **Next undecided molecule** go through the molecules in the order that the
list shows. So does the move to the next molecule after an accept or a reject. The status bar
says which order that is, for example `Molecule mol-7 (1/412, sorted by Score, high to low)`.

The sort is done when you click or press the keys. A later accept or reject does not move the
row, so the list does not move under the selection. Click the header again, or press Shift+Up
or Shift+Down, to sort with the new values.

### Go to a molecule

Type a number or a name in **Go to molecule**, above the list, and press Enter. A number
selects the molecule with that number: `12` selects `mol-12`. When the box above the list
hides that molecule, the list shows all molecules first. When no molecule has that name, the
status bar says so.

To find a row of an [exported molecule table](export-results.md#export-the-molecule-table) in
the list, copy its `display_name` into **Go to molecule**. Its whole `molecule_id` or
`molecule_key` works too.

### Count and filter the molecules

Above the list, two lines count the molecules. The first line counts the molecules of the
movie of the selected molecule. The second line counts all the molecules of the project.
Each line gives the number of accepted, rejected and undecided molecules, and the total. An
accept or a reject changes the row and the counts immediately.

The box above the list selects which molecules the list shows. It offers **All molecules**,
**Undecided**, **Accepted**, **Rejected bin** and each category. It can also show only the molecules
with one tag ([Tag a molecule or a condition](#tag-a-molecule-or-a-condition)).

The arrow keys then move only
through the molecules that the list shows. The box only hides rows. It does not change the
order of the list, and it keeps a sort. When the selected molecule is hidden, Tether selects the next molecule
that the list shows.

To find the next molecule that has no decision, press **U**. Or select **Curation → Next
undecided molecule**. Tether selects the next undecided molecule below the selected one.
After the last row, it continues from the top of the list. It does not change the order of
the list.

The entry for rejected molecules is the rejected bin. It gives their number, for example
**Rejected bin (3)**. A reject is never a deletion. To get a molecule
back from the bin, select it and click **Un-reject selected**.

The Analyze plots and **Idealize project…** leave the rejected molecules out. To include them,
clear **Leave rejected molecules out of analysis** in the
[**Analyze** section](analyze.md) or in the
[**Idealize project** dialog](idealize.md#fit-the-whole-project-in-the-application).

When no molecule is undecided, the status bar reads `No undecided molecule is left`. When the box hides the undecided molecules, the status bar says how many it hides.

The box and **Next undecided molecule** need extracted traces. Until the project has them,
both are off. The tooltip of the box and the **Curation** menu name the step to do first.

### See the ranker's order and the feature values

When you open a project, the quality ranker learns from the accepts and rejects that the
project holds. Then it sorts the molecules of each movie by its score, the best first. The
movies stay in the order of the file. The ranker only changes the order. It does not hide,
reject or remove a molecule. A molecule with no score comes after the scored molecules of
its movie.

The ranker works in the background. Until its scores arrive, the list is in file order and
you can curate as usual. Then the list sorts one time, and the selected molecule stays
selected. The **Score** column then shows the score of each molecule, from 0 to 1. A higher
score means that the ranker expects a good trace.

The order stays the same for this pass, whatever you accept or reject. A retrain uses your new
decisions to sort the next movies
([Keep the condition's model](#keep-the-conditions-model)). The next open of the project uses
them for every movie.

To see the molecules in the order of extraction, select **File order** above the list. The
scores stay on the rows. Clear **File order** to go back to the ranker's order.

The **Ranker** dock shows the selected molecule's score and its feature values, each with
its unit. It also shows the two flags of the ranker: a second molecule in the aperture, and
an acceptor-then-donor bleach. This version does not compute the second flag yet, and the
dock says so.

The ranker needs the feature values of the project, and at least one accept and one reject.
When it cannot fit, the list stays in file order, and the dock and the **Messages** panel say why.
The status bar says it too, unless it keeps the result of an action, such as an added movie.

The labels of a [movie that was extracted again](#after-a-movie-is-extracted-again) do not train
the ranker until you confirm them. When no other label can train, the dock says how many labels
wait and where to confirm them.

When molecules have no feature values, the dock says how many have none. Click **Compute now**
to compute them. The button is off in a read-only project, and its tooltip says why.

The computation runs as a job. The status bar shows its progress and a **Cancel** button. A
cancel writes nothing. When the job ends, the ranker fits again. A search that is open in the
**Similar traces** dock also runs again. The command line computes the same values with
[`tether compute-feature-values`](../cli.md#tether-compute-feature-values).

<a id="keep-the-conditions-model"></a>

### Keep the condition's model

Each condition has one model file of its own. That model serves every project that holds the
condition. The project records which file it is. The **Ranker** dock shows the model of the
selected molecule's condition. It says whether a model is loaded, and names its file. It also
says when the model was last trained, and on how many human labels.

When you open a project, the application finds the model file that the project records. With
no record, it looks for `<condition>.tethermodel` in the folder of the project. The dock then
names the file.

A model file can run code when it loads. So the application loads a model file only after
you choose it. To load it, select **Load model…** and choose the file. Choose only a model
file from a person that you trust. The application trusts the chosen version of the file
until you quit it. It also trusts each model that it saves.

A model file can also appear after you open the project. **Seed from another condition…** and
**Retrain model** do not use such a file. The dock then says why, and both buttons are off.
Load the file, or remove it and select another molecule of the condition.

When a model file changes after you chose it, choose it again. A loaded model sorts the
movies of its condition. **Load model…** can also choose another file. That model sorts the
next movies, and the movie that is open keeps its order. A writable project then records the
file. When the application refuses the file that you choose, the model in use stays as it is.

At the end of a movie, retrain the model on your labels:

1. Select **Finish movie**, or select a molecule of the next movie. The dock offers to
   retrain.
2. Select **Retrain model**. The model refits on the labels of this project. It also refits
   on the labels of each project that it learned from before. The decay law gives each provisional
   label its weight again. The retrain runs in the background, with its progress and
   **Cancel** in the status bar.
3. When the retrain ends, the application saves the model to its file. The next movies are
   sorted by the new model. The movie that is open keeps its order.

**Retrain model** is for the condition of the movie in the offer. When you select a molecule of
another condition, the tooltip of the button names the condition that it retrains. When you
finish another movie during a retrain, the dock makes the new offer after the result.

The first text of the **Ranker** dock says which models gave the scores of the list. After a
load or a retrain, it also names each movie that was open and kept its order. When a retrain
is refused because the model file changed, you can delete that file. The dock drops the model when
you next select a molecule of the condition. Its scores and the order of the list stay. The
text then says that these scores are from a model that is no longer loaded.

**Cancel** stops the retrain, and the model on disk does not change. With no model file yet,
the first retrain makes `<condition>.tethermodel` beside the project. A first model needs at
least one accept and one reject of the condition. The dock says how many labels it has.

Sometimes the model is saved but the project cannot record it. The dock then says so. The
new model still sorts the next movies.

Only the session that holds the model's lock can save the model. The application takes the
lock when it loads the model. When another session holds the lock, **Retrain model** is off.
The dock and its tooltip name that session and say when it last renewed the lock. The model
still sorts the list.

The application can also fail to release its own lock, for example when a network folder is
away. If you load the same model file again then, the dock says that Tether itself still has the
lock. The application tries the release again by itself, and **Retrain model** turns on after it.
If the application cannot take the lock again after the release, it also tries that again.

A project that is open read-only cannot retrain either. When another session takes the lock of
the project during a retrain, the application does not save the model.

When you [correct a condition](#name-the-conditions), the dock follows it. After you close the
**Conditions** window, the dock shows the corrected condition and its model. **Retrain model**
then trains that model. A loaded model sorts the next movies of its condition, and the movie
that is open keeps its order. The model file of the old condition does not change. A retrain that
was running for the old condition is not saved, and the dock says so.

### Seed a condition from another condition

A new condition has no model, so its first movie has no pre-sort. You can seed its model from
the model of another condition. A seed is a set of provisional labels, not human labels.

1. Select a molecule of the new condition.
2. In the **Ranker** dock, select **Seed from another condition…**. The button is off when the
   condition has a model already. Its tooltip then says why.
3. Choose the model file of the other condition. It can be in the folder of another project.
   Choose only a model file from a person that you trust, as for **Load model…**.

A dialog then shows the drift check of the two conditions. The check compares the feature values
of the two conditions, one feature at a time, with a two-sample Kolmogorov-Smirnov test. The
source sample is the other condition's molecules in each project that its model learned from. The
target sample is the new condition's molecules in the open project.

The dialog shows three parts of the check: the feature distribution, the FRET range and the SNR.
For each feature, it shows the statistic, the p-value, the threshold α / n and the verdict. The
level α is in [Parameters](../reference/parameters.md).

- With no drift, the dialog says so, and **Seed** is on. There is no warning.
- With drift, or with no check, the dialog says what happened, why it matters, and what you can do.
  The check cannot run when a project of the other model is not on this computer. It also needs
  the feature values: when a project has none, select **Compute now** there and seed again.
  **Seed** stays off until you select **Use this seed anyway**. The model then records that you
  chose to override the advisory. That box does not show when the open project has no feature
  values, because the seed needs them too.

When you select **Seed**, the other model scores each undecided molecule of the new condition.
Each score above one half becomes a provisional accept, and each other score a provisional
reject. These labels go to the label log of the project with the source `cross-condition-seed`.
They do not change the accept or reject state of a molecule. Your own label of a molecule
replaces its seed label.

Only the session that holds the lock of the new condition's model can save that model. When
another session holds the lock, the application refuses the seed and writes no label. The message
names the session that holds the lock. After that session ends, open the project again and seed
the condition.

Then the application fits the model of the new condition and saves it. The fit uses the seed
labels and your labels. Each seed label has the weight w₀ / (1 + n), where n is the number of
your labels of the condition.

The fit cannot always run at once. For example, all the seed labels can be accepts, and the
condition then has no reject. The seed labels stay in the label log, and the project keeps the
record of the seed. The **Ranker** dock says that the seed is not in a model yet.

Give the labels that the fit needs, then select **Retrain model**. That fit records the seed, as
the first fit does. You can close the project before that, and do it in a later session.

You can also select **Load model…** before that fit. If the model that you load has no seed
record, its next retrain records the seed. If it has one, it keeps its own, and the project keeps
the record of your seed.

You can also [correct the condition](#name-the-conditions) after its model recorded the seed. The
seed labels then go to the corrected condition, and the **Ranker** dock names the seed. Select
**Retrain model**. The first model of the corrected condition records the same seed. If the
corrected condition has a model with a seed record already, that model keeps its own. The project
keeps the other record, and the dock says so.

A seed from a development version before 27 December 2026 left no record in the project. After a
correction, the dock does not name such a seed. Its record is only in the model file of the old
condition.

The **Ranker** dock marks the model "Seeded from" the other condition. It states the
weight of each seed label now, and of all of them together. The weight changes with each label
that you give. The mark stays while the seed labels together weigh at least one human label.
After that, the dock says that the seed is now negligible.

**Load model…** with the model file of another condition shows the same dialog. It does not load
that model in place of the model of this condition.

### Reject the low scores of a movie

The ranker never rejects a molecule by itself. You can reject the low-score molecules of one
movie in one action. Tether asks you to confirm first.

1. Select a molecule of the movie.
2. Click **Threshold-reject…** in the panel on the left, or choose **Curation →
   Threshold-reject…**. The dialog shows a histogram of the scores of the movie.
3. Set the threshold in the **Threshold** box, or drag the line on the histogram. The
   threshold starts at 0, so no molecule is below it at first.
4. Read the list. It shows each undecided molecule of the movie whose score is below the
   threshold. Accepted and rejected molecules are never on the list, and they do not change.
5. Click **Reject**. The button gives the number of molecules, for example **Reject 4…**.
6. Read the question. It gives the same number. Click Yes to reject them.

Each of these rejects goes to the curation log as a reject that you made. Its reason is
`threshold`. The log also keeps the threshold and the model that gave the scores. So a
reader can tell a threshold reject from a reject that you made with the reject key. The
ranker learns from it as from any other reject.

To take back the whole action, choose **Edit → Undo threshold-reject**. One undo gives
each of its molecules back its earlier state.

A write can fail part way, for example when the disk is full. Then the status bar gives the
molecules that are rejected and those that are not. A molecule can also be rejected with no
stored reason. The undo takes back every molecule that is rejected. A redo after it stores the
missing reason, with the threshold and the model of the action.

**Threshold-reject…** is off until the ranker's scores arrive. Point at it to see why.

### Find the traces like the selected one

When you find one example of a behavior, you can ask for the molecules that are like it.
Select the molecule and press **F**. Or select **Curation → Find similar traces**.

The **Similar traces** dock lists the molecules of the same movie, the nearest first. Each row
gives the name of the molecule, its distance, its state and its category.

The distance uses the feature values that the **Ranker** dock shows. Tether scales each feature
to the same spread. Thus a feature with large values does not decide the order alone. The
header names the features that the distance uses. A feature with one value for all the
molecules adds nothing, and the header says so.

A molecule with a missing or undefined feature value has no distance. The dock does not list
it, and the header gives the count of such molecules.

The box at the top of the dock sets where Tether searches. Select
**This condition in this project** to search all the movies of the molecule's condition. Select
**This movie** to search the movie again.

The dock is a list of its own. It does not change the order of the curation list.

1. Click a row of the dock. The curation list selects that molecule, and the trace panel shows
   its trace.
2. Use the curation keys on it as usual, for example **Space** to accept it.
3. Click **Back to the list**. The curation list selects the molecule that you left, with the
   filter that it had.

**Close** closes the dock and also gives the list its place back.

To give one category to several molecules of the dock:

1. Select the rows. Hold Ctrl (Cmd on macOS) and click, or hold Shift and click.
2. Select the category in the box below the rows.
3. Click **Assign to selected…**.
4. Tether asks a question that states the count, for example
   `Assign category bound to 3 molecules?`. Click **Yes**.

Each molecule gets its own entry in the edit log of the project, and its own step for
**Edit → Undo**. The dock does not accept or reject several molecules at once.

When a write fails, Tether stops there. The status bar names the molecule of that write and
gives its stored category, which the dock shows too. The molecules before it keep the new
category. When Tether cannot read a molecule's state before or after its write, the molecule has
no undo step. The status bar then names that molecule.

The search needs the feature values of the project. When they are missing, the dock and the
status bar say why there is no result. The dock then shows **Compute now**. When the values are
computed, the search runs again.

<a id="label-the-recommended-traces-first"></a>

### Label the recommended traces first

The ranker learns most from a label on a molecule that it is not sure of. Its score for such a
molecule is near 0.5. When a movie opens, the list marks the undecided molecules of that movie
with the scores nearest 0.5. Each marked row has a star on its mark and the words
`recommended next`. Point at the row to see what the mark means. The header above the list
counts the marked molecules of the movie, and says how many of them you labeled.

A movie gets at most five marks. It gets fewer when fewer of its undecided molecules have a
score. The
[parameter reference](../reference/parameters.md#curation-ranker) gives this number.

The marks do not change the order of the list, and they do not select a molecule. To go to
the next marked molecule that is undecided, press **N**. Or select **Curation → Go to
recommended**. After the last row, the search goes on from the top.

The marks stay the same for the whole pass through the movie. A marked molecule that you
label keeps its mark: the star becomes hollow, and the row says `recommended next, done`.
When you go to another movie, that movie gets its own marks from your labels so far.

When no marked molecule is undecided, the status bar says
`No recommended molecule is left in this movie; the next movie gets its own`. When the filter
hides the marked molecules, the status bar says how many it hides.

With no model, the list has no marks, and **Go to recommended** is off. Point at it to see
why.

<a id="go-between-a-trace-and-its-movie-spot"></a>

### Go from a trace to its spot

When you open a project, the **Movie** panel shows the whole movie of the selected molecule.
Then the panel follows the list. When you select another molecule, the panel shows the
molecule's own movie and puts its donor spot in the center. If the molecule is in another
movie, the panel changes to that movie, and the **Movie** box names it.

When no movie is shown, the project has no **Movie** panel. The **Movie** box then names the
movie of the selected molecule. When the cause is the movie file, the reason follows the name,
for example `movie_011.tif (file missing)`.

After you move the view or choose another movie, go back to the spot of the selected molecule:

1. Select the molecule in the list.
2. Press **Enter**.

The panel shows the molecule's movie again, with its donor spot in the center. The status bar
reads, for example, `Jumped to mol-4 in movie movie_011.tif`. A closed **Movie** panel opens
again.

A molecule whose movie is not shown has no spot to go to. For such a molecule, **Enter**
gives the reason, for example
`Jump to movie spot unavailable: mol-4 has no spot in a movie shown here`.

### Go from a spot to its trace

1. In the **Movie** panel, find the spot of the molecule.
2. Click inside the ring of its donor or acceptor spot.

The list selects that molecule, and the trace panel shows its trace. The status bar names the
molecule and its place in the list, for example `Molecule mol-4 (5/412)`. The view of the movie
does not move.

When the box above the list hides that molecule, the list shows all molecules first. The status
bar line then ends with `the filter now shows all molecules`. A click outside all rings selects
nothing, and a drag moves the view.

### Move through the trace and the movie together

The trace plots have a **frame cursor**: a vertical line on the intensity plot and on the
FRET plot. The movie panel follows the cursor, and the cursor follows the movie.

- To see a frame of the trace in the movie, drag the cursor. It stops on whole frames, and
  the panel shows the same frame of the molecule's movie.
- To see where a movie frame is on the trace, move the time slider under the movie. The
  cursor moves to that frame. Before the trace starts or after it ends, the cursor stops at
  the first or last frame of the trace.
- When you select another molecule in the list, the cursor stays on its frame and the movie
  shows that frame.
- When you click a spot to select its molecule, the movie stays on its frame. The cursor
  moves to that frame.

The link works only while the panel shows the selected molecule's own movie. If you choose
another movie in the **Movie** box, the cursor and that movie do not move each other. When
you choose the molecule's movie again, the cursor moves to the frame that the movie shows.

To turn the link off, clear **Curation → Link trace and movie frames**. The setting is for
Curate and correct in this window only. It stays as you set it while the window is open, also
when you open another project. When you start Tether again, the link is on.

**Help → Keyboard shortcuts…** shows every key at any time. The **Curation** menu also has an
entry for each curation key, and it shows the key beside the entry. On macOS the key is in
brackets. The entry does what the key does. **Idealize project…** is in the **Process** menu.

The keys on this page are the ones Tether starts with. To move one, see
[Change a key](#change-a-key).

The curation keys act only in the **Curate and correct** section. In **Prepare** and
**Analyze** they change no molecule. There, **Help → Keyboard shortcuts…** lists no key. To
curate again, choose **View → Section → Curate and correct**.

You can open a section at any time. Click its name on the section bar under the menu bar,
or choose it in **View → Section**. Or press Ctrl+1 for Prepare, Ctrl+2 for Curate and correct
and Ctrl+3 for Analyze. On macOS, use Cmd.

**Tab** and **Shift+Tab** also stop on the buttons of the section bar. Press **Space** or
**Enter** to push the button that has the focus.

The section bar also shows the next step that `tether status` gives for the open project.
Click **Go to** on the bar to open the section of that step. A project made from imported
traces opens in **Curate and correct**. While a background task runs, the bar keeps its step.
The window reads the next step again when the task ends.

In the section of the next step, the bar has no **Go to** button. It names the control to use
instead, such as the keys that accept and reject. In a narrow window, a long step ends in "…".
Point at it to read all of it.

A control that needs an earlier step is disabled. Its tooltip names the missing step and
says what to do, and a screen reader reads the same text. To open the section of that step,
click **Go to this step**. For a button it is next to the button. For a menu command it is
the next item in the same menu.

In the **Curation** menu, some commands of a group share the item. In the submenus
**Assign category** and **Move analysis window** it is the last item.

While no project is open, the text is "Open or import a project first." The text for each
step is:

- **sources and geometry**: Add a movie to the project in Prepare.
- **map**: Make or choose a map for each movie in Prepare.
- **trace generation**: Extract the traces of a movie in Prepare.
- **curation**: Accept or reject the molecules in Curate and correct.
- **corrections**: Complete the corrections in Curate and correct.
- **analysis sets**: Make an analysis set in Analyze.
- **fits**: Fit the molecules in Analyze.
- **results**: Save a result snapshot in Analyze.
- **deposit**: Make the deposit package in Deposit.

The same table is `REQUIREMENTS` in
[`tether.gui.requirements`](../api/gui.md#tether.gui.requirements).

Some controls work only at some steps of the corrections. They are **Process → Run
correction pass…** and the buttons of the **Corrected review** panel. When one of them is
disabled, its reason says what it needs. It also says where the corrections are and what to do
next. A button has the reason in its tooltip. That table is `STATE_REQUIREMENTS` in the same
module.

To see why a menu command is disabled, open its menu. On every system, the reason is gray
text above the first command that it is for. It shows once for all the commands of that menu
with the same reason. You cannot choose it. **Run correction pass…** says there what it needs.

On Windows and Linux, the tooltip of the command gives the reason too. The macOS menu bar
shows no tooltip. On no system does the status bar give the reason for a disabled command.

In a read-only project, **Process → Conditions…** and **Process → Import return leg…** are
disabled. The **Process** menu gives the reason, and so does the banner **Read-only project**.

The menu commands use your operating system's standard keys. Each key includes a modifier
key or is a function key, so no menu command replaces a curation key. On macOS, use Cmd
where this list shows Ctrl:

- **File → Open project…**: Ctrl+O.
- **File → Close project**: Ctrl+W.
- **File → Quit**: Ctrl+Q.
- **Edit → Undo**: Ctrl+Z.
- **Edit → Redo**: Ctrl+Shift+Z. On Windows, Ctrl+Y also works.
- **Help → Help for this page**: F1. It opens the guide to the panel that has the keyboard
  focus. With no panel in focus, it opens the guide to the section that shows. In a dialog,
  F1 opens the guide to that dialog.

**Help → Documentation** opens the start of the documentation for your version of Tether.

Each section, each panel and each dialog also has a small **?** button:

- A section has its button at the right of the section bar.
- A panel has its button in its title bar.
- A dialog has its button beside its other buttons.

The button opens the guide to that part of the window, for your version of Tether. Tether opens
no web page until you click a **?** button or press F1.

The first time a section shows, a short hint names its three main actions. It shows at the top
right of the window. **Don't show again** closes it. Each hint shows once on this computer.
To see the hints again, click **Show first-use hints again** in **Edit → Preferences…**.

Tether saves each mark when you make it, so **File → Close project** has nothing to save. It
releases the project so that another application window can open it, and it shows the start page again. **File → Quit** releases the project in the
same way before Tether closes.

## 3. Accept or reject each molecule

1. Press **Space** to accept the selected molecule. The status bar reads `Accepted` followed
   by the molecule's ID.
2. Press **Backspace** or **Delete** to reject it. The status bar reads `Rejected` followed by
   the ID.

Each decision is written into the project as you make it. There is no save step.

After an accept or a reject, Tether shows the next molecule in the list. One key decides and
moves on. The status bar then reads `Accepted` or `Rejected` and the ID. After that it names the
new molecule and its place in the list, for example `Molecule mol-4 (5/412)`. Some actions do
not move the selection:

- If the decision was not saved, the selection stays where it is and the status bar gives the
  reason. This happens when the project is read-only or the write fails.
- **Un-reject** and the number keys do not move the selection.
- On the last molecule of the list, the selection stays and the status bar ends with
  `end of the list reached`.
- If some molecules are hidden from the list, Tether shows the next molecule that the list
  shows. Moving on never changes the order of the list.

This behavior is the preference **Advance after accept or reject**, which is on by default.
**Help → Keyboard shortcuts…** shows whether it is on. To turn it off, choose
**Edit → Preferences…** and clear **Show the next trace after accept or reject**. Then Space and
Backspace store the decision and keep the same molecule selected. The application keeps the
setting for the next start. A script that opens the window can also set it with
`TetherShell(advance_after_curation=False)`.

When a button has the keyboard focus, **Space** and **Enter** push that button. They do not
accept the molecule or jump to it. On a check box, such as **File order**, **Space** selects or
clears the box and does not accept the molecule. Click the molecule list to curate with the
keys again.

### Give a reject its reason

Each reject keeps a reason, so a later reader knows why the molecule is out. The reject key
stays one key. A reject with no choice records the reason `unspecified`. The reject key on a
molecule that is rejected already keeps the reason it has.

The **Reject reason** row under the plots shows the reason of the selected molecule's reject.
Point at the reason to read the whole note. For a threshold reject, the note names the model
that gave the score.
To choose another reason:

1. Select the rejected molecule. After a reject, the selection moves on, so go back one row.
2. Choose the reason in the list of the row.
3. For the reason `other`, type a note that says the reason. For the other reasons a note is
   optional.
4. Click **Set reason**, or press **Enter** in the note field. The status bar reads
   `Reject reason of`, the ID and the reason.

The reasons are these:

- `unspecified`: no reason was given.
- `no-anticorrelation`: donor and acceptor do not anti-correlate.
- `multiple-molecules`: more than one donor or acceptor is in the spot.
- `artifact`: a blink, spike, drift or other artifact makes the trace unusable.
- `low-signal`: the signal is too low or too noisy to use.
- `other`: another reason, which the note says.

The list leaves out `threshold`. A score threshold writes that reason, with the threshold
value, and the row shows it. For such a reject the list selects no reason, so choose one before
**Set reason**.

The reason `other` with no note is refused, and nothing is written. The status bar then reads
`Reject reason refused` and the cause. The row's controls are off for a molecule that is not
rejected and in a read-only project. Point at a control to see why it is off.

**Edit → Undo** takes a reason change back. The menu reads, for example,
**Undo reject reason of mol-0412**. A reason never changes which molecules an analysis uses.
Only the reject does that.

The command line gives a reason with the same rows, through
[`tether label reject`](../cli.md#tether-label-reject). It records your login name unless you
give your curator name with `--by`. Close the application window first:

```console
tether label reject movie.tether --molecule 9f3c2a71 --reason other --note "two spots merge" --by ana
```

## 4. Set a category and the analysis window

These keys save to the project at once, like accept and reject. None of them moves the
selection. Each saved change is added to the project's molecule edit log, with your curator
name.

The keys change nothing while a project fit runs or when the project is read-only. The status
bar then reads `unavailable` and gives the reason.

### Set a category

1. Select the molecule.
2. Press a number key from **1** to **9**. **1** gives the first name in the list of the
   molecule's condition, **2** the second, and so on.

The status bar reads, for example, `Category 2 (bound) set for mol-4`. The row of the list
then shows `category bound`.

- **Curation → Assign category** and **Help → Keyboard shortcuts…** show the name each number
  key gives, for example `Assign category 2 (bound)`.
- For a category after the ninth, choose **Curation → Assign category (overflow)…** and pick
  it from the list.
- A number past the end of the list changes nothing. The status bar then says how many
  categories the condition has.
- **0** clears the category. The molecule is then *uncategorized*, which is not the same as
  any named category.

### Set the analysis window

The [analysis window](../reference/parameters.md) is the part of the trace that the
histograms, idealization and the other analyses read. The trace panel marks it with two dashed
lines on the FRET plot. It shades the frames outside the window in gray. An idealization is
drawn only inside it.

1. Select the molecule.
2. Press **-** or **=** to move the start of the window one frame earlier or later.
3. Press **[** or **]** to move its end one frame earlier or later. Hold Shift with one of
   these four keys to move the edge 10 frames.
4. To give the window back the whole trace, press **R**.

You can also set the window with the mouse, on the intensity plot or the FRET plot:

- Drag an edge of the window. The pointer changes to a two-way arrow when it is over an edge.
  Press Esc before you release the button to keep the earlier window.
- Right-click a frame and choose **Start window here** or **End window here**. That frame
  becomes the first or the last frame inside the window.

When an edge is close to the frame cursor, the drag moves the nearer of the two. To move the
edge, point at its other side.

After each key, drag or menu choice, the status bar gives the window that is now saved. An
example is `Analysis window [12, 340) for mol-4`. The first number is the first frame inside the window.
The second is the first frame after it. After **R** the line starts with
`Analysis window reset to`.

An edge stops at the end of the trace, and the window always keeps at least one frame. A
change that is not possible changes nothing. The status bar then starts with
`Analysis window unchanged at` and says why.

A window you set by hand is kept when photobleach detection runs again over the whole project.
After **R**, that detection may set the window of the molecule automatically again.

### Mark the photobleach point

1. Select the molecule.
2. Press **P**.

Tether finds where the total intensity photobleaches and ends the analysis window there. The
start stays where it is. The status bar reads, for example,
`Photobleach at frame 340: analysis window [12, 340) for mol-4`.

If the trace does not bleach, the window ends at the last frame. The line then starts with
`No photobleach step found`. A bleach at or before the window start changes nothing, and the
status bar says so.

**P** sets only the analysis window. The bleach frames that the corrections read come from the
project's photobleach detection
([Estimate the factors with a script](apply-corrections.md#estimate-the-factors-with-a-script)).

After the window, the FRET plot draws E faint. After both dyes bleach, E is a ratio of two
values near zero. Drawn at full contrast, these frames fill the plot with spikes. When you
auto-scale the FRET plot, only the E inside the window sets the range.

### Mark the photobleach point of every molecule

To do what **P** does for each molecule of a movie at once:

1. Select a molecule of the movie.
2. Choose **Curation → Mark photobleach for all molecules**.

Tether runs the detection of **P** on each molecule of the movie. It ends each analysis window
at the bleach. A molecule whose window you set already is skipped, so your windows stay.
The status bar gives the counts, for example
`Photobleach marked for movie movie-1: 52 windows set, 3 skipped (window already set), 10 not found`.
A molecule is *not found* when its trace has no bleach step after the window start. Its window
does not change.

To take back the whole action, choose **Edit → Undo**. One undo gives every window back. On the
command line, [`tether mark-photobleach`](../cli.md#tether-mark-photobleach) does the same.

### Edit the categories of a condition

Each condition has its own list of categories. Tether gives no categories of its own: you
make the list. To change it, select a molecule of that condition. Then click
**Categories…** in the panel on the left, or choose **Curation → Categories…**. The window
shows the list of the selected molecule's condition, with the number key of each name. When
the project has several conditions, select a molecule of the other condition to edit its
list.

- **Add**: type a name in the field and press **Enter** or click **Add**. The new name goes
  at the end of the list and takes the next number key. The window stays open, and the field
  is empty for the next name. **Enter** in the field or the list never closes the window:
  click **Close** when you are done.
- **Rename**: click a name, change it in the field and click **Rename**. The name keeps its
  number key. Each molecule that had the old name gets the new name. The molecule edit log
  records each one, with the reason `category renamed from` the old name `to` the new name.
- **Move up** and **Move down**: the name moves one place in the list. The two names then
  change number keys. Each molecule keeps its category.
- **Remove…**: click a name and click **Remove…**. When molecules have that name, Tether
  first says how many and asks. Those molecules keep the name as their category. But the name
  is no longer in the list, so no number key gives it again. To change it, select the molecule
  and press **0** or a number key. The names after the removed one move up by one number key.

A condition with no category can start its list in one step. These two buttons are available
only while the list is empty:

- **Use a starter set**: adds *static*, *dynamic*, *aggregate* and *other* as the number keys
  1 to 4. Rename them as you need.
- **Copy from…**: choose another condition of the project. Its names go into this list in the
  same order. Each name then has the same number key in both conditions.

Each one writes the whole list at once. Neither changes the category of a molecule. When the
condition already has a category, the window says why the button is not available.

Two names in one list cannot be the same. A name that is already in the list is refused,
and the window says why. The changes save to the project at once. They are not available
when the project is read-only.

A condition that is not named yet cannot have a category. The window then tells you to
[name the condition](#name-the-conditions) first.

The digits and letters type into the name field of this window. There they never curate.

### Name the conditions

Tether reads the condition of each movie from its file name. To see the conditions of the
project, choose **Process → Conditions…**. The table shows each condition, its number of
molecules, its status and its tags. The status is one of these:

- **named**: the project keeps the details of the condition.
- **not named yet**: the project does not keep its details yet. To name each of these
  conditions from its movie file names, click **Use the names from the file names**. When the
  file names cannot name a condition, it shows as *Unnamed condition 1*, *2* and so on. Name
  it yourself. The **Files** column shows which movies it holds. It gives the name of one file
  and the number of other files. When you name another condition, the *1* or *2* can change,
  but the files do not. The column shows only while a condition has no name.
- **needs checking**: its details changed after it was named. Name it again.

To name a condition yourself, select it and click **Name this condition…**. You can also
change a name this way.

Each field shows its unit beside it: **°C** for the temperature and **mW** for the laser
power. The concentration has its unit field beside it. Each field lists
the values that the project uses already. Pick a value from the list. Then one value is not
typed in two ways, for example *10 mM* and *10mM*, which make two conditions. Leave a number
blank if it does not apply.

Every molecule of the condition takes the new name. If the new details are the details of
another condition, Tether asks first. The two conditions become one only when you click
**Yes**. The project logs each new name, with your curator name.

The project file and the command line use technical terms for the same things. At the Expert
detail level, the window shows these terms and the condition ids too. This list gives each word
of the window and its technical term:

- **named** is `ok`: the condition id of the molecules has its row in the conditions table.
- **not named yet** is `dangling`: no row of the conditions table has that condition id.
- **needs checking** is `inconsistent`: the fields of the row no longer give its condition id.
- **Use the names from the file names** is *materialize*: it writes the rows that the file
  names give.
- **Name this condition…** is *re-key*: it moves the molecules to the condition id of the new
  details.

### Tag a molecule or a condition

A tag is a free label of your own, for example *revisit*, *figure 2 candidate* or
*odd baseline*. A tag does not change the accept or reject decision, the category or the
ranker. The ranker does not read tags.

To tag the selected molecule, use the **Tags:** row under the plots of the trace panel.

- **Add**: type the tag in the field and press **Enter**. The field completes from the tags
  that the project already uses. The tag shows as a button: its name and a **×**.
- **Remove**: click the button of the tag. To take back a click by mistake, choose
  **Edit → Undo**.

A tag cannot contain a comma. The project keeps the tags of a molecule in one field, joined
with commas. A tag with a comma is refused, and the status bar says why. Tether also writes
two tags of its own: `low-confidence-registration` and `round-trip-unavailable`
([the `tags` field](../reference/tether-format.md)). They show in the row. You cannot add or
remove them.

To show only the molecules with a tag, choose **Tag:** and the tag in the box above the list.

To tag a condition, choose **Process → Conditions…** and select the condition in the
table. Then use the **Tags of the selected condition:** row in the same way. The **Tags**
column of the table shows the tags of each condition. A condition must be named first
([Name the conditions](#name-the-conditions)).

The tags save to the project at once. The tag edit log of the project records each change,
with your curator name and the time. The molecule-table export has a `tags` column
([Exports](../reference/exports.md)). Tags are not available when the project is read-only.
The letters and digits that you type in a tag field never curate.

## 5. Change your mind

- To accept a molecule you rejected, select it and press **Space**. Tether then shows the
  next molecule, as after any accept.
- To return a rejected molecule to *uncurated*, select it. Then choose **Curation → Clear
  decision (un-reject)**, or click **Un-reject selected** in the panel on the left. You can also
  move the focus to that button with **Tab** and press
  **Space** or **Enter**. The status bar reads `Un-rejected` and the ID. On a molecule that is
  not rejected it reads `Un-reject unavailable: selected molecule is not rejected` and changes
  nothing.

### Undo a key you pressed by mistake

To take back the last curation action, choose **Edit → Undo** or press **Ctrl+Z** (**Cmd+Z**
on macOS). To do it again, choose **Edit → Redo** or press **Ctrl+Shift+Z**. On Windows,
**Ctrl+Y** also works. Undo works for these actions:

- Accept, reject and un-reject.
- A category key (**1**–**9**, the overflow list) and **0**.
- The analysis-window keys **-**, **=**, **[**, **]** and **R**, and the photobleach key **P**.
- A drag of a window edge, **Start window here** and **End window here**. One drag is one step.
- A reason you set in the **Reject reason** row.
- A tag that you add to a molecule or remove from it.
- A change in the **Categories** window: add, rename, move or remove a category, or start a
  list. The undo of a rename gives each molecule its earlier category name back.
- A threshold reject. One undo takes back all of its molecules.
- **Mark photobleach for all molecules**. One undo gives back all of its windows.

The menu names the action and the molecule, for example **Undo reject mol-0412** or
**Undo analysis window of mol-4**. For a change to the category list, it names the category.

You can undo several actions, one at a time, newest first. After an undo, the list selects the
molecule again, so you see what changed. A change to the category list selects no molecule. The status bar starts with `Undo` or `Redo` and names the action. A new
action clears the redo list.

An undo gives the molecule back what it had before the action. That includes the reason of a
reject and the review mark of a label from an earlier
[extraction](#after-a-movie-is-extracted-again). The undo list belongs to the open project in
this session. Tether clears it when you close the project, when you open another one, and
when the project becomes read-only. Tether does not save it in the project file. In a
read-only project, the status bar reads `Undo unavailable: project is read-only` and the
reason.

Undo does not take back a correction pass, an idealization, an import or a change in the
**Conditions** window.

Sometimes Tether cannot read a molecule's state around an action, or a write fails part way.
Then Tether keeps what was stored and removes that molecule's actions from both lists.

The undo or redo of some actions writes several molecules, and it can fail part way. These are a
threshold reject, **Mark photobleach for all molecules** and the rename of a category. Then the
status bar gives the molecules that were written back and those that were not. It names at most
ten of each. The **Messages** panel names them all under the message. The action leaves the
lists, so correct the other molecules by hand.

A rename writes the category list first, and the message says when the list is written back.

An import or a bulk reject can also change a molecule after an action on the list. Then the
undo of that action does not run. The status bar says so, and the molecule's actions leave
the lists. So an undo never takes back a change that is not on the list.

Nothing you do here deletes a molecule or a decision. An undo adds the rows that restore the
earlier state. It removes no row, so the history survives a reversal.

Each accept, reject, un-reject and reason change goes to the project's
[curation log](../reference/tether-format.md#labels-the-append-only-curation-log). So does its
undo or redo. A category or window edit, and its undo or redo, goes to the molecule edit log
`/settings/molecule_audit`. A tag edit goes to the tag edit log `/settings/tag_audit`. A change
to the category list itself is not logged. A rename logs one row for each molecule it changes.

## 6. Finish the curation of a movie

You do not have to decide every molecule. When you have decided the molecules that matter,
choose **Curation → Finish curation…**. The **Finish curation…** button beside the counts
above the molecule list does the same. It finishes the curation of the open movie.

- When undecided molecules remain, a question gives their count. Click **Leave them out** to
  leave them out of idealization and plots, or **Keep them** to keep them. **Cancel** changes
  nothing.
- When no molecule is undecided, Tether asks nothing.

Tether records the answer with the curator name and the time. The status bar names the rule,
and the next-step strip then moves to the next step. The Ranker dock also offers to retrain the
model of the condition, as **Finish movie** does.

After the finish, each layer of Analyze states the rule beside its name, for example
`All molecules — accepted only; 25 undecided left out`. The idealization of the project follows
it too ([Idealize](idealize.md)).

An accept, a reject or an un-reject of a molecule of the movie returns the movie to curation.
To do that without a decision, choose **Curation → Reopen curation**. Finish the movie again
when you are done. The command line has the same two actions, `tether finish-curation` and
`tether reopen-curation` ([command line](../cli.md#tether-finish-curation)).

## Change a key

You can move every curation key, for example to a key that is easier to reach. Choose
**Help → Edit keyboard shortcuts…**. The window lists each action with its key.

1. Click the action, for example **Accept trace**.
2. Click the **New key** field and press the key you want. You can hold Shift, Ctrl or Alt
   with it.
3. If the key is free, click **Assign**. The table shows the new key.
4. Click **Save**. The new key works at once. **Help → Keyboard shortcuts…** and the
   **Curation** menu show it. Tether uses it again the next time it starts.

**Cancel** closes the window and keeps the keys you had.

The window tells you when it cannot use a key, and **Assign** stays off:

- A key another action already has. Each key does one thing, so give that action another key
  first.
- **C** and **V**. They stay reserved and do nothing.
- A key a menu command already uses, such as Ctrl+O for **File → Open project…**.
- **Tab**, **Shift+Tab** and **Esc**. They move between the fields and close the window.

A letter or digit you assign still types into the name field of the **Categories…** window.
There it never curates.

An action you give a new key loses its old keys. **Reject trace**, for example, then has
only the new key. To get an action's first keys back, click it and then **Restore default**.
When another action now has one of those keys, the window names it and changes nothing.
**Restore all defaults** gives every action its first keys.

Tether keeps the keys in a file named `keymap.json`. The editor shows where, under the table:

- Windows: `%LOCALAPPDATA%\MondragonLab\Tether\tether\`
- macOS: `~/Library/Preferences/MondragonLab/Tether/tether/`
- Linux: `~/.config/MondragonLab/Tether/tether/`, or under `$XDG_CONFIG_HOME` when that
  variable is set

Delete that file to start with the first keys again. Tether may not be able to use the file,
for example after an edit by hand. It then starts with the first keys and says so once in the
status bar. It does not change the file until you save new keys in the editor.

A file from an older version of Tether keeps your keys. An action that version did not have
gets its first key, unless you already use that key.

## What each label does downstream

- **Uncurated** is where every molecule starts. Uncurated molecules are **included** in
  histograms, idealization and the other analyses, exactly like accepted ones.
- **Accept** records your judgment. Accepting an uncurated molecule does not change which
  molecules an analysis uses, because only rejection removes a molecule. Accepting a
  rejected one does: it replaces the rejection and puts the molecule back in.
- **Reject** keeps the molecule out of population analyses and idealization, and out of the
  trace matrix and subset exports. The molecule-table CSV still lists it, with `reject` in
  its `curation_label` column. That table is a full inventory
  ([Exports: selection](../reference/exports.md#selection)).

- **Finish curation** of a movie decides what its undecided molecules do. **Leave them out**
  keeps them out of idealization and plots. **Keep them** keeps them in
  ([Finish the curation of a movie](#6-finish-the-curation-of-a-movie)).

Accepts and rejects are also the training labels for the quality ranker that orders molecules
for review ([curation label](../glossary.md#curation-label-category-quality-class)).

## Who made each decision

Every row in the curation log records a `labeler`: the name of the curator who made the
decision. The desktop application fills it in with your login name on this computer, unless
you set a curator name. The status bar shows the name for new decisions, for example
`Curator: ana`.

To use a different name, choose **File → Curator name…** and type it. Do this on a lab
computer that several people share under one login. Decisions you make after that carry the
new name. Decisions already recorded keep their name. Leave the field empty to go back to your
login name. The application keeps the name for your next session on this computer.

If the application refuses a name, for example because it contains a control character, the
earlier name still applies. The status bar gives the reason until you click **Dismiss**.

From a script, pass the name with
`labeler=`. For example, this script un-rejects every rejected molecule in the project and
credits the change to `your-name`. Close the Tether application window first. Then run the
script with the Python that came with Tether. At the default install locations, that is:

- `~/tether/envs/tether/bin/python` on Linux.
- `~/Tether/envs/tether/bin/python` on macOS.
- `$env:USERPROFILE\Tether\envs\tether\python.exe` on Windows.

```python
from tether.project.core import Project

project = Project.open("movie.tether")
for key in sorted(project.rejected_molecule_keys()):
    project.unreject(key, labeler="your-name")
```

`project.accept(key, labeler=…)` and `project.reject(key, labeler=…)` work the same way.

## After a movie is extracted again

A new map, channel geometry or extraction option can make you extract a movie again. Use
[`tether reextract`](../cli.md#tether-reextract) or a recipe step for it. That writes a new
*trace generation* and keeps the one you curated
([ADR-0136](../adr/0136-a-new-extraction-of-a-movie-is-a-new-trace-generation.md)). A molecule
that did not move keeps its key. Its label, category, analysis window and your tags move to it
with the mark **carried**. Every fit and correction of the movie becomes stale.

If only the donor half and the acceptor half are swapped, choose
**Curation → The halves are swapped…**. Tether then extracts the movie again for you
([steps](extract-traces.md#correct-a-movie-whose-halves-are-swapped)).

To see what moved, open the project and choose **Curation → Reconcile trace generations…**.
The page lists each movie extracted again, in three groups:

- **Carried**: the label moved. The row names who labeled the molecule and when. It says
  *waiting for confirmation* until you confirm it.
- **New**: a molecule with no partner in the previous extraction. It has no labels yet.
- **Lost**: a molecule of the previous extraction with no partner in the new one. It and its
  labels stay in the previous generation. The trace view does not show it.

Check **Show only the carried molecules** to hide the other two groups. To see the trace of a
carried or new molecule, double-click it. You can also select it and click **Open in trace
view**.

A carried label is a proposed match, not a verified molecule. Tether matches the molecules by the
positions of their spots. Where spots are close together, a label can be on the wrong molecule.
So in a dense field, open the molecules and confirm them one by one.

Click **Confirm selected** for the molecules you selected. The list then goes to the next molecule
that waits, and does not select it: look at it first. Click **Confirm all carried** for every molecule that waits. Tether then says again
that the matches are not verified, and asks you first.

A confirmation removes the mark and records your curator name and the time. The label does not
change.

A carried label does not train the quality ranker until you confirm it. An accept or a reject
of the molecule confirms it too. `tether status` prints the counts of the three groups.

With no model loaded and only carried labels, the list opens in file order. After you confirm the
last one on this page, the ranker fits, and the list sorts one time. After an accept or a reject in
the trace view, the list keeps its order. The **Ranker** dock then says when the labels can train
the ranker.

## Curate while another curator holds the project

Only one Tether window at a time can write a project. When another curator holds it, the
project opens read-only and a banner says who holds it. You can still curate. Click
**Curate into my own copy…** on the banner and choose a file for your copy. The application
suggests a name beside the project with your curator name in it, for example
`movie.ana.tether`. The copy cannot have the file name of the project, also not in another
folder.

The application copies the traces, the movies and the curation state into that file. Then it
opens the file, and you can write it. It only reads the locked project. The window title and
the status bar say `Personal copy of movie.tether`. You can save the copy in another folder: it
still finds the movies of the project where they are.

Accept, reject and undo work as usual, and each decision goes into the curation log of your
copy. The copy does not take the curation log of the project or its ranker models. Other
changes in the copy, such as categories, stay in the copy. When you are done, tell the curator
who holds the project where your copy is.

### Merge the labels of a copy back

The curator who holds the project merges the labels. Open the project so that you can write
it. Then choose **File → Merge labels from…** and select one or more copies. Before it writes,
the application shows what the merge does:

- the number of labels to add,
- the number of labels that the project holds already, from an earlier merge,
- each molecule where your decision and the decision in the copy differ.

Click **Merge** to write, or **Cancel** to write nothing. The merge only adds rows to the
curation log. It never changes or removes a row. A molecule that you had not decided takes the
decision of the copy. A molecule where the two decisions differ keeps your decision.

After the merge, the molecule list, the plot in **Analyze** and the next step show the merged
labels.

If a copy changed after the preview, the merge writes nothing. Then choose the copies again.

If the merge of a later copy fails, the copies before it stay merged. The status bar names them
and each condition whose ranker model needs a retrain.

Choose the filter **Curators disagree** in the molecule list to see these molecules, and
accept or reject each one. A file that is not a copy of this project is refused, and nothing
is written. The status bar then says how many labels were added. If a condition has a ranker
model, it also says that the model needs a retrain. The merge does not retrain it.

## What the application remembers on this computer

Between sessions the desktop application keeps these things for your user account on this
computer:

- The last ten projects you opened, for **File → Open recent**.
- For each project, the molecule you had selected when you closed it.
- The size of the window and the positions of its panels.
- The curator name, if you set one.
- Whether the application opens your last project when it starts.
- The theme, whether accept and reject show the next trace, and the detail level.
- The default work folder, and the folder you last chose to save each kind of file in.
- The columns that the molecule list shows, and their widths.
- Which first-use hints have shown.

**Edit → Preferences…** shows these settings in one window:

- The curator name.
- The theme.
- The trace colors.
- The detail level.
- The default work folder.
- Whether the application opens your last project when it starts.
- Whether accept and reject show the next trace.
- The update check.

On macOS the item is in the application menu, **Tether**. A change takes effect at once. Some
of these settings also have a menu item, for example **View → Theme**. The menu item and the
window show the same value.

The window does not show the other things that the application remembers. To change the columns
of the molecule list, see [Choose the columns of the list](#choose-the-columns-of-the-list). To
see the first-use hints again, click **Show first-use hints again** in the window.

**Theme** offers eight themes for the window, four light and four dark, and **System**. The
picture beside it shows a theme when you point at its name in the list. The window changes when you
select the name. The plots and the movie viewer change with it.

**Default work folder** is where a save dialog starts when no project is open. **Extract…**
and **Make channel map…** use it, and so do the other save dialogs. A dialog uses this folder
only if you have not chosen a folder for that kind of file before.

Click **Choose…** to set the folder. Click **Use Documents** to go back to your documents
folder, the default. It does not clear the folders you chose for each kind of file. With a
project open, a save dialog starts in the folder of the project.

**Detail level** is **Simple** or **Expert**, and Simple is the default. Expert is for more
options and the full identifiers. The pages and windows that follow the setting change at once,
with no restart.

When you start the application without a project, it opens the top project of
**File → Open recent** again. Then it shows the section of the next step that `tether status`
gives. It does not show the section that was open when you closed the project.

If the project or its next step cannot be read, the start page shows. The status bar then says
why. To start on the start page, clear **File → Reopen last project at start**. A project that
you name at start, or open from your file manager, opens in place of the last project.

Tether keeps the size of the window and the positions of its panels for the next start. Each
section keeps its own panel widths and heights.

**View → Reset layout** puts the window and its panels back in their first positions and sizes.
A maximized window gets its first size again. It also forgets the saved positions.

The window opens with its first positions if the saved positions cannot be used:

- The positions come from another version of Tether.
- They name a panel that this version does not have.
- They put the window off every screen.

The **Messages** panel then shows one line that tells you why.

The application writes none of this into the `.tether` file, so a project you share carries
none of it. It keeps it in a file named `preferences.json` in your own settings folder:

- Windows: `%LOCALAPPDATA%\MondragonLab\Tether\`
- macOS: `~/Library/Application Support/MondragonLab/Tether/`
- Linux: `~/.config/tether/`, or `$XDG_CONFIG_HOME/tether/` when that variable is set

Delete that file and the application forgets all of it. Nothing else changes. Beside it sits
an empty file, `preferences.json.lock`. It lets two open Tether windows take turns saving, so
neither loses what the other saved. To use another
file, set the environment variable `TETHER_PREFERENCES_FILE` to its full path.

## Next

[Correct the dataset for leakage and gamma](apply-corrections.md), then
[idealize the traces](idealize.md).
