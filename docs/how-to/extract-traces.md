---
description: "Make a .tether project of donor and acceptor traces from a dual-view TIRF movie in the application, and add more movies to it."
---

# Extract traces from a dual-view movie

## Who this page is for

You have a dual-view TIRF movie on disk. Each frame holds the donor and the acceptor channel.
You want a `.tether` project that holds one donor trace and one acceptor trace for every
molecule in the movie. This page does it in the desktop application, with no terminal.

You may also have a Deep-LASI `.tmap` (a channel map) from the same microscope. This page says
when to use it.

If you have not run Tether before, do [Your first analysis](../tutorial.md) first. It takes a
small sample movie through every stage once. This page and the five after it pick up from
there with your own data.

If your traces were already extracted in Deep-LASI, you do not need this page. Bring them in
with [Legacy Deep-LASI import](../io/legacy-import.md) instead. For a script or an unattended
run, see [Extract from the command line](#extract-from-the-command-line).

## Before you start

- Tether is installed, and you can
  [start the application](../install.md#5-check-that-tether-runs).
- Your movie fits what Tether reads. [Does Tether fit my data?](../compatibility.md) has the
  details.
- You know which channel of the frame is the donor. Ask whoever set up the emission path, or
  check an earlier analysis of the same setup.
- You know the condition of the movie, and its frame time if the file does not record one.
- Optional: a channel map from a calibration of the same microscope. It is a Tether map file
  (`.npz`) or a Deep-LASI `.tmap`.

The examples below use a movie called `movie.tif`.

## Extract in the application

The **Prepare** section of the application window extracts a movie. Open it with
**View → Section → Prepare**, or press Ctrl+1 (Cmd+1 on macOS). **Preview** and **Extract…**
stay at the foot of the page, however far you scroll.

<!-- Screenshot: the Prepare section with a movie chosen, before a preview. -->

The mouse wheel scrolls the page. It changes a box only after you click the box or move to it
with Tab. To zoom an image, hold Ctrl (Command on macOS) and turn the wheel. The movie viewer
and the frame of **Apertures and background** are images. The first time that you turn the
wheel over an image, a hint near it tells you this.

### 1. Choose the movie and the project

1. Click **Choose…** beside **Movie** and choose the movie file. The dialog lists every movie
   container that extraction reads.
2. Read the line under **Movie**. It gives the file name, the number of frames, the frame size,
   the bit depth and the frame time. For a movie that no reader opens, the line gives the reason
   instead.
3. In the **Project** group, choose where the movie goes:
    - **New project** makes a project of this one movie.
    - **Add to the open project** puts the movie into the project that is open. Tether chooses
      it when a project that you can write is open. See
      [Add a movie in the application](#add-a-movie-in-the-application).
4. In **Condition**, type the name of the movie's condition. **Extract…** does not start without
   one. A name that you used before on the page is in the list.
5. Look at **Frame time (s)**. If it is empty, type the seconds per frame, or leave it empty.

The project then holds a row for that condition, so the **Conditions** window shows it as
*named*.

The line under **Frame time (s)** says where the value comes from:

- `From the movie's file.` You cannot change this value.
- `From you, typed in the Import dock: recorded as not verified.`
- `From you: recorded as not verified.`

Without a frame time, the time axis is in frames, and rates in s⁻¹ are not available. You can
give the frame time later in the **Open project** group of the **Import** dock.

You can also choose the movie in the **Import** dock on the left. **Use in extraction** there
fills the same **Movie** and the same layout rows. See
[Import movies and set their channels](import-movies.md). For two camera files or a turned
frame, see [Extract a movie pair or a turned movie](#extract-a-movie-pair-or-a-turned-movie).

### 2. Check the channel split and the donor half

> **Check which half of the frame is the donor before you extract.** The wrong half raises no
> error. It swaps the two channels and inverts every FRET efficiency.

Set the split in the **Channels** group of **Options**:

1. For the usual frame, with the two channels side by side, keep **Channel layout** at `(none)`.
2. In **Donor half**, choose `left` or `right`. The default is `left`.
3. For another frame, choose the **Channel layout**: `side-by-side`, `top-bottom` or
   `rectangles`. Then set the options that the layout shows.
    - For two halves, choose the **Donor half of the layout**.
    - For `rectangles`, type the **Donor rectangle** and the **Acceptor rectangle** as
      `y1, x1, y2, x2`.

A layout names its own donor, so **Donor half** is then not offered. A line under the group says
which options are not offered, and why. Tether reads such an option at its default.

A channel map file and a `.tmap` hold their own channel layout. With one of them, Tether does not
use **Donor half**.

If you are not sure of the donor half, see
[Help to choose the donor half](#help-to-choose-the-donor-half). After the extraction, Tether also
checks the side from the bleach events and warns you ([step 5](#5-check-that-it-worked)).

### 3. Set the registration and the options

The registration lines up the two channels. In **Registration**, choose where the channel map
comes from:

- **Native fit from the movie's own spots**, the default. Tether matches spots between the two
  channels of your movie and fits the map from them.
- **Channel map file (.npz)**: a map that Tether saved, for example from a bead slide. To make one,
  see [Make a channel map in the application](#make-a-channel-map-in-the-application).
- **Deep-LASI .tmap**: a channel map from Deep-LASI. Tether splits each channel with the
  rotation, flip and crop of the map. A movie whose frames cannot hold that geometry stops with
  an error. An example is a movie turned by 90 degrees against the map.

For a map file or a `.tmap`, click **Choose…** beside **Map file** and choose the file.

Tether checks a map file against the movie before it uses it. It refuses a map made at another
pixel size, with a message beside the buttons. The page has no field for the optics, so this
[reuse check](../cli.md#reuse-a-map-file) does not compare them.

Then set the options. For most movies, the defaults are a good start:

- **Detection method** sets how Tether finds spots. Empty uses `wavelet`, which copes with an
  uneven background.
- **Detection threshold** applies to the methods `intensity`, `bandpass` and `zmw`. A lower
  threshold finds more, dimmer molecules.
- **Colocalization rule** sets which donor spots become molecules.

The default rule is `partner-in-both`, a partner in both channels. Tether keeps a donor spot
only when it also finds an acceptor spot where the map puts it. Deep-LASI uses the same rule.

> **Choose `donor-anchored` in Colocalization rule for low-FRET molecules or a dark acceptor.**
> The default rule drops these molecules. A FRET histogram without them leans toward high FRET.

With `donor-anchored`, Tether keeps every donor spot. It reads the acceptor at the mapped place,
found or not. The preview gives the count of both rules, so you can compare them before you
extract.

!!! note "The default changed"
    Before this version every extraction was `donor-anchored`. A new extraction now keeps
    only molecules with an acceptor spot. It can find fewer molecules than before. A
    project made before the change opens as it was, and reads as `donor-anchored`.

At the **Simple** detail level, the page shows only the options that a first extraction needs. A
line above them reads `Other options at their defaults.` when you left the others alone. Otherwise
it counts the ones that differ. To see every option, choose **Expert** in **Edit → Preferences…**.
Both levels run the same options.

For example, **Minimum spot separation** is an Expert option. Lower it if two molecules close
together come out as one.

A dot before a label marks an option that differs from its default. **Reset to defaults** sets
every option back. The tooltip of an option says what it does and gives its code name.
[Analysis parameters](../reference/parameters.md#detection-and-extraction) lists every option,
with its default, its unit, its label on this page and its command-line flag.

### 4. Preview, then extract

1. Click **Preview**. Tether runs each stage on the movie and writes nothing.
2. Read the stage table. The outcome of each stage is `ok`, `over-gate`, `skipped` or `failed`.
3. Read the **Preview result** panel. Compare the count of molecules with what you see in the
   movie. See [Read the preview result](#read-the-preview-result).
4. Look at the spots in the movie viewer. **Detected spots** marks the spots of each channel.
   See [Read the movie viewer](#read-the-movie-viewer).
5. If a stage or a count is not right, change an option and click **Preview** again.
6. Click **Extract…**.
7. With **New project** chosen, give a name for the project and save. Tether refuses a name that
   already exists.

<!-- Screenshot: the stage table, the Preview result panel and the detected spots. -->

A failed stage gives its reason, and the stages after it are `not run`. Before a preview, every
stage is `not run yet`. If Tether refuses a value of the page, the reason shows beside the two
buttons and nothing starts.

While the preview runs, a busy mark and **Cancel** show beside the buttons, and both buttons are
disabled. **Cancel** frees the page at once. The status bar then says `Preview cancelled`, and
nothing of that preview is shown. In the background, the stage that runs goes to its end, and no
later stage runs. A preview or an extraction that you start next waits only for that stage. Until
it starts, the page says `Waiting for the cancelled preview to stop…`.

With **Add to the open project** chosen, the extraction starts at once and asks for no name. One
line under the buttons says what the run makes until it ends. For example, it reads
`A new project from movie.tif: side-by-side layout, donor left; a native fit`.

While the extraction runs, a line under the buttons gives its stage, for example
`Reading the traces… 7 of 9 stages done`. The **Jobs** panel shows the same count. You can go
to another section. To stop the extraction, see [Cancel an extraction](#cancel-an-extraction).

The dialog for the name proposes the movie's name, in one of these folders:

1. The folder of the open project.
2. With no project open, the folder that you chose for your last new project.
3. Else the default work folder of **Preferences**. That is your documents folder unless you set
   another.

If the registration is over its gate, a dialog asks what to do before Tether writes anything. See
[When the registration is over the gate](#when-the-registration-is-over-the-gate).

### 5. Check that it worked

When the extraction ends, the **Extraction result** panel shows. Check four things in it:

1. **The molecule count.** The first line gives it, with the condition and the frame time. The
   count is roughly what you see in the movie. If it is far off, see
   [Extraction found far fewer, or far more, molecules than
   expected](../troubleshooting.md#extraction-found-far-fewer-or-far-more-molecules-than-expected).
   If the line starts with `Extraction failed:`, it gives the reason. For a failed registration, see
   [Extraction found no molecules](../troubleshooting.md#extraction-found-no-molecules).
2. **The registration.** The line says where the channel map came from. It gives the residual and
   the gate, and ends with `The two halves line up.` when the residual is within the gate. The
   residual of a `.tmap` is not known, so check a few of its traces.
3. **The donor half.** The next line gives the donor-side check:
    - `Donor side:` with `bleach events agree with the donor side as extracted`. The side is
      right. Go on.
    - `Warning:` with `consistent with swapped donor and acceptor halves`. The halves are
      swapped. The rest of the line names the controls to change. For a new project, make the
      change and extract the movie again under another project name. In place of that, you can
      [exchange the halves from Curate](#correct-a-movie-whose-halves-are-swapped). For a movie
      of the open project, the line tells you to do so. That keeps your settings and your
      labels, with a channel map too. Then change the control before the next movie. With a
      channel map, the line gives [two ways](#when-the-halves-of-a-channel-map-look-swapped).
    - `Donor side, inconclusive:`. The check cannot decide, which is usual with low FRET, with no
      acceptor or with few molecules. Do
      [the check on a few traces](#when-the-donor-side-check-cannot-decide).
4. **The tags.** The panel lists each tag that the extraction applied to the molecules, with what
   it is for. With no tag, it reads
   `Tags: none. The extraction applied no tag to the molecules.`

The donor-side check never changes the data
([how it works](../compatibility.md#getting-donor-side-backwards-raises-no-error-and-relabeling-afterwards-will-not-fix-it)).

<!-- Screenshot: the Extraction result panel. -->

Then click **Open in Curate**. Tether opens the project in **Curate and correct** with its first
molecule selected.

The option **Compute the feature values after the extraction** is on by default. Tether then
computes the values that the ranker and **Find similar traces** read. **Open in Curate** shows when
they are ready. If Tether cannot compute them, the first line of the panel ends with
`Feature values not computed:` and the reason. The window holds that line as a warning until you
click **Dismiss** in the status bar.

An extraction applies one tag, and only when the registration is over the gate and you accept
it. The panel lists it with this line:

- `low-confidence-registration`: The registration was over the gate, so an acceptor may be
  read beside its spot. Check a few of these molecules in Curate. Nothing later in Tether
  removes a tagged molecule.

### Cancel an extraction

1. Click **Cancel** beside the busy mark or in the **Jobs** panel. When the movie goes into the
   open project, the status bar has a **Cancel** too. Tether does not ask you to confirm.
2. Wait until the stage that runs goes to its end. The page says so until then. Tether stops the
   checksum of a large movie file without that wait.
3. Read the line in the **Extraction result** panel:
    - `Extraction cancelled: nothing was written`: there is no new project and no temporary file.
    - `Extraction cancelled: movie.tether is as it was`: the open project did not change. The line
      gives the name of your project.

If the project already holds the movie when you click **Cancel**, the movie stays there. Tether
then stops only the calculation of the feature values, and the panel says so.

If you close the window of Tether during an extraction, Tether cancels the extraction. The open
project stays as it was, and there is no new project. To add the movie, extract it again. The
project stays locked until the extraction has stopped.

### When the registration is over the gate

Tether measures how well the channel map fits: the RMS residual, in pixels. The gate is the
option **Registration gate**, 0.5 px by default. A saved channel map file keeps the gate it was
made with. When the residual is over the gate, the extraction stops before it writes anything. A
dialog then gives the RMS residual, the gate and the number of control-point pairs. It says what
they mean:

`The two halves may not line up, so an acceptor may be read beside its spot.`

On Windows and Linux, the title of the dialog is **Low-confidence registration**. On macOS, the
dialog is a sheet on the window of Tether. A sheet has no title bar, so it shows no title and
no close button.

<!-- Screenshot: the Low-confidence registration dialog. -->

Choose one of three:

- **Import a .tmap…**: `Tether extracts the movie with a Deep-LASI channel map that you choose.
  The .tmap also sets where the two channels are, so a channel layout that you set is not
  used.` This is the default, so the Enter key chooses it. A file dialog asks for the `.tmap`. If
  you cancel it, the three choices show again. The extraction then runs, and the page shows the
  `.tmap` in **Registration**. Tether cannot measure the residual of a `.tmap`, so check a few
  traces in Curate.
- **Accept with a flag**: `Tether keeps every molecule and tags each one
  low-confidence-registration. Curate shows the tag. Nothing later in Tether removes a tagged
  molecule.` Tether then reads the movie again and extracts it. The **Extraction result** panel
  names the tag. Check a few of these molecules in Curate.
- **Abort this movie**: `Tether writes nothing. The Esc key does the same.` Where the
  dialog has a title bar, its close button aborts too. The page then says why the movie was
  not extracted, with the residual. Choose another registration or another option, and click
  **Extract…** again.

A fourth button, **Open the mapping page**, aborts the movie too. It then opens the
**Channel mapping** window, where you can
[make a channel map](#make-a-channel-map-in-the-application) from a bead image.

To use a saved channel map file (`.npz`) instead, abort the movie. Then choose **Channel map
file (.npz)** in **Registration** and click **Extract…** again.

Your answer counts for this movie only. The next movie over the gate asks again. **Extract a
movie with the channel map…** in the **Calibration** menu shows the same dialog. The command
line never asks: `tether extract` keeps the movie, tags its molecules and prints a warning. For
`tether batch`, `--policy` decides
([Registration was flagged low-confidence](../troubleshooting.md#registration-was-flagged-low-confidence)).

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

When the residual of the fit is over the **Registration gate**, the `register` stage is `over-gate`. A note
under the panel then gives the residual and the gate. It says what that means:

`The two halves may not line up, so an acceptor may be read beside its spot.`

Tether decides nothing for you. The note gives the two choices:

`Choose one: use a channel map file or a Deep-LASI .tmap in Registration, or click
Extract… to continue.`

1. To use a channel map, click **Use a channel map file**. **Registration** becomes
   **Channel map file (.npz)**. Choose the file in **Map file**, or choose **Deep-LASI .tmap**
   in **Registration** instead.
   Then click **Preview** again.
2. To continue, click **Extract…**. The note says what follows: `Extract… asks you again before
   it writes. If you accept, it keeps every molecule and tags each one
   low-confidence-registration. Nothing later in Tether removes a tagged molecule.` See
   [When the registration is over the gate](#when-the-registration-is-over-the-gate).

Click a spot in the movie viewer to read it. A line under the panel names the nearest
detected spot and its channel. It gives the position of the spot in the frame, in pixels. It
also gives the value of its pixel in the frame on show. A click farther than the
**Signal disk radius** from every spot says so, with that radius:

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

After **Extract…**, the donor-side check ([step 5](#5-check-that-it-worked)) can end without a
decision:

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

A conclusive result does not add the next check.

### When the halves of a channel map look swapped

A channel map says where the donor half is, so **Donor half** does not change a run that uses one.
The warning then gives two ways. Use one of them:

- Correct the map. For a `.tmap`, the line says: `check the channel order of the .tmap`. For a
  channel map file, it sends you to **Calibration → Make channel map…**. If you made the map in an
  earlier session, that window has no bead file. So the line says: `first choose the bead file with
  Choose… if Bead file shows None chosen`. Then set **Channels** to the other order, fit again and
  click **Use in extraction**.
- Use no map. In **Registration**, choose **Native fit from the movie's own spots**. Then set
  **Donor half** to the side that the line gives. That is the half where the map put the
  acceptor. The channels of some maps are one above the other. The line then names **Channel
  layout** and **Donor half of the layout** instead.

If Tether cannot tell the half from the spots, the line sends you to the **Movie** panel of Curate.
Look there for the half with the acceptor spots of this movie. When both channels are in one half,
no **Donor half** parts them. Then set **Channel layout** to top-bottom or rectangles.

### Correct a movie whose halves are swapped

Do this when a project already holds a movie whose donor half and acceptor half are swapped. You
keep your labels, and you set no extraction option again.

1. Open the project in Curate, and select a molecule of the movie.
2. Choose **Curation → The halves are swapped…**. The question names the movie and what becomes
   stale.
3. Click **Extract again**. You cannot change the project until the extraction ends. To stop it,
   click **Cancel** in the status bar. The project then stays as it was, as when you
   [cancel another extraction](#cancel-an-extraction). If you close the window, Tether cancels
   the extraction too.
4. The **Reconcile trace generations** window opens. Confirm the labels that Tether carried
   ([how](curate-traces.md#after-a-movie-is-extracted-again)). They are proposed matches. In a
   dense field, a label can be on a neighbor of its molecule. Confirm them one by one there.
5. Correct and idealize the movie again. Its corrections and its idealizations are stale.

Tether uses the settings that the project records for the movie, and exchanges only the two
halves. A native map is fitted again. An imported map is read from the project, so you do not need
its file. The movie file must be there, and its content must be the same. The extraction that you
had stays in the project as an earlier
[trace generation](../glossary.md#trace-generation).

The donor spots are now in the other half of the frame. So Tether compares each new donor position
with the acceptor position that the molecule had. It takes the two as one molecule when they are
2 px apart or less. A molecule with no such partner is new and has no label.

The number of a molecule can change, for example from `mol-0` to `mol-16`. Its label moves with
it. The number is the place of the molecule in the project. Tether sorts the molecules of a movie
by their brightness in the donor channel. Each new extraction of a movie can change the numbers,
also those of the movies after it.

The status bar gives the reason when Tether refuses the action:

- The project is read-only, or a background task runs.
- The movie file is missing. If it moved, choose **Curation → Locate movie…**. If it moved while
  the project was open, open the project again first.
- The movie is a movie pair. Extract the pair again with the two files exchanged.
- The project holds no extraction settings for the movie, as for some imported projects.
- The new native map is over the registration gate, and the earlier one was not.

### Extract a movie pair or a turned movie

A movie pair is one acquisition in two files: a donor file and an acceptor file. Geometry steps
turn, flip, shift or crop the frame or one channel before the extraction. Set both in the
**Import** dock:

1. Pair the two files, or set the geometry steps, as
   [Import movies and set their channels](import-movies.md) tells you.
2. Check the channels on the frame view of the dock. Click **Apply**, then **Use in extraction**.
3. On the extraction page, read the line under the movie. It names the acceptor file and the
   steps.
4. Set the registration and the options, then click **Extract…**.

**Preview** and **Review apertures** cannot read a movie pair or geometry steps yet. The page says
so when you click them. The default frame steps of a channel map count too. Use the frame view of
the dock in place of the preview.

Each file of a pair is one whole channel, so the page does not offer the layout options. A pair
takes a native fit or a channel map that was made from a pair of bead files. It takes no `.tmap`.

The pair goes when you choose another movie. The steps stay, as the options do. To drop both,
click **Remove the pair and the steps**.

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

1. Click **Apertures and background** above the stage table. Then click **Review apertures**. The
   review runs in the background, and the window stays usable.
2. Look at the frame. It is the mean of all frames of the movie. Each spot has a solid circle,
   its signal aperture. Two dotted circles show its background ring. The options of the group
   **Apertures and background** set the three radii. Each spot is drawn twice: at the donor spot, and where the
   registration maps it in the acceptor half.
3. Read the marks and the counts above the frame. The rules are the ones the run applies.
    - Orange is a spot at an edge. The square of its **Aperture window** leaves a channel, so
      the run skips it.
    - Magenta is a molecule whose aperture overlaps the aperture of its nearest neighbor. The
      **Overlap** panel of **Curate and correct** uses the same rule. The centers are closer than
      twice the **Signal disk radius**.
    - Gray is a spot with no acceptor partner. The `partner-in-both` rule skips it.
4. Select molecules in the list to see their preview traces, donor and acceptor. A preview
   trace is the trace the run gives that molecule.
5. Change an option, for example **Signal disk radius**, and press Enter. The view reviews the
   movie again.
6. Click **Save report…** to write the report. The JSON file has the options, the counts, every
   spot and the traces of the selected molecules. The PNG shows the frame with the apertures.

The command line writes the same report with
[`tether apertures`](../cli.md#tether-apertures).

### Read the movie viewer

The **Overlay** box above the movie viewer chooses the view. Its text names the color of each
channel, as **View → Trace colors** sets it. For example, it reads
`Detected spots (green: donor, magenta: acceptor)`. The box has two views:

- **Detected spots** shows the spots of each channel.
- **Control-point residuals** shows the control points in the acceptor channel. One color is where
  the fit puts each donor control point. The other is the acceptor spot of its pair. The distance
  between the two is the residual of that pair.

A map file or a `.tmap` has no fit, so it has no residual view.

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
5. Click **Extract…**. You cannot change the project until the extraction ends. You can look at
   its molecules, or [cancel the extraction](#cancel-an-extraction).

The **Extraction result** panel then gives the number of molecules added and their condition.
The molecule list and the plots of **Analyze** show the larger project. The list of edits that
you can undo starts again.

If the project already holds the movie, Tether extracts it again into a new
[trace generation](../glossary.md#trace-generation). The movie keeps its condition and its
frame time. A molecule that did not move keeps its labels. The window **Reconcile trace
generations** then opens and lists the carried, new and lost molecules.

An extraction that fails or that you cancel leaves the project as it was. That includes an
extraction during which another writer takes the project's lock.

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

## Extract from the command line

Use the command line for a script, or to run movies while nobody is at the computer. It does the
same extraction, with the same options and defaults:

```bash
tether extract movie.tif -o movie.tether
```

The [command-line reference](../cli.md#tether-extract) gives every option and what the command
prints. These parts of it answer the questions of this page:

- [Name the donor half and read the check](../cli.md#get-donor-side-right-and-read-the-donor-side-check).
- [Take the detection settings from a Deep-LASI `.tdat`](../cli.md#detection-settings-pick-one-source).
  The application has no control for a `.tdat`.
- [Choose the source of the channel map](../cli.md#registration-one-map-source).
- [Count the molecules under both colocalization rules](../cli.md#choose-the-colocalization-rule).
- [Keep the options in a file](../cli.md#extraction-profiles).
- [Extract a pair of files from two cameras](../cli.md#channel-layout-movie-pairs-and-the-reader).

## Many movies at once

The queue of the application and `tether batch` extract many movies while nobody is at the
computer. Both make the same project from the same options. One movie that fails does not stop
the others.

### Extract a queue of movies in the application

1. Open the **Prepare** section. Choose the registration and the options as in
   [Extract in the application](#extract-in-the-application). Check them on one movie with
   **Preview**. For geometry steps, check one movie on the frame view of the **Import** dock.
   Then click **Use in extraction** there.
2. In the **Project** group, choose **Add to the open project** or **New project**.
3. Above the results on the right, click **Queue**.
4. Click **Add movies…** or **Add a folder…**. **Add from Import** adds the movies and the movie
   pairs of the **Import** dock. A pair is one row.
5. Under **Registration over the gate**, choose **Keep the movie with a flag** or **Leave the
   movie out**. The queue asks no question about
   [such a movie](#when-the-registration-is-over-the-gate) while it runs.
6. Click **Start the queue**. With **New project**, the window asks for the project. If you name
   a project that exists, the queue adds its movies to it. The queue keeps its project until you
   click **Clear**.

Every movie of the queue gets the same registration and the same options. All three choices of
**Registration** are possible: a native fit, a channel map file (`.npz`) and a `.tmap`. With a
map file or a `.tmap`, set **Channel layout** to `(none)`.

Every movie also gets the geometry steps that the page shows under **Movie**. Each file of a pair
gets the whole-frame steps. The queue does not use the steps that other movies have in the
**Import** dock. A movie pair takes no `.tmap`. It can share a queue with movies of one file only
when their donor is the left half. If not, put the pairs in a queue of their own.

The queue also takes two values from the **Project** group of the page:

- **Condition**: each movie gets this name. If the field is empty, each movie gets the
  provisional condition parsed from its filename. So clear the field when the movies of the queue
  have different conditions.
- **Frame time (s)**: each movie whose file records no frame time gets the value that you typed.
  A movie whose file records one keeps it. You cannot type a value while the field shows the
  frame time that the file of the movie records. Choose a movie whose file records none first. A
  value that came from the Import dock is for its own movie, so the queue does not use it.

The queue skips a movie that the project holds already. That movie keeps its condition and its
frame time. To extract such a movie again, use **Extract…**.

The table shows each movie with its state:

- `waiting`: its turn comes later.
- `running`: the row names the stage of the extraction.
- `done`: the movie is in the project, and the row gives its molecules.
- `flagged`: the movie is in the project, but look at it first. Its registration is over the
  gate, or its halves look swapped.
- `failed`: the row gives the reason. Point at it to read the whole text.

After the last movie, Tether corrects the whole project. With **Idealize the corrected project**
on, it then idealizes the project too. The queue does not calculate the feature values. Click
**Compute now** in the **Ranker** panel of Curate to calculate them.

The idealization needs the [sidecar](../glossary.md#sidecar). If it is not available, each row
says `Idealize deferred: the sidecar is not available`, and the queue does not wait for it. When
you have the sidecar, open the project in Curate and [fit it there](idealize.md).

The **Queue summary** gives the result of every movie. **Save summary…** writes it to a text
file. **Save as recipe…** writes the queue to a file that `tether run` runs.

**Retry failed** runs only the movies that failed. **Start the queue** runs the movies and the
project stages that are not complete. If nothing stopped the queue, you can change
the registration or the options first. The movies that failed then get the new ones.

**Cancel** stops the queue between two stages. The movies that are done stay in the project. The
next start goes on after them, with the same registration, geometry steps, options, condition and
frame time. A line above **Start the queue** names the map file, the steps, the condition and the
frame time. To use other ones, click **Clear** first.

If you close the application, the queue stops in the same way.
**Queue** shows the movies that are left when you open the application again. They keep their
registration, geometry steps, options, condition and frame time. Click **Start the queue** to go
on, or **Clear** to drop them.

### Extract a folder from the command line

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

By default, `tether batch` extracts every movie with the donor on the left and the default
detector. For a donor on the right, add `--channel-layout side-by-side --layout-donor right`. A
shared `--tmap` sets the channel layout from the map instead. A shared `--tdat` replaces only the
detector settings, never the donor side. An
[extraction profile](../cli.md#extraction-profiles) sets every option.

For a channel map file (`.npz`) in place of a `.tmap`, give `--map`. `--condition` names the
condition of every movie. `--frame-time` gives the seconds per frame of each movie whose file
records none. They mean the same as for `tether extract`.

The batch summary marks a movie whose halves look swapped `halves-swapped?`. It lists that
movie at the end. So a movie with its donor on the other side is named there, if it has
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
