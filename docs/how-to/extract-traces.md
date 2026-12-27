---
description: "Make a .tether project of donor and acceptor traces from a dual-view TIRF movie, with or without a Deep-LASI channel map."
---

# Extract traces from a dual-view movie

## Who this page is for

You have a dual-view TIRF movie on disk, saved as a TIFF. Each frame holds the donor and
acceptor channels side by side. You want a `.tether` project that holds one donor trace and
one acceptor trace for every molecule in the movie.

You may also have a Deep-LASI `.tmap` (a channel map) or `.tdat` (a detection setup) from the
same microscope. This page says when to use them.

If you have not run Tether before, do [Your first analysis](../tutorial.md) first. It takes a
small sample movie through every stage once. This page and the five after it pick up from
there with your own data.

If your traces were already extracted in Deep-LASI, you do not need this page. Bring them in
with [Legacy Deep-LASI import](../io/legacy-import.md) instead.

## Before you start

- Tether is installed and `tether --version` answers, as in
  [step 5 of the install guide](../install.md#5-check-that-tether-runs).
- Your movie fits what Tether reads. That is an uncompressed multi-page TIFF from one camera.
  The vertical midline splits each frame into a left and a right half.
  [Does Tether fit my data?](../compatibility.md) has the details.
- You know which half of the frame is the donor channel. Ask whoever set up the emission
  path, or check an earlier analysis of the same setup.
- Optional: a `.tmap` from a calibration of the same microscope.
- Optional: a `.tdat` from a Deep-LASI analysis whose detection you want to match.

The examples below use a movie called `movie.tif` and run in the folder that holds it.

## 1. Name the donor half

Tether assumes the donor is the **left** half. If yours is on the right, you will add
`--donor-side right` to the command in step 4
([`donor_side`](../reference/parameters.md#param-donor-side)).

Getting this backwards raises no error. It swaps the channels and inverts every FRET
efficiency. When the movie has enough bleach events, Tether checks the side after the
extraction and warns you. Step 5 shows what to look for. It also shows how to check a trace
yourself when the check cannot decide.

## 2. Choose how molecules are found

Pick one of these:

- **Most movies:** add nothing. Tether uses its `wavelet` detector, which copes with an
  uneven background.
- **To match a Deep-LASI analysis of the same movies:** add `--tdat run.tdat`. Tether reads
  the detection method and threshold from that file. You cannot combine `--tdat` with the
  two options in the next item.
- **To set the detector yourself:** add `--detection-mode intensity`,
  `--detection-mode bandpass` or `--detection-mode zmw`
  ([`detection_mode`](../reference/parameters.md#param-detection-mode)). You can also add
  `--detection-threshold`
  ([`detection_threshold`](../reference/parameters.md#param-detection-threshold)). Give it as
  a fraction of the brightest pixel in the image that the detector searches. The fraction is
  at least 0 and below 1. A lower threshold finds more, dimmer molecules.

If two molecules close together come out as one, lower `--min-separation`
([`min_separation`](../reference/parameters.md#param-min-separation)).

Then choose which donor spots become molecules
([`colocalization`](../reference/parameters.md#param-colocalization)):

- **Most movies, and to match Deep-LASI:** add nothing. Tether keeps a donor spot only
  when it also finds an acceptor spot there (`partner-in-both`).
- **Low-FRET molecules, or a dark acceptor:** add `--colocalization donor-anchored`.
  Tether then keeps every donor spot. It reads the acceptor at the mapped place, found or
  not. The default drops these molecules. A FRET histogram without them leans toward high
  FRET.

!!! note "The default changed"
    Before this version every extraction was `donor-anchored`. A new extraction now keeps
    only molecules with an acceptor spot. It can find fewer molecules than before. A
    project made before the change opens as it was, and reads as `donor-anchored`.

To see the cost before you run, count the molecules under both rules. This writes no
project:

```bash
tether extract movie.tif -o movie.tether --count-only
```

```text
Molecules in movie.tif under each colocalization rule (nothing written):
  partner-in-both: 412 (selected)
  donor-anchored: 455
```

## 3. Choose how the two halves are lined up

- **Native registration (the default):** add nothing. Tether matches spots between the two
  halves of your movie and fits the map from them.
- **An imported map:** add `--tmap beads.tmap` to use a Deep-LASI channel map instead,
  for example one made from a bead slide. The map carries its own channel layout, so
  `--donor-side` is ignored when you pass one. Tether splits each channel with the map's
  rotation, flip and crop, in that order. A movie whose frames cannot hold that geometry stops
  the extraction with an error. An example is a movie turned by 90 degrees against the map.
  The error names the frame size of the movie and the geometry of the map.
- **A saved Tether map:** make a map once from a bead slide with
  `tether map create beads.tif -o beads.npz`, or
  [make it in the application](#make-a-channel-map-in-the-application). Then add
  `--map beads.npz` to extract each later movie with it. The map keeps its own channel layout.
  So `--donor-side` is ignored here too.

Pass one map at most. Tether refuses `--tmap` and `--map` together. The
[command reference](../cli.md#registration-one-map-source) gives the full rule.

## 4. Run the extraction

With the defaults:

```bash
tether extract movie.tif -o movie.tether
```

With the donor on the right and detection matched to a Deep-LASI `.tdat`:

```bash
tether extract movie.tif -o movie.tether --donor-side right --tdat run.tdat
```

With an imported channel map:

```bash
tether extract movie.tif -o movie.tether --tmap beads.tmap
```

Tether refuses to replace a project that already exists. To extract again into the same
file, add `--overwrite`. Tether then takes the project's writer lock before it replaces the
file.

Close the project in any other Tether application window or process first. If another one has
the project open, the command stops with `is locked` and does not change the file. There is one
exception. Another user may have opened the same file through a different hard-link name. See
[Troubleshooting](../troubleshooting.md) for that case.

## 5. Check that it worked

A successful run prints three lines. The first names the molecule count and the project. The
second names the colocalization rule and the count that the other rule would keep. The third
gives the result of the donor-side check:

```text
Extracted 412 molecule(s) -> movie.tether
  colocalization: partner-in-both kept 412 (donor-anchored would keep 455)
  donor side: 38 of 40 bleach events agree with the donor side as extracted.
```

With `--tmap`, it adds a line starting `registration: imported from`. With `--tdat`, it adds
a line starting `detection: mode`. Each line names what was applied. Then check three things:

1. No line starting `warning: registration RMS` appeared. If one did, the extraction still
   finished. But every molecule is tagged as having a doubtful channel map. See
   [Registration was flagged low-confidence](../troubleshooting.md#registration-was-flagged-low-confidence).
2. The molecule count is roughly what you see in the movie. If it is far off, see
   [Extraction found far fewer, or far more, molecules than
   expected](../troubleshooting.md#extraction-found-far-fewer-or-far-more-molecules-than-expected).
   If the command stopped with `registration failed` instead, see
   [Extraction found no molecules](../troubleshooting.md#extraction-found-no-molecules).
3. The donor half is right. Tether checks this from the molecules whose acceptor bleaches
    before their donor ([how it works](../cli.md#get-donor-side-right-and-read-the-donor-side-check)):

    - `donor side: 38 of 40 bleach events agree with the donor side as extracted.` The
      side is right. Go on.
    - `warning: 38 of 40 bleach events are consistent with swapped donor and acceptor
      halves; extract this movie again with --donor-side right.` The halves are swapped.
      Extract again as the message says, with `--overwrite`, which replaces
      `movie.tether`. With `--tmap`, the message names the channel order of the map instead,
      because `--donor-side` is ignored. Extract again with a correctly oriented map. Or
      extract without `--tmap`, and give the `--donor-side` of the true donor. With a
      channel layout from Python
      ([other layouts](../compatibility.md#acquisition-geometry)), the message names a
      change to the layout. Give the other half as the donor, or exchange `donor_rect` and
      `acceptor_rect`.
    - `donor side: not enough bleach events to check the donor side (…)`, or a result that
      is *not a clear majority either way*. The check cannot decide, which is usual with
      low FRET, with no acceptor, or with few molecules. Check a trace yourself.

    **To check a trace yourself**, open the project with `tether-gui movie.tether`. Find a
    molecule whose acceptor bleaches partway through. When the acceptor goes dark, the
    **donor** trace (green) should step **up**. If it steps down instead, close the project
    in `tether-gui`. Then extract again with the other `--donor-side` and `--overwrite`.

    If you extracted with `--tmap`, extract again with a correctly oriented map instead. Or
    extract without `--tmap`, and give the `--donor-side` of the true donor.

## Extract in the application

The **Prepare** section of the application window does the same extraction, with a preview of
each stage first. Open it with **View → Section → Prepare**, or press Ctrl+1.

The mouse wheel scrolls the page. It changes a box only after you click the box or move to it
with Tab. To zoom an image, hold Ctrl (Command on macOS) and turn the wheel. The movie viewer
and the frame of **Apertures and background** are images. The first time that you turn the
wheel over an image, a hint near it tells you this.

1. Choose the movie with **Choose…** beside **Movie**. The dialog lists every movie container
   that extraction reads, and **Preview** reads the movie the same way as **Extract…**. The
   line under **Movie** gives the file name and the number of frames. It also gives the frame
   size, the bit depth and the frame time, or "frame time not given". A movie that no reader
   opens shows the reason on that line instead. A movie that extraction refuses gives the same message on
   **Preview** and **Extract…**, beside the two buttons. **Use in extraction** in the
   **Import** dock fills the same **Movie** and the same layout rows.
2. Choose the registration: a native fit, a saved channel map file (`.npz`), or a Deep-LASI
   `.tmap`. A map file or a `.tmap` needs its file in **Map file**. **Preview** and
   **Extract…** run the same [reuse check](../cli.md#reuse-a-map-file) on a map file. A map
   made at another pixel size is refused on both, with the same message beside the buttons. The
   page has no optics field, so the check does not compare the optics. Use
   `tether extract --optics` for that.
3. Set the options. There is one row for each field of an
   [extraction profile](../cli.md#extraction-profiles), with the same default. The rows sit in
   five groups: **Channels**, **Detection**, **Registration**, **Colocalization** and
   **Apertures and background**. Each label gives the option in plain words, with its unit.
   Its tooltip adds one sentence and the code name of the profile field. A value that Tether
   refuses shows its reason beside **Preview** and **Extract…**, and nothing starts.

   At the **Simple** detail level, the page shows only the options that a first extraction
   needs. A line under them reads `Other options at their defaults.` when you left the others
   alone. Otherwise it counts the ones that differ. Choose **Expert** in **Preferences** to
   see every option, with its code name. Both levels run the same options.
   [The options and their code names](#the-options-and-their-code-names) lists them.

   The channel layout decides which donor options the page offers. With no layout,
   **Donor half** names the donor half. A layout names its own donor, so **Donor half** is
   then not offered. A line under **Channels** says which options are not offered, and why.
   Tether reads such an option at its default.

   A dot before a label marks an option that differs from its default. **Reset to defaults**
   sets every option back to its default.

   Fill the **Project** group under **Movie**. It first asks where the movie goes:

   - **Add to the open project** puts the movie into the project that is open. Tether chooses
     it when a project that you can write is open. See
     [Add a movie in the application](#add-a-movie-in-the-application).
   - **New project** makes a project of this one movie.

   The group then asks for two values:

   - **Condition** is the name of the movie's condition. **Extract…** does not start without
     one. The project then holds a row for that condition, so the **Conditions** window shows
     it as *named*. A name that you used before on the page is in the list.
   - **Frame time (s)** shows the frame time of the movie's file. It is marked *From the movie's
     file*, and you cannot change it. Otherwise it shows a frame time that you typed in the
     **Import** dock. If neither is there, type the seconds per frame, or leave the field empty.
     Tether records a frame time that you give as *from you, not verified*. Without a frame
     time, the time axis is in frames, and rates in s⁻¹ are not available. The result line
     after the run says so. You can give the frame time later in the **Open project** group of
     the **Import** dock.

   `tether extract --condition NAME --frame-time SECONDS` does the same from the
   [command line](../cli.md#tether-extract).
4. Click **Preview**. **Preview** and **Extract…** stay at the foot of the page, however far
   you scroll. Before a preview, a line above the stage table says that no preview has run, and every
   stage is `not run yet`. The preview
   gives the outcome of each stage: `ok`, `over-gate`, `skipped` or `failed`. A failed stage
   gives its reason, and the stages after it are `not run`. Nothing is written. While the
   preview runs, a busy mark and **Cancel** show beside the buttons. **Preview** and
   **Extract…** stay disabled until the preview ends, so a second click starts nothing.
   **Cancel** frees the page at once. The status bar then says `Preview cancelled`, and
   nothing of that preview is shown. In the background, the stage that runs goes to its end,
   and no later stage runs. A preview or an extraction that you start next waits only for
   that stage.
5. Look at the movie viewer. **Detected spots** shows the spots of each half (donor green,
   acceptor red). **Control-point residuals** shows the control points in the acceptor half.
   Green is where the fit puts each donor control point. Red is the acceptor spot of its pair.
   The distance between the two is the residual of that pair. A map file or a `.tmap` has no
   fit, so it has no residual view.
6. Click **Extract…**. With **Add to the open project** chosen, the extraction starts at once.
   With **New project** chosen, give a name for the new project. One line says what it makes: the
   movie, the channel layout and the channel map. It is the title of the dialog, and it shows
   under **Extract…** until the run ends. For example, it reads
   `A new project from movie.tif: side-by-side layout, donor left; a native fit`. The dialog
   proposes the movie's name in the folder of the open project. With no project open, it
   proposes the folder you chose for your last new project. Else it proposes the default work folder of
   **Preferences**. That is your documents folder unless you set another. It proposes the
   movie's folder only when it is one of these folders. Tether refuses a name that already
   exists. If the registration is over its gate, a dialog asks what to do before anything is
   written. See [When the registration is over the gate](#when-the-registration-is-over-the-gate).
7. Read the **Extraction result** panel. It gives:
    - The molecule count, the condition and the frame time.
    - The registration in plain words: where the channel map came from, its residual and its
      gate.
    - The donor-side check. It is a warning with the evidence and the remedy when the halves
      look swapped. A check that cannot decide reads `Donor side, inconclusive:` and names the
      next check. The check never changes the data.
    - Each tag that the extraction applied to the molecules, with what it is for.
8. Click **Open in Curate**. Tether opens the project in **Curate** with its first molecule
   selected. The option **Compute the feature values after the extraction** is on by default.
   Tether then computes the feature values that the ranker and **Find similar traces** read.
   **Open in Curate** waits for them.

An extraction applies one tag, and only when the registration is over the gate and you accept
it. The panel lists it with this line:

- `low-confidence-registration`: The registration was over the gate, so an acceptor may be
  read beside its spot. Check a few of these molecules in Curate. Nothing later in Tether
  removes a tagged molecule.

### When the registration is over the gate

Tether measures how well the channel map fits: the RMS residual, in pixels. The gate is the
option **Registration gate** (`rms_gate`), 0.5 px by default. A saved channel map file keeps
the gate it was made with. When the residual is over the gate, the extraction stops before it
writes anything. A dialog then gives the RMS residual, the gate and the number of
control-point pairs. It says what they mean:

`The two halves may not line up, so an acceptor may be read beside its spot.`

On Windows and Linux, the title of the dialog is **Low-confidence registration**. On macOS, the
dialog is a sheet on the window of Tether. A sheet has no title bar, so it shows no title and
no close button.

Choose one of three:

- **Import a .tmap…**: `Tether extracts the movie with a Deep-LASI channel map that you choose.
  The .tmap also sets where the two channels are, so a channel layout that you set is not
  used.` This is the default, so the Enter key chooses it. The page then shows the `.tmap` in
  **Registration**. Tether cannot measure the residual of a `.tmap`, so check a few traces in
  Curate.
- **Accept with a flag**: `Tether keeps every molecule and tags each one
  low-confidence-registration. Curate shows the tag. Nothing later in Tether removes a tagged
  molecule.` The movie is then read again and extracted.
- **Abort this movie**: `Tether writes nothing. The Esc key does the same.` Where the
  dialog has a title bar, its close button aborts too. The page then says why the movie was
  not extracted, with the residual.

To use a saved channel map file (`.npz`) instead, abort the movie. Then choose **Channel map
file (.npz)** in **Registration** and click **Extract…** again.

Your answer counts for this movie only. The next movie over the gate asks again. **Extract a
movie with the channel map…** in the **Calibration** menu shows the same dialog. The command
line never asks: `tether extract` keeps the movie, tags its molecules and prints a warning. For
`tether batch`, `--policy` decides
([Registration was flagged low-confidence](../troubleshooting.md#registration-was-flagged-low-confidence)).

### The options and their code names

Each option of the page is a field of an [extraction profile](../cli.md#extraction-profiles).
The command line and a profile file name it by its code name. The list gives each label with
its code name, then its group, its unit and the levels that show it.

- **Donor half** (`donor_side`): Channels, no unit, Simple and Expert.
- **Channel layout** (`channel_layout`): Channels, no unit, Simple and Expert.
- **Donor half of the layout** (`channel_layout_donor`): Channels, no unit, Simple and Expert.
- **Donor rectangle** (`channel_layout_donor_rect`): Channels, unit px, Simple and Expert.
- **Acceptor rectangle** (`channel_layout_acceptor_rect`): Channels, unit px, Simple and Expert.
- **Detection method** (`detection_mode`): Detection, no unit, Simple and Expert.
- **Detection threshold** (`detection_threshold`): Detection, unit fraction of the maximum, Simple and Expert.
- **Frames averaged for detection** (`detection_block`): Detection, unit frames, Expert only.
- **Minimum spot separation** (`min_separation`): Detection, unit px, Expert only.
- **Prealignment** (`prealign`): Registration, no unit, Expert only.
- **Prealignment upsampling** (`prealign_upsample`): Registration, no unit, Expert only.
- **Prealignment low sigma** (`prealign_low_sigma`): Registration, unit px, Expert only.
- **Prealignment high sigma** (`prealign_high_sigma`): Registration, unit px, Expert only.
- **Pairing tolerance** (`pair_tol`): Registration, unit px, Expert only.
- **Registration gate** (`rms_gate`): Registration, unit px, Expert only.
- **Colocalization distance** (`coloc_distance`): Colocalization, unit px, Expert only.
- **Colocalization rule** (`colocalization`): Colocalization, no unit, Simple and Expert.
- **Aperture window** (`window`): Apertures and background, unit px, Expert only.
- **Signal disk radius** (`disk_radius`): Apertures and background, unit px, Expert only.
- **Background ring inner radius** (`ring_inner`): Apertures and background, unit px, Expert only.
- **Background ring outer radius** (`ring_outer`): Apertures and background, unit px, Expert only.
- **Background window** (`bg_window`): Apertures and background, unit frames, Expert only.

### Read the preview result

The **Preview result** panel under the stage table says what the preview found. Each count
has one line on what it means:

- **Donor spots**: `The spots that detection found in the donor half.`
- **Acceptor spots**: `The spots that detection found in the acceptor half.`
- **Control-point pairs**: `Donor and acceptor spots matched to each other, to fit the
  channel map.` A map file or a `.tmap` shows `not used` instead, with `An imported map
  needs no pairs: nothing is fitted.`
- **Molecules**, twice. The first line is the colocalization rule in use, marked `(in use)`.
  It ends with `Extract… keeps these molecules.` The second is the count of the other rule,
  marked `(not in use)`. It ends with `Choose this rule in colocalization to keep these
  molecules instead.` Each line also says what its rule keeps:
    - `partner-in-both`: `A donor spot is a molecule only when an acceptor spot is found
      where the map puts it.`
    - `donor-anchored`: `Every donor spot whose window fits in both halves is a molecule,
      with an acceptor spot found or not.`
- **Donor half, mean intensity**: `The mean intensity of the previewed frames in the half set
  as donor.`
- **Acceptor half, mean intensity**: `The mean intensity of the previewed frames in the half
  set as acceptor.` A line under the two means says: `These numbers describe the two halves.
  They do not say which half is the donor.`

When the residual of the fit is over `rms_gate`, the `register` stage is `over-gate`. A note
under the panel then gives the residual and the gate. It says what that means:

`The two halves may not line up, so an acceptor may be read beside its spot.`

Tether decides nothing for you. The note gives the two choices:

`Choose one: use a channel map file or a Deep-LASI .tmap in Registration, or click
Extract… to continue.`

1. To use a channel map, click **Use a channel map file**. **Registration** becomes
   **Channel map file (.npz)**. Choose the file in **Map file**, or choose **Deep-LASI .tmap**
   in **Registration** instead. Then click **Preview** again.
2. To continue, click **Extract…**. The note says what follows: `Extract… asks you again before
   it writes. If you accept, it keeps every molecule and tags each one
   low-confidence-registration. Nothing later in Tether removes a tagged molecule.` See
   [When the registration is over the gate](#when-the-registration-is-over-the-gate).

Click a spot in the movie viewer to read it. A line under the panel names the nearest
detected spot and its channel. It gives the position of the spot in the frame, in pixels. It
also gives the value of its pixel in the frame on show. A click farther than `disk_radius`
from every spot says so, with the radius of the form:

`No detected spot within 3 px of the click.`

### Help to choose the donor half

Tether does not choose the donor half for you. Two places give numbers that describe each
half, and nothing more:

- In the **Import** dock, look at the **Halves** row of **Channels**. It gives the mean
  intensity of each half of the frame on show. The halves are the ones the layout sets now.
  The row changes when you change the layout, swap the roles, or show another frame. It ends
  with `These numbers describe the frame. They do not say which half is the donor.` A movie
  pair has no **Halves** row, because each file is one whole channel.
- After a preview, look at the **Preview result** panel. It gives the spots and the mean
  intensity of each half of the previewed frames
  ([Read the preview result](#read-the-preview-result)).

Use these numbers with what you know of the setup ([Before you start](#before-you-start)).

### When the donor-side check cannot decide

After **Extract…**, the donor-side check can end without a decision:

- `not enough bleach events to check the donor side`.
- A result that is not a clear majority either way.
- A check that did not run.

The note on the page then adds the next check, with a link to this section:

`Next check: open the project in Curate. Look at a few molecules whose two traces both
end at background. See which channel falls first. When the acceptor bleaches first, the
acceptor trace falls and stays at background, and the donor trace rises before it falls too.
When the donor bleaches first, both traces fall together.`

1. Click **Open in Curate**.
2. Find a molecule whose two traces both end at background. One trace falls first, and the
   other trace falls later.
3. Look at the first step. One trace falls to background and stays there. The other trace
   rises at the same frame, and falls to background later. Then the trace that fell first is
   the acceptor. If that trace is the one marked donor, the halves are swapped.
   [Correct them](#correct-a-movie-whose-halves-are-swapped).
4. Some molecules cannot tell the halves apart. Look at another one when:
    - Both traces fall together. The donor bleached first.
    - A trace falls but does not stay at background. That can be a change of FRET state.
    - The other trace never reaches background. That can be a change of FRET state too.

This is the trace check of [step 5](#5-check-that-it-worked). A conclusive result does not add
the next check.

### Correct a movie whose halves are swapped

Do this when a project already holds a movie whose donor half and acceptor half are swapped. You
keep your labels, and you set no extraction option again.

1. Open the project in Curate, and select a molecule of the movie.
2. Choose **Curation → The halves are swapped…**. The question names the movie and what becomes
   stale.
3. Click **Extract again**. You cannot change the project until the extraction ends.
4. The **Reconcile trace generations** window opens. Confirm the labels that Tether carried
   ([how](curate-traces.md#after-a-movie-is-extracted-again)).
5. Correct and idealize the movie again. Its corrections and its idealizations are stale.

Tether uses the settings that the project records for the movie, and exchanges only the two
halves. A native map is fitted again. An imported map is read from the project, so you do not need
its file. The movie file must be there, and its content must be the same. The extraction that you
had stays in the project as an earlier
[trace generation](../glossary.md#trace-generation).

The donor spots are now in the other half of the frame. So Tether compares each new donor position
with the acceptor position that the molecule had. It takes the two as one molecule when they are
closer than the **Colocalization distance** (`coloc_distance`), 3 px by default. A molecule with no
such partner is new and has no label.

The status bar gives the reason when Tether refuses the action:

- The project is read-only, or a background task runs.
- The movie file is missing. Choose **Curation → Locate movie…** if it moved.
- The movie is a movie pair. Extract the pair again with the two files exchanged.
- The project holds no extraction settings for the movie, as for some imported projects.
- The new native map is over the registration gate, and the earlier one was not.

### Make a channel map in the application

A channel map tells Tether where each donor position is in the acceptor channel. Make it from
an image or a video of beads that show in both channels. Then use it for each movie of the same
microscope setup. The **Channel mapping** window shows the spots and the pairs that the map
comes from. Check them before you use the map.

1. Choose **Calibration → Make channel map…**. The menu is there while the **Prepare** section
   shows.
2. Click **Choose…** and choose the bead file. The window shows the bead image, with a dashed
   outline round each channel.
3. Set **Channels** to the place of the two channels in the image. The outlines move with your
   choice. The two channels are side by side, or one above the other. Tether cannot see which
   one is the donor, so check the names on the outlines.
4. Click **Fit** and give the map a file name. Tether finds the spots, matches them into pairs
   and fits the map.
5. Check the pairs on the image and the quality record beside it. The next list explains them.
6. Click **Accept map**, or change the map and click **Fit again**.

- **A dot** is a spot that Tether found. It is blue in the donor channel and orange in the
  acceptor channel.
- **A ring round a dot** marks a spot of a pair.
- **A yellow line** is the residual of a pair, drawn 20 times as long. It goes from the place
  that the map gives to the acceptor spot.
- **A pink cross** marks a pair that you removed.
- **RMS residual** is the typical length of the residuals, in pixels. Over the gate of 0.5 px,
  the map has low confidence.
- **Pairs used** and **Pairs removed** count the pairs of the fit and the pairs left out.
- **Field inside the pairs** is the part of the image that the pairs cover. The map is less
  sure outside them.

Turn the mouse wheel over the image to zoom, and drag to move it. **Show whole image** shows all
of it again.

Few pairs for many spots can mean a wrong layout. Check **Channels** first. Where all the
yellow lines near each other point the same way, the map does not fit well.

**To change the map:**

- Select the pairs that do not fit, in the table or on the image, and click **Remove pairs**.
  The table lists the largest residual first. A removed pair stays in the table, and **Put
  back** uses it again. It also stays removed when another detection method puts its spot up
  to 2 pixels away. The page tells you when a fit does not find a removed pair.
- Choose another **Detection method**, or give a **Detection threshold** from 0 to below 1. A
  lower threshold finds more spots. The wavelet method sets its own limit and takes no
  threshold.
- Click **Fit again** to see the new quality record. The new map replaces the file of the
  last one. After you accept the map or give it to the extraction page, the next fit asks for
  another file name.

A fit refuses to replace two kinds of map file:

- The file of a map that the open project records as accepted. For a map accepted only in
  another project, the save dialog alone asks before it replaces the file.
- The file of a map that you gave to the extraction page, until you close Tether.

A map needs at least 6 spots in each channel and 2 pairs. When a fit finds fewer, the window
shows the spots that it did find and says what to change. No file is written.

**To give the map default frame steps**, click **Change** beside **Default frame steps**. The
steps take the place of the pairs. Add the steps, then fit the map. The pairs then come back, as
they do when you click **Done**.

Each later movie gets these steps before the map splits it. Use them when your movies are stored
turned or mirrored against the bead image. They do not change the bead image. A movie can have its
own steps instead: see [Use a channel map](import-movies.md#use-a-channel-map).

**To accept the map**, open the project first. **Accept map** records your name, the date and
the time in that project, with the map's report as the evidence. A map over the gate asks you
first, in the dialog **Low-confidence registration**. After you accept the map, the extraction
page shows it in **Map file**.

You can make a map before you have a project. **Use in extraction** gives the map to the
extraction page and records no acceptance. Extract the first movie with it. Then open the
mapping window again and click **Accept map**. After a later fit, click **Use in extraction**
again to give the new map.

Each fit writes a report beside the map file: `beads.json` and `beads.png` for `beads.npz`.
[`tether map create`](../cli.md#tether-map-create) writes the same report for the same bead
file and settings. Its options set the channels, the detection method, the threshold and each
removed pair.

### Check the apertures before the run

The **Apertures and background** view of the same page reviews the apertures before you
extract. It uses the movie and the options on the left. Nothing is written to a project.

1. Click **Apertures and background** above the stage table. Then click **Review apertures**. The review runs in the background, and the window stays usable.
2. Look at the frame. It is the mean of all frames of the movie. Each spot has a solid circle,
   its signal aperture of `disk_radius`. Two dotted circles show its background ring, from
   `ring_inner` to `ring_outer`. Each spot is drawn twice: at the donor spot, and where the
   registration maps it in the acceptor half.
3. Read the marks and the counts above the frame. The rules are the ones the run applies.
   - **Orange** is a spot at an edge. Its `window`-pixel crop leaves a channel, so the run
     skips it.
   - **Magenta** is a molecule whose aperture overlaps the aperture of its nearest neighbour.
     The curation overlap view uses the same rule: the centres are closer than twice
     `disk_radius`.
   - **Grey** is a spot with no acceptor partner. The `partner-in-both` rule skips it.
4. Select molecules in the list to see their preview traces, donor and acceptor. A preview
   trace is the trace the run gives that molecule.
5. Change an option, for example `disk_radius`, and press Enter. The view reviews the movie
   again.
6. Click **Save report…** to write the report. The JSON file has the options, the counts, every
   spot and the traces of the selected molecules. The PNG shows the frame with the apertures.

The command line writes the same report with the same functions. Give it the movie, an
extraction profile, the registration source and the molecules:

```sh
tether apertures movie.tif --json apertures.json --png apertures.png --profile profile.json --molecule 0
```

`--disk-radius`, `--ring-inner`, `--ring-outer` and `--window` change one option of the
profile. The command refuses to replace an existing report without `--overwrite`.

### Read the movie viewer

The **Overlay** box above the movie viewer chooses the view. Its text names the color of each
channel, as **View → Trace colors** sets it. For example, it reads
`Detected spots (green: donor, magenta: acceptor)`.

Above the movie, **Contrast** sets the brightness shown as white. **Fit to view** shows the whole
movie again. At the Simple detail level, the spots cannot be moved, deleted or recolored from
the viewer. The viewer inside the page is napari. At the Expert detail level, **Layer controls**
shows its layer list and its layer controls. There the layers can be edited as in napari.

## Add another movie to a project

A project can hold several movies of one experiment
([`.tether` project](../glossary.md#tether-project)). You can add a movie in the application,
from the command line or with a Python script.

### Add a movie in the application

1. Open the project.
2. Open the **Prepare** section, and choose the movie and its options as in
   [Extract in the application](#extract-in-the-application).
3. In the **Project** group, keep **Add to the open project**.
4. Type the **Condition** of the movie. Type its **Frame time (s)** if the file does not
   record one.
5. Click **Extract…**. You cannot change the project until the extraction ends.

The **Extraction result** panel then gives the number of molecules added and their condition.
The molecule list and the plots of **Analyze** show the larger project. The list of edits that
you can undo starts again.

If the project already holds the movie, Tether extracts it again into a new
[trace generation](../glossary.md#trace-generation). The movie keeps its condition and its
frame time. A molecule that did not move keeps its labels. The window **Reconcile trace
generations** then opens and lists the carried, new and lost molecules.

An extraction that fails leaves the project as it was. That includes an extraction during
which another writer takes the project's lock.

You cannot choose **Add to the open project** in these cases, and its tooltip gives the reason:

- No project is open.
- The project is read-only, for example because another computer has it open.
- A background task runs, for example an idealization.
- The project does not hold the raw traces and image patches of its molecules. An analysis-only
  import is such a project, and so is a subset that was exported without its raw layers.

### Add a movie from the command line

`tether extract` writes a project of one movie. To add a second movie, give it to
`tether batch --into`. That also corrects and idealizes the whole project again
([Many movies at once](#many-movies-at-once)):

```bash
tether batch movie_2.tif --into movie.tether
```

### Add a movie with a Python script

To add the movie without correcting and idealizing again, use the application or run a short
Python script.

The project's correction and idealization stay as they were after an append. They no longer
cover every movie, so the next `tether batch --into` run over the project does them again.

Close the project in the desktop application first. The script needs the project's writer lock.

Save this as `add_movie.py` beside the project, with your project and movie names:

```python
from tether.project.extract import add_movie_to_project
from tether.project.lock import publish_lock

with publish_lock("movie.tether") as guard:
    summary = add_movie_to_project("movie.tether", "movie_2.tif", publish_guard=guard)
print(f"Added {summary.n_molecules} molecule(s) as {summary.movie_id}")
```

Run it with the Python that came with Tether, as in [Analyze](analyze.md#before-you-start). It
prints one line:

```text
Added 388 molecule(s) as mov-6f1d0c2e-93a4-4b7e-8d55-2c0e9b7a41f3
```

Then check the project:

```bash
tether info movie.tether
```

It lists each movie and its molecules:

```text
  movies: 2
    movie.tif: 1800 frames, 0.1 s/frame, 412 molecules
      curation: 0 accepted, 0 rejected, 412 undecided
    movie_2.tif: 1800 frames, 0.1 s/frame, 388 molecules
      curation: 0 accepted, 0 rejected, 388 undecided
```

The printed `movie_id` identifies the movie inside the project. Each molecule carries the
`movie_id` of its movie, and so does each row of the
[molecule table](export-results.md#export-the-molecule-table). Two movies can share a file name,
so pick a movie by its `movie_id`.

The script extracts the movie with the same steps as `tether extract`, with the donor on the
left and native registration. To change that, pass these arguments to `add_movie_to_project`:

- `options=ExtractOptions(donor_side="right")`, with `ExtractOptions` imported from
  `tether.project.extract`, for a donor on the right.
- `tmap="beads.tmap"` for an imported channel map.
- `tdat="run.tdat"` to match a Deep-LASI detection.

Each molecule of the new movie gets the provisional condition parsed from the filename of that
movie. So a project of two movies can hold two [conditions](../glossary.md#condition).

The script stops with an error, and leaves the project unchanged, in these cases:

- The movie is already in the project. The error ends `a movie is appended once`.
- The new movie's window, radii or background window differ from those of the first movie.
- The project has no raw traces, for example an analysis-only import or a subset exported
  without them.
- Another Tether application window or process has the project open. The error says
  `is locked`.

## Many movies at once

`tether batch` extracts a whole folder of movies, either into one project each or all into
one project. Then it corrects and idealizes them. Give it the folder:

```bash
tether batch data -d projects
```

The command is the same in PowerShell, cmd and bash. A condition can be in several day
folders. Then give the parent folder with `--recursive`. You can also give a pattern in
quotes. Tether expands the pattern itself in every shell:

```bash
tether batch data --recursive -d projects
tether batch "data/2026-11-*/*.tif" -d projects
```

Check what the run will do first with `--dry-run`. It prints each movie and its output
project. It tells you if a project is new, finished or to be resumed. It writes nothing.

Two movies can have the same file name in different day folders. Each one then gets its
own project, with the folder name in front, such as `day1__movie_010.tether`. [Command
line](../cli.md#output-names-when-two-movies-have-the-same-file-name) states the rule.

To put every movie of the experiment into one project, give `--into` in place of `-d`:

```bash
tether batch data --recursive --into experiment.tether
```

The first movie creates the project if it does not exist, and each other movie is added to
it. A movie that is already in the project is skipped. So you can run the same command again
after the movies of a new day land in the folder. Only the new movies are added. Then the
project is corrected and idealized again, over every movie in it.

`--dry-run` shows which
movies are new to the project. [Command line](../cli.md#every-movie-into-one-project-into)
gives the details.

To add one movie from Python, with extraction only, see
[Add another movie to a project](#add-another-movie-to-a-project).

`tether batch` has no `--donor-side`, `--detection-mode` or `--detection-threshold` option.
So it extracts every movie with the donor on the left and the default detector. A shared
`--tdat` replaces only the detector settings, never the donor side. A shared `--tmap` sets the
channel layout from the map.

So use `tether batch` when your donor is on the left. Also use it when you pass a `--tmap` from
the same microscope. Otherwise, run `tether extract --donor-side right` on each movie.

The batch summary marks a movie whose halves look swapped `halves-swapped?`. It lists that
movie at the end. So a right-side movie that slipped into a batch is named there, if it has
enough bleach events. [Command line](../cli.md#tether-batch) lists the options of
`tether batch`.

`tether batch` corrects and idealizes every molecule before you have curated any. If you then
reject molecules, the stored factors and model still include them. To leave them out,
[export the accepted molecules](apply-corrections.md#leave-out-the-molecules-you-rejected),
correct that project, and
[fit it again](idealize.md#after-you-change-the-project).

## Next

[Curate the traces](curate-traces.md) to set aside the molecules you do not want in your
analysis.
