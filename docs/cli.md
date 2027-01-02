---
description: "Run tether extract and tether batch without the application window: script the pipeline, run movies unattended or repeat an extraction."
---

# Command line

**Who this page is for.** You run Tether without the application window. You script the
pipeline, process many movies unattended, extract a movie again from recorded settings or export
the results of many projects. The page assumes that you can type a command in a terminal. It does
not assume that you know Python.

The command line has these subcommands:

| Command | What it does |
|---|---|
| [`tether extract`](#tether-extract) | Makes a `.tether` project from one movie. |
| [`tether reextract`](#tether-reextract) | Extracts a movie of a project again, as a new trace generation. |
| [`tether batch`](#tether-batch) | Makes projects from many movies, and corrects and idealizes them. |
| [`tether map create`](#tether-map-create) | Writes a channel map file for later extractions, and its report. |
| [`tether map check`](#tether-map-check) | Checks whether a map file may register a movie. |
| [`tether map show`](#tether-map-show) | Prints the record of a map file. |
| [`tether run`](#tether-run) | Runs the steps of a recipe file. |
| [`tether approve`](#tether-approve) | Records that a person approved a step. |
| [`tether finish-review`](#tether-finish-review) | Finishes the review in corrected E and stores a review snapshot. |
| [`tether calibration-changed`](#tether-calibration-changed) | Records that the calibration evidence of a stale applied version changed. |
| [`tether calculate-again`](#tether-calculate-again) | Calculates the correction factors again after the evidence changed. |
| [`tether correct`](#tether-correct) | Runs the correction pass, and reviews, approves and applies the correction factors. |
| [`tether save-composition`](#tether-save-composition) | Saves a plot composition of the plot builder to a file. |
| [`tether open-composition`](#tether-open-composition) | Reads a saved plot composition and names each series that cannot be found. |
| [`tether plot`](#tether-plot) | Draws a saved plot composition and writes it as a PDF, SVG or PNG file. |
| [`tether hand-off`](#tether-hand-off) | Writes the molecules of a project to an SMD file for the standalone tMAVEN window. |
| [`tether return-leg`](#tether-return-leg) | Reads what the SMD file that tMAVEN saved changes, and writes the changes that you name. |
| [`tether deeplasi-import`](#tether-deeplasi-import) | Makes a project from a folder of Deep-LASI files, without re-extraction. |
| [`tether label reject`](#tether-label-reject) | Rejects a molecule with a reason, or gives its reject another reason. |
| [`tether mark-photobleach`](#tether-mark-photobleach) | Ends the analysis window of each molecule at its photobleach, as the **P** key does. |
| [`tether finish-curation`](#tether-finish-curation) | Records that the curation of a movie is finished, and what happens to its undecided molecules. |
| [`tether reopen-curation`](#tether-reopen-curation) | Returns a movie whose curation is finished to curation. |
| [`tether info`](#tether-info) | Reads projects and prints a summary. It changes nothing. |
| [`tether status`](#tether-status) | Reads a project and prints which steps are complete, which are stale and what to do next. |
| [`tether idealize`](#tether-idealize) | Fits the traces of a project that exists. |
| [`tether set`](#tether-set) | Makes, changes, freezes and shows an analysis set. |
| [`tether scan`](#tether-scan) | Fits an analysis set with several model families and state counts, compares the fits and selects the active one. |
| [`tether results`](#tether-results) | Lists, shows and exports the results of a project. |
| [`tether compute-feature-values`](#tether-compute-feature-values) | Computes the feature values that the ranker and the similar-trace search read. |
| [`tether metadata`](#tether-metadata) | Shows or gives the frame time, the pixel size and the channel roles of the movies of a project. |
| [`tether export`](#tether-export) | Writes the molecule table, the trace text file or a subset project. |
| [`tether package`](#tether-package) | Writes, checks and verifies the deposit package of one or more projects. |
| [`tether deposit`](#tether-deposit) | Sends a package to Zenodo as a draft, and publishes it. A publication cannot be undone. |
| [`tether lock recover`](#tether-lock-recover) | Removes a writer lock that a stopped Tether of yours left on this computer. |

**You do not need this page to extract a movie.** The desktop application extracts a movie in its
**Prepare** section. [Extract traces](how-to/extract-traces.md) gives the steps. The application is
the better place for a first movie, because it shows each stage before it writes a project.

Use `tether extract` and `tether batch` for a script, for many movies or for an unattended run.
Both make the same `.tether` project as the application, and the application opens it. In the
application, you then curate traces by hand, select states by looking at the traces and read
plots.

## How to read this page

Each command has one entry, with these parts in this order:

1. **What the command does**, in one or two sentences.
2. **Synopsis**: the usage line that `--help` prints for the command. Square brackets mark an
   optional argument. Braces, as in `{left,right}`, give the allowed values. A word in capitals,
   such as `PATH` or `N`, is a value that you give.
3. **Warnings**, before the table, when a value can change a result and give no error.
4. **Options table**, with three columns:
    - **Argument**: the option name and its value, as the synopsis gives them.
    - **Default**: the value that the command uses when you do not give the option. A number is
      the string that `--help` prints.
    - **Meaning**: what the option does, in at most 25 words, with the unit of a number. A longer
      note is in the numbered notes below the table.
5. **Exit codes**: what each exit code of the command means.
6. **Example**: one command line and its output.

Distances are in pixels, times are in seconds and frame counts are in frames. A JSON layout
table gives each key of the document and its meaning. The [Background](#background) section at
the end gives the reasons.

The tables come from the argparse parser in `src/tether/cli.py`. `--help` prints from the same
parser. A guard test,
[`tests/test_cli_reference.py`](https://github.com/bioedca/tether/blob/main/tests/test_cli_reference.py),
fails when that parser gains, loses or renames an option and this page does not change with it.

This page gives only the options that the command line has. Most of the values that Tether
applies to your data have no flag. These are the correction, idealization, analysis and
rendering defaults. You set them from Python or in the desktop application.
[Analysis parameters](reference/parameters.md) gives each one. It also tells whether the
`.tether` project records the value that you used.

## Launching Tether after an installer install

The installer does **not** edit your `PATH`
([ADR-0051](adr/0051-installed-app-launch-surface.md)). So, after an install, you cannot type
either command by its name alone. The installer writes both launchers into one directory:
`bin/` under the install root that you chose during installation.

| Platform | Command-line launcher | Application-window launcher |
|---|---|---|
| Windows | `<install-root>\bin\tether.bat`, or `tether` in Start Menu → **Tether Command Prompt** from the next release | Start Menu → **Tether**, or `<install-root>\bin\tether-gui.bat` in a terminal |
| Linux | `<install-root>/bin/tether` | Applications menu → **Tether**, or `<install-root>/bin/tether-gui` |
| macOS | `<install-root>/bin/tether` | `<install-root>/bin/tether-gui` |

From the next release, the two launchers are in `launchers/` (`launchers\` on Windows) under
the install root. That folder holds nothing else. Read `launchers` for `bin` in the table.

On Windows, from the next release, Start Menu → **Tether Command Prompt** opens a console
that needs no `PATH` change. In it, you
can type `tether` by name. An example written for one shell, such as the Bash or PowerShell
batch example, still needs that shell.

To type `tether` by name in any terminal, put that one directory on your `PATH`, as
[Install Tether, step 4](install.md#optional-put-the-launcher-folder-on-your-path) tells you.

Without either, write the full launcher path from the table in place of `tether` in each
command below. Nothing else changes. To check the install, run this command:

```console
$ tether --version
tether <version>
```

`--version` is the one flag that never reads or writes your data, so it is the right first
check. The build makes the version string from git. So an installer or CI build, made from the
git checkout, prints a version that identifies the build that you installed. Two other outputs
do not mean that the install is broken:

- A source tree that was never built prints `tether 0.0.0+unknown`. No build made the version
  file.
- A build from a tree with no git metadata, such as a downloaded source zip, prints the fixed
  `tether 0.0.0`.

Running `tether` with no subcommand prints the top-level help and exits 0.

## `tether extract`

Run the native extraction pipeline on one dual-channel movie, a TIFF, CZI, ND2 or cellSens
`.vsi` file, and write a new `.tether` project. The stages are split, detect, register, colocalize
and integrate.

```text
tether extract [-h] -o OUTPUT [--overwrite] [--donor-side {left,right}]
               [--channel-layout {side-by-side,top-bottom,rectangles}]
               [--layout-donor {left,right,top,bottom}] [--donor-rect Y1,X1,Y2,X2]
               [--acceptor-rect Y1,X1,Y2,X2] [--acceptor-movie PATH] [--adapter NAME]
               [--detection-mode {wavelet,intensity,bandpass,zmw}]
               [--detection-threshold FRAC] [--window WINDOW]
               [--min-separation MIN_SEPARATION]
               [--detection-block DETECTION_BLOCK]
               [--prealign {translation,similarity}] [--pair-tol PAIR_TOL]
               [--coloc-distance COLOC_DISTANCE]
               [--colocalization {partner-in-both,donor-anchored}]
               [--count-only] [--rms-gate RMS_GATE] [--tmap PATH]
               [--map PATH] [--optics TEXT] [--confirm-optics]
               [--tdat PATH] [--profile PATH] [--frame-steps STEPS]
               [--map-frame-steps STEPS] [--donor-recipe RECIPE]
               [--acceptor-recipe RECIPE] [--condition NAME]
               [--frame-time SECONDS]
               movie
```

> **Check `--donor-side` before you extract.** A wrong value inverts every FRET efficiency in
> the project, and it raises no error. Read
> [Get `--donor-side` right](#get-donor-side-right-and-read-the-donor-side-check).

| Argument | Default | Meaning |
|---|---|---|
| `movie` | *(required)* | Path to the dual-channel movie, a TIFF, CZI, ND2 or cellSens `.vsi` file. |
| `-o OUTPUT`, `--output OUTPUT` | *(required)* | Path to the `.tether` project to create. |
| `--overwrite` | off | Replace an existing output project. Tether refuses a project that another writer has open (note 1). |
| `--donor-side {left,right}` | `left` | Which horizontal half of the frame is the donor channel. |
| `--channel-layout {side-by-side,top-bottom,rectangles}` | none | Where the two channels are in each frame. None is the left and right split that `--donor-side` gives (note 9). |
| `--layout-donor {left,right,top,bottom}` | the first half | With `side-by-side` or `top-bottom`: the donor half (note 9). |
| `--donor-rect Y1,X1,Y2,X2` | none | With `rectangles`: the donor rectangle, 1-based and inclusive (note 9). |
| `--acceptor-rect Y1,X1,Y2,X2` | none | With `rectangles`: the acceptor rectangle, 1-based and inclusive (note 9). |
| `--acceptor-movie PATH` | none | The acceptor movie of a movie pair. `movie` is then the donor movie (note 10). |
| `--adapter NAME` | any reader | The reader that must open the movie, such as `TIFF` or `ND2`. Tether refuses a movie that another reader opens (note 11). |
| `--detection-mode {wavelet,intensity,bandpass,zmw}` | `wavelet` | The particle-detection method, which is the Deep-LASI `findPart` mode. You cannot give it with `--tdat` (note 2). |
| `--detection-threshold FRAC` | each mode's own — intensity `0.5`, bandpass `0.98`, zmw `0.5` | The detection threshold, as a fraction of the detection-image maximum, in `[0, 1)`. You cannot give it with `--tdat` (note 2). |
| `--window WINDOW` | `21` | The side length of the aperture window (the crop box), in pixels. It must be odd. |
| `--min-separation MIN_SEPARATION` | unset uses each detection mode's faithful default (wavelet 8, intensity/bandpass/zmw 3) | The minimum distance between two spots, in pixels. |
| `--detection-block DETECTION_BLOCK` | `50` | The block size of the moving average that makes the detection image, in frames. |
| `--prealign {translation,similarity}` | `translation` | The degrees of freedom of the registration prealignment. |
| `--pair-tol PAIR_TOL` | `2` | The pairing tolerance of the control points, in pixels. |
| `--coloc-distance COLOC_DISTANCE` | `3` | The acceptor colocalization distance, in pixels. |
| `--colocalization {partner-in-both,donor-anchored}` | `partner-in-both` | Which molecules to keep. `partner-in-both` is the Deep-LASI rule, and `donor-anchored` keeps every donor spot (note 3). |
| `--count-only` | off | Run detection, registration and colocalization, print the molecule count of each colocalization rule, and write nothing. |
| `--rms-gate RMS_GATE` | `0.5` | The gate on the RMS residual of the registration, in pixels. |
| `--tmap PATH` | none | Apply an imported Deep-LASI `.tmap` in place of a native fit. You cannot give it with `--map` (note 4). |
| `--map PATH` | none | Apply a saved Tether `.npz` map file from [`tether map create`](#tether-map-create) in place of a native fit. You cannot give it with `--tmap` (note 4). |
| `--optics TEXT` | none | With `--map`: the optics text of this movie, such as the objective, the filters and the camera (note 7). |
| `--confirm-optics` | off | With `--map`: use the map although its optics text differs from `--optics`. The project records the confirmation. |
| `--tdat PATH` | none | Apply the particle-detection mode decoded from a Deep-LASI `.tdat` (`temp/ParticleDetectionMode`). It sets only the detection mode and the detection threshold (note 5). |
| `--profile PATH` | none | Read every extraction option from an [extraction profile](#extraction-profiles). An option that the file leaves out keeps its default (note 6). |
| `--frame-steps STEPS` | the map's default | Turn, flip, move or crop the whole of every frame before the channel split, such as `rotate 90`. `none` is no steps. They replace the default of the map (note 8). |
| `--map-frame-steps STEPS` | none | With `--tmap`: the default frame steps of the `.tmap`, which holds none of its own (note 8). |
| `--donor-recipe RECIPE` | none | Turn, flip, move or crop the donor channel after the split, such as `flip h`. Beside `--tmap` or `--map` it may only turn and flip the channel (note 12). |
| `--acceptor-recipe RECIPE` | none | The same for the acceptor channel (note 12). |
| `--condition NAME` | the file name's condition | The name of the movie's condition. Tether writes the condition's row, so the condition is not left without a row (note 13). |
| `--frame-time SECONDS` | none | The seconds per frame of a movie whose file records no frame time. Tether records it as *from you, not verified*. A frame time that the file records is kept (note 13). |

**Notes**

1. Tether holds the writer lock of the project for the run. The lock does not see another user
   who opened the project through a different hard-link name. If a Tether of yours stopped on
   this computer while it held the lock, the refusal names
   [`tether lock recover`](#tether-lock-recover).
2. The `intensity`, `bandpass` and `zmw` modes use `--detection-threshold`. The `wavelet` mode
   ignores it. A `.tdat` supplies the mode, so Tether refuses either flag beside `--tdat`.
3. `partner-in-both` keeps a donor spot only when an acceptor spot was detected at its mapped
   position. `donor-anchored` keeps every donor spot, for weak-acceptor and low-FRET samples. See
   [Choose the colocalization rule](#choose-the-colocalization-rule).
4. A `.tmap` or a map file splits each frame at its own channel geometry, and Tether then ignores
   `--donor-side`. See [Registration: one map source](#registration-one-map-source).
5. Use `--tdat` so that the extraction uses the detection method of the movie. It sets
   `detection_mode` and `detection_threshold`. Tether refuses it beside `--detection-mode`,
   `--detection-threshold` or a `--profile` that sets either. See
   [the rule](#detection-settings-pick-one-source).
6. You cannot give `--profile` with an option flag, from `--donor-side` to `--rms-gate`. The
   four layout options count as option flags.
7. Tether refuses a map whose own optics text differs, unless you give `--confirm-optics`. See
   [Reuse a map file](#reuse-a-map-file).
8. See [Frame steps: turn the frame before the split](#frame-steps-turn-the-frame-before-the-split).
9. See [Channel layout, movie pairs and the reader](#channel-layout-movie-pairs-and-the-reader).
   The four layout options are the four layout fields of an
   [extraction profile](#extraction-profiles).
10. Each file of a pair is one whole channel, so no layout and no `--donor-side` applies. With
    `--count-only`, Tether counts the molecules of the pair.
11. The content of the file picks the reader. `--adapter` checks that choice before the run
    opens the movie. It never makes another reader open the file.
12. See [Channel recipes: turn one channel after the split](#channel-recipes-turn-one-channel-after-the-split).
    Like the frame steps, the recipes are not fields of an extraction profile, so you can give
    them beside `--profile`.
13. The name replaces the construct/variant of the condition that the file name gives. The other
    fields of that condition stay as the file name gives them. Without a frame time, the time
    axis is in frames and rates in s⁻¹ are not available. You can give the frame time later
    with [`tether metadata`](#tether-metadata) `--frame-time`. Only `--confirm-frame-time`
    verifies it. The fields `condition` and `frame_time` of an `extract` step in a
    [recipe](#tether-run) do the same.

### Get `--donor-side` right, and read the donor-side check

`left` and `right` name the horizontal halves of the dual-channel frame. Give the half that
carries donor emission.
[Does Tether fit my data?](compatibility.md#getting-donor-side-backwards-raises-no-error-and-relabeling-afterwards-will-not-fix-it)
explains what a wrong value does, how the donor-side check works and how to check the traces
yourself.

A value that is neither, such as `--donor-side sideways`, is a usage error. argparse prints the
usage line and `invalid choice: 'sideways' (choose from left, right)`. It then exits with code 2
before it opens a file.

**The donor-side check.** After each extraction, Tether reads the donor side back from the
traces. When they point to swapped halves, the command writes a warning on standard error. The
warning gives the evidence and the remedy:

```text
Extracted 27 molecule(s) -> wrong.tether
  warning: 27 of 27 bleach events are consistent with swapped donor and acceptor halves; extract this movie again with --donor-side left.
```

**The remedy exchanges the recipe flags too.** A
[channel recipe](#channel-recipes-turn-one-channel-after-the-split) belongs to the optical path
of its channel, so it stays with its half. When you gave `--donor-recipe` or `--acceptor-recipe`,
the remedy for swapped halves also exchanges the two flags, with their values. For a movie
extracted with `--donor-side right --acceptor-recipe "flip h"`:

```text
  warning: 27 of 27 bleach events are consistent with swapped donor and acceptor halves; extract this movie again with --donor-side left, and with --donor-recipe and --acceptor-recipe exchanged (--donor-recipe 'flip h' --acceptor-recipe none).
```

If you keep the flags as they were, each recipe runs on the other channel, often with no error. A
channel with no recipe gets `none`, so that `tether reextract` does not use its recorded recipe
again. The remedies for a map file, a `.tmap`, a channel layout and a movie pair exchange the
flags in the same way. With no recipe, the remedy is as above.

Otherwise the command prints one `donor side:` line on standard output, for example
`donor side: 32 of 32 bleach events agree with the donor side as extracted.` The check is
**advisory**. It never changes the project or the exit code. Tether stores its result and its
thresholds as `donor_side_check` in `/settings/extraction`. `tether batch` lists the flagged
movies in its summary.

When the check cannot decide, the `donor side:` line holds
`not enough bleach events to check the donor side` or `not a clear majority either way`.

**Audit the value afterward.** Tether writes each `ExtractOptions` field, unchanged, into
`/settings/extraction` in the project file. For a **natively registered** project, the
`donor_side` there is the value that the extraction applied. You can read it from any `.tether`
project without running the extraction again.

**A `--tmap` run.** An imported Deep-LASI map carries its own channel geometry, so Tether ignores
`--donor-side` when you give `--tmap`. Tether still records the value. So on a `--tmap` run,
`/settings/extraction` holds the value that you *requested*, not the geometry that the run used.
Audit the imported map itself in that case. Tether records its file name beside it, as
`tmap_source`.

The donor-side check still runs on a `--tmap` run. Its warning then points at the
channel order of the map, not at `--donor-side`.

**Other values that argparse refuses.** Tether refuses an unrecognized `--detection-mode` or
`--prealign` value in the same way. You get the usage line, an `invalid choice` message that
names the allowed values, and exit code 2. The three flags read their allowed values from the
constants that `ExtractOptions` checks (`tether.extract_choices`). So the command line and the
library accept the same values. `--policy` on `tether batch` and `--intensity-quantity` on
`tether export` also have an argparse `choices` list.

### Detection settings: pick one source

`--tdat` and `--detection-mode`/`--detection-threshold` set the same values. So Tether refuses
the combination before it reads a movie. It does not let one of them win with no message:

```console
$ tether extract movie.tif -o movie.tether --tdat run.tdat --detection-mode wavelet
tether extract: --detection-mode/--detection-threshold cannot be combined with --tdat (the .tdat supplies the detection mode); pass one or the other
```

The rule for `--tdat`, in `tether extract` and `tether batch` alike:

- **A `.tdat` sets `detection_mode` and `detection_threshold`, and no other option.** Every
  other option keeps its value from a flag, a profile or its default. A `.tdat` that holds no
  threshold keeps the threshold unset, so each detection mode uses its own.
- **It is refused beside a choice of either field**: a `--detection-mode` or
  `--detection-threshold` flag, or an [extraction profile](#extraction-profiles) in which
  either is not `null`. The refusal comes before any movie is read.
- **The values it applied are recorded.** `/settings/extraction` stores the
  `detection_mode` and `detection_threshold` that ran, and the `.tdat` file name as
  `tdat_source`.

### Registration: one map source

Each run takes its registration map from exactly one source. These are the sources, in the order
in which they apply:

1. **Native fit**, the default. Tether pairs control points from the detections of the movie
   and fits a degree-2 map. `--donor-side` names the donor half.
2. **`--tmap PATH`**: a Deep-LASI `.tmap` replaces the native fit.
3. **`--map PATH`**: a saved Tether `.npz` map file replaces the native fit. Tether applies it as
   it was saved. Its coefficients, its channel geometry, its RMS residual and its low-confidence
   verdict do not change. The run records the RMS gate of the map, and `--rms-gate` does not
   change it.

A map file or a `.tmap` replaces the native fit, so Tether ignores `--donor-side`. Tether never
combines the two files. Neither one can win, so Tether refuses both together before it reads a
movie. `--tdat` is a separate rule. It sets **detection**, not registration. So you can give it
with any of the three sources, but not with `--detection-mode`/`--detection-threshold` (above).

```console
$ tether extract movie.tif -o movie.tether --tmap run.tmap --map beads.npz
tether extract: --tmap and --map cannot be combined (each one supplies the registration map); pass one or the other
```

The project records which source made the map. In `/settings/extraction`,
`registration_source` is `native`, `imported` (a `.tmap`) or `map-file`. `tmap_source` or
`map_source` holds the file name. The `/calibration` group of a map-file run also stores a
`map_file` record in its provenance, beside the origin of the map. The record holds the name and
the sha256 of the file, the map id and the record of the map. It also holds the result of the
reuse check.

### Reuse a map file

A map file is an asset of its own. One bead map can register the movies of many projects. Each
project records the **map id** and the **sha256** of the map file that it used. So two projects
that used the same map name the same file.

Before a map registers a movie, Tether checks that the map fits the movie. The check compares the
optics, never the date. An old map with the same optics is as good as a new one
([ADR-0146](adr/0146-the-map-file-is-a-separate-asset-and-reuse-checks-optics-not-the-date.md)).

| The map and the movie differ in | Result |
|---|---|
| The pixel size: the map's `--pixel-size`, and the movie's from its file. | Refused. The message gives both values. |
| The optics text: the map's `--optics`, and the movie's `--optics`. | Refused, unless you confirm with `--confirm-optics`. |
| A value that one side does not know. | Not compared. The project records it as *not compared*. |

A count with `--count-only` runs the same check, so it refuses what the extraction would refuse.

```console
$ tether map create beads.tif -o beads.npz --optics "60x TIRF, Cy3/Cy5, EMCCD 1x1" --pixel-size 0.267
$ tether extract movie.tif -o movie.tether --map beads.npz --optics "100x TIRF, Cy3/Cy5"
tether extract: movie.tif: could not use --map beads.npz: the map's optics differ from the movie's (optics: the map says '60x TIRF, Cy3/Cy5, EMCCD 1x1'; the movie says '100x TIRF, Cy3/Cy5'); confirm that the map applies to use it (--confirm-optics, or confirm_optics=True)
```

The library check is
[`check_map_reuse`](api/imaging.md#tether.imaging.map_asset.check_map_reuse). It also compares
the channel layout and the channel geometry when the caller gives those of the movie, and it
refuses a difference in either.
[`save_project_map`](api/imaging.md#tether.imaging.map_asset.save_project_map) saves the map
that a project holds as a separate map file.
[`map_asset_from_tmap`](api/imaging.md#tether.imaging.map_asset.map_asset_from_tmap) makes a map
file from a `.tmap`, with the origin `tmap` and no quality record.

### Frame steps: turn the frame before the split

A map gives its cut positions in the frame it was made on. A movie stored in another orientation
still fits the map, so Tether extracts it, but it reads the wrong part of each frame. Say that a
map was made on TIFFs that ImageJ turned 90° right. It does not fit the `.vsi` movies of the same
series, because Tether reads a `.vsi` in its stored orientation
([Movie containers](reference/movie-containers.md)). **Frame steps** fix this
([ADR-0157](adr/0157-frame-steps-run-on-the-whole-frame-before-the-split.md)).

The steps run on the whole of every frame, in the order given, **before** the split of the map or
of the channel layout. The split is then read in the frame after them. Separate the steps with
commas:

| Step | Meaning |
|---|---|
| `rotate 90`, `rotate 180`, `rotate 270` | Turn clockwise. `rotate 90` is ImageJ's *Rotate 90 Degrees Right* (`numpy.rot90(frame, k=3)`). |
| `flip h`, `flip v`, `flip vh` | Mirror left-right (`h`), top-bottom (`v`) or both. |
| `translate DOWN RIGHT` | Move by whole pixels. Negative values move up or left. A later `crop` must remove the part the move leaves empty. |
| `crop Y1 X1 Y2 X2` | Keep the rectangle from row `Y1`, column `X1` to row `Y2`, column `X2`, 1-based and inclusive. |
| `none` | No steps. |

No step resamples a pixel: each pixel of the result is one pixel of the movie. There is no
default. With no steps on the map and none on the movie, Tether reads the frames as they are
stored.

**Where the steps come from.** A map can carry default steps. They say how the frames it was
made on relate to the movies it will be used with. A map file from
[`tether map create --frame-steps`](#tether-map-create) stores them. A `.tmap` holds none, so you
give its default with `--map-frame-steps`.

A movie's own `--frame-steps` replace the map's default. `none` is a valid value, for a TIFF that
was already turned in ImageJ. `tether batch` gives one value to every movie.

```sh
tether extract series.vsi -o series.tether --tmap series.tmap --map-frame-steps "rotate 90"
tether extract series_imagej.tif -o imagej.tether --tmap series.tmap --frame-steps none
```

**What the project records.** When steps were applied, the profile of the movie in
`/settings/extraction` stores `frame_steps`: the steps, and their source, `map` or `movie`. With
no steps, the profile is as before. The `/movies` row stores one geometry per channel, the steps
and the cut folded together, so it reads each channel from the stored movie.

A map's default is also kept in the provenance of its `/calibration` group, as
`map_frame_steps`. `tether reextract` without `--frame-steps` uses the recorded steps again. A
map's default gives way to the default of a new map, if the new one has its own.

**Refusals.** Tether refuses steps that do not fit the frame. It also refuses
steps that leave the frame too small for the channels of the map or the layout. The message names the size of the movie's frames
and their size after the steps.

### Channel recipes: turn one channel after the split

Frame steps turn the whole frame. Sometimes only one channel is turned against the other, for
example by a mirror in one emission path. A **channel recipe** fixes that.

`--donor-recipe` and `--acceptor-recipe` each take steps, written as for the
[frame steps](#frame-steps-turn-the-frame-before-the-split). The steps run on one channel's
image **after** the split. The split is the cut of the map (`--tmap` or `--map`), of the
[channel layout](#channel-layout-movie-pairs-and-the-reader), or the whole file of a movie pair.
A layout's own recipes run first, then the movie's.

**Beside a map, a recipe may only turn and flip its channel**
([ADR-0164](adr/0164-a-channel-recipe-beside-a-map-brings-the-channel-into-the-map-s-coordinates.md)).
The map keeps its cut. Its transform is read between the two channel images after the recipes.
So the recipe turns the movie's channel into the orientation of the map's own channel image.
The channel must keep the size that the map was made on. A crop or a move would shift the
coordinates of the map with no error, so Tether refuses it.

Tether also refuses a quarter turn of a channel that is not square, beside a map. Without a map,
the native fit is made on the channel images after the recipes. The two images must then have
the same size.

```sh
tether extract mirrored.tif -o mirrored.tether --map series.npz --acceptor-recipe "flip h"
tether batch data/*.tif -d out --tmap series.tmap --acceptor-recipe "rotate 180"
```

**A map that Tether fits with a recipe holds it.** The native fit is made on the channel images
after the recipes. So the map's channel geometry reads those images, recipe included. A movie
stored like the one the map was fitted on takes no recipe beside that map.

A map fitted on a movie pair with a recipe has two channel geometries that differ. Its
provenance says that it was fitted on a pair, and the map file keeps that. So Tether uses it for
its pair and refuses it for one movie, as it does any pair map.

The map file of such a map is [version 4](#tether-map-create), with the pair flag in the array
`movie_pair`. So an older Tether that reads only version 3 refuses the file and says why. A
version-3 file from an earlier build holds the flag in its provenance only, and Tether still
reads it there ([ADR-0168](adr/0168-a-map-file-that-carries-the-pair-flag-is-format-4.md)).

**What the project records.** When you give a recipe, `none` included, the movie's profile in
`/settings/extraction` stores `channel_recipes`. It holds the recipe of each channel, and under
`donor_cut` and `acceptor_cut` the cut that each recipe ran on. Under `map` it names the map they
ran beside, by its transform and channel geometry, or `native`. The first extraction of a project
also keeps it in the provenance, `/settings/extraction@profile_json`. With no recipe, the profile
is as before.

`/calibration` keeps the map as you gave it. The `/movies` row stores one geometry per channel,
the cut and the recipe folded together. So it reads each channel from the stored movie.

**A re-extraction uses the recorded recipes again** when you give no `--donor-recipe` or
`--acceptor-recipe`. A recipe turns the image of one cut into the orientation of one map. So
Tether reuses it only with the same map and on the same cut. The same map from another file
counts as the same.

Say that you extracted a movie with a recipe and no map, and you now give the map that this fit
made. That map already holds the recipe, so Tether refuses to apply it twice. Another map, the
native fit in place of a map, or new frame steps that move the cut are refused the same way.
Give the recipe again for this run, or `none`.

**Refusals.** The message names the recipe and the channel geometry it was applied to: the
map's, the layout's or the pair's, with its size. Tether writes nothing.

### Channel layout, movie pairs and the reader

**The channel layout** says where the donor and the acceptor channels are in each frame. Without
a layout, the donor is the half that `--donor-side` names, and the acceptor is the other half.

- `--channel-layout side-by-side` cuts each frame into a left and a right half. `--layout-donor`
  names the donor half, `left` or `right`.
- `--channel-layout top-bottom` cuts each frame into a top and a bottom half. `--layout-donor`
  names the donor half, `top` or `bottom`.
- `--channel-layout rectangles` reads each channel from its own rectangle. Give both
  `--donor-rect` and `--acceptor-rect`, each as `Y1,X1,Y2,X2`: the first row, the first column,
  the last row and the last column, 1-based and inclusive. The two rectangles must be the same
  size.

Tether refuses a layout beside a `--donor-side` other than `left`, and beside `--tmap` or
`--map`, which split each frame at their own geometry. The layout is read in the frame after the
[frame steps](#frame-steps-turn-the-frame-before-the-split). An extraction profile gives the same
four values as its fields `channel_layout`, `channel_layout_donor`, `channel_layout_donor_rect`
and `channel_layout_acceptor_rect`.

```sh
tether extract movie.tif -o movie.tether --channel-layout top-bottom --layout-donor bottom
tether extract movie.tif -o movie.tether --channel-layout rectangles \
    --donor-rect 1,1,256,256 --acceptor-rect 1,257,256,512
```

**A movie pair** is two files of one acquisition, one for each camera. Give the donor file as
`movie` and the acceptor file with `--acceptor-movie`. Tether refuses the pair when the frame
count, the frame time, the pixel type or the frame size differ.

A map file for a pair must be one made from a bead file pair. The project records both files in
its source registry, with their roles. `tether reextract --acceptor-movie` extracts a pair again.
`tether batch --pair` takes pairs ([see below](#movie-pairs-and-the-reader-in-a-batch)).

`--count-only` counts a pair too. It runs the whole extraction of the pair in memory, the traces
included, and reads the counts from it. So it takes about as long as the extraction. It writes
no output file.

The count can still need room in the system temporary folder, as an extraction does. Tether
writes there the decoded frames of each movie that is not a TIFF, such as an ND2, CZI or `.vsi`
file. That can take more room than the file, as for a CZI that is compressed with Zstd. Both
files of a pair are open at once, so the folder needs room for the decoded frames of both
([ND2 movies](compatibility.md#nd2-movies)).

```sh
tether extract donor.tif --acceptor-movie acceptor.tif -o pair.tether
```

**The reader.** The content of the file picks the reader, and the extension only breaks a tie.
`--adapter NAME` checks that choice before the run opens the movie. Tether refuses a movie that
another reader opens and names both readers. The names are `TIFF`, `CZI`, `ND2`, `SIF`,
`cellSens VSI`, `SIRA` and `AVI`, without regard to case. With a pair, both files must open with
that reader.

The check reads only the start of each file. The run then picks the reader again when it opens
the movie. So the check does not see a file that you replace after the check.

### Extraction profiles

An *extraction profile* is a JSON file that holds every extraction option. So one file describes
how a movie was extracted. `tether extract --profile` and `tether batch --profile` read one. Its
form is the form of a [service-command request](#service-commands), with
`"extraction-profile"` in place of the command name:

```json
{"command":"extraction-profile","fields":{"disk_radius":2.5,"ring_inner":5.0,
"window":19},"version":1}
```

- **A field that you leave out keeps its default.** So a profile that you write by hand names
  only the options that it changes. The fields are the option names with `_` for `-`. Seven more
  options have no flag: `prealign_upsample`, `prealign_low_sigma`, `prealign_high_sigma`,
  `disk_radius`, `ring_inner`, `ring_outer` and `bg_window`.
  [Analysis parameters](reference/parameters.md) gives the default and the effect of each one.
- **The channel layout is four fields.** `channel_layout` is the kind: `side-by-side`,
  `top-bottom` or `rectangles`, or `null` for the split that `donor_side` gives.
  `channel_layout_donor` is the donor half of a half layout: `left` or `right`, or `top` or
  `bottom`. `null` takes the first. `channel_layout_donor_rect` and
  `channel_layout_acceptor_rect` are the two rectangles of a `rectangles` layout. Each is
  `[y1, x1, y2, x2]`, with 1-based inclusive bounds.

  Tether refuses a layout beside a `donor_side` other than `left`, and beside `--tmap` or
  `--map`. An example of a layout follows this list. The options `--channel-layout`,
  `--layout-donor`, `--donor-rect` and `--acceptor-rect` give the same four values.
- **Tether checks the profile before it reads a movie.** The command stops when the profile has
  an unknown field, a value of the wrong type or a value that extraction refuses. Its message
  names the file. An even `window` and a `ring_outer` that does not fit in the aperture
  window are values that extraction refuses.
- **The profile replaces the option flags.** Tether refuses `--profile` with any flag from
  `--donor-side` to `--rms-gate`, also when the flag repeats the value of the profile. Change the
  value in the file instead. You can give `--tdat` with a profile whose `detection_mode` and
  `detection_threshold` are `null` ([the rule above](#detection-settings-pick-one-source)).
- **The values that ran are recorded.** Tether writes every option into `/settings/extraction`,
  as for a run with no profile. It does not record the file name of the profile.

For example, this profile is for a camera that puts the donor in the bottom half:

```json
{"command":"extraction-profile","fields":{"channel_layout":"top-bottom",
"channel_layout_donor":"bottom"},"version":1}
```

A profile is a file that you name, not a setting of the application. So you can keep it with the
data and use it on another computer
([ADR-0129](adr/0129-an-extraction-profile-is-a-file-in-the-request-text-form.md)). From
Python, `tether.services.write_profile` writes a profile, and
`tether.services.ExtractionProfile.from_options` makes one from an `ExtractOptions`.

### Choose the colocalization rule

A molecule starts as a donor spot. The default rule is `--colocalization partner-in-both`, which
is the rule that Deep-LASI uses. It keeps a donor spot only when Tether also detected an acceptor
spot within `--coloc-distance` of its mapped position.

> **Extract with `--colocalization donor-anchored` when your sample has a weak acceptor or a
> low-FRET population.** The default rule **drops the low-FRET and acceptor-dark molecules**.
> Their acceptor is too weak to be detected as a spot of its own.

`donor-anchored` keeps every donor spot whose aperture fits in the frame. Under both rules,
Tether reads the acceptor intensity at the mapped donor position.

To see what each rule keeps before you start a run, add `--count-only`. It writes nothing, but
`-o` is still required:

```console
$ tether extract movie.tif -o movie.tether --count-only
Molecules in movie.tif under each colocalization rule (nothing written):
  partner-in-both: 412 (selected)
  donor-anchored: 455
```

A large difference between the two counts means that many donor spots have no detected
acceptor. The project records the rule of each movie. Each molecule records whether an acceptor
spot was detected for it (`/molecules/acceptor_detected`).

- A project that was extracted before the rule could be chosen used the donor-anchored rule, and
  Tether reads it that way.
- When you extract the movie again, the new default applies, unless you name `donor-anchored`.
- `tether batch --colocalization` sets the rule of every movie in a batch.
- In an [extraction profile](#extraction-profiles), the rule is the `colocalization` field.
  Tether then refuses `--colocalization` beside `--profile`, as it does the other option flags.

**Exit codes**: see the `tether extract` column of the [exit-code table](#exit-codes).

### Example — one movie to one project

```bash
tether extract movie.tif -o movie.tether
```

```console
Extracted 412 molecule(s) -> movie.tether
  colocalization: partner-in-both kept 412 (donor-anchored would keep 455)
  donor side: 38 of 40 bleach events agree with the donor side as extracted.
```

The second line names the [colocalization rule](#choose-the-colocalization-rule) and what the
other rule would keep. The third line is the
[donor-side check](#get-donor-side-right-and-read-the-donor-side-check).

With `--condition` or `--frame-time`, a line after the first names the condition and the frame
time with its origin. Without a frame time, it says what is not available (note 13):

```console
Extracted 412 molecule(s) -> movie.tether
  condition WT (cond-3f9a1c0b7e21); frame time 0.05 s, from you, not verified
```

When the RMS residual of the registration is over `--rms-gate`, the extraction still succeeds
and exits 0. A warning goes to stderr. Tether tags the affected molecules
`low-confidence-registration` in the project. You can filter on that tag later, so the result is
not a pass with no message.

## `tether reextract`

Extract a movie of a project again, as a new *trace generation*
([ADR-0136](adr/0136-a-new-extraction-of-a-movie-is-a-new-trace-generation.md)). Use it when the
map, the channel geometry or an extraction option of a movie that you curated changes. Tether
never overwrites the earlier extraction. It stays readable in the project, with its labels.

```text
tether reextract [-h] [--acceptor-movie PATH] [--map PATH] [--tmap PATH] [--tdat PATH]
                 [--profile PATH] [--match-px PX] [--frame-steps STEPS] [--map-frame-steps STEPS]
                 [--donor-recipe RECIPE] [--acceptor-recipe RECIPE]
                 project movie
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that holds the movie. |
| `movie` | *(required)* | The movie file, with the bytes that the project recorded. |
| `--acceptor-movie PATH` | none | The acceptor file, when the project holds `movie` as the donor of a [movie pair](#channel-layout-movie-pairs-and-the-reader). The project records the checksum of the two files together, so both files are needed. |
| `--map PATH` | none | Apply a saved Tether `.npz` map file in place of a native fit. You cannot give it with `--tmap`. |
| `--tmap PATH` | none | Apply an imported Deep-LASI `.tmap` in place of a native fit. |
| `--tdat PATH` | none | Apply the particle-detection mode of a Deep-LASI `.tdat`, as for `tether extract`. |
| `--profile PATH` | none | Read every extraction option from an [extraction profile](#extraction-profiles). Without one, each option has the default of `tether extract`. |
| `--match-px PX` | `None` | The "did not move" distance, in pixels. `None` means 0.5 pixels (`GENERATION_MATCH_PX`). |
| `--frame-steps STEPS` | the recorded steps | The movie's own [frame steps](#frame-steps-turn-the-frame-before-the-split). Without it, Tether uses the steps that the movie was last extracted with. |
| `--map-frame-steps STEPS` | none | With `--tmap`: the default frame steps of the `.tmap`. |
| `--donor-recipe RECIPE` | the recorded recipe | The donor channel's [recipe](#channel-recipes-turn-one-channel-after-the-split). Without it, Tether uses the recipe that the movie was last extracted with, with the same map and on the same cut only. `none` clears it. |
| `--acceptor-recipe RECIPE` | the recorded recipe | The same for the acceptor channel. |

**What moves to the new generation.** A molecule of the new extraction *did not move* when it is
within `--match-px` of a molecule of the previous extraction. Each must also be the closest to
the other. It then keeps the key of that molecule. Its label, its category, its analysis window
and its curator tags move to it, with the mark **carried**.

A profile can name the other half of the frame as the donor, because the halves were swapped. The
donor positions of the new extraction are then in the other half. So Tether compares them with the
acceptor positions of the previous extraction. `None` for `--match-px` then means 2 pixels
(`EXCHANGED_MATCH_PX`).

- A carried label does not train the ranker until a person confirms it in the application
  (Curation → Reconcile trace generation…). Accepting or rejecting the molecule again also
  confirms it.
- Every fit and correction of the movie becomes stale.
- The aperture options of the profile (`disk_radius`, `ring_inner`, `ring_outer`, `bg_window`)
  must equal the aperture options of the project.

The command holds the writer lock of the project for the whole run. So it refuses a project that
the application or another command has open for writing. It prints the counts of the three lists
that the reconciliation page shows:

```console
$ tether reextract experiment.tether movie_010.tif --map beads.npz
Extracted 214 molecule(s) as generation 2 of movie movie_010 -> experiment.tether
  198 carried (198 waiting for confirmation), 16 new, 9 lost. The fits and corrections of the movie are stale
```

A **new** molecule has no partner in the previous generation, so it has no labels. A **lost**
molecule of the previous generation has no partner in the new one. It and its labels stay
readable in the previous generation. `tether status` prints the same counts.

**Exit codes:**

- `0`: Tether wrote the new generation.
- `1`: the run failed, and the project did not change. For example, the movie is not in the
  project, or the project is locked.
- `2`: bad command-line arguments.

A recipe step runs the same command:
`{"command": "reextract", "fields": {"project": ..., "movie": ...}}`.

## `tether batch`

Process many movies unattended. Give it a folder of movies, a pattern or the movie files
themselves. With `--out-dir`, each movie becomes its own `<out-dir>/<stem>.tether`. With
`--into PROJECT.tether`, every movie goes into that one project, which can hold several movies of
one experiment ([`.tether` project](glossary.md#tether-project),
[see below](#every-movie-into-one-project-into)). Give one of the two.

One bad movie does not stop the run. Tether records a checkpoint after each stage. So when you
run the same command again, it does only the stages that are not complete.

```text
tether batch [-h] [--pair DONOR ACCEPTOR] [--adapter NAME] [--recursive]
             [--dry-run] (-d OUT_DIR | --into PROJECT.tether)
             [--tmap PATH] [--map PATH] [--tdat PATH] [--frame-steps STEPS]
             [--map-frame-steps STEPS] [--donor-recipe RECIPE]
             [--acceptor-recipe RECIPE] [--condition NAME] [--frame-time SECONDS]
             [--profile PATH] [--policy {warn,fail}]
             [--colocalization {partner-in-both,donor-anchored}]
             [--channel-layout {side-by-side,top-bottom,rectangles}]
             [--layout-donor {left,right,top,bottom}] [--donor-rect Y1,X1,Y2,X2]
             [--acceptor-rect Y1,X1,Y2,X2] [--no-idealize]
             [--overwrite] [--log PATH] [--max-restarts N] [--sidecar-timeout SECONDS]
             [--sidecar-python PATH] [--no-defer] [--quiet | --verbose]
             [movies ...]
```

| Argument | Default | Meaning |
|---|---|---|
| `movies` | *(one or more, unless `--pair` gives a pair)* | Dual-channel movies, TIFF, CZI, ND2 or cellSens `.vsi`. Each is a movie file, a folder or a quoted pattern ([see below](#which-movies-a-folder-or-a-pattern-gives)). |
| `--pair DONOR ACCEPTOR` | none | A movie pair: the donor movie and the acceptor movie of one acquisition. Tether extracts it as one movie, named after the donor movie. Repeat it for each pair (note 8). |
| `--adapter NAME` | any reader | The reader that must open every movie, and both files of every pair, such as `TIFF` or `ND2`. A movie that another reader opens fails its extract stage (note 9). |
| `--recursive` | off | A folder argument also gives the movies in its sub-folders. |
| `--dry-run` | off | Print each movie, its output project and what the run would do with it, then exit `0` (note 1). |
| `-d OUT_DIR`, `--out-dir OUT_DIR` | *(this or `--into`)* | The directory for the per-movie `.tether` projects. Tether creates it if it is absent. |
| `--into PROJECT.tether` | *(this or `--out-dir`)* | Append every movie to this one project. The first movie creates the project if it is absent (note 2). |
| `--tmap PATH` | none | A shared imported Deep-LASI `.tmap`, applied to every movie. You cannot give it with `--map`. |
| `--map PATH` | none | A shared Tether `.npz` [map file](#reuse-a-map-file), applied to every movie in place of a native fit. You cannot give it with `--tmap` or a layout (note 10). |
| `--tdat PATH` | none | A shared Deep-LASI `.tdat` detection configuration, applied to every movie. It sets only the detection mode and the detection threshold (note 3). |
| `--frame-steps STEPS` | the map's default | One value of [frame steps](#frame-steps-turn-the-frame-before-the-split) for every movie. It replaces the default of the map, and `none` is no steps. |
| `--map-frame-steps STEPS` | none | With `--tmap`: the default frame steps of the `.tmap`. |
| `--donor-recipe RECIPE` | none | One donor channel [recipe](#channel-recipes-turn-one-channel-after-the-split) for every movie. Beside `--tmap` or `--map` it may only turn and flip the channel. |
| `--acceptor-recipe RECIPE` | none | One acceptor channel recipe for every movie. |
| `--condition NAME` | the file name's | The name of the condition of every movie that the run extracts (note 11). |
| `--frame-time SECONDS` | none | The seconds per frame of each movie whose file records none. A movie whose file records one keeps it (note 11). |
| `--profile PATH` | none | Extract every movie with the options of an [extraction profile](#extraction-profiles). You cannot give it with `--colocalization` or a layout option (note 4). |
| `--policy {warn,fail}` | `warn` | The over-gate registration policy. `warn` keeps an over-gate movie with a flag, and `fail` records its extract stage as failed (note 5). |
| `--colocalization {partner-in-both,donor-anchored}` | `partner-in-both` | The colocalization rule of the extraction of each movie. See [`tether extract`](#choose-the-colocalization-rule). |
| `--channel-layout {side-by-side,top-bottom,rectangles}` | none | One [channel layout](#channel-layout-movie-pairs-and-the-reader) for every movie. None is the left and right split. |
| `--layout-donor {left,right,top,bottom}` | the first half | With `side-by-side` or `top-bottom`: the donor half of every movie. |
| `--donor-rect Y1,X1,Y2,X2` | none | With `rectangles`: the donor rectangle of every movie. |
| `--acceptor-rect Y1,X1,Y2,X2` | none | With `rectangles`: the acceptor rectangle of every movie. |
| `--no-idealize` | off | Skip the idealization stage, so the run only extracts and corrects. |
| `--overwrite` | off | Extract an incomplete output again, or a completed extraction that the current `fail` policy rejects. Tether does not replace an incomplete output that holds labels, tags or an audit log (note 6). You cannot give it with `--into`. |
| `--log PATH` | `<out-dir>/batch-log.jsonl`, or `<project>-batch-log.jsonl` beside the `--into` project | Write a JSONL structured log to this path. |
| `--max-restarts N` | `3` | Restart the idealization of a movie up to N times after a transient sidecar failure, a crash or a time-out. `0` disables restarts. |
| `--sidecar-timeout SECONDS` | `1800` | The sidecar time-out of each idealization call, in seconds. |
| `--sidecar-python PATH` | `$TETHER_SIDECAR_PYTHON` | The sidecar interpreter for idealization (note 7). |
| `--no-defer` | off | Do not defer idealization when the sidecar is unavailable at startup. The idealize stage of each movie then fails on its own. |
| `--quiet` | off | Print no progress lines on stderr. The summary on stdout does not change ([see below](#progress-while-the-batch-runs)). |
| `--verbose` | off | Also print each stage event on stderr, as the structured log records it. You cannot give it with `--quiet`. |

**Notes**

1. A dry run writes nothing. It reads no movie, except to hash it under `--into`. With
   `--adapter`, it also reads the start of each file. See
   [Check a batch before it runs](#check-a-batch-before-it-runs-dry-run).
2. Tether skips a movie that is already in the project. Correct and idealize run once, over the
   whole project. See [Every movie into one project](#every-movie-into-one-project-into).
3. A `.tdat` sets `detection_mode` and `detection_threshold`. Tether refuses it with a
   `--profile` that sets either. See [the rule](#detection-settings-pick-one-source).
4. An option that the file leaves out keeps its default. Without a profile, every option except
   `--colocalization` and the four layout options is at its default.
5. Under `fail`, Tether still writes the project file, so you can inspect it. On a resumed run,
   Tether evaluates the saved residual again. See
   [How policy `fail` behaves on resume](#how-policy-fail-behaves-on-resume).
6. An accepted completed checkpoint is still skipped. An incomplete output can hold curation, for
   example a Deep-LASI import that has the name of the output. Its movie then fails, and Tether
   does not change the project. Choose another `--out-dir`, or move the project.
7. Idealization runs in the isolated tMAVEN sidecar, not in the application environment. Without
   `--sidecar-python`, Tether uses `$TETHER_SIDECAR_PYTHON`. An installed build also falls back
   to the `envs/sidecar` interpreter that comes with the application. So a normal install needs
   neither.
8. Each file of a pair is one whole channel. So Tether refuses `--pair` beside `--tmap`, a
   layout option or a profile with a `donor_side` other than `left`. See
   [Movie pairs and the reader in a batch](#movie-pairs-and-the-reader-in-a-batch).
9. The run goes on with the other movies. Tether refuses a name that is not a reader before the
   run, with exit code `2`. See
   [Movie pairs and the reader in a batch](#movie-pairs-and-the-reader-in-a-batch).
10. Each movie gets the same registration as from `tether extract --map`. The map file splits the
    frame at its own crops. A movie that the map file does not fit fails its extract stage, and
    the run goes on. `tether batch` has no `--optics`, so it does not compare the optics text of
    the map file with the movies.
11. Both values mean the same as for `tether extract`. They go to each movie that the run
    extracts. A movie that the run skips keeps the condition and the frame time that it has.

**When no sidecar is found at startup, the run *defers* idealization.** Extraction and correction
still happen for every movie. With `--no-defer`, the idealize stage of each movie fails on its
own instead.

> **Use a new `--out-dir` to extract a set of movies with a changed profile.** A profile changes
> how a movie is extracted, not which stages count as done. A movie whose extraction finished in
> an earlier run is not extracted again with a new profile, not even with `--overwrite`.

### Stage status in the batch summary

`tether batch` prints one status for each stage of each movie (`tether.project.batch`):

| Status | Meaning | Counts as failure? |
|---|---|---|
| `done` | the stage ran and succeeded | no |
| `skipped` | a checkpoint found the stage already complete | no |
| `failed` | the stage raised (or an over-gate movie under `--policy fail`) | **yes** |
| `blocked` | an upstream stage did not complete, or (with `--into`) the movie left the project | no |
| `deferred` | the sidecar was unavailable at startup | no |
| `not-requested` | `--no-idealize` | no |

A `warning` is not a stage status. It is a log event for a problem that is not fatal. Examples
are a failed provenance stamp and a write lock that was not released. It goes to the structured log at
the WARNING level. Unless you give `--quiet`, the progress output on stderr shows it too. It does
not change the exit code.

In a finished run, only `failed` makes the run exit `1`. A `deferred` stage in a run with no
`failed` stage makes it exit `3`. See
[a deferred idealization exits 3](troubleshooting.md#the-batch-finished-ok-but-nothing-was-idealized).
The command also exits `1`, with no summary, when it cannot create the output directory or write
the batch log (`tether.services.batch`).

A stage is usually blocked because its upstream stage was not `done`/`skipped`. So a `blocked`
usually travels with a `failed` in the same movie, and the run exits `1` anyway. There is one
exception. With `--into`, a movie that another writer removed from the project after its
extract stage gets `correct=blocked`, with the detail `no longer in <project>`. Its extract
stage is `done` or `skipped`, so that run can exit `0`.

### Which movies a folder or a pattern gives

Each `movies` argument is one of three things. Tether expands it itself, so the same command
gives the same movies in PowerShell, cmd and bash:

- **A folder** gives the movie files directly in it. A movie file has an extension that
  extraction reads, in uppercase or lowercase. Today these are `.tif`, `.tiff`, `.czi`, `.nd2`
  and `.vsi`. With `--recursive`, a folder also gives the movies in its sub-folders.
    - Tether opens `.sif` and `.sira` movies too, but extraction does not read them yet. So a
      folder or a pattern leaves them out. A `.sif` or `.sira` file that you name on its own
      fails its extraction stage, with a message that says so
      ([Movie containers](reference/movie-containers.md)).
    - An original beside its TIFF export in one folder (`x.nd2` and `x.tif`, `x.czi` and `x.tif`,
      or `x.vsi` and `x.tif`) is one movie. So the run stops before it writes anything, and the
      message names both files. Move or rename one.
    - A `.vsi` movie needs the optional Bio-Formats stack. Without it, its stage fails with the
      install message.
- **A pattern** is an argument with `*`, `?` or `[...]` in it that is not an existing path. It
  gives the movie files that it matches. `**` matches any number of folders. Tether expands a
  folder that the pattern matches as a folder argument. Put a pattern in quotes, so that bash
  gives it to Tether as it is.
- **A file** is used as it is, whatever its extension.

Folders and patterns leave out names that start with `.`. On some drives, macOS writes
`._name.tif` files beside movies. Tether puts the movies of all the arguments in one list,
sorted by path. It processes a movie that two arguments give once. An argument that gives no
movie stops the run before anything is written, and the message names the argument:

```console
$ tether batch data/day4 -d out
tether batch: folder 'data/day4' holds no movie file (.tif, .tiff, .czi, .nd2, .vsi); add --recursive to include its sub-folders
```

A folder that Tether cannot list stops the run in the same way. This includes each sub-folder
that `--recursive` or a pattern looks in. So a batch never runs with one of them left out.

### Output names when two movies have the same file name

Acquisition software often numbers the files in the same way in the folder of each day. So
`day1/movie_010.tif` and `day2/movie_010.tif` are common. Two movies with one output name would
share one project. The checkpoint would then take the second movie as done, with the data of the
first. So the output name follows one rule:

- Tether names an output after the file name of the movie without its extension, as
  `movie_010`.
- While two names are the same, each of those movies adds its next parent folder in front,
  joined with `__`: `day1__movie_010` and `day2__movie_010`. A movie whose name is not shared
  keeps its own name. So a batch without equal file names writes the same names as before.
- Tether compares names without regard to case on every operating system.
  `Movie_010.tether` and `movie_010.tether` are one file on Windows and macOS.

The folders are those of the full path of the movie. So the names do not depend on the folder
that you run the command from. Tether reads the folders as you typed them, with one exception:
after a link, `..` goes to the parent of the target of the link.

For example, `work/link` is a
link to `archive/sub`. Then `work/link/../m.tif` is the file `archive/m.tif`. Tether reads its
folders from where it really is, so its name is `archive__m`. Windows reads `..` before it
follows a link. So on Windows the path is `work/m.tif`, and the batch holds that movie once.

If no folder tells two movies apart, as for `A.tif` and `a.tif` in one folder, the run stops
before it writes anything. `--dry-run` shows each name before the run. The structured log
records each movie and its output as an `input` event with status `mapped`.

> **Run the batch with `--dry-run` first when you change the movies that it holds.** An output
> name depends on the whole list of movies. For example, you add `day3/movie_010.tif` to a batch
> that had only `day1/movie_010.tif`. The output of the day 1 movie then becomes
> `day1__movie_010`, and the run does not resume the old `movie_010.tether`.

The names are compared only within one run. A later run can give a different movie the name of
an earlier output, as `x.sif` after `x.tif` into the same `-d` folder. Tether then compares the
checksum of the movie with the movie that the existing `.tether` records. If they differ, the
extraction of that movie fails and names both movies, and Tether does not change the existing
project. This holds also with `--policy fail --overwrite` when the existing extraction is over
its gate. The same movie, also when you moved it to another folder, still resumes from its
checkpoint.

### Movie pairs and the reader in a batch

**A movie pair** is two files of one acquisition, one for each camera
([movie pairs](#channel-layout-movie-pairs-and-the-reader)). Give each pair with
`--pair DONOR ACCEPTOR`, the donor file first, and repeat the option for each pair. You can give
pairs and movie arguments in one run, or pairs alone:

```bash
tether batch --pair day1/cam1_010.tif day1/cam2_010.tif \
    --pair day1/cam1_011.tif day1/cam2_011.tif -d projects
tether batch data --pair day2/cam1_010.tif day2/cam2_010.tif --into experiment.tether
```

- **Tether extracts a pair as one movie.** Each file is one whole channel. The project has one
  movie for the pair, and its source registry records both files with their roles, as
  `tether extract --acceptor-movie` does.
- **The donor movie names the pair.** Its output name follows
  [the output name rule](#output-names-when-two-movies-have-the-same-file-name), and the pair
  takes its place among the movies in the order of the donor path.
- **Each file of a pair is a file.** A folder or a pattern is not a pair. Tether refuses a pair
  before the run when a file is missing or when the two files are one file. It also refuses a
  file that is in two pairs, and a file of a pair that a movie argument also gives. Two names of
  one file, such as a hard link, are one file. So leave the files of a pair out of the folders
  and patterns that you give.
- **A pair takes no `--tmap` and no layout.** A `.tmap` splits one camera frame, and a layout
  places two channels in one frame. So Tether refuses `--pair` beside `--tmap`, a layout option,
  or a profile that sets a layout or a `donor_side` other than `left`. Run the pairs in a batch
  of their own if your other movies need them.
- **A pair resumes from its checkpoint**, with a project for each movie and with `--into`.
  Tether knows a pair by the checksum of both files. The donor file alone is another movie, so
  it does not resume the project of its pair.
- When the [donor-side check](#the-donor-side-check-in-the-batch-summary) finds the channels of
  a pair swapped, the remedy is to give the pair again with the two files exchanged. A pair
  extracted with a channel recipe also exchanges `--donor-recipe` and `--acceptor-recipe`, with
  their values, since each recipe stays with its file. The exchanged pair is another movie, so
  the rerun keeps the swapped one
  ([what a rerun of a pair does](#the-donor-side-check-in-the-batch-summary)).

The dry run names both files of a pair:

```text
  day1/cam1_010.tif + day1/cam2_010.tif -> projects/cam1_010.tether  [new]
```

In the report of the run, the row of a pair names its two files after its stages:

```text
  ok    cam1_010  extract=done correct=done idealize=not-requested pair=cam1_010.tif + cam2_010.tif
```

**The reader.** `--adapter NAME` checks the reader of each movie, and of both files of each
pair, as [`tether extract --adapter`](#channel-layout-movie-pairs-and-the-reader) does. The
content of the file picks the reader, and `--adapter` never makes another reader open it.

- A movie that another reader opens fails its extract stage, and the message names the movie
  and both readers. Tether checks the reader first, before it reads the checkpoint of the movie,
  and it does not change the output of a refused movie. The run goes on with the next movie.
- Tether refuses a name that is not a reader before the run, with exit code `2`.
- The dry run shows a refused movie as `will fail:` with the same message. With `--into`, the
  first movie that the reader accepts creates the project.
- The settings line of the dry run shows `adapter=NAME`.

### Every movie into one project (`--into`)

`--into PROJECT.tether` writes the movies of one experiment into one project. So the conditions,
the population views and the ranker see them together:

```bash
tether batch data --recursive --into experiment.tether
```

- **Each movie is appended.** The first movie creates the project when it does not exist. Tether
  appends each later movie under the writer lock of the project. So a failed append leaves the
  project as it was, and the run goes on with the next movie. Every movie must use the aperture
  window, the radii and the background window of the first movie of the project. A movie
  extracted with other values fails.
  If another writer replaces or removes the project during the run, each later movie fails. Tether
  appends nothing to the replacement and makes no new project in its place.
- **A movie already in the project is skipped.** Tether knows a movie by its content, not by its
  name. So the same command run again appends no movie twice. Two copies of one file go in once.
  Tether hashes a movie to check this only when the project holds a movie of the same file size.
- **A movie in the project stays there.** No command removes a movie from a project. A pair
  given again with its two files exchanged is another movie, so Tether appends it beside the
  swapped one. To get a project without the swapped pair, run into a new project
  ([the donor-side check](#the-donor-side-check-in-the-batch-summary)).
- **Correct and idealize run once, over the whole project,** after the last append. The α
  and γ of a condition then come from its molecules in every movie.
    - A run that appends a movie runs both again, over every movie in the project. Tether then
      fits the idealization model again, in place of the stored one.
    - A run that appends nothing skips them. There are two exceptions. One is an earlier `--into`
      run that left them unfinished, for example with idealization deferred. The other is a
      movie appended since then from Python with `tether.project.extract.add_movie_to_project`.
      Each append marks both stages unfinished when it adds the movie.
    - A project that has gained no movie keeps its correction and its model.
- **The summary still has one line for each movie.** The name of a movie is the name that
  [the output name rule](#output-names-when-two-movies-have-the-same-file-name) would give its
  own project. So movies with one file name stay apart. Each movie in the project shows the
  correct and idealize results of the project. A movie that is not in it has them `blocked`.
  The progress lines and the structured log give those two stages once, as `tether batch:` run
  lines and `(batch)` events.
- **`--policy fail` keeps an over-gate movie out.** Its extract stage is `failed`, and Tether
  writes nothing of it, so it is not in the project. A later run tries it again.
- `--into` with `--out-dir` is a usage error (exit `2`). So is `--into` with `--overwrite`,
  because Tether skips a movie that is in the project and never replaces it.

`--dry-run --into` prints one line for each movie. The line names the project and says whether
the movie is new to it. A `Project:` line for correct and idealize comes last:

```text
Batch plan (dry run): 3 movie(s) into the one project experiment.tether; nothing was written (a movie is read only to hash it, when the project or an earlier movie of the run has its size)
  data/day1/movie_010.tif -> experiment.tether  [already in the project as movie 'a3f1c2d4e5b6': will be skipped]
  data/day1/movie_011.tif -> experiment.tether  [will be appended]
  data/day2/movie_010.tif -> experiment.tether  [will be appended]
Project: correct and idealize will run over every movie in the project after the appends
```

When the project does not exist yet, the line of the first movie shows
`new project: will be created with this movie`. A file that holds the same movie as an earlier
file of the run shows `same content as <name>: will be skipped`. The run skips it after the
earlier file is in.

### Check a batch before it runs (`--dry-run`)

`--dry-run` prints the plan and exits `0`. It creates no folder and writes no file. It reads a
movie only to hash it. It does so when the output project of the movie exists and records a
movie of the same size, and [with `--into`](#every-movie-into-one-project-into). With
`--adapter`, it also reads the start of each file, to check which reader opens it. It prints
these lines:

- one line for each movie, with its output project and what the run would do with it,
- the settings,
- the path of the structured log,
- whether a sidecar interpreter was found.

```text
Batch plan (dry run): 3 movie(s) into projects; nothing was written (a movie is read only to hash it, when its existing output project records a movie of its size)
  data/day1/movie_010.tif -> projects/day1__movie_010.tether  [new]
  data/day1/movie_011.tif -> projects/movie_011.tether  [exists, complete: will be skipped]
  data/day2/movie_010.tif -> projects/day2__movie_010.tether  [exists: will resume at idealize]
Settings: policy=warn, idealize=on, overwrite=off, recursive=on, tmap=none, tdat=none, channel-layout=none, donor-side=left, detection-mode=wavelet, detection-threshold=mode default, max-restarts=3, sidecar-timeout=1800.0s, defer=on
Structured log: projects/batch-log.jsonl
Sidecar: found at /opt/tether/envs/sidecar/bin/python (the run checks that it starts before the first movie)
```

The settings also say how Tether would extract each movie:

- `channel-layout` gives the split. Without a layout, `donor-side` follows it. A half layout
  adds its `donor` half, and a `rectangles` layout adds `donor-rect` and `acceptor-rect`. With
  `--tmap`, the split reads `from .tmap`, because the `.tmap` holds its own crops. With `--map`,
  it reads `from map file`.
- `map`, `condition` and `frame-time` are there only when you gave them.
- `detection-mode` and `detection-threshold` follow. The threshold reads `mode default` when the
  profile leaves it `null`. Both read `from .tdat` when `--tdat` supplies them.

The text of a line comes from the checkpoint of the output project, which Tether opens
read-only:

| The line says | The output project |
|---|---|
| `new` | does not exist yet |
| `exists, complete: will be skipped` | holds every stage the run asks for |
| `exists: will resume at` a stage | holds some stages, and the run does the others |
| `exists, incomplete:` | holds no finished extraction, and only `--overwrite` replaces it |
| `exists, incomplete: will fail; it holds curation` | holds no finished extraction, but holds labels, tags or an audit log, and `--overwrite` does not replace it |
| `exists, incomplete: will fail; it cannot be checked for curation` | is an HDF5 file that Tether cannot read, and `--overwrite` does not replace it |
| `exists, over the gate:` | holds an extraction that `--policy fail` rejects |
| `exists, extracted from <movie>: will fail` | holds the extraction of another movie, such as `x.tif` when the movie is `x.sif`; the run refuses it with or without `--overwrite`, also when `--policy fail` rejects it |
| `will fail:` and a reader | is not read: `--adapter` names another reader than the one that opens the movie |

The plan makes the same checksum comparison as the run
([output names](#output-names-when-two-movies-have-the-same-file-name)). So it never promises
to skip or resume a checkpoint that the run refuses. The same movie moved to another folder
keeps its plan.

The dry run reports a refusal to start as the run would, with exit code `2`. A movie argument
that gives no movie is one refusal. `--tmap` beside `--map` is another. A profile
`channel_layout` beside either of them is a third, because each of them splits the frame at its
own crops. The dry run only looks for the sidecar
interpreter. The real run also starts it once before the first movie.

### Progress while the batch runs

A batch over a condition can run for hours. So `tether batch` prints progress to **stderr** while
it works:

1. One setup line comes before the first movie is read. It gives the number of movies, the
   output folder, the policy and whether you asked for idealization. Check that line first. A
   wrong option shows there, not hours later in the summary.
2. Each movie then gets a start line and an end line. The end line gives its position, its name,
   the result, the time that it took and the status of every stage:

```text
tether batch: 3 movie(s) into projects (policy=warn, idealize=on)
tether batch: idealize deferred - sidecar unavailable — idealization deferred: no sidecar interpreter: pass sidecar_python= or set TETHER_SIDECAR_PYTHON to a Python in an env built from sidecar/conda-lock.yml with tMAVEN installed
[1/3] cond_a_010: started
[1/3] cond_a_010: ok in 4m12s (extract=done correct=done idealize=deferred)
[2/3] cond_a_011: started
[2/3] cond_a_011: ok in 3m58s (extract=done correct=done idealize=deferred; flagged: extract)
[3/3] cond_a_012: started
[3/3] cond_a_012: FAIL in 0.1s (extract=failed(could not extract from cond_a_012.tif: not a TIFF file: header=b'not ') correct=blocked idealize=blocked)
```

A line about the whole run starts with `tether batch:`, as the deferred idealization above does.
The end line names a flagged stage after `flagged:`. A stage is flagged when it kept the movie
with a flag, as an over-gate registration under `--policy warn` does. A stage is also flagged
when it raised a warning, as the
[donor-side check](#the-donor-side-check-in-the-batch-summary) does.

There are three levels:

| Level | stderr while the run works |
|---|---|
| `--quiet` | no progress line |
| default | the setup line, the run-level lines, and a start and an end line for each movie |
| `--verbose` | the default lines, and also one line for each stage event, such as `[1/3] cond_a_010 extract: done - 3 molecule(s)` |

The lines come from the same events as the structured log, so the two cannot disagree. They are
plain text with no cursor control. So a redirected stderr or the log file of a scheduler reads
the same as a terminal.

**stdout does not change at any level.** It holds only the end-of-run summary and its
`Exit code` line. So a script that reads stdout is not affected. These lines on stderr do not
depend on the level:

- the `structured log:` path at the end,
- a failed stage, which Python's logging prints as `movie · stage: failed — reason`,
- the [apparent-E warning](#the-apparent-e-warning), just before the log's path, when the run
  idealized a movie.

### How policy `fail` behaves on resume

`fail` is a verdict that Tether records about a movie. It does not stop the output. Extraction
writes the `.tether` project first. Tether then applies the gate to the summary that the write
returns.

So an over-gate movie under `--policy fail` leaves a **complete, checkpointed** project
in `<out-dir>`. Its extract stage is recorded `failed`, and correct and idealize are `blocked`.
That run exits `1`, as documented.

On a later run with `--policy fail`, Tether reads the saved `registration_rms_px` and the
effective `rms_gate` again. It does this before it accepts that extraction checkpoint. If the
residual is still over the saved gate, extraction stays `failed` and the downstream stages stay
`blocked`. The command exits `1` again. The project stays available for inspection.

- **A rerun with `--policy warn`** accepts the flagged extraction checkpoint. Extraction is then
  `skipped`, and the incomplete downstream stages can continue.
- **`--overwrite --policy fail`** extracts again only a rejected checkpoint, and applies the gate
  to the new result. A completed extraction within the gate stays checkpointed and is still
  skipped.

**The locks of `--overwrite --policy fail`.** Batch claims the lock of each destination first.
It does this before it tests whether the project file exists and before it reads a checkpoint.

An existing writer lock fails that movie as locked. This includes a lock that another thread of
the same process holds. Batch does not refresh or release that existing lock. A
reservation for each destination, inside the process, also stops another local thread from
refreshing that lock file or writing through it. Batch holds both claims while it creates,
skips or extracts the destination again.

### The donor-side check in the batch summary

`tether batch` has no `--donor-side` option, so Tether extracts every movie with the donor on the
left. The channels of a [pair](#movie-pairs-and-the-reader-in-a-batch) are its two files
instead. After each extraction, batch reads the stored
[donor-side check](#get-donor-side-right-and-read-the-donor-side-check). It also does this on a
resumed run that skips the extract stage. A movie whose halves look swapped is marked
`halves-swapped?` and listed in a footer. The check never changes the status of a movie or the
exit code:

```text
Batch run: 2 movie(s), 2 ok, 0 failed (policy=warn, idealize=off)
  ok    fine_012     extract=done correct=done idealize=not-requested
  ok    flipped_011  extract=done correct=done idealize=not-requested halves-swapped?
Donor and acceptor halves look swapped in 1 movie(s) (advisory; nothing was changed):
  flipped_011: 27 of 27 bleach events are consistent with swapped donor and acceptor halves; extract this movie again with --donor-side right
Exit code 0: every requested stage ran for every movie.
```

The structured log carries the same finding, as a `donor-side-check` event with status
`warning`. A movie with too few bleach events to check, or with no clear majority, adds nothing
to the summary. To act on a flagged movie, extract it again with `tether extract` and the remedy
that the message names. For a movie with a channel recipe, the remedy also exchanges
`--donor-recipe` and `--acceptor-recipe`. It names the values that the movie's profile records.

The message for a pair names the rerun in two forms, one for `tether batch` and one for
`tether extract`:

```text
  cam1_011: 27 of 27 bleach events are consistent with swapped donor and acceptor files; run the pair again with the two files exchanged (--pair cam2_011.tif cam1_011.tif, or tether extract cam2_011.tif --acceptor-movie cam1_011.tif -o OUTPUT.tether)
```

`tether extract` takes no `--pair`. Give it the acceptor file as the movie, and the donor file
with `--acceptor-movie`:

```bash
tether extract day1/cam2_011.tif --acceptor-movie day1/cam1_011.tif -o cam2_011.tether
```

`tether extract --pair` fails with `argument --pair-tol: invalid float value`, because argparse
reads `--pair` as the start of `--pair-tol`.

**A rerun of a flagged pair adds a movie, and the swapped one stays.** The roles of the two files
are part of the checksum of a pair, so the exchanged pair is another movie. No command removes a
movie from a project, and `tether reextract` refuses the exchanged files, because it finds the
pair by the same checksum. What to do depends on the run:

- **With a project for each movie**, the exchanged pair is named after its new donor file, as
  `cam2_011`. So the rerun writes a new project, and the project of the swapped pair stays.
  Delete that project or move it away. Both projects can get one name, as when the files are
  `cam1/m.tif` and `cam2/m.tif` and no other movie of the run is named `m`. The rerun then fails
  the pair and does not change the swapped project, so move that project away first.
- **With `--into`**, the exchanged pair is appended as a second movie. The correction and the
  idealization of the project then include both. To get a project without the swapped pair, run
  the batch again into a new project. Give that pair with its files exchanged.

**Exit codes**: see the `tether batch` column of the [exit-code table](#exit-codes).

### Example — a folder of movies, extraction and correction only

```bash
tether batch data -d projects --no-idealize
```

When `data` holds three movies, the summary on stdout reads like this:

```text
Batch run: 3 movie(s), 3 ok, 0 failed (policy=warn, idealize=off)
  ok    movie_010  extract=done correct=done idealize=not-requested
  ok    movie_011  extract=done correct=done idealize=not-requested
  ok    movie_012  extract=done correct=done idealize=not-requested
Exit code 0: every requested stage ran for every movie.
```

The same command works in PowerShell and cmd. To take the movies of several day folders, give
the parent folder with `--recursive`, or a quoted pattern. A quoted pattern also works in every
shell:

```bash
tether batch data --recursive -d projects --dry-run
tether batch "data/2026-11-*" -d projects --no-idealize
```

The end-of-run summary goes to stdout. The JSONL log goes to `projects/batch-log.jsonl`, unless
you give another path with `--log`. Later, run the same command without `--no-idealize`. Only the
idealization stage runs, and Tether skips everything that already has a checkpoint.

## `tether import`

Add movies to a project from the command line, as the import page of the application does. Each
movie is extracted into the project and appended to it, as with
[`tether batch --into`](#every-movie-into-one-project-into). Tether then prints the
record of each file it added in the source registry, the `/sources` table of the project. A
record holds the file name, its size, the reader that opened it, its checksum and its path. A
source is a movie file of the project, and a movie pair has two.

```text
tether import [-h] --into PROJECT.tether [--acceptor-movie PATH] [--adapter NAME]
              [--donor-side {left,right}]
              [--channel-layout {side-by-side,top-bottom,rectangles}]
              [--layout-donor {left,right,top,bottom}] [--donor-rect Y1,X1,Y2,X2]
              [--acceptor-rect Y1,X1,Y2,X2]
              [--colocalization {partner-in-both,donor-anchored}] [--tmap PATH]
              [--map PATH] [--optics TEXT] [--confirm-optics] [--tdat PATH]
              [--profile PATH] [--frame-steps STEPS] [--map-frame-steps STEPS]
              [--frame-time SECONDS] [--json]
              movies [movies ...]
```

| Argument | Default | Meaning |
|---|---|---|
| `movies` | *(required, one or more)* | The movies to append, in this order. TIFF, CZI, ND2 or cellSens `.vsi`. |
| `--into PROJECT.tether` | *(required)* | The project to append to. The first movie creates it when it does not exist. |
| `--acceptor-movie PATH` | none | The acceptor movie of a [movie pair](#channel-layout-movie-pairs-and-the-reader). Give exactly one movie, the donor movie. Tether records both files, with their roles (note 1). |
| `--adapter NAME` | none | The reader that must open every movie. See [`tether extract`](#channel-layout-movie-pairs-and-the-reader). |
| `--donor-side {left,right}` | `left` | Which horizontal half is the donor channel. See [`tether extract`](#get-donor-side-right-and-read-the-donor-side-check). |
| `--channel-layout {side-by-side,top-bottom,rectangles}` | none | One [channel layout](#channel-layout-movie-pairs-and-the-reader) for every movie. None is the split that `--donor-side` gives. |
| `--layout-donor {left,right,top,bottom}` | the first half | With `side-by-side` or `top-bottom`: the donor half of every movie. |
| `--donor-rect Y1,X1,Y2,X2` | none | With `rectangles`: the donor rectangle of every movie. |
| `--acceptor-rect Y1,X1,Y2,X2` | none | With `rectangles`: the acceptor rectangle of every movie. |
| `--colocalization {partner-in-both,donor-anchored}` | `partner-in-both` | The [colocalization rule](#choose-the-colocalization-rule) of each extraction. |
| `--tmap PATH` | none | An imported Deep-LASI `.tmap`, applied to every movie. |
| `--map PATH` | none | A Tether `.npz` [map file](#reuse-a-map-file), applied to every movie. You cannot give it with `--tmap`. |
| `--optics TEXT` | none | With `--map`: the optics text of the movies, as for `tether extract`. |
| `--confirm-optics` | off | With `--map`: use the map although its optics text differs. |
| `--tdat PATH` | none | A Deep-LASI `.tdat` detection configuration, applied to every movie. See [the rule](#detection-settings-pick-one-source). |
| `--profile PATH` | none | Read every extraction option from an [extraction profile](#extraction-profiles). You cannot give it with `--donor-side`, `--colocalization` or a layout option. |
| `--frame-steps STEPS` | the map's default | One value of [frame steps](#frame-steps-turn-the-frame-before-the-split) for every movie. |
| `--map-frame-steps STEPS` | none | With `--tmap`: the default frame steps of the `.tmap`. |
| `--frame-time SECONDS` | none | The frame time of each movie whose file records none (note 2). |
| `--json` | off | Print the result as JSON instead of text. |

**Notes**

1. The two sources of a pair have the role `movie`, and their `pair_role` is `donor` or
   `acceptor`. A pair takes no `--donor-side` and no layout, because each file is one whole
   channel.
2. Tether records the value with the origin `user`, and it is **not verified**. Verify it with
   a separate [`tether metadata --confirm-frame-time`](#tether-metadata) call. A movie whose file
   records a frame time keeps it, and the output says so in a `note:` line. So does a movie that
   another writer gave a frame time while the import waited for the lock.
3. A request cannot start for these reasons:
    - no movie,
    - `--acceptor-movie` with more than one movie,
    - a `--frame-time` that is not a finite number above zero,
    - an extraction option or frame steps that do not read,
    - a `--profile` that cannot be used, or a detection choice beside `--tdat`.

Each movie goes in on its own. A movie that cannot be appended leaves the project as it was, and
Tether goes on with the next one. An `--into` file that is not a project fails each movie with a
`Not imported` line, and Tether does not change the file. Tether refuses the file before it takes
the lock of the project, so it leaves no lock file beside it.

Tether knows a movie by its content, as `tether batch --into` does. A movie whose content is already in the project is skipped and not appended again. Its
output line starts with `Skipped`, and its records are still printed. So the same command run
again, or a resumed [recipe](#tether-run), finishes. A movie that went in stays in the report
when one of its records cannot be read back afterwards, and its `note:` line says which. Every
movie must use the aperture window, the radii and the
background window of the first movie of the project.

Tether checks for the movie again once it holds the lock of the project. So a movie that another
writer adds meanwhile is skipped too.

Tether reports two results of each extraction, as `tether extract` does. The first is the
advisory [donor-side check](#get-donor-side-right-and-read-the-donor-side-check). The second is
the registration RMS, which Tether compares with its gate. A skipped movie was not extracted, so it
has neither result.

Each problem gives a `warning:` line on stderr that names the movie. A movie whose halves look
swapped gives the remedy. For a movie pair, the remedy is to extract the pair again with the two
files exchanged. A registration over its gate names the RMS and the gate, and its molecules are
tagged `low-confidence-registration`. The warnings go to stderr with `--json` too, and they do not
change the exit code. Any other verdict of the check is a `donor side:` line in the report.

A rerun with the remedy does not take the swapped movie out of the project, because no command
removes a movie. The exchanged pair is another movie, so Tether appends it beside the swapped
one. A movie of one file has the same content with either `--donor-side`, so Tether skips it. For
a project without the swapped movie, import into a new project.

Some file names hold a character that cannot be printed, such as a line break or a terminal
control sequence. Tether shows such a name escaped in the report and in these warnings, as
`tether batch` shows the name of a recorded movie. A line break shows as `\n`, and the escape
character shows as `\x1b`. So the name cannot split one of those lines in two or act on the
terminal. A printable name is shown as it is. JSON already escapes the names in the `--json`
output.

`tether import` only extracts. It does not correct or idealize. Each append marks the correction
and the idealization of the project unfinished. So a later `tether batch --into` over the project
runs them again over every movie.

The exit codes are these:

- `0`: every movie is in the project, appended now or skipped.
- `1`: at least one movie was not appended, or `--adapter` names no reader. A movie that the
  `--adapter` reader does not open is one that was not appended. A
  recipe step that runs `import` then fails, so `tether run --resume` runs it again.
- `2`: bad arguments, or a request that cannot start. Exit code `2` reads no movie and writes
  nothing (note 3).

### Example — two movies, then a movie pair, into one project

```bash
tether import day1/movie_010.tif day1/movie_011.tif --into experiment.tether --frame-time 0.1
tether import cam1/movie_020.tif --acceptor-movie cam2/movie_020.tif --into experiment.tether
```

The first command creates the project and prints one block for each movie:

```text
Imported movie_010.tif -> experiment.tether as movie mov-838cd2ef-b611-4013-98f1-6ac316e95947 (148 molecule(s); created the project)
  source movie:mov-838cd2ef-b611-4013-98f1-6ac316e95947: movie, movie_010.tif, 52428800 bytes, reader unknown, checksum not calculated, path day1/movie_010.tif
  frame time: 0.1 s, from you, not verified
```

A pair prints two `source` lines, one `donor` and one `acceptor`, each with its checksum. The
registry may hold no row of its own yet for a single movie. Its record is then made from the
`/movies` row of the movie, and its reader and checksum read `unknown` and `not calculated`.

With `--json`, the output is one object with three keys:

- `project` is the project.
- `imported` has one entry for each movie in the project. It holds `movie`, `movie_id`,
  `n_molecules`, `created_project`, `skipped`, `sources`, `frame_time`, `note`,
  `donor_side_check` and `registration`. A skipped movie has `n_molecules` `0`, and its
  `donor_side_check` and `registration` are `null`. `frame_time` holds `seconds`, `origin`
  and `verified`.
- `failed` has one `{"movie", "error"}` entry for each movie that was not appended.

The `donor_side_check` of an entry holds its `verdict` and `swapped`. Its `verdict` is
`consistent`, `swapped`, `mixed`, `insufficient` or `not-run`. It also holds the counts
`n_molecules`, `n_consistent`, `n_swapped`, `n_together` and `n_events`. The thresholds of the
check, its `reason` and its `text` follow, and the `text` is the sentence of the report. It is
`null` when the extraction ran no check.

The `registration` of an entry holds `rms_residual` and `rms_gate` in pixels and
`n_control_points`. Its `low_confidence` is `true` when the RMS is over the gate. The
`rms_residual` is `null` when the RMS is unknown, as for a `.tmap` with no control points. The
`rms_gate` is `null` when the gate of a map file is not a finite number.

Each entry of `sources` holds `pair_role` and the fields of the registry record. These are
`source_id`, `relative_path`, `original_name`, `file_size`, `sha256`, `adapter`,
`adapter_version`, `role`, `acquisition`, `movie_id`, `derived_from`, `recipe`, `created_utc` and
`stored`. `stored` is `false` for a record made from a `/movies` row.

## `tether map create`

Make a channel map file from a bead-slide video or from one bead image. Later movies can then be
extracted with it (`tether extract --map`), and each one does not fit its own registration.

Tether detects, pairs and fits the beads of both halves with the stages of a native extraction.
It saves the map as one `.npz` file with three records:

- its source identifier, the sha256 of the bead file,
- its projection settings,
- its quality record.

The mapping page of the application runs the same command. Open it with **Calibration → Make
channel map…** in the Prepare section
([how to use it](how-to/extract-traces.md#make-a-channel-map-in-the-application)).

It also writes the map's report beside the map: `NAME.json` and `NAME.png` for `NAME.npz`. The
report is the evidence of an acceptance of the map (`--accept`, and the
[`map.accept` step](#tether-approve) of a recipe).

```text
tether map create [-h] -o OUTPUT [--overwrite] [--frames START STOP]
                  [--projection {max,mean}]
                  [--donor-side {left,right,top,bottom}]
                  [--detection-mode {wavelet,intensity,bandpass,zmw}]
                  [--detection-threshold FRAC] [--remove-pair X,Y]
                  [--rms-gate RMS_GATE] [--optics TEXT] [--pixel-size UM]
                  [--frame-steps STEPS] [--accept PROJECT] [--by NAME]
                  source
```

| Argument | Default | Meaning |
|---|---|---|
| `source` | required | A bead TIFF: one image, or a video of frames. |
| `-o`, `--output OUTPUT` | required | The `.npz` map file to write. The name must end in `.npz`. |
| `--overwrite` | off | Replace an existing map file, only with a complete one, and its report, under one writer lock. Tether refuses while another `tether map create` holds the writer lock of the map file. |
| `--frames START STOP` | every frame | For a video: the 0-based, half-open range of frames to project. |
| `--projection {max,mean}` | `max` | For a video: how Tether reduces the frames to one image. |
| `--donor-side {left,right,top,bottom}` | `left` | Which half of the frame is the donor channel. `top` and `bottom` are for a frame whose channels lie one above the other. |
| `--detection-mode {wavelet,intensity,bandpass,zmw}` | `wavelet` | How Tether detects the beads. The methods are those of [`tether extract`](#tether-extract). |
| `--detection-threshold FRAC` | each mode's own — intensity `0.5`, bandpass `0.98`, zmw `0.5` | The detection threshold, as a fraction of the detection-image maximum, in `[0, 1)`. The `wavelet` mode ignores it. |
| `--remove-pair X,Y` | none | Leave this bead pair out of the fit. Give the option once for each pair. |
| `--rms-gate RMS_GATE` | `0.5` | The gate on the RMS residual of the registration, in pixels. |
| `--optics TEXT` | none | A text for the optics, such as the objective, the filters, the camera and the binning. The map keeps it, and [the reuse check](#reuse-a-map-file) compares it with the `--optics` of a later movie. |
| `--pixel-size UM` | not known | The camera pixel size in micrometres. The map keeps it, and Tether refuses a later movie with another pixel size. |
| `--frame-steps STEPS` | none | The default [frame steps](#frame-steps-turn-the-frame-before-the-split) of the map: how the frames it is made on relate to the movies it will be used with, such as `rotate 90`. A movie's own `--frame-steps` replace them. |
| `--accept PROJECT` | off | Accept the map in this `.tether` project, on the evidence of its report. |
| `--by NAME` | your login name | With `--accept`: the name of the person who accepts. |

```console
$ tether map create beads.tif -o beads.npz
Map -> beads.npz: RMS 0.214 px over 38 bead pair(s), 71% of the field covered
  map id: map:3f2a9c0d6e1b47a8b5c4d3e2f1a0b9c8
  report: beads.json and beads.png
$ tether extract movie.tif -o movie.tether --map beads.npz
```

A map over `--rms-gate` is still written, and the command exits `0` with a warning on stderr.
Tether flags the map low-confidence. It tags every molecule extracted with the map
`low-confidence-registration`.

The report holds what [`tether map show --json`](#tether-map-show) prints. It adds the name of the
map file and its sha256, and the name of the PNG and its sha256. So the JSON names the exact map
and PNG that it reports on. The PNG shows the bead image with the spots, the pairs and the residual
of each pair, drawn 20 times as long. Beside it is a histogram of the residuals, with the gate.

**Make a map of the mapping page again.** Give the settings that the page used. The report of that
map lists the pairs that a person removed under `quality.removed_pairs`. Each one is the position
of its donor spot, in pixels of the donor channel. Give each position to `--remove-pair`:

```sh
tether map create beads.tif -o again.npz --detection-mode intensity \
  --detection-threshold 0.4 --remove-pair 21.98,30.02
```

The option removes the nearest matched pair, at most 2 pixels away. When no pair is there, the
option changes nothing. Tether then writes the map and names the position on stderr. With
`--accept`, Tether also does not record the acceptance, and the command exits `1`.

**Accept the map.** A map that a person checked is *accepted*
([ADR-0102](adr/0102-a-batch-run-stops-at-an-approval-step-or-applies-a-recipe-policy.md)).
`--accept PROJECT` records the acceptance in that project. It is a `map.accept` approval, and its
subject is the map id. It has the same fields as `tether approve`: the person (`--by`, or your
login name), the time, and the sha256 of the report's JSON and PNG. `tether approve PROJECT
map.accept --subject MAP_ID --report NAME.json` records the same acceptance later.

In a recipe, the `map` step accepts the map only with a `map.accept` policy, and only when the
step names its `project`. A step with a `map.accept` policy and no `project` fails before it
reads the beads, because the policy would have nowhere to record its approval. The rule `rms-gate` accepts a map with an RMS residual at or below
`gate_px`. Above it, `otherwise` decides: `flag` accepts it, `fail` fails the step and `stop`
stops the run with [exit code `4`](#exit-code-4-a-person-must-approve-a-step). A step with no
policy stops after it wrote the map and its report.

When a person accepts the map, `tether run
RECIPE --resume` goes on with the map that is already there: it does not fit it again. Tether
takes that map only when the same request made it. The bead file, the frames, the settings, the
report and its PNG must all match it, or the step fails as `output exists`. A step with
`overwrite: true` fits the map again on a new run. A `--resume` of the attempt that stopped at
`map.accept` goes on with the map it stopped at. The map a person reviewed is not replaced.

The step stores its job in its `project`. **Save as recipe** keeps the step, and `tether approve`
of the map that a recipe stopped at records the sha256 and the version of that recipe.

The approval holds
only for the evidence that it recorded. If the report or the PNG changed since, the step fails.
A person then approves the map again. `flag`
accepts the map, but only the map's own `--rms-gate` decides whether its molecules are tagged
`low-confidence-registration`.

**Exit codes:**

- `0`: Tether wrote the map and its report, also when the map is over the gate.
- `1`: one line on stderr gives the reason. These are the reasons:
    - a bead file with too few beads in either half,
    - a bad frame range,
    - an output or a report that exists, without `--overwrite`,
    - an output whose writer lock another writer holds,
    - an output name without `.npz`,
    - a `--detection-threshold` outside `[0, 1)`,
    - a `--remove-pair` that is not a position,
    - with `--accept`, a `--remove-pair` with no matched pair at that position. Tether writes the
      map and its report, but does not record the acceptance,
    - a project that cannot record the acceptance.
- `2`: bad command-line arguments, or an `--accept` that Tether refuses before it reads the
  beads. These are the reasons:
    - a project that is not a file,
    - `--by` without `--accept`,
    - an empty name.

Without `--overwrite`, Tether saves the map as a hard link to a finished temporary file. A hard
link never replaces a file. Some file systems have no hard links, such as a FAT drive or some
network shares. There, Tether copies the map instead, under the writer lock of the map file. So a copy that fails removes
only its own file. Whenever Tether takes the writer lock, it leaves a `<file>.lock.guard` file
beside the map, as it does beside a project.

The map file has a `format_version`. This Tether reads version `4` and older. It refuses a map
file that a newer version of Tether wrote.

Version 2 makes the map a separate asset
([ADR-0146](adr/0146-the-map-file-is-a-separate-asset-and-reuse-checks-optics-not-the-date.md)).
Besides the transform and the channel geometry, it holds the map id and its origin: `beads`,
`tmap` or `native-fit`. It also holds the source ids of the files that made it and the channel
layout. Then come the quality record, the optics text, the pixel size, the time of the save and
the Tether version. A file of version 0 or 1 still reads. Its id is the sha256 of its bytes, and
it has no layout, optics text, pixel size or time.

Version 3 adds the default [frame steps](#frame-steps-turn-the-frame-before-the-split) of the
map, or none ([ADR-0157](adr/0157-frame-steps-run-on-the-whole-frame-before-the-split.md)). A
file of version 2 or older still reads, with no default.

Version 4 adds the pair flag, the array `movie_pair` ([ADR-0168](adr/0168-a-map-file-that-carries-the-pair-flag-is-format-4.md)). Tether writes
version 4 only for a map that it fitted on a movie pair with a
[channel recipe](#channel-recipes-turn-one-channel-after-the-split). Each other map stays version 3, so
a Tether that reads version 3 still uses it. That older Tether refuses a pair map of version 4.
It could not tell that map from the map of one camera frame.

The file holds only plain arrays and text.
Tether reads it with pickling switched off, so no stored Python object can run when a map loads.
[ADR-0128](adr/0128-the-map-file-carries-a-format-version-and-a-reader-refuses-a-newer-one.md)
records this version rule.

## `tether map check`

Check whether a map file may register a movie, before an extraction with it. Tether runs the
checks that `tether extract --map` runs. The frames of the movie, after their
[frame steps](#frame-steps-turn-the-frame-before-the-split), must hold the channel geometry of
the map. Then the [reuse check](#reuse-a-map-file) compares the pixel size of the movie, which
it reads from the movie file, with the map's. It also compares the optics text of the movie
(`--optics`) with the map's.

The check reads only the movie's metadata and frame size, never its frames. So an ND2 or CZI movie
is not copied to a temporary file. A movie that extraction does not read is refused, as extraction
refuses it.

A field that the map or the movie does not give is not compared, and the command lists it. The
movie gives no channel layout of its own, so the layout is never compared. The date of the map is
never compared.

```text
tether map check [-h] [--optics TEXT] [--confirm-optics] [--frame-steps STEPS]
                 map movie
```

| Argument | Default | Meaning |
|---|---|---|
| `map` | required | The `.npz` map file. |
| `movie` | required | The movie that the map would register. |
| `--optics TEXT` | none | The optics text of the movie, as `tether extract --optics` gives it. |
| `--confirm-optics` | off | Accept an optics text that differs from the map's, as `tether extract --confirm-optics` does. |
| `--frame-steps STEPS` | the map's | The frame steps of the movie, as `tether extract --frame-steps` gives them. Without it, Tether uses the default frame steps of the map, as an extraction does. |

```console
$ tether map check beads.npz movie.tif --optics "60x TIRF, Cy3/Cy5, EMCCD 1x1"
  not compared: channel layout, channel geometry
Map map:3f2a9c0d6e1b47a8b5c4d3e2f1a0b9c8 can register movie.tif
```

**Exit codes:**

- `0`: the map may register the movie.
- `1`: the map may not register the movie. One line on stderr names each difference. These
  are the differences:
    - frames that cannot hold the channel geometry of the map,
    - a map with no channel geometry,
    - a map made for a movie pair, which an extraction of one movie refuses,
    - another pixel size,
    - another optics text without `--confirm-optics`.
- `2`: bad command-line arguments or frame steps, or a map or a movie that Tether cannot read.

## `tether map show`

Print the record of a map file. These are its fields:

- the map id and its origin, and the source ids,
- the channel layout and geometry,
- the optics text, the pixel size and the frame steps,
- the quality record, the RMS residual and its gate, and the low-confidence verdict,
- the time of the save and the Tether version.

A value that the map does not give prints as `not known`. The text form leaves out the residual
of each bead pair. `--json` prints the whole record as one JSON object. A residual that is not a number,
such as that of a `.tmap` with no control points, is `null` there.

```text
tether map show [-h] [--json] map
```

| Argument | Default | Meaning |
|---|---|---|
| `map` | required | The `.npz` map file. |
| `--json` | off | Print the record as one JSON object. |

**Exit codes:**

- `0`: Tether printed the record.
- `2`: bad command-line arguments, or a file that is not a readable map.

## `tether run`

Run a recipe file. A recipe is a list of service requests, the same requests that
`tether extract`, `tether batch`, `tether idealize` and `tether map create` send
([service commands](#service-commands)). The application writes one with
**File → Save as recipe…**. The [recipe guide](how-to/run-a-recipe.md) shows a full recipe.

```text
tether run [-h] [--dry-run] [--resume] recipe
```

| Argument | Default | Meaning |
|---|---|---|
| `recipe` | required | The recipe file (`.json`). |
| `--dry-run` | off | Print the steps, the inputs of each step and each approval step, and change nothing. |
| `--resume` | off | Skip the completed steps at the start of the latest run, and continue from the first unfinished step. |

**How a run records its steps.** Each step runs through its service command, in order. It runs
as a job stored in the project that the step writes:

- the `output` of `extract`,
- the `project` of `reextract`, of `idealize`, of `idealize --each-condition` and of `map`, and of
  `return-leg` with `apply`,
- the `into` of `batch`.

The one part of the job names the recipe by the SHA-256 of its text, and the step by its number.
Tether also records progress in its per-user state, for the path and the contents of the recipe.
This includes the successful steps that write no single project, such as `map` without
`project`, `batch` without `into`, `hand-off` and `deeplasi-import`. The run stops at the first failed step. A count-only extraction records progress
in the recipe checkpoint, and does not change the named project. Nor does a `return-leg`
without `apply`, which only reads the project.

**How `--resume` continues.** A run without `--resume` starts a new checkpoint. `--resume` tries
the first unfinished step again. It then runs every later step again, because those steps can
depend on its results. When no step is complete, as for a changed recipe, `--resume` starts from
the first step.

**A step that finds a problem.** Some commands finish with a result that has a problem. Alone,
such a command says so on stderr and ends with its own exit code. As a step it ends as `failed`,
and the recipe stops there. After the line of the step, `tether run` prints the same lines on
stderr. These steps do this:

- `correct run`, when Tether withheld a factor of at least one molecule. The project keeps the
  corrections of the other molecules.
- `map check`, when the map cannot register the movie.
- `open-composition`, when a series cannot be drawn.
- `open-composition`, when the plot cannot be drawn in corrected E or with rates in s⁻¹, as it was
  saved.

```text
step 1/3 correct run: failed: corrections unavailable for cond-b: 2 molecule(s) stay at apparent E
tether correct run: corrections unavailable for cond-b: a factor was withheld, so those molecules stay at apparent E. Load a donor-only sample, or enter a manual α and γ with their source: tether correct override PROJECT CONDITION --gamma G --alpha A --source TEXT
```

Correct the cause, and then use `--resume`. It starts again at that step. You can also keep the
whole project at apparent E on purpose. Set the field `apparent_e_only` of the `correct run` step to
`true`. Then run the changed recipe from its start.

**A correction step that a person repaired.** A `correct run` step that failed can then never run
again, because the pass refuses a project with manual or approved factors. So `--resume` counts
the step as completed, and does not run the pass again, when all of these are true:

- no molecule is at apparent E because of a withheld factor, in any condition,
- the project records no correction failure,
- after that failed attempt, a person stored a manual α and γ
  ([`tether correct override`](#tether-correct-override)), approved the factors
  ([`tether correct approve`](#tether-correct-approve)) or applied the approved version
  ([`tether correct apply`](#tether-correct-apply)).

So a manual α and γ for one condition does not let the recipe go on while another condition has a
withheld factor. An approval alone does not correct the molecules that a withheld factor left at
apparent E. Apply the version first.

In each other case the step runs again. A run without `--resume` always runs the step. The output,
and the plan of `--dry-run`, name the record, its person and its time:

```text
step 1/3 correct run: skipped: not run again: the manual α and γ (source: 'calibration of 2026-11-30'), stored by curator at 2026-12-23T18:04:11.120394+00:00
```

A `deeplasi-import` step that is the first unfinished step keeps what its earlier attempt
imported. Tether keeps each reconstruction whose movie the project holds, and each analysis-only
project written from its own SMD or `.txt`. It imports only the other acquisitions, even with
`overwrite`. A project that holds none of the movies is refused or replaced as in a new run.

The run stops when a step defers a stage. If the step has a job, Tether stores the job as
`failed`. `--resume` runs that step again. So the checkpoint of the command can finish the
deferred stage before the next recipe step starts. Tether reads relative paths from the folder of
the recipe file.

**A step that fits each condition.** An `idealize --each-condition` step fails when one of its
conditions was not saved. The models that it saved stay in the project, so `--resume` finds their
names in use. Give the step `"on_existing": "replace"`. It then fits each condition again and
replaces only its own earlier fits.

**The warnings of a step.** A command can warn about its result, for example that the donor and
acceptor halves of a movie look swapped. After the line of the step, `tether run` prints on stderr
the warnings that the command prints alone, in the same words:

```text
step 1/1 import: done
warning: a.tif: registration RMS 0.812 px exceeds the 0.5 px gate (3 control points); molecules tagged 'low-confidence-registration'.
```

These steps have such warnings:

- `extract` and `import`: the registration is over its gate, or the halves look swapped.
- `batch`: a stage kept a movie with a flag, for example because its registration is over the gate.
  `tether batch` alone names the stage in its progress on stderr.
- `batch`: the halves of a movie look swapped. `tether batch` alone says it in its report on
  stdout.
- `deeplasi-import`: the warnings of each acquisition. The command alone says them in its report on
  stdout.
- `idealize --each-condition`: the movies of a condition have different frame times.
- `map`: the map is over its gate, or a removed pair is no pair of the fit.
- `map check`: the optics differ.
- `plot` and `open-composition`: the model was fitted again after the plot was saved. A `plot` step
  also gives the warnings of its figure, and names the files of an earlier figure that stay.

A warning does not change stdout or the exit code. A step that ends as `failed` prints its warnings
too, when its command gave a result. A skipped step prints none, and `--dry-run` prints none. If
stderr cannot take a line, the recipe goes on. The
[apparent-E warning](#the-apparent-e-warning) comes once in a run.

**Refused recipes.** Tether refuses a recipe before anything runs when it is not valid. These
make a recipe not valid:

- an unknown command, field or version,
- a value of the wrong type,
- a policy with a missing value,
- a **publish step**. A recipe can make and upload a deposit draft, but it can never publish.
- an `approve` step. A recipe approves only with a policy.
- a `finish-review`, `finish-curation` or `reopen-curation` step with no `policy` field. The
  field holds the text of the rule. A `plot` step with an `analysis_set` needs it too,
  and it needs the `project` field.
- a field that names an account secret.

**A recipe from a later version of Tether.** A request holds every field, even a field that holds
its default ([service commands](#service-commands)). So a recipe that a later version saved can
hold a field that an earlier version does not know. An extract step that Tether saves holds
`acceptor_movie` and `adapter`, and a reextract step holds `acceptor_movie`, even when the step
does not use them. Extract, reextract and batch steps also hold `donor_recipe` and
`acceptor_recipe`, the channel recipes.

An earlier version without those options refuses the recipe before anything runs. Its error
names the fields:

```text
tether run: step 1: unknown field(s) for 'extract': ['acceptor_movie', 'adapter']
```

An earlier version never reads such a recipe wrongly. Run a recipe with a version of Tether at
least as new as the one that saved it.

For a recipe that idealizes, select the sidecar interpreter on your computer with
`TETHER_SIDECAR_PYTHON`, or use the installed sidecar. A recipe cannot select the interpreter.

**Approval steps.** At a step that needs a person, a policy that the recipe names for the step
decides (ADR-0102). With no policy and no recorded approval, the run stops with exit code `4`. It
prints the command that approves the step and the command that continues the run.

Two commands reach an approval step: [`tether map create`](#tether-map-create) the step
`map.accept`, and [`tether scan select`](#tether-scan-select) the step `fit.select`. Tether refuses
a recipe with such a policy for another command, and it gives the reason.

At `fit.select`, a person must select one of the fits, and an approval alone selects none. So the
run prints a `tether scan select` command in place of `tether approve`, and the names of the
candidates. Write one of the names in the place of `CANDIDATE`.

**Exit codes:**

- `0`: every step ran, or `--dry-run` printed its plan.
- `1`: a step failed.
- `2`: Tether refused the recipe, and nothing ran.
- `3`: no step failed, but a stage was deferred, as for [`tether batch`](#tether-batch).
- `4`: the run stopped at a step that needs a person.

### Example — a run that stops at an approval step

```text
tether run: stopped at approval step 'gamma.approve' for 'KJG_231027': the recipe has no policy for it.
  evidence: runs/gamma-KJG_231027.json
  approve:  tether approve exp.tether gamma.approve --subject KJG_231027 --report runs/gamma-KJG_231027.json
  continue: tether run recipe.json --resume
```

You can copy each command and run it as printed. Tether puts a path or a subject that holds a
space in quotes. It uses double quotes for the Tether Command Prompt on Windows, and shell quotes
on macOS and Linux, for example `--subject 'condition 1'`. The command that `tether run` prints
when a step fails has the same quotes.

The message of a step and the plan of `--dry-run` show a character that cannot be printed as
text. For example, the escape character shows as `\x1b`. A command that `tether run` prints
keeps the character.

> **On Windows, run the printed commands in the Tether Command Prompt.** PowerShell reads quotes
> in a different way.

On Windows, Tether writes a `"` in a value as `""`, and a `%` as `^%` outside the quotes. For
example, it writes the subject `%USERNAME%` as `--subject ""^%"USERNAME"^%""`. The Tether Command
Prompt then gives Tether the value as it is, also when the value holds `&`, `|`, `<`, `>` or `^`.
It does not expand a `%NAME%` of the environment in the value.

## `tether approve`

Record that a person approved a step that needs a person, on the evidence of its report
([ADR-0102](adr/0102-a-batch-run-stops-at-an-approval-step-or-applies-a-recipe-policy.md)).

```text
tether approve [-h] --subject SUBJECT --report REPORT [--by NAME]
               project {map.accept,alpha.confirm,gamma.approve,fit.select}
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project to record the approval in. |
| `step` | required | The approval step: `map.accept`, `alpha.confirm`, `gamma.approve` or `fit.select`. |
| `--subject SUBJECT` | required | What is approved: the map, the condition or the analysis set. |
| `--report REPORT` | required | The report that is the evidence: a `.json` file. Tether also records each PNG beside it whose name starts with its stem. |
| `--by NAME` | your login name | The name of the person. The default is the operating-system login name, as for the `labeler` of a label written from the command line. The command line does not read the curator name set in the application. |

The approval is one row of `/settings/approvals`. The row holds the step and the subject,
`person` and the name, the SHA-256 of each report file, and the time. When `tether run` stopped
in this project, the row also names that recipe. `tether run RECIPE --resume` then goes on past
the step.

An approval of `fit.select` names no fit, so it selects none. Use
[`tether scan select`](#tether-scan-select) for that step.

For a subject that starts with a hyphen, write `--subject=SUBJECT`, for example `--subject=-FMN`.
If the subject also holds a space, put quotes around the whole word, for example
`"--subject=-FMN 1"`. The command that `tether run` prints has this form.

**Exit codes:**

- `0`: Tether recorded the approval.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused the approval before any write. The reasons are an unknown step, an empty
  subject, a report that is not a readable `.json` file and a project that cannot be opened.

### Example — approve γ for one condition

```console
$ tether approve exp.tether gamma.approve --subject KJG_231027 --report runs/gamma-KJG_231027.json --by "A. Curator"
exp.tether: gamma.approve for 'KJG_231027' approved by A. Curator
```

When `tether run` stopped at this step, a second line follows. It names the first 12 characters
of the SHA-256 of the recipe and tells you to continue with `--resume`.

## `tether finish-review`

Finish the review of a project in corrected E, as **Finish review** does in the application. The
command stores a review snapshot and moves the correction state from `CORRECTED_REVIEW` to
`ANALYSIS_READY`.

```text
tether finish-review [-h] [--by NAME] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project whose review is finished. |
| `--by NAME` | your login name | The name of the person who finished. The default is the operating-system login name, as for `tether approve`. |

The snapshot is one row of `/settings/review_snapshots`. It holds the applied correction
version, and who finished and when. It also holds one SHA-256 for each of three sets: the labels,
the analysis windows and the bleach boundaries. A recipe step must give the field `policy` in
place of `by`. The snapshot then records that rule, not a person.

A later edit of a label, a category or an analysis window returns the project to
`CORRECTED_REVIEW`. The snapshot stays stored, and you finish the review again.

**Exit codes:**

- `0`: Tether stored the snapshot.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write. The message says what is missing. The state is not
  `CORRECTED_REVIEW`, no correction version is applied, or a version the review depends on is
  stale. A correction pass run after the version was applied also refuses: apply a version again.

### Example — finish the review

```console
$ tether finish-review exp.tether --by "A. Curator"
exp.tether: review snapshot 1 of correction version 1 finished by A. Curator; the correction state is ANALYSIS_READY
```

## `tether calibration-changed`

Record that the calibration evidence changed, as **Mark stale** does in the application. The
command moves the correction state from `CORRECTED_REVIEW` to `CALIBRATION_STALE`. Run it after
you applied a correction version whose evidence is stale. It is the second step of the way back
in [Apply corrections](how-to/apply-corrections.md#if-the-panel-warns-that-the-version-has-stale-evidence).

```text
tether calibration-changed [-h] [--by NAME] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project whose calibration evidence changed. |
| `--by NAME` | your login name | The name of the person who sends the event. The default is the operating-system login name, as for `tether approve`. |

Tether allows the command only while a version that the review depends on is stale. That is
the case in which `tether finish-review` refuses. Other changes of the evidence send this event by
themselves. A recipe step cannot name this command, because only a person sends the event.

**Exit codes:**

- `0`: Tether stored the event.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write. The state is not `CORRECTED_REVIEW`, or no version
  that the review depends on is stale.

### Example — record the stale evidence

```console
$ tether calibration-changed exp.tether --by "A. Curator"
exp.tether: calibration evidence changes sent (factor_version '1' is stale (New trace generation: calibration evidence changes)); the correction state is CALIBRATION_STALE. Next: tether calculate-again
```

## `tether calculate-again`

Calculate the correction factors again, as **Calculate again** does in the application. The
command moves the correction state from `CALIBRATION_STALE` to `GAMMA_REVIEW`. Without a confirmed
bleedthrough factor for each condition, the state becomes `BLEEDTHROUGH_REQUIRED` instead.

```text
tether calculate-again [-h] [--by NAME] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project whose factors are calculated again. |
| `--by NAME` | your login name | The name of the person who sends the event. The default is the operating-system login name, as for `tether approve`. |

After this command, approve a new correction version and apply it in the application. A recipe
step cannot name this command, because only a person sends the event.

**Exit codes:**

- `0`: Tether stored the event.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write. The state is not `CALIBRATION_STALE`.

### Example — calculate the factors again

```console
$ tether calculate-again exp.tether --by "A. Curator"
exp.tether: the correction state is GAMMA_REVIEW (confirmed bleedthrough factors: KJG_231027 version 1)
```

## `tether correct`

Run the correction pass, and do the actions of the correction pages, without the application
window. The command has eight forms. Each form does what one control of the application does,
and it runs the same service code. So a form writes the same records as its control.
[Apply corrections](how-to/apply-corrections.md) gives the steps in the application.

| Form | What it does | Control in the application |
|---|---|---|
| [`tether correct run`](#tether-correct-run) | Runs the correction pass. | **Process → Run correction pass…** |
| [`tether correct show`](#tether-correct-show) | Prints the correction state, why each action is off, and the evidence of each page. It changes nothing. | the **Factor review** dock |
| [`tether correct report`](#tether-correct-report) | Writes the report of a review page: a JSON file and a PNG image. | **Save report…** |
| [`tether correct bleedthrough`](#tether-correct-bleedthrough) | Sets the bleedthrough factor α of a condition with its source, and confirms it. | **Confirm factor** |
| [`tether correct contributor`](#tether-correct-contributor) | Leaves a molecule out of γ with a reason, or takes it back. | **Exclude** and **Include** |
| [`tether correct override`](#tether-correct-override) | Applies a manual α and γ to a condition whose correction failed. | **Enter α and γ…** |
| [`tether correct approve`](#tether-correct-approve) | Approves the factors as a frozen correction version. | **Approve** |
| [`tether correct apply`](#tether-correct-apply) | Applies the approved correction version to the molecules. | **Apply version** |

These rules apply to all the forms:

- **A form that changes the project takes its writer lock.** If another writer holds the
  lock, the form stops with exit code `1` before it writes. A Tether window that has the
  project open is such a writer. So close the project in the application first.
  `tether correct report` does not change the project, so it does not take the writer lock.
- **A refused action writes nothing.** Each form checks the rule of its control before it
  writes. If the rule refuses, the form exits `2` and prints the reason. It is the reason that
  the control shows when you hold the pointer over it.
- **`tether correct show` prints every reason at once.** Run it first to see which actions
  are available now.
- **The report is the evidence of a decision.** `bleedthrough` and `approve` write the report of
  their page first, as **Confirm factor** and **Approve** do. If the write is then refused or
  fails, Tether removes that report again. But Tether keeps a report that a stored approval
  names, because that decision stands.
- **The evidence stays as it was recorded.** `tether correct report` never replaces a file that
  is the evidence of a stored approval.
- **A given report must name the same decision.** With `--report`, `bleedthrough` and `approve`
  take only a report of the same project, the same page and the same factors. Its
  `report_version` must be `2`. An approval that a project stored with an older report stays
  valid.
- **The reports go into one folder.** It is `<project>-reports` beside the project, for example
  `exp-reports` for `exp.tether`. Each file name holds the page and the UTC time.
- **A recipe can run two of the forms.** A step of a [recipe](#tether-run) can name
  `correct run` or `correct report`. The other five forms record a decision of a person, so a
  recipe step cannot name them. A `correct run` step fails when `tether correct run` exits `3` or
  `5`. When a person has corrected every condition with a withheld factor,
  [`tether run --resume`](#tether-run) goes on with the next step.

**Exit codes:** `tether correct run` has codes `3` and `5` of its own. Its codes are in
[its section](#tether-correct-run). The other forms exit `0`, `1` or `2`, with the meanings
that the [exit-code section](#exit-codes) gives.

## `tether correct run`

Run the correction pass, as **Process → Run correction pass…** does in the application.
The pass records the correction method of each molecule from the α and γ that it carries. It
does not estimate α or γ.

```text
tether correct run [-h] [--apparent-e-only] [--dry-run] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project to correct. |
| `--apparent-e-only` | off | Keep every molecule at apparent E on purpose, also where valid factors exist. This is not a failure. |
| `--dry-run` | off | Run the pass on a temporary copy of the project, print its result and write nothing. The exit code is the same. |

The pass is available only in some correction states. Before Tether stores the first α or γ,
the state is `APPARENT_REVIEW`, and Tether refuses the pass. Tether also refuses it after an
approval, because a new pass would change the corrected traces behind the approval. A project
that holds a manual α or γ refuses the pass too. Then use `tether correct override` again.

The first output line gives the counts of the pass and the correction state. Each further line
gives one condition, with its α and γ. The α has every digit, so
`tether correct bleedthrough --alpha` takes it as printed. A withheld factor prints `withheld`.
A condition without an id prints `(no condition)`.

**Exit codes:**

- `0`: every molecule carries a correction, or you gave `--apparent-e-only`, or the project has
  no molecule.
- `1`: the pass failed, for example because another writer holds the lock.
- `2`: Tether refused the pass before any write. The message says why.
- `3`: the pass ran, and a factor was withheld for at least one molecule. Those molecules stay at
  apparent E.
- `5`: the pass ran, and no molecule carries a correction. Corrections are unavailable for the
  whole project.

With `3` and `5`, one line on stderr names the conditions and the two ways out. Code `4` keeps
its one meaning in every command, so a total failure is `5`
([exit code 4](#exit-code-4-a-person-must-approve-a-step)).

### Example — run the pass

```console
$ tether correct run exp.tether
exp.tether: 12 molecules: 12 corrected, 0 manual, 0 at apparent E; the correction state is GAMMA_REVIEW
  KJG_231027: α 0.1, γ 1.199: 12 corrected, 0 manual, 0 at apparent E
```

### Example — no molecule has both factors

```console
$ tether correct run exp.tether
exp.tether: 4 molecules: 0 corrected, 0 manual, 4 at apparent E; the correction state is GAMMA_REVIEW
  KJG_231027: α withheld, γ 1.1: 0 corrected, 0 manual, 4 at apparent E
tether correct run: corrections unavailable for KJG_231027: a factor was withheld, so those molecules stay at apparent E. Load a donor-only sample, or enter a manual α and γ with their source: tether correct override PROJECT CONDITION --gamma G --alpha A --source TEXT
$ echo $?
5
```

## `tether correct show`

Print the correction state of a project, whether each action is available now, and the
evidence of the bleedthrough, gamma and blocked pages. The command only reads the project. It
takes no lock and changes nothing.

```text
tether correct show [-h] [--json] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project to read. |
| `--json` | off | Print one JSON object in place of the text. It holds the state, the reason of each action that is off, and the report of each page. |

The text names four actions: `run`, `override`, `approve` and `apply`. Each one is `available`,
or `off` with the reason. Then a line for each condition gives its α and its γ. The last lines
count the γ contributors and name each condition whose correction failed.

The JSON object has the keys `project`, `state` and `refusals`, and one key for each page:
`bleedthrough`, `gamma` and `blocked`. The value of a page is its report, as
`tether correct report` writes it. The `molecule_key` of each γ contributor is in the
`contributors` list of `gamma`.

**Exit codes:**

- `0`: Tether printed the state.
- `2`: the project cannot be read, or a later version of Tether wrote it with a newer schema
  version. The other forms refuse such a project too.

### Example — what is available now

```console
$ tether correct show exp.tether
exp.tether: the correction state is GAMMA_REVIEW
  run: available
  override: off: the project records no correction failure, so there is nothing to recover from
  approve: off: each condition needs a confirmed bleedthrough factor (missing or not confirmed: KJG_231027)
  apply: off: the correction state is GAMMA_REVIEW, and a version is applied in CALIBRATION_APPROVED
  KJG_231027: estimated α withheld; no factor
  KJG_231027: γ 1.199 from 12 molecules, 0 excluded
  γ contributors: 12 rows, 0 excluded
```

## `tether correct report`

Write the report of one review page, as **Save report…** does. The report is a JSON file and a
PNG image beside it, with the same stem. They are the same files that the page writes.

```text
tether correct report [-h] [-o JSON] [--condition CONDITION] [--alpha ALPHA]
                      [--source {donor-only-sample,estimated,literature,manual}]
                      [--reference REFERENCE]
                      project {bleedthrough,gamma,blocked}
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project to read. |
| `kind` | required | The page of the report: `bleedthrough`, `gamma` or `blocked`. |
| `-o JSON`, `--output JSON` | a new file in the reports folder | The `.json` file to write. The PNG image goes beside it. |
| `--condition CONDITION` | none | The `condition_id` of the factor that the report is the evidence of. Only for `bleedthrough`. |
| `--alpha ALPHA` | none | The bleedthrough factor α of that condition, from 0 to 0.3. |
| `--source {donor-only-sample,estimated,literature,manual}` | none | Where that α comes from. |
| `--reference REFERENCE` | none | The reference of that source. |

The command reads the project and writes no record into it. A report is evidence only when a
decision records it: give it to `bleedthrough --report` or `approve --report`.

Each report names its project and its decision:

- `project_identity` is a SHA-256 checksum of the movies of the project. A project with no movie
  uses its molecules. A renamed project and a copy keep the same checksum.
- `decision` holds the factors of the decision that the report is made for, or `null`. A gamma
  report holds the factors that `approve` would freeze now, or `null` while an approval is off. A
  bleedthrough report holds the factor that `--condition`, `--alpha`, `--source` and
  `--reference` give. Give all four together.

If `-o` names an existing file, the command replaces it. But Tether refuses if the JSON file or the
PNG image is the evidence of a stored approval. An approval stores the name and the SHA-256
checksum of each evidence file, not its folder. So Tether refuses for each file that has a stored
name and its checksum, in any folder. A hard link needs only the checksum, because it can have
another name. A file that has the name but other content is not evidence.

`tether correct bleedthrough` or `tether correct approve` can record a file while this command
runs. So Tether does not replace a file at that time: it waits for some seconds, and then it
stops with exit code `1`. Try again, or give a new name. For this, the three commands use a hidden
`.<file>.evidence.guard` file beside the project. Leave it there, as Tether uses it again. If you
cannot write in the folder of the project, this command makes new files and replaces none.

If you give `--report` a symbolic link, the approval stores the name of the file that the link
leads to. Tether refuses a given report with an image that is a symbolic link.

**Exit codes:**

- `0`: Tether wrote both files.
- `1`: a file could not be written, or Tether did not replace a file that another command can be
  recording at the same time.
- `2`: Tether refused before any write, for example because `-o` does not end in `.json`.
  Tether also refuses a JSON or PNG file that is the project itself or the evidence of a stored
  approval, by its path or by a link. An incomplete factor, or one that cannot be confirmed, is
  refused too.

### Example — save the gamma report

```console
$ tether correct report exp.tether gamma
exp.tether: wrote the gamma report exp-reports/gamma-20261211T021201395217Z.json and gamma-20261211T021201395217Z.png
```

### Example — write a report first, and confirm the factor with it

```console
$ tether correct report exp.tether bleedthrough -o alpha.json --condition KJG_231027 --alpha 0.1 --source donor-only-sample --reference donly.tether
exp.tether: wrote the bleedthrough report alpha.json and alpha.png
$ tether correct bleedthrough exp.tether KJG_231027 --alpha 0.1 --source donor-only-sample --reference donly.tether --report alpha.json --by "A. Curator"
exp.tether: bleedthrough factor of KJG_231027, version 1: α 0.1, donor-only-sample, confirmed by A. Curator; the correction state is GAMMA_REVIEW
  evidence: alpha.json
```

## `tether correct bleedthrough`

Set the bleedthrough factor α of one condition with its source and reference, and confirm it,
as **Confirm factor** does. The confirmation is an `alpha.confirm` approval. It records the
bleedthrough report as its evidence.

```text
tether correct bleedthrough [-h] --alpha ALPHA --source
                            {donor-only-sample,estimated,literature,manual}
                            [--reference REFERENCE] [--report JSON]
                            [--no-confirm] [--by NAME]
                            project condition
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project of the condition. |
| `condition` | required | The `condition_id` of the condition. Give `''` for the molecules that have none. |
| `--alpha ALPHA` | required | The bleedthrough factor α, from 0 to 0.3. |
| `--source {donor-only-sample,estimated,literature,manual}` | required | Where α comes from. |
| `--reference REFERENCE` | none | The reference of the source, for example the donor-only project. A confirmation needs it. |
| `--report JSON` | a new bleedthrough report | The report that is the evidence. It must be a [bleedthrough report](#tether-correct-report) of this project that names this factor. Without it, Tether writes the report first. |
| `--no-confirm` | off | Store the value with no confirmation. A value, source and reference equal to the latest version store nothing. |
| `--by NAME` | your login name | The name of the person who confirms. The default is the operating-system login name, as for `tether approve`. |

Tether keeps each version of the factor of a condition. Once each condition has a confirmed
factor, the correction state moves from `BLEEDTHROUGH_REQUIRED` to `GAMMA_REVIEW`. Until then,
the output names the conditions that still miss one.

Confirm the α that the molecules of the condition carry. `tether correct approve` refuses while
a confirmed α differs from the α of its molecules.

If the latest version has the same α, source and reference and is confirmed, the command stores
nothing and writes no report. The output says so, and names the evidence files of the stored
confirmation. Tether ignores `--report` then.

An approval freezes the factors. In `CALIBRATION_APPROVED`, Tether refuses a change of a factor
before it writes a report. Apply the version first with `tether correct apply`.

**Exit codes:**

- `0`: Tether stored the factor, or the factor had these values already.
- `1`: the write failed, for example because the project is locked or no molecule has the
  condition.
- `2`: Tether refused before any write. The reasons are an α outside the range, a source with no
  reference and a project that cannot be opened. A change of a frozen factor is refused too. So
  is a `--report` of another project, page or factor, or of an earlier report version.

### Example — confirm α from a donor-only sample

```console
$ tether correct bleedthrough exp.tether KJG_231027 --alpha 0.1 --source donor-only-sample --reference donly.tether --by "A. Curator"
exp.tether: bleedthrough factor of KJG_231027, version 1: α 0.1, donor-only-sample, confirmed by A. Curator; the correction state is GAMMA_REVIEW
  evidence: exp-reports/bleedthrough-20261211T021201886204Z.json
```

## `tether correct contributor`

Leave the bleach step of one molecule out of γ with a reason, or take it back. **Exclude** and
**Include** on the gamma page do the same. Tether then computes the γ estimate of each condition
again.

```text
tether correct contributor [-h] (--exclude REASON | --include)
                           [--by NAME]
                           project molecule
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project of the molecule. |
| `molecule` | required | The `molecule_key` of the γ contributor. The JSON form of `tether correct show` gives it. |
| `--exclude REASON` | required, or `--include` | Leave the step out of γ, for this reason. The reason must not be empty. |
| `--include` | off | Take the step back into γ. |
| `--by NAME` | your login name | The name of the person who decides. The default is the operating-system login name, as for `tether approve`. |

Tether stores the choice by molecule key. Two rows of the gamma table can share a key. The
choice then holds for both, and the output names the number of rows. Too many exclusions
withhold γ, and the project moves to `CALIBRATION_BLOCKED`.

An `--include` that makes γ valid again moves the project back to `GAMMA_REVIEW`. If Tether stored
the choice but that move failed, give the same `--include` again. Tether then only makes the move,
and the output says so.

**Exit codes:**

- `0`: Tether stored the choice.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write. The key is not a row of the gamma table, or the gate of
  the estimator excludes it. Or the contributor is already in that state, or the reason is empty.

### Example — leave out a molecule with two bleach steps

```console
$ tether correct contributor exp.tether e3a092a2734a94583257c5b1d1e7f9b529149f83bdc7f68cf08a842b357d3e54 --exclude "two bleach steps" --by "A. Curator"
exp.tether: γ contributor e3a092a2734a94583257c5b1d1e7f9b529149f83bdc7f68cf08a842b357d3e54 excluded; the estimate is computed again; the correction state is GAMMA_REVIEW
```

## `tether correct override`

Apply a manual α and γ with their source to one condition whose correction failed, as
**Enter α and γ…** does. The molecules of that condition are then marked `manual`.

```text
tether correct override [-h] --gamma GAMMA [--alpha ALPHA] --source
                        SOURCE
                        project condition
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project of the condition. |
| `condition` | required | The `condition_id` of a condition whose correction failed. |
| `--gamma GAMMA` | required | The manual γ. It must be a finite number above 0. |
| `--alpha ALPHA` | the α of each molecule | The manual α. Leave it out only when each molecule of the condition already has one. |
| `--source SOURCE` | required | Where the values come from, for example the sample or the calibration. |

The command offers only a condition that stays at apparent E for want of a factor. In the
correction state `BLEEDTHROUGH_REQUIRED`, `--alpha` is required even then. The project records
the values, their source and your user name with its correction state. Then the command prints
the result of the pass, as `tether correct run` does. While another condition has still failed, a
line on stderr names it. The exit code stays `0`.

To replace the factors of a condition that did not fail, use the script of
[Apply corrections, step 3](how-to/apply-corrections.md#3-if-a-factor-was-withheld-or-you-measured-it-elsewhere).

**Exit codes:**

- `0`: Tether applied the values.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write. The message says why, for example that the condition did
  not fail.

### Example — enter α and γ from a calibration

```console
$ tether correct override exp.tether KJG_231027 --gamma 1.2 --alpha 0.1 --source "calibration of 2026-11-30"
exp.tether: 4 molecules: 0 corrected, 4 manual, 0 at apparent E; the correction state is GAMMA_REVIEW
  KJG_231027: α 0.1, γ 1.2: 0 corrected, 4 manual, 0 at apparent E
```

## `tether correct approve`

Approve the factors as a frozen correction version, as **Approve** does. The correction state
moves from `GAMMA_REVIEW` to `CALIBRATION_APPROVED`. Each condition records a `gamma.approve`
approval with the gamma report as its evidence.

```text
tether correct approve [-h] [--report JSON] [--by NAME] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project to approve. |
| `--report JSON` | a new gamma report | The report that is the evidence. It must be a [gamma report](#tether-correct-report) of this project that names the factors as they are now. Without it, Tether writes the report first. |
| `--by NAME` | your login name | The name of the person who approves. The default is the operating-system login name, as for `tether approve`. |

An approval needs a confirmed α and a valid γ for each condition. The message of a refusal
names what is missing. After the approval, apply the version with `tether correct apply`.

**Exit codes:**

- `0`: Tether stored the correction version.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write. The message says what is missing. Or `--report` is of
  another project, page or factors, or of an earlier report version.

### Example — approve the factors

```console
$ tether correct approve exp.tether --by "A. Curator"
exp.tether: approved the correction factors as version 1 (evidence exp-reports/gamma-20261211T021202000665Z.json); the correction state is CALIBRATION_APPROVED. Next: tether correct apply
```

## `tether correct apply`

Apply the approved correction version, as **Apply version** does. The command writes the frozen
α and γ of the version to the molecules. The correction state moves from
`CALIBRATION_APPROVED` to `CORRECTED_REVIEW`.

```text
tether correct apply [-h] [--expected-version N] [--by NAME] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project to correct. |
| `--expected-version N` | the approved version | Refuse unless `N` is the approved version. A script can use it to apply only the version that it expects. |
| `--by NAME` | your login name | The name of the person who applies. The default is the operating-system login name, as for `tether approve`. |

A molecule added after the approval is not in the version. It stays at apparent E, and the
output counts it. Then review the traces in corrected E, and finish the review with
[`tether finish-review`](#tether-finish-review).

**Exit codes:**

- `0`: Tether applied the version.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write. The state is not `CALIBRATION_APPROVED`, or `N` is not
  the approved version.

### Example — apply version 1

```console
$ tether correct apply exp.tether --expected-version 1 --by "A. Curator"
exp.tether: correction version 1 applied: 12 corrected, 0 manual, 0 at apparent E (0 not in the version); the correction state is CORRECTED_REVIEW
```

## `tether save-composition`

Write a plot composition to a file: the plot, the project it reads, the series in drawing order
and the plot parameters. The file holds no trace data. *Save composition…* in the Analyze section
of the application runs the same service command. [Read a plot](how-to/analyze.md) describes the
plot builder.

```text
tether save-composition [-h] --project PROJECT --plot PLOT --series SPEC [--model MODEL]
                        [--state NAME=K] [--efficiency {apparent,corrected}]
                        [--rate-unit {s,frame}] [--force]
                        path
```

| Argument | Default | Meaning |
|---|---|---|
| `path` | required | The composition file to write, a `.json` file. |
| `--project PROJECT` | required | The `.tether` project that the plot reads. |
| `--plot PLOT` | required | The plot: the name of a population function, such as `population_dwell_times`. |
| `--series SPEC` | required | A series. Give it once for each series, in drawing order (note 1). |
| `--model MODEL` | none | The idealization model that a model-derived plot reads. The file also keeps the number of states and the time of its fit. |
| `--state NAME=K` | none | A state option of the plot: `state`, `init_state` or `final_state`. Give it once for each option. |
| `--efficiency {apparent,corrected}` | `apparent` | The FRET efficiency that a FRET-efficiency histogram is drawn in (note 3). |
| `--rate-unit {s,frame}` | s⁻¹ where the frame time is verified, else per frame | The unit of the rates of `population_dwell_times` (note 4). |
| `--force` | off | Replace a file that exists (note 2). |

1. A `SPEC` is `all`, for every molecule of the project, or a preset: `condition=VALUE`,
   `movie=VALUE` or `source_file=VALUE`. Tether freezes the molecules of a preset when the command
   runs. A later change of the project does not change which molecules the file names. A series
   leaves its stale fits out of a model-derived plot. Put `stale:` before the `SPEC`, such as
   `stale:all`, to include them. The file keeps the choice for each series.
2. `--force` replaces a plot composition or an empty file, such as one that a killed save left.
   It never replaces an empty file that another save is still writing: that save holds a lock on
   it, and the forced save is refused. On Windows, and on a file system with no file locks,
   there is no such lock to check.
3. Only `population_apparent_e_histogram` and `population_apparent_e_histogram_ci` can be
   drawn in corrected E. Any other plot given `corrected` is refused. The file keeps the
   choice, and *Corrected E* in the Analyze section sets it.
4. `s` gives rates in s⁻¹ and times in seconds. `frame` gives rates per frame and times in
   frames. Tether refuses `s` when a movie of the plot has no
   [verified frame time](#tether-metadata), or when its movies have different frame times. The
   message is the one that the Analyze section shows. Without the option, the file states no
   unit. *Rates in s⁻¹* in the Analyze section sets it.

The saved file has the mode of any new file under your umask, such as 0644 under umask 022 and
0600 under umask 077.

The text output and the errors show a character that cannot be printed as text. For example, a
line break shows as `\n` and the escape character as `\x1b`. The file keeps each name as it is.

**Exit codes:**

- `0`: Tether wrote the file.
- `1`: the write failed.
- `2`: Tether refused before any write. The file exists and `--force` is not given, or the
  project cannot be found. Or the plot, a preset value or a state option is unknown to the plot.
  Or `--rate-unit s` is not available. Or two series have one name. Tether never replaces the
  project, or a file that is neither a plot composition nor empty, also with `--force`. Or, with
  `--force`, the file is empty and another save is still writing it, or it is empty and Tether
  cannot open it to check.

### Example — save a dwell-time plot of every molecule

```console
$ tether save-composition dwell.json --project exp.tether --plot population_dwell_times --series all --model vbconhmm --state state=1
dwell.json: population_dwell_times over All molecules
```

## `tether open-composition`

Read a plot composition file. Print its plot, its project, its parameters and its layer list, and
name each series whose project or molecules cannot be found. *Open composition…* in the
application runs the same service command.

```text
tether open-composition [-h] path
```

| Argument | Default | Meaning |
|---|---|---|
| `path` | required | The composition file to read. |

Tether prints `stale fits included` beside each series that includes its stale fits. A file of
format version 1 keeps no such choice, so each of its series leaves its stale fits out.

Tether prints `efficiency: corrected E` for a histogram saved in corrected E. A file of format
version 1 or 2 keeps no such choice, so it opens in apparent E. Tether reads the correction state
of the project for a file saved in corrected E. When that state does not allow corrected E,
stderr says why, and the application refuses to open the file.

Tether prints `rates: in s^-1` or `rates: per frame` for a file that states the unit of its rates.
When the file states s⁻¹ and it is not available now, stderr says why, and the application refuses
to open the file.

Tether prints `rejected molecules: included` for a file that draws rejected molecules too. The
application saves such a file while **Leave rejected molecules out of analysis** is off. A file of
format version 1 to 6 keeps no such choice, so it opens with rejected molecules left out.

A file of a model-derived plot names the fit that the plot was drawn with, from format version 8.
When the project now holds another fit under that model name, Tether prints a warning on stderr
that names the fit of the file. A plot of the file can then differ from the one that was saved.
The application says the same when it opens the file. The exit code does not change.

A file of format version 10 has a model for each series. Tether then prints the model and the
state beside each series, and the warning names the series.

Tether checks each series against the project. A series is missing when its project cannot be
found or when a molecule that it names is not in the project. The application leaves a missing
series out of the layer list and never draws it.

The text output and the errors show a character that cannot be printed as text. For example, a
line break shows as `\n` and the escape character as `\x1b`. So a name in a file from another
person cannot act on the terminal.

**Exit codes:**

- `0`: Tether read the file, and every series can be drawn.
- `1`: Tether read the file, and at least one series cannot be drawn. stderr names each one and
  what is missing. Or the file is saved in corrected E, and the correction state does not allow
  it now. Or the file states rates in s⁻¹, and they are not available now.
- `2`: Tether refused the file. It cannot be read, it is not a plot composition, or it is of a
  format version that this Tether does not read.

## `tether plot`

Draw a saved plot composition, and write the figure and its provenance file. The composition comes
from *Save composition…* in the Analyze section, or from
[`tether save-composition`](#tether-save-composition). The figure is the one that *Export figure…*
writes for the same composition, with the same data and the same provenance. The command needs no
display.

```text
tether plot [-h] -o FILE [--format {pdf,svg,png}] [--data-csv] [--set SET] [--set-version N]
            [--by NAME] [--force]
            composition [project]
```

| Argument | Default | Meaning |
|---|---|---|
| `composition` | required | The composition file to draw. |
| `project` | the project of the file | The `.tether` project to draw in place of the one that the file names (note 1). |
| `-o FILE`, `--output FILE` | required | The figure file to write. Its ending, `.pdf`, `.svg` or `.png`, is the format. |
| `--format {pdf,svg,png}` | the ending of the output | A format to write, for an output name with no such ending. Give it once for each format. |
| `--data-csv` | off | Also write the [numbers behind the figure](reference/exports.md#the-numbers-behind-a-figure) as CSV files. `--set` always writes them. |
| `--set SET` | none | Draw a frozen version of this analysis set of the project, given by its name or its id (notes 2 and 3). |
| `--set-version N` | the latest | With `--set`: the version of the set. |
| `--by NAME` | your login name | With `--set`: the name of the person who saves the result. The default is the operating-system login name, as for `tether approve`. |
| `--force` | off | Replace files that exist. |

1. **Another project.** To draw one composition for several projects, run the command once for
   each. A series of every molecule is then every molecule of that project. A series of a
   preset, such as `condition=WT`, is that condition of that project now. Some series are only a
   list of molecules, such as a part of a plot. No filter can select them in another project, so
   Tether refuses the composition.
2. **An analysis set.** The series of every molecule becomes the whole version. Another series
   becomes the series of the version that has the name of its selection, such as a condition. When
   there is none, it becomes the one that has its own name. A version that an earlier Tether froze
   can have two series with that label. Tether then draws neither: freeze the set again. The project
   must own the set. The command also stores a
   [result snapshot](reference/exports.md#a-figure-with-its-result-snapshot) in the project, so it
   needs the writer lock. Without `--set`, the command writes nothing to the project.
3. **A set with molecules of several projects.** A figure
   [reads one project](reference/exports.md#a-figure-of-a-set-reads-one-project), so the molecules
   of the other projects are not in it. For each series that leaves some out, a warning gives their
   number. A series with no molecule in the drawn project is an error, and Tether writes nothing.

The command follows the rules of the Analyze section:

- A model-derived plot leaves out the fits that are stale, unless the series includes them.
- The frame time comes from the movies. A plot with a time axis is refused when its movies have
  different frame times. So is the transition-probability histogram, because its probabilities are
  [per frame](how-to/analyze.md#transition-probabilities-are-per-frame).
- After [`tether finish-curation`](#tether-finish-curation), a series follows its choice for the
  undecided molecules.
- The rejected molecules are drawn only when the composition was saved with *Leave rejected
  molecules out of analysis* off. Without them, a plot that reads a model is refused when a
  series has no molecule left. The message names the series.

There are two differences, because no person sees what a script draws:

- When a project cannot give a series, the application leaves the series out and says so. The
  command writes no figure.
- When each series has its own model, a model that was fitted again can lack a state of the file.
  The application then draws the first states and says so. The command writes no figure and names
  the state.

Tether prints each file that it wrote, and one line for each series. That line has the number of
molecules read, the stale fits and the frame time. When each series has its own model, it also has
the model, its states and the molecules that have no fit in it. Warnings go to stderr. All the files are
written, or none.

When the project now holds another fit of the model than the file names, a warning names the fit
of the file, as [`tether open-composition`](#tether-open-composition) does. The figure can then
differ from the one that was saved. The exit code does not change. There is no such warning when
you draw another project, because a fit of one project says nothing about another.

**Use a new name for each figure.** With `--force`, the command replaces only the files that it
writes, and one of them is always the provenance file. It deletes nothing. A figure in another
format, or a CSV file of the earlier figure, stays.

The new provenance file does not describe the files that stay, although such a CSV file still
names it. Tether names these files in a warning. To keep the files of each figure together, give
each figure its own name.

**Exit codes:**

- `0`: Tether wrote the files.
- `1`: the plot cannot be drawn, or a file cannot be written. The message gives the reason. For
  example, a series cannot be found, or the movies have different frame times. With `--set`, the
  project is locked, or its data are not those of the version.
- `2`: Tether refused before any write. The file is not a composition, or the project cannot be
  found. Or a file exists and `--force` is not given. Or the output gives no format. Or the
  analysis set has no such version or series, or the version has two series with that label.

### Example — draw one composition for two projects

```console
$ tether plot dwell.json -o day1.pdf
Wrote day1.pdf
Wrote day1.provenance.json
  population_dwell_times of /data/day1.tether
  series All molecules: 212 molecule(s) read, 0.1 s per frame
$ tether plot dwell.json /data/day2.tether -o day2.pdf
Wrote day2.pdf
Wrote day2.provenance.json
  population_dwell_times of /data/day2.tether
  series All molecules: 187 molecule(s) read, 0.1 s per frame
```

## `tether hand-off`

Write the molecules of a project to an SMD file that the standalone tMAVEN window opens. The file
holds the intensity traces of each molecule, its analysis window and its class. **Process → Hand
to tMAVEN…** in the application runs the same function. Tether reads the project and changes
nothing in it.

```text
tether hand-off [-h] -o SMD [--molecule KEY] [--overwrite] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project to hand off. |
| `-o SMD`, `--output SMD` | required | The SMD file to write, an `.hdf5` file. |
| `--molecule KEY` | every molecule | A `molecule_key` to hand off. Give it once for each molecule, in the order of the rows of the file. |
| `--overwrite` | off | Write into an SMD file that exists. Tether replaces its `dataset` group. |

The SMD file holds the corrected intensities, which are the background-subtracted traces. The class
of each molecule is the number of its category on the list of its condition. A category that is
not on that list goes out as class `0`, and Tether counts these molecules in its output.

**Exit codes:**

- `0`: Tether wrote the file.
- `1`: the write failed.
- `2`: Tether refused, and the file you named is as it was. The project cannot be found or does not open as a
  project, or the file exists and `--overwrite` is not given. Or the file is a `.tether` project
  or a symbolic link, even with `--overwrite`. Or a `molecule_key` is not in the project, or the
  project has no molecules. Or a file appeared at the name, or the file there changed, while
  Tether wrote. Tether leaves that file as it is.

Tether writes the SMD file in the same folder under a temporary name, then gives it the name you
chose. Just before that, it checks that the name still holds what it held at the start.

### Example — hand off a project

```console
$ tether hand-off exp.tether -o exp-tmaven.hdf5
exp-tmaven.hdf5: 212 molecule(s) of exp.tether, corrected intensities
```

## `tether return-leg`

Read the SMD file that standalone tMAVEN saved, and match each returning trace to its molecule by
its intensities. Print each change of an analysis window and of a class, and the returning model.
With `--apply`, write the changes that you name. **Process → Import return leg…** in the
application runs the same functions. There, you accept each change in a prompt.

```text
tether return-leg [-h] [--model MODEL] [--model-name NAME] [--apply] [--windows ID]
                  [--classes ID] [--idealization]
                  project smd
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project that the molecules were handed off from. |
| `smd` | required | The SMD file that tMAVEN saved, an `.hdf5` file. |
| `--model MODEL` | none | The tMAVEN model file that came back with the SMD file. |
| `--model-name NAME` | `tmaven-import` | The name of the idealization that `--idealization` writes. |
| `--apply` | off | Write the changes that `--windows`, `--classes` and `--idealization` name (note 1). |
| `--windows ID` | none | A `molecule_id` whose window change to write, or `all`. Give it once for each molecule. |
| `--classes ID` | none | A `molecule_id` whose class change to write, or `all`. Give it once for each molecule. |
| `--idealization` | off | Write the model of `--model` as a new idealization of the project (notes 2 and 3). |

1. Without `--apply`, Tether only reads. With `--apply`, it takes the writer lock of the project
   and reads the return leg again under the lock. Then it writes what you named. A `molecule_id`
   that matches no returning trace is refused, and Tether writes nothing. A molecule that already
   reads as the return leg has it writes nothing. The lock does not cover
   the SMD file or the model file. If either is saved again after that read, Tether refuses and
   writes nothing. Run the command again to read the new file.
2. Tether never replaces an idealization. A name that the project already holds for another model
   is refused. Give another with `--model-name`. If the project holds this same model under the
   name, Tether keeps it and prints a `kept:` line. A trace that tMAVEN did not fit is left out of
   the model.
3. Tether writes the model first, then the window and class changes. If the second write fails,
   the model stays in the project. The error names it and counts the changes that read as written.
   Run the same command again. Tether keeps the model and writes the changes that it missed.

Tether matches by intensity, not by the row order of the file. The tMAVEN window can drop or
reorder rows. A row that matches no molecule is reported and never guessed. A window change makes the
idealizations of that molecule stale. A class that is not on the list of the condition is shown,
and Tether does not write it.

**Exit codes:**

- `0`: Tether read the return leg, and with `--apply` wrote what you named.
- `1`: the return leg could not be read, or the write failed. Another writer holds the project,
  for example. A model already written stays in the project (note 3).
- `2`: Tether refused before any write. A file cannot be found, or a change is named without
  `--apply`, or `--apply` names no change. Or `--idealization` has no `--model`, or a name or a
  `molecule_id` is refused. Or the SMD file or the model file changed after Tether read it.

### Example — read a return leg, then write one window change

```console
$ tether return-leg exp.tether exp-tmaven.hdf5
exp-tmaven.hdf5: 212 returning trace(s) matched to molecules of exp.tether
  window mol-3f2a9c1e0b7d4a5e8f6c2b1a0d9e8f7c: frames 0-1200 -> 0-845
nothing written; name the changes with --windows, --classes or --idealization and pass --apply
$ tether return-leg exp.tether exp-tmaven.hdf5 --apply --windows mol-3f2a9c1e0b7d4a5e8f6c2b1a0d9e8f7c
exp-tmaven.hdf5: 212 returning trace(s) matched to molecules of exp.tether
  window mol-3f2a9c1e0b7d4a5e8f6c2b1a0d9e8f7c: frames 0-1200 -> 0-845
written: 1 window(s), 0 class(es)
  stale: the idealizations of 1 molecule(s) whose window changed
```

## `tether deeplasi-import`

Make a project from a folder of Deep-LASI files, without re-extraction. **Import → Deep-LASI
bundle…** in the application runs the same functions through its wizard. The command takes the
plan that the wizard proposes before you change it.
[Compatibility](compatibility.md) tells what each legacy file holds.

```text
tether deeplasi-import [-h] -o PROJECT [--recursive] [--overwrite] folder
```

| Argument | Default | Meaning |
|---|---|---|
| `folder` | required | The folder of Deep-LASI files. |
| `-o PROJECT`, `--output PROJECT` | required | The `.tether` project that the reconstructions go into. |
| `--recursive` | off | Read the sub-folders too. |
| `--overwrite` | off | Replace a project that exists. Tether refuses a project that another writer has open. |

Tether groups the files of the folder into acquisitions by their names. Then it imports each
acquisition in one of two ways:

- **Reconstructed**, when the acquisition has a movie and a `.mat`. Tether reads the traces from
  the `.mat` and hashes the movie. It reads the coordinates from the `.tdat` when there is one,
  else from the `.mat`. The first reconstruction makes the project, and each later one adds its
  movie to it.
- **Analysis-only**, when the acquisition has an SMD or a `.txt` but cannot be reconstructed. It
  has no coordinates to add to the project, so Tether writes `KEY.tether` beside the project.
  `KEY` is the name of the acquisition.

An acquisition that neither way can take is skipped, and the output names what it lacks. If one
acquisition fails, Tether goes on with the next one. A failed acquisition leaves the project as it
was before it.
If another writer replaces or removes the project between two acquisitions, each later
reconstruction fails. Its message names the project, and Tether appends nothing to the
replacement.
A recipe run with `--resume` imports only the acquisitions that the failed attempt missed
([`tether run`](#tether-run)).

**Exit codes:**

- `0`: Tether imported every acquisition that it can import.
- `1`: at least one acquisition failed. The output names each one and why.
- `2`: Tether refused before any write. The folder cannot be read, or no acquisition in it can
  be imported. Or a project exists and `--overwrite` is not given, or an analysis-only
  acquisition would write the project itself. Or two analysis-only acquisitions would write
  names that differ only in case, which are one file on Windows and macOS.

### Example — a folder of two acquisitions

```console
$ tether deeplasi-import deeplasi-run/ -o run.tether
deeplasi-run: 2 acquisition(s) imported, 0 failed, 0 skipped
  Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010: reconstructed into run.tether, 18 molecule(s), .mat coordinates
  Bla_UCKOPSB_T-box_35pM_tRNA_600nM_011: appended to run.tether, 18 molecule(s), .mat coordinates
```

## `tether label reject`

Reject a molecule with a reason, or give the reject of a rejected molecule another reason.
The trace dock of the application runs the same command, so both write the same rows. The
command line does not read the curator name set in the application. To record that name, give
it with `--by`.

```text
tether label reject [-h] --molecule KEY --reason CODE [--note TEXT] [--by NAME]
                    project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project of the molecule. |
| `--molecule KEY` | required | The `molecule_key` of the molecule. |
| `--reason CODE` | required | The reason code. The next table gives each code. |
| `--note TEXT` | none | More about the reason. The code `other` needs a note. |
| `--by NAME` | your login name | The name of the curator. |

| Code | Meaning |
|---|---|
| `unspecified` | No reason was given. |
| `no-anticorrelation` | Donor and acceptor do not anti-correlate. |
| `multiple-molecules` | More than one donor or acceptor in the spot. |
| `artifact` | A blink, spike, drift or other artifact makes the trace unusable. |
| `low-signal` | The signal is too low or too noisy to use. |
| `other` | Another reason. The note says which. |

The code `threshold` is refused. A score threshold writes that code, with the threshold value.

The reject is one row of `/labels` and one row of `/labels/reject_log`. Each row names the
curator and the time. A molecule that is rejected already gets a new reject with the new reason.
So both logs only gain rows, and the earlier reason stays on record. The same code and note
again write nothing.

A reason never changes which molecules an analysis uses. Only the reject does that.

**Exit codes:**

- `0`: Tether wrote the reject, or the reject already had this code and note.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused the reject before any write. It refuses an unknown code, the code
  `threshold` and the code `other` with no note. It also refuses a project that cannot be
  opened and a molecule that the project does not hold. For an unknown code and for
  `threshold`, the message names the codes that Tether accepts.

### Example — reject a molecule for drift

```console
$ tether label reject exp.tether --molecule 9f3c2a71 --reason artifact --note "drift at 40 s"
exp.tether: rejected 9f3c2a71 with the reason artifact (drift at 40 s)
```

On a molecule that is rejected already with another reason, the line reads
`exp.tether: the reject of 9f3c2a71 now has the reason artifact (drift at 40 s)` instead.

## `tether mark-photobleach`

End the analysis window of each molecule at its photobleach, as the **P** key of the trace panel
does for one molecule. **Curation → Mark photobleach for all molecules** in the application runs
the same command on the molecules of one movie.

```text
tether mark-photobleach [-h] [--movie ID] [--by NAME] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project of the molecules. |
| `--movie ID` | every molecule | Mark only the molecules of this `movie_id`. |
| `--by NAME` | your login name | The name of the curator that the window edits are written for. |

For each molecule, Tether finds the first frame where the summed donor and acceptor intensity
bleaches. It uses the detector of the **P** key and ends the window there. The window start does
not move. No new detection rule or threshold is used, and no stored E value changes.

- A molecule whose window is narrower than its trace already is skipped. A curator or an earlier
  pass set that window.
- A molecule with no bleach step after the window start keeps its window.

Each window edit is one row of the molecule edit log, as an edit with **P** is. Tether finds the
bleach of every molecule before the first write, so a detection that fails writes nothing.

**Exit codes:**

- `0`: Tether wrote the windows, or there was no window to change.
- `1`: a write failed, for example because the project is locked.
- `2`: Tether refused the command before any write. It refuses a project that cannot be opened,
  a movie with no molecule, a blank `--by` and a project with no background-subtracted traces.

### Example — mark one movie

```console
$ tether mark-photobleach exp.tether --movie movie-0001
exp.tether: 52 windows set, 3 skipped (window already set), 10 with no photobleach found
```

## `tether finish-curation`

Record that the curation of one movie is finished for now, as **Finish curation** does in the
application. The record names who finished and when. When undecided molecules remain, give
`--undecided` to say what happens to them. After the finish of each movie that has undecided
molecules, `tether status` no longer names curation as the next step.

```text
tether finish-curation [-h] [--movie MOVIE] [--by NAME]
                       [--undecided {leave-out,keep}]
                       project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project. |
| `--movie MOVIE` | the one movie | The movie, by its `movie_id` or its file name. You can leave it out when only one movie of the project has molecules. |
| `--by NAME` | your login name | The name of the person who finished. |
| `--undecided {leave-out,keep}` | none | What happens to the undecided molecules of the movie. `leave-out` leaves them out of idealization and plots. `keep` keeps them. It is necessary when undecided molecules remain. |

The record is one row of `/settings/curation_finishes`. It holds the rule, the accepted, rejected
and undecided counts, and one SHA-256 of the curation labels of the movie. A later accept, reject
or clear of a molecule of the movie changes that SHA-256. The movie then returns to curation, and
you finish it again. A category change does not return the movie to curation.

A recipe step must give the field `policy` in place of `by`. The record then names that rule, not
a person.

`tether idealize` fits every molecule that is not rejected. It leaves out the undecided molecules
of a movie finished with `leave-out`, and its report says how many it left out. ADR-0171 gives
the full rule.

**Exit codes:**

- `0`: Tether stored the finish, or the same finish was in force already.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write. The movie has undecided molecules and no `--undecided`,
  the movie has no molecules, or the project has more than one movie and no `--movie`.

### Example — finish a movie and leave out its undecided molecules

```console
$ tether finish-curation exp.tether --movie movie_01.tif --undecided leave-out --by "A. Curator"
exp.tether: the curation of movie_01.tif is finished by A. Curator (32 accepted, 8 rejected, 25 undecided); the 25 undecided are left out of idealization and plots
```

## `tether reopen-curation`

Return a movie whose curation is finished to curation, as **Reopen curation** does in the
application. `tether status` then names curation as the next step again.

```text
tether reopen-curation [-h] [--movie MOVIE] [--by NAME] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project. |
| `--movie MOVIE` | the one movie | The movie, by its `movie_id` or its file name. |
| `--by NAME` | your login name | The name of the person who reopened. |

The command adds one `reopen` row to `/settings/curation_finishes`. The earlier finish stays on
record.

**Exit codes:**

- `0`: Tether stored the reopen.
- `1`: the write failed, for example because the project is locked.
- `2`: Tether refused before any write, for example because the curation of the movie is not
  finished.

## `tether info`

Print a summary of what one or more projects hold, without the application and without a Python
script. The summary gives the movies, the molecule and curation counts, the corrections, the
idealization models and the lock holder. Use it to check the result of a batch run, or to put a
summary of a project in a support request.

```text
tether info [-h] [--json] [--stale] projects [projects ...]
```

| Argument | Default | Meaning |
|---|---|---|
| `projects` | *(required, one or more)* | One or more `.tether` projects. |
| `--json` | off | Print one JSON document in place of text. The layout is [below](#json-layout). |
| `--stale` | off | Also count the stale molecules of each idealization model. This reads the trace arrays of the fits, so it is slower on a large project. |

**It does not change the project.** The command opens the project read-only and takes no lock. So
it works on a project that another user holds. It does not change the project file or its
`.lock` file.

It reads only the tables and the attributes of the project. It does not read the
trace arrays, except for `--stale`, and it never opens a movie file. So it is fast on a large
project, and it does not download a OneDrive placeholder movie.

For each project, the text output gives these items:

- The schema version, and the Tether version that created the project.
- Each movie: its file name, its frame count, its frame time, its molecule count and the
  curation counts of its molecules.
- Each condition and its molecule count. A condition that the molecules name but that has no
  `/conditions` row yet shows `(not yet in /conditions)`.
- The molecule count and the curation counts (accepted, rejected, undecided) for all movies.
- The category counts, and how many molecules have no category.
- Whether the correction pass ran, and how many molecules have each correction method
  (`none` is a molecule with no method).
- Each idealization model: its method, its state count, its molecule count and, with
  `--stale`, its stale molecule count. Without `--stale` the text says `stale not checked`.
- The ranker model reference: the entries under `/models`, or `none`.
- The lock: `not held`, the holder, or `present but unreadable` when Tether cannot parse the
  `.lock` file. The holder is the user, the host, the process identifier, the time it took the
  lock, and `active` or `stale`. A lock is stale after 30 minutes, the same limit that the
  application uses.

**Exit codes**: see the `tether info` column of the [exit-code table](#exit-codes).

### Example — check the projects of a batch run

```console
$ tether info out/movie_010.tether
out/movie_010.tether
  schema version 5, written by Tether <version>
  movies: 1
    movie_010.tif: 1200 frames, 0.1 s/frame, 214 molecules
      curation: 120 accepted, 30 rejected, 64 undecided
  conditions: 1
    cond-353fd5a76531: 214 molecules
  molecules: 214
  curation: 120 accepted, 30 rejected, 64 undecided
  categories: none set (214 uncategorized)
  corrections: ran (corrected 190, apparent-E (corrections unavailable) 24)
  idealizations: 1
    vbconhmm: method vbconhmm, 3 states, 184 molecules, stale not checked (use --stale)
  ranker model: none
  lock: not held
```

Give several projects to summarize them in one run. `tether info` does not expand a pattern
itself. So in Windows PowerShell, list the projects, or use
`tether info (Get-ChildItem projects\*.tether)`.

A project that Tether cannot read gives one line on stderr, `tether info: <path>: <reason>`. The
other projects are still printed. These are the reasons:

- the file does not exist,
- it is not a `.tether` project,
- its schema version is newer than this version of Tether can read.

### JSON layout

`--json` prints one JSON document for all the projects that you give. The layout has a version,
`format_version`. A later version of Tether can add keys and keep the version. It changes the
version when it renames or removes a key, or changes the meaning of a value. A value that the
project does not record is `null`. These are the keys:

| Key | Meaning |
|---|---|
| `format` | always `"tether-info"` |
| `format_version` | the version of this layout (now `1`) |
| `tether_version` | the version of Tether that printed the document |
| `projects` | one entry for each project argument, in the order given |
| `projects[].path` | the project path as given |
| `projects[].error` | only in the entry of a project that could not be read: the reason. Such an entry has no other keys |
| `projects[].schema_version` | the schema version of the project |
| `projects[].written_by` | the Tether version that created the project, or `null` |
| `projects[].n_molecules` | the molecule count |
| `projects[].movies` | one entry for each movie |
| `projects[].movies[].movie_id` | the movie identifier in the project |
| `projects[].movies[].name` | the file name of the movie |
| `projects[].movies[].uri` | the movie path recorded at extraction (the file is not opened) |
| `projects[].movies[].n_frames` | the frame count |
| `projects[].movies[].frame_time_s` | seconds for each frame, or `null` when the project does not record it |
| `projects[].movies[].n_molecules` | the molecule count of the movie |
| `projects[].movies[].curation` | the curation counts of the molecules of the movie |
| `projects[].movies[].curation.accepted` | accepted molecules |
| `projects[].movies[].curation.rejected` | rejected molecules |
| `projects[].movies[].curation.undecided` | molecules not accepted and not rejected |
| `projects[].conditions` | one entry for each condition |
| `projects[].conditions[].condition_id` | the condition identifier |
| `projects[].conditions[].materialized` | `true` when the condition has a `/conditions` row |
| `projects[].conditions[].n_molecules` | the molecule count of the condition |
| `projects[].conditions[].key` | the identity fields of the `/conditions` row: `construct_variant`, `dye`, `ligand`, `ligand_concentration`, `ligand_concentration_unit`, `buffer`, `temperature_c`, `laser_power`. Empty when `materialized` is `false` |
| `projects[].curation` | the curation counts of all molecules |
| `projects[].curation.accepted` | accepted molecules |
| `projects[].curation.rejected` | rejected molecules |
| `projects[].curation.undecided` | molecules not accepted and not rejected |
| `projects[].categories` | a map from each category name to its molecule count |
| `projects[].uncategorized` | molecules with no category |
| `projects[].corrections` | the correction state |
| `projects[].corrections.ran` | `true` when the correction pass ran |
| `projects[].corrections.methods` | a map from each correction method to its molecule count; the key `""` is a molecule with no method |
| `projects[].idealizations` | one entry for each idealization model |
| `projects[].idealizations[].name` | the model name |
| `projects[].idealizations[].method` | the method that made the model, for example `vbconhmm` |
| `projects[].idealizations[].n_states` | the state count |
| `projects[].idealizations[].n_molecules` | the molecule count of the model |
| `projects[].idealizations[].stale` | the stale molecule count with `--stale`, else `null` (not checked) |
| `projects[].models` | the entries under `/models` (the ranker model reference); empty when there is none |
| `projects[].lock` | the `.lock` file as read |
| `projects[].lock.held` | `true` when a `.lock` file is present |
| `projects[].lock.corrupt` | `true` when the `.lock` file cannot be parsed; the owner fields are then `null` |
| `projects[].lock.host` | the computer of the holder |
| `projects[].lock.user` | the user name of the holder |
| `projects[].lock.pid` | the process identifier of the holder |
| `projects[].lock.acquired_utc` | the time the lock was taken (ISO 8601, UTC) |
| `projects[].lock.age_s` | the age of the lock in seconds |
| `projects[].lock.stale` | `true` when the lock is older than 30 minutes |

## `tether status`

Print the readiness of each step of a project. The output gives the steps that are complete, the
steps that are stale and why, the jobs stored in the project, and the next step. The application
reads the same function to know where a project is. So the command line and the application
agree on the next step. Use the command in a script to wait for a stage, or to see where to
continue a project.

```text
tether status [-h] [--json] [--require STAGE] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project. |
| `--json` | off | Print one JSON document in place of text, in the layout [below](#status-json-layout). |
| `--require STAGE` | none | Exit `3` unless the stage is ready or not needed. Give it again for more stages (note 1). |

**Notes**

1. `STAGE` is one of the stage keys in the table below.

**It does not change the project.** As for `tether info`, Tether opens the project read-only and
takes no lock. So the command works on a project that another user holds. To say whether a fit is
stale, it reads the trace arrays of the fit, as `tether info --stale` does.

The stages, in the order of the workflow, and the section of the application that holds each one:

| Stage key | Name | Section | Ready when |
|---|---|---|---|
| `sources` | sources and geometry | Prepare | the project has a movie |
| `map` | map | Prepare | each movie has a map |
| `traces` | trace generation | Prepare | the project has molecules |
| `curation` | curation | Curate and correct | no molecule is undecided, or the initial curation was finished |
| `corrections` | corrections | Curate and correct | the correction state is `ANALYSIS_READY` |
| `analysis_sets` | analysis sets | Analyze | the project has a frozen version of an [analysis set](#tether-set), and no latest version is stale |
| `fits` | fits | Analyze | the project has a fit and no fit is stale, or it has only candidates of a model scan and one is not stale |
| `results` | results | Analyze | the project has a result, and at least one result is not stale |
| `deposit` | deposit | Deposit | the project has a published record on `zenodo.org` |

Each stage has one of these states:

- `ready`.
- `not needed`: a project made from imported traces has no movie and no map.
- `in progress` or `not started`.
- `stale`: a record it depends on has changed, and the record has not been made again.
- `blocked`: the correction state is `CALIBRATION_BLOCKED`.
- `running`: a job of the stage is running now.
- `not available in this version`: the feature of the stage is not in this version yet.

A trace generation is stale when its movie checksum or its map has changed since the extraction.
The extraction records both, once for each generation ([what extraction records](reference/tether-format.md#jobs-recorded-inputs-and-stale-marks)).
Only the active generation of each movie is compared. A project written before Tether recorded
them compares nothing.

In a project that has only candidates of a [model scan](#tether-scan), the fits stage is `stale`
when every candidate is stale. The list of stale records then gives each candidate and the reason.
With at least one candidate that is not stale, the stage stays `ready`. Its detail then gives the
number of stale ones, for example `3 scan candidates, 1 stale`. Tether finds a stale candidate by
the same rule that refuses it as the active fit. For this it reads the traces of the molecules of
the candidates, also those in a linked project.

The analysis sets stage is `in progress` while the project has a set and no frozen version. One
frozen version makes it `ready`, also when another set has none. It is `stale` when the data of a
latest version changed, also in a linked project. A linked project that Tether cannot read counts
as changed, because no analysis can then use the version. The list of stale records gives the
version and the reason.

The results stage counts the [results](#tether-results) of the project. It is `stale` when every
result is stale. With at least one that is not stale, the stage stays `ready`, and its detail gives
the number of stale ones. A project can be complete with no result, so the results stage is never
the next step.

The deposit stage is `in progress` when the project has only drafts, or records of the Zenodo
sandbox. A project can be complete with no deposit, so this stage is never the next step either.

The corrections stage also names the correction state of the project
([the correction states](reference/tether-format.md#correction-states),
[ADR-0131](adr/0131-the-correction-states-are-a-transition-log-in-the-project.md)). It is one of
`APPARENT_REVIEW`, `BLEEDTHROUGH_REQUIRED`, `GAMMA_REVIEW`, `CALIBRATION_BLOCKED`,
`CALIBRATION_APPROVED`, `CORRECTED_REVIEW`, `ANALYSIS_READY` and `CALIBRATION_STALE`.

The output also lists the frozen correction versions of the project. An approval of the factors
makes each version, and no version is changed or deleted
([the correction versions](reference/tether-format.md#correction-versions)). Each line names who
approved the version and when. The line of the version that made the corrected E ends in
`(applied)`. A correction pass run after it writes no version, so then no version is applied.
No version is applied either once the molecules no longer carry it, as after a new γ pass or a
new trace generation.

The output also lists the deposits of the project on Zenodo, in the order the project stored
them ([the deposit records](reference/tether-format.md#deposits-the-deposit-records)). A draft
line gives its deposit id and when it was made, so a later run can continue that draft. A
published line gives the publication date, the version of the record and the DOI. A deposit on
the Zenodo sandbox is a test: its line says "not a publication", and `--json` gives it no
citation. A new version of a record has its own deposit id and its own line, and the earlier
lines stay.

Each line of the text output shows a character that cannot be printed as text, for example the
escape character as `\x1b`. So the values of a project from another person cannot act on the
terminal. The error of a job that holds several lines shows on one line.

**How the next step is chosen.** Tether looks for these, in this order:

1. a failed or interrupted job to try again, unless a job of the same command finished
   successfully after its latest attempt,
2. a running job to wait for,
3. the first stale stage,
4. the first stage that is not ready.

Once curation is ready, the corrections come before a stale stage after them, such as a
stale fit. A fit made before the corrections apply goes stale again when they do.

A stage that is not available is never the next step. The same is true of the analysis sets, the
results and the deposit, because a project can be complete with none. The step for a stale fit is
`tether idealize PROJECT --stale-only`. A fit imported from standalone tMAVEN is the exception,
because that command never refits it. For such a fit, the step is to give its molecules to tMAVEN
again and import the new fit. For a model scan with only stale candidates, the step is to freeze
a new version of the analysis set and scan it again.

**Exit codes:**

- `0`: Tether read the project, and each `--require` stage is ready.
- `1`: Tether could not read the project. One line `tether status: <path>: <reason>` goes to
  stderr.
- `2`: bad command-line arguments.
- `3`: a `--require` stage is not ready. One line for each such stage goes to stderr, and the
  document or the text is printed too.

### Example — the status of a project with a stale fit

```console
$ tether status out/movie_010.tether
out/movie_010.tether
  Prepare
    sources and geometry: ready (1 movie)
    map: ready (1 movie with a map)
    trace generation: ready (214 molecules)
  Curate and correct
    curation: in progress (120 accepted, 30 rejected, 64 undecided)
    corrections: not started (correction state APPARENT_REVIEW)
  Analyze
    analysis sets: not started (no set)
    fits: stale (1 model)
    results: not started (no result)
  Deposit
    deposit: not started (no deposit)
  new trace generations: 1 movie(s), 198 carried (12 waiting for confirmation), 16 new, 9 lost
  correction versions: none
  deposits: none
  stale: 1
    fit vbconhmm: 3 of 184 molecules changed since the fit (their traces, window or correction factors)
  jobs: none
  next step: refit the stale models (tether idealize PROJECT --stale-only)
```

### Status JSON layout

`--json` prints one JSON document. The layout has a version, `format_version`, with the same rule
as `tether info`. A later version of Tether can add keys and keep the version. It changes the
version when it renames or removes a key, or changes the meaning of a value.

| Key | Meaning |
|---|---|
| `format` | always `"tether-status"` |
| `format_version` | the version of this layout (now `1`) |
| `tether_version` | the version of Tether that printed the document |
| `path` | the project path as given |
| `stages` | one entry for each stage, in workflow order |
| `stages[].key` | the stage key, as `--require` takes it |
| `stages[].name` | the name the text output prints |
| `stages[].section` | `prepare`, `curate`, `analyze` or `deposit` |
| `stages[].state` | `ready`, `not_needed`, `in_progress`, `not_started`, `stale`, `blocked`, `running` or `not_available` |
| `stages[].detail` | a short detail, for example the counts |
| `stages[].action` | what to do when the stage is not done, or `""` when it is done or not available |
| `stages[].issue` | for a stage that is not available, the issue that adds it, else `null` |
| `correction_state` | the correction state, for example `"GAMMA_REVIEW"` |
| `stale` | one entry for each stale record |
| `stale[].stage` | the stage key of the record |
| `stale[].item` | the record |
| `stale[].reason` | why it is stale |
| `jobs` | one entry for each job stored in the project, in the order they were made |
| `jobs[].job_id` | the job identifier (the text output prints its first 8 characters) |
| `jobs[].command` | the command the job runs, for example `extract` |
| `jobs[].stage` | the stage key the job works on, or `null` |
| `jobs[].state` | `queued`, `running`, `done`, `failed`, `cancelled` or `interrupted` |
| `jobs[].n_parts` | how many parts the job has |
| `jobs[].n_completed` | how many parts are complete |
| `jobs[].error` | the error of a failed job, else `""` |
| `next_step` | the next step |
| `next_step.stage` | its stage key, or `null` when every available stage is ready |
| `next_step.section` | its section, or `null` |
| `next_step.action` | what to do |
| `reconciliation` | the molecules of the movies extracted again ([`tether reextract`](#tether-reextract)). The text output prints this line only when `movies` is not `0` |
| `reconciliation.movies` | how many movies have more than one trace generation |
| `reconciliation.carried` | the molecules whose labels moved from the previous generation |
| `reconciliation.new` | the molecules of the active generation with no partner in the previous one |
| `reconciliation.lost` | the molecules of the previous generation with no partner in the active one |
| `reconciliation.waiting` | the carried molecules that wait for a person to confirm them |
| `correction_versions` | one entry for each frozen correction version, oldest first |
| `correction_versions[].version` | the number of the version: `1`, `2`, … |
| `correction_versions[].by` | `person` or `policy` |
| `correction_versions[].approved_by` | the person's name, or the policy text |
| `correction_versions[].approved_at` | when the version was approved, an ISO-8601 UTC time |
| `correction_versions[].applied` | `true` for the version that made the corrected E |
| `applied_correction_version` | the number of the version that made the corrected E, or `null` |
| `deposits` | one entry for each deposit of the project on Zenodo, in the order the project stored them |
| `deposits[].deposit_id` | the deposit id on Zenodo; a later run continues a draft with it |
| `deposits[].site` | `production` or `sandbox`. A `sandbox` deposit is a test |
| `deposits[].state` | `draft` or `published` |
| `deposits[].publication` | `true` only for a published record on `production` |
| `deposits[].manifest_sha256` | the SHA-256 of the `manifest.json` of the package that the deposit holds |
| `deposits[].doi` | the DOI of the record, or `""` for a draft |
| `deposits[].concept_doi` | the DOI of all versions of the record, or `""` |
| `deposits[].record_version` | the version text of the record, or `""` |
| `deposits[].record_url` | the page of the record on Zenodo, or `""` |
| `deposits[].title` | the title that the record published, or `""` for a draft |
| `deposits[].creators` | the names that the record published, each as `Family name, Given names` |
| `deposits[].publication_date` | the publication date, `YYYY-MM-DD`, or `""` for a draft |
| `deposits[].created_utc` | when the project first stored the deposit, an ISO-8601 UTC time |
| `deposits[].published_utc` | when Tether read the record as published, or `""` for a draft |
| `deposits[].citation` | the citation text of a publication, or `null` for a draft and for each `sandbox` deposit |

## `tether idealize`

Fit a hidden Markov model to the traces of a project that exists, without a Python script. The
project can come from `tether extract`, or be one that you curated or corrected after
`tether batch`. The fit gives a small set of FRET states and the state of each molecule at each
frame. Tether stores it in the project as an idealization model. With `--stale-only`, the command
refits each model whose inputs changed after its fit.

With `--each-condition`, it [fits each condition separately](#fit-each-condition-separately).
[Idealize traces into FRET
states](how-to/idealize.md) explains the methods and what to do with the result.

The fit reads apparent E, so the command prints the
[apparent-E warning](#the-apparent-e-warning) on stderr.

```text
tether idealize [-h] [--method {vbconhmm,ebhmm}] [--nstates N | --nstates-grid LIST]
                [--model-name NAME] [--condition ID] [--include-rejected] [--overwrite]
                [--seed N] [--stale-only] [--max-restarts N]
                [--sidecar-timeout SECONDS] [--sidecar-python PATH]
                [--each-condition] [--keep-both]
                project
```

> **Close the project in the desktop application before you run the command.** The command holds
> the lock of the project while it fits. When another user or the application holds the lock,
> the command exits `1` and fits nothing.

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project to fit. |
| `--method {vbconhmm,ebhmm}` | `vbconhmm` | The fit. `vbconhmm` is the consensus VB-HMM, one shared model across all molecules, and `ebhmm` is ebFRET. |
| `--nstates N` | automatic | Fit exactly N states. Without it, the command fits each state count of `--nstates-grid` and keeps the one with the largest ELBO. |
| `--nstates-grid LIST` | `1,2,3,4` | The state counts that the automatic choice tries, comma-separated, for example `2,3,4,5`. Do not give it with `--nstates`. |
| `--model-name NAME` | the method | Store the fit as `/idealization/NAME`, where NAME is one name with no `/`. With `--stale-only`, refit only this model. With `--each-condition`, give it with exactly one `--condition`. |
| `--condition ID` | all molecules | Fit only the molecules of this condition ID, which `tether info` lists. Give it again for more conditions. With `--each-condition`, a label such as `WT` is accepted too. |
| `--include-rejected` | off | Also fit the molecules marked rejected. Without it, the command leaves them out. |
| `--overwrite` | off | Replace a model of the same name. Without it, the command refuses and fits nothing. With `--each-condition`, it replaces only an earlier fit of the same condition with the same method. |
| `--seed N` | unseeded | Seed every fit, so the same project, options and seed give the same model on the same build. The project does not store the seed. |
| `--stale-only` | off | Refit each model that has a stale molecule, with the settings stored in the model. Leave the other models as they are (note 1). |
| `--max-restarts N` | `3` | Restart a fit up to N times after a sidecar crash or time-out. `0` disables restarts. |
| `--sidecar-timeout SECONDS` | `1800` | The sidecar time-out of each fit, in seconds. |
| `--sidecar-python PATH` | `$TETHER_SIDECAR_PYTHON` | The sidecar interpreter for the fit. |
| `--each-condition` | off | Fit each condition separately, as a model of its own. With `--condition`, fit only those conditions. |
| `--keep-both` | off | With `--each-condition`, give a new model the next free number when its name is in use. Do not give it with `--overwrite`. |

**Notes**

1. `--stale-only` takes none of the fit options above except `--model-name`.

**The default fit.** With no option, the command fits the molecules that are not rejected. It
uses the consensus VB-HMM and an automatic state count. It stores the model under the name of the
method, so the default fit is the model `vbconhmm`. This is the same fit as
`idealize_molecules` in Python with the same options.

**Each molecule is chosen by itself.** The command reads the condition and the curation label of
each molecule, and fits it by its unique `molecule_id`. Two molecules can have the same
`molecule_key`. A fit of one condition does not take a molecule of another condition with the same
key. After the fit, the command checks that the fit holds exactly the molecules it chose. If it
does not, the command stores nothing and exits `1`.

**The sidecar.** The fit runs in the tMAVEN sidecar, which the command finds as `tether batch`
does. Before it writes anything, the command checks that the sidecar can start. When the sidecar
cannot start, the command says why, exits `3` and does not change the project.

**The lock.** The command reads the molecules of each `--condition` again after it takes the
lock. A fit can take minutes. The command releases the lock when it ends.

**`--stale-only` refits a whole model.** A molecule is *stale* in a model when its trace, its
analysis window or its correction factors changed after the fit. The command refits every
molecule of a model that has a stale molecule, not only the stale ones
([why](#why-stale-only-refits-a-whole-model)).

It does not refit a model with no stale molecule.
When no model has one, the command needs no sidecar. The command counts the stale molecules again
after it takes the lock. So it also refits a change that another writer made before then.

**After a new trace generation, a refit finds each molecule by its key.** A new extraction of a
movie gives each of its molecules a new `molecule_id`. The refit finds a molecule of the model by
its `molecule_id`, or else by its `molecule_key`. A molecule that did not move keeps its key. When
several molecules have that key, the refit takes one only if its traces and settings are exactly
those of the fit. Otherwise it treats the molecule as moved.

A molecule that moved has a new key. So the refit leaves it out, and the command names it on a
line `N moved in a new trace generation, not refitted: <keys>`. When no molecule of a model is
left, Tether refuses the refit of that model.

**`--stale-only` never refits a model imported from standalone tMAVEN.** Such a model stores no
fit settings that Tether can repeat. The command reports it as `imported from tMAVEN, not
refitted`, and leaves it as it is, stale or not. Tether refuses such a model named with
`--model-name`. To refresh it, give its molecules to tMAVEN again and import the new fit.

The command stores the fit. It does not select an *active fit*: only a candidate of
[`tether scan`](#tether-scan) can be one.

### Fit each condition separately

Without `--each-condition`, the command makes one model, also when you give several conditions.
All the molecules then share the states and the kinetics of that model. With `--each-condition`,
the command makes one fit for each condition, one after another. Each fit takes only the molecules
of its condition, and finds its own states and kinetics. With an automatic state count, each
condition gets its own number of states.

**The names.** A model gets the label of its condition and the method as its name, such as
`WT_vbconhmm`. The label is the construct. When two conditions have the same construct, their
labels also have the other fields of the condition, such as the ligand. A character that a model
name cannot have becomes `-`. To give another name, use `--model-name` with one `--condition`.

**The record.** Each model stores the condition that it was made for. A fit without
`--each-condition` stores it too, when you give exactly one `--condition`.

**When a name is in use,** the command refuses the run before the first fit. You have two choices:

- `--keep-both` changes no stored model. The new model gets the next free number, such as
  `WT_vbconhmm_2`.
- `--overwrite` replaces a model only when it stores the same condition and the same method. It
  never replaces a fit of the whole project, an imported model, or a model that stores no condition.

A model that an earlier version of Tether made stores no condition. When you correct a field of a
condition, the condition gets a new ID. So its earlier fit is then a fit of another condition, and
`--overwrite` refuses to replace it. Use `--keep-both` in these cases.

**When a fit fails,** the command keeps the models that it saved, and goes on with the next
condition. It exits `1`. To run only the failed conditions again, name each one with `--condition`.
The command stops at a lost lock, or when the sidecar can no longer start, because each later fit
would fail too. The conditions that it did not reach are `not started`.

**A condition whose molecules are all left out is `skipped`.** That is not a failure. The table does
not have a condition that no molecule is in, such as the earlier ID of a corrected condition. The
last line of the table counts the molecules that have no condition. No fit takes them. When the movies of one
condition have different frame times, the command prints a warning and fits them.

The command prints the apparent-E warning when it saved at least one model.

```console
$ tether idealize study.tether --each-condition --seed 1
study.tether: 3 of 4 conditions fitted (vbconhmm)
  condition  state    molecules  states  model
  WT         saved    184        3       WT_vbconhmm
  M 1        saved    97         2       M-1_vbconhmm
  C          saved    120        3       C_vbconhmm
  D          skipped  -          -       -
  not fitted: 6 molecule(s) with no condition
```

The numbers above are an example, not a reference result.

### Exit codes of `tether idealize`

- `0`: Tether stored the fit, or `--stale-only` found nothing stale. With `--each-condition`,
  Tether stored a fit for each condition that has a molecule to fit.
- `1`: the fit failed, or the command could not take the lock. With `--each-condition`, at least one
  condition has no saved model. The saved models stay.
- `2`: bad command-line arguments, or a refusal to start. These are the refusals:
    - an unknown condition,
    - a model that exists, without `--overwrite`,
    - a project that cannot be opened,
    - fit options with `--stale-only`,
    - an imported model named with `--stale-only`,
    - a model that `--each-condition` cannot replace,
    - `--each-condition` when no condition has a molecule to fit.
- `3`: the sidecar was not available, and the command wrote nothing.

### Example — fit a project, then refit it after a correction

```console
$ tether idealize movie_010.tether --seed 1
movie_010.tether
  model: vbconhmm
  method: vbconhmm
  states: 3 (largest ELBO)
  ELBO by state count:
    1: -1520.4
    2: -1302.7
    3: -1288.1
    4: -1291.6
  molecules fitted: 184
$ tether idealize movie_010.tether --stale-only
movie_010.tether
  vbconhmm: 12 stale, 172 current; refitted
```

The numbers above are an example, not a reference result.

## `tether set`

Make, change, freeze and show an [analysis set](reference/tether-format.md#analysis-sets). A set
names the molecules of one or more projects that are analyzed together. One subcommand has nine
forms:

| Form | What it does |
|---|---|
| [`tether set create`](#tether-set-create) | Makes a set with no member. |
| [`tether set edit`](#tether-set-edit) | Changes the name or the settings of a set. |
| [`tether set add`](#tether-set-add) | Adds molecules of a project. |
| [`tether set remove`](#tether-set-remove) | Removes molecules, or a whole project. |
| [`tether set group`](#tether-set-group) | Puts conditions in a group that is analyzed as one condition. |
| [`tether set replicates`](#tether-set-replicates) | Gives the movies their biological replicates from a table file. |
| [`tether set relink`](#tether-set-relink) | Gives the set the new path of a project that moved. |
| [`tether set freeze`](#tether-set-freeze) | Freezes the set as its next version. |
| [`tether set show`](#tether-set-show) | Prints a set, or lists the sets of a project. |

- **One project stores the set.** This is the `project` of each form. Another project that has
  members is only read. The set keeps a link to it.
- **Each change is one revision.** It never changes a frozen version, and no data of a project.
  A form that would change nothing writes nothing.
- **An analysis reads a frozen version**, not the set. So freeze the set after the last change.

Each form except `show` holds the lock of the project for a short time. Close the project in the
desktop application first.

**In a recipe.** A step that changes or freezes a set needs the text of its rule in the field
`policy`, as for [`tether finish-curation`](#tether-finish-curation). A recipe is never recorded as
a person.

**Exit codes:**

- `0`: the command is done, also when nothing changed.
- `1`: the command failed, for example because the project is locked or cannot be read.
- `2`: bad command-line arguments, or a refusal. No set changed.

### Example — a set of two projects

```console
$ tether set create day1.tether "WT 35 pM" --mode apparent
day1.tether: 'WT 35 pM': made the set, with no member
  revision 1, 0 member(s), set-2f0c6c1b8a5e4d6f9b7a3c1d0e2f4a5b
$ tether set add day1.tether "WT 35 pM" --all
day1.tether: 'WT 35 pM': added 214 member(s) of day1.tether
  revision 2, 214 member(s), set-2f0c6c1b8a5e4d6f9b7a3c1d0e2f4a5b
$ tether set add day1.tether "WT 35 pM" --from day2.tether --condition WT
day1.tether: 'WT 35 pM': added 180 member(s) of day2.tether
  revision 3, 394 member(s), set-2f0c6c1b8a5e4d6f9b7a3c1d0e2f4a5b
$ tether set freeze day1.tether "WT 35 pM"
day1.tether: froze version 1 of 'WT 35 pM'
  371 molecules, 5 movies
  sha256 0c9a4e7d51f2b8c3a6e0d4f7b1c5a9e8d2f6b0c4a7e1d5f9b3c8a2e6d0f4b7c1
```

The freeze took 371 of the 394 members, because the other ones are rejected.

## `tether set create`

```text
tether set create [-h] --mode {apparent,corrected}
                  [--filter {not-rejected,accepted}] [--scope {pooled,per-movie}]
                  [--not-kinetic] [--by NAME] [--json]
                  project name
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `name` | *(required)* | The name of the new set. No other set of the project has it. |
| `--mode` | *(required)* | The E that the set is analyzed in: `apparent` or `corrected`. |
| `--filter` | `not-rejected` | The members that a freeze takes: each one that is not rejected, or only accepted ones. |
| `--scope` | `pooled` | Analyze the movies of a condition together, or each movie alone. |
| `--not-kinetic` | off | No time or rate is read from the set, so its movies can have different frame times. |
| `--by NAME` | your login name | The name of the person who made the change. |
| `--json` | off | Print one JSON document in place of the text. |

A corrected set can be frozen only when each of its projects is `ANALYSIS_READY`
([the correction states](reference/tether-format.md#correction-states)).

## `tether set edit`

```text
tether set edit [-h] [--name NAME] [--mode {apparent,corrected}]
                [--filter {not-rejected,accepted}] [--scope {pooled,per-movie}]
                [--kinetic | --not-kinetic] [--by NAME] [--json]
                project analysis_set
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `--name NAME` | no change | A new name. No other set of the project has it. |
| `--mode` | no change | The E that the set is analyzed in: `apparent` or `corrected`. |
| `--filter` | no change | The members that a freeze takes: each one that is not rejected, or only accepted ones. |
| `--scope` | no change | Analyze the movies of a condition together, or each movie alone. |
| `--kinetic` | no change | A time or a rate is read from the set, so its movies need one frame time. |
| `--not-kinetic` | no change | No time or rate is read from the set, so its movies can have different frame times. |
| `--by NAME` | your login name | The name of the person who made the change. |
| `--json` | off | Print one JSON document in place of the text. |

Give one or more of the settings. A setting that you do not give stays as it is. The frozen
versions keep the name and the settings that they were frozen with.

## `tether set add`

```text
tether set add [-h] [--from PROJECT] [--all] [--condition NAME] [--movie MOVIE]
               [--molecule KEY] [--by NAME] [--json]
               project analysis_set
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `--from PROJECT` | the project of the set | Take the molecules from this other `.tether` project. |
| `--all` | off | Every molecule that the project has now. |
| `--condition NAME` | none | The molecules of this condition (note 1). Give it again for more. |
| `--movie MOVIE` | none | The molecules of this movie, by its file name or its id. Give it again for more. |
| `--molecule KEY` | none | The molecule with this `molecule_key`. Give it again for more. |
| `--by NAME` | your login name | The name of the person who made the change. |
| `--json` | off | Print one JSON document in place of the text. |

**Notes**

1. NAME is the label of the condition, which is its construct where that is clear, or its
   condition ID.

Give `--all`, or one or more of the other three. Each molecule that one of the options names is
added. A molecule that joins the project later is not a member until you add it.

**Rejected molecules can be members.** The filter of the set works at the freeze. So you can add
all molecules now and curate them later.

**Two molecules can have one key.** A set names its members by key, so it cannot take one of the
two without the other. The command prints a note when another molecule comes with a named one.

**A project that moved.** Give the set its new path with [`tether set relink`](#tether-set-relink).

## `tether set remove`

```text
tether set remove [-h] [--from PROJECT] [--all] [--condition NAME] [--movie MOVIE]
                  [--molecule KEY] [--by NAME] [--json]
                  project analysis_set
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `--from PROJECT` | the project of the set | Remove members of this other `.tether` project. |
| `--all` | off | Remove the whole project from the set. |
| `--condition NAME` | none | The members of this condition, by its label or its id. Give it again for more. |
| `--movie MOVIE` | none | The members of this movie, by its file name or its id. Give it again for more. |
| `--molecule KEY` | none | The member with this `molecule_key`. Give it again for more. |
| `--by NAME` | your login name | The name of the person who made the change. |
| `--json` | off | Print one JSON document in place of the text. |

`--all` also takes the conditions of the project out of the groups and removes its replicates. It
works when the file of the project is not there any more: give the path that `tether set show`
prints.

## `tether set group`

```text
tether set group [-h] --condition NAME [--from PROJECT] [--remove] [--by NAME]
                 [--json]
                 project analysis_set group
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `group` | *(required)* | The name of the condition group. |
| `--condition NAME` | *(required)* | A condition, by its label or its id. Give it again for more. |
| `--from PROJECT` | the project of the set | The conditions are of this other `.tether` project. |
| `--remove` | off | Take the conditions out. A group with no condition is removed. |
| `--by NAME` | your login name | The name of the person who made the change. |
| `--json` | off | Print one JSON document in place of the text. |

A condition that is in no group stays separate in each project, also when two projects have the
same condition. To analyze it as one, put the condition of each project in one group:

```console
$ tether set group day1.tether "WT 35 pM" WT --condition WT
day1.tether: 'WT 35 pM': the group 'WT' has 1 condition(s)
  revision 4, 394 member(s), set-2f0c6c1b8a5e4d6f9b7a3c1d0e2f4a5b
$ tether set group day1.tether "WT 35 pM" WT --condition WT --from day2.tether
day1.tether: 'WT 35 pM': the group 'WT' has 2 condition(s)
  revision 5, 394 member(s), set-2f0c6c1b8a5e4d6f9b7a3c1d0e2f4a5b
```

A condition is in one group at most. To move it, take it out of its group first.

## `tether set replicates`

```text
tether set replicates [-h] [--by NAME] [--json] project analysis_set table
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `table` | *(required)* | The CSV file with the replicate of each movie. |
| `--by NAME` | your login name | The name of the person who made the change. |
| `--json` | off | Print one JSON document in place of the text. |

A movie is a technical replicate. A *biological replicate* is a fact about your experiment, so
only you can give it. The file is a CSV file in UTF-8 with commas. Its first line names these three
columns, in any order:

| Column | Meaning |
|---|---|
| `project` | The project of the movie. An empty cell is the project of the set. |
| `movie` | The movie, by its file name or its `movie_id`. |
| `replicate` | The name of its biological replicate. An empty cell gives none. |

```text
project,movie,replicate
,movie_010.tif,prep 1
,movie_011.tif,prep 2
day2.tether,movie_003.tif,prep 2
```

A `project` cell holds the file name of the project, or its path from the folder of the table. The
project must have members in the set.

- **The file is the whole assignment.** A movie that is not in it has no biological replicate.
- **One movie has one replicate.** Tether refuses a second replicate for a movie. This is also so
  for one movie file that is in two projects.
- **A line with an error changes nothing.** The message gives the number of the line.

## `tether set relink`

```text
tether set relink [-h] --from PROJECT [--json] project analysis_set moved
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `moved` | *(required)* | The other project, where it is now. |
| `--from PROJECT` | *(required)* | The earlier path of that project, as `tether set show` prints it. It can also be a project that only a frozen version still has. |
| `--json` | off | Print one JSON document in place of the text. |

Tether keeps a checksum of the movies or the molecules of each other project. It refuses a file with a
different checksum, because that file is another project. Each set and each frozen version of
`project` then reads the project from the new path. The store keeps the time of the new link, and no
name.

## `tether set freeze`

```text
tether set freeze [-h] [--by NAME] [--json] project analysis_set
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `--by NAME` | your login name | The name of the person who freezes the set. |
| `--json` | off | Print one JSON document in place of the text. |

A version holds the molecules, their analysis windows, the correction version of each project and
the replicate of each movie. No later action changes it. The version is the same one that each
other part of Tether gets for this set. When nothing changed since the latest version, the command
writes nothing and names that version.

Tether refuses a set that cannot be analyzed, and it prints each reason. For example, a kinetic set
needs one frame time for all its movies. `tether set show` gives the reasons before the freeze.

**Each series needs its own label.** A figure takes a series of a version by its label. The label of
a condition group is its name. The label of a condition in no group is its condition ID, and in a
set of several projects also the reference of its project. So a freeze is refused when a group has
the name of a condition that is not in it. To repair the set, take the conditions out of the group
and put them in a group with another name:

```console
$ tether set group day1.tether "WT 35 pM" WT --condition mutant --remove
day1.tether: 'WT 35 pM': the group 'WT' has 0 condition(s)
  revision 7, 394 member(s), set-2f0c6c1b8a5e4d6f9b7a3c1d0e2f4a5b
$ tether set group day1.tether "WT 35 pM" "all mutants" --condition mutant
day1.tether: 'WT 35 pM': the group 'all mutants' has 1 condition(s)
  revision 8, 394 member(s), set-2f0c6c1b8a5e4d6f9b7a3c1d0e2f4a5b
```

A new version makes the fits and the results of the earlier versions stale.

## `tether set show`

```text
tether set show [-h] [--json] project [analysis_set]
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | each one | The name or the id of the set. Without it, print one line for each set. |
| `--json` | off | Print one JSON document in place of the text. |

The command opens the project read-only and takes no lock. For one set, it prints these:

- the settings and the number of members of each project,
- the condition groups, and the number of movies of each biological replicate,
- each reason to refuse a freeze now, or the number of molecules that a freeze takes,
- each frozen version.

With `--json`, `counts` has one entry for each project, with its correction state. For the project,
each of its movies and each of its conditions, it gives three numbers of molecules. They are those of
the project, those of the set, and those that a freeze takes now.

### Example — a set with one reason to refuse a freeze

```console
$ tether set show day1.tether "WT 35 pM"
WT 35 pM (set-2f0c6c1b8a5e4d6f9b7a3c1d0e2f4a5b): revision 6, 394 members, version 1
  apparent E, filter not_rejected, scope pooled, kinetic
  214 members of this project
  180 members of /data/day2.tether
  condition group WT: 2 condition(s)
  biological replicate prep 1: 2 movie(s)
  biological replicate prep 2: 3 movie(s)
  a freeze is refused: a kinetic set needs one frame time, and its movies have (0.1 s: this project mov-1; 0.2 s: day2.tether mov-7)
  version 1, frozen 2026-12-27T21:04:11.120394+00:00: 371 molecules, 5 movies
```

## `tether scan`

Fit a frozen version of an [analysis set](reference/tether-format.md#analysis-sets) with several
model families and several state counts, and keep every fit. One subcommand has five forms:

| Form | What it does |
|---|---|
| [`tether scan run`](#tether-scan-run) | Fits each family with each state count, as one shared model or for each condition separately. |
| [`tether scan retry`](#tether-scan-retry) | Runs again the fits that were not stored. |
| [`tether scan list`](#tether-scan-list) | Lists the stored fits with their scores, their ranks and the active fit. |
| [`tether scan report`](#tether-scan-report) | Writes the comparison of the fits to a file, and selects none. |
| [`tether scan select`](#tether-scan-select) | Selects one fit as the active fit. |

- **Each fit is one job.** Tether stores every job before the first fit starts. A fit that fails
  does not stop the other fits.
- **Each finished fit is one *candidate*.** Tether stores it with its score, its settings, its
  seed and the ids of its molecules
  ([candidates of a model scan](reference/tether-format.md#candidates-of-a-model-scan)).
- **A scan replaces nothing.** It changes no model of `tether idealize` and no other candidate.
- **A scan does not select an active fit.** A person selects it with `tether scan select`, or a
  recipe selects it with a policy.

`run` and `retry` fit in the tMAVEN sidecar and hold the lock of the project while they run. Close
the project in the desktop application first. The fits read apparent E, so both print the
[apparent-E warning](#the-apparent-e-warning) on stderr when a fit was stored.

**Exit codes of `run` and `retry`:**

- `0`: every fit is stored.
- `1`: at least one fit was not stored, or the command could not take or keep the lock.
- `2`: bad command-line arguments, or a refusal to start. Nothing was written.
- `3`: the sidecar was not available. Nothing was written.

The other three forms exit `0` when they are done, `1` when they failed, and `2` for bad
command-line arguments or a refusal. After a refusal, nothing was written.

## `tether scan run`

```text
tether scan run [-h] [--set-version N] [--each-condition] [--condition NAME]
                [--family {vbconhmm,ebhmm,vbgmm,kmeans_vbhmm,vbfret}]
                [--nstates LIST] [--set NAME=VALUE] [--seed N] [--max-restarts N]
                [--sidecar-timeout SECONDS] [--sidecar-python PATH]
                project analysis_set
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that owns the analysis set. |
| `analysis_set` | *(required)* | The name or the id of the set. It needs a frozen version. |
| `--set-version N` | the latest | Refuse unless N is the latest version of the set. |
| `--each-condition` | off | Fit each condition separately. Without it, one model is fitted to the whole version. |
| `--condition NAME` | every condition | With `--each-condition`, fit only this condition (note 1). Give it again for more. |
| `--family` | `vbconhmm` | A model family to fit (note 2). Give it again for more. |
| `--nstates LIST` | `1,2,3,4` | The state counts to fit, comma-separated. |
| `--set NAME=VALUE` | the tMAVEN defaults | Change one setting of the fits (note 3). Give it again for more. |
| `--seed N` | drawn | Seed every fit. Without it, Tether draws one seed. Each candidate stores the seed. |
| `--max-restarts N` | `3` | Restart a fit up to N times after a sidecar crash or time-out. |
| `--sidecar-timeout SECONDS` | `1800` | The sidecar time-out of each fit, in seconds. |
| `--sidecar-python PATH` | `$TETHER_SIDECAR_PYTHON` | The sidecar interpreter for the fits. |

**Notes**

1. NAME is the label that the command prints, the condition ID that `tether info` lists, or the
   name of a condition group of the set. A group is fitted as one condition. So Tether refuses a
   condition that is in a group, and the message gives the name of the group.
2. `vbconhmm` is the consensus VB-HMM and `ebhmm` is ebFRET. `vbgmm` is a Gaussian mixture with no
   transitions. `vbfret` fits a VB-HMM to each trace on its own, so its molecules share no states.
   `kmeans_vbhmm` groups the levels of such fits into shared states. For these two, the state count
   is the largest number of states of one trace.
3. The names are `nrestarts`, `maxiters`, `converge`, `clip`, `clip_min`, `clip_max` and the priors
   of a family, such as `vbconhmm.prior.beta`. A name that is not known is refused, and the message
   lists the names of the families of the scan.

**The version.** The scan takes the latest version of the set. When the traces, the windows, the
labels or the corrections changed after the freeze, Tether refuses the scan. Freeze a new version
first.

**The conditions.** With `--each-condition`, the molecules of all movies of a condition go into one
fit. A condition that no group of the set names stays separate in each project. The command reports
a chosen condition with no molecule in the version as skipped, and makes no job for it. It reports
the molecules that have no condition in the same way. Two conditions that are fitted separately
each have their own states: state 1 of one condition is not the state 1 of the other.

**The names.** A candidate has the name `<condition>_<family>_K<state count>`, such as
`WT_vbconhmm_K3`. The first part is `all` for the whole version, or the label of the condition with
`-` for each character that a name cannot have. A name that is in use gets the next free number,
such as `WT_vbconhmm_K3_2`.

**The labels of the conditions.** The label of a condition group is its name, and the label of
another condition is its construct. Where two labels would be equal, a condition gets more words
until they differ. First come its other fields, such as the ligand, and then the name of its project
file. The last word is the reference of the project with the condition ID, such as
`owner:cond-4569449763e3`. When a group has that whole label as its name, the label of
the condition also gets the next free number, such as `_2`.

**The parity mark.** Some families have no check that compares their fits with an independent
result. The line of each fit of such a family ends in `no parity evidence`. In a scan, these
families are `kmeans_vbhmm` and `vbfret`
([what each fit can be used for](reference/exports.md#what-each-fit-can-be-used-for)).

**The scores.** The line of each candidate gives its score and the type of the score. `best` marks
the largest score among the fits of one scan, one condition and one family that read the same
traces. Scores of different families cannot be compared, because they are not the same quantity.

`kmeans_vbhmm` has no `best`, because its score does not compare state counts. For `vbfret`, Tether
adds up the best score of each trace. Each trace can use fewer states than the state count, so a
larger count seldom lowers the sum. Do not take `best` as the number of states of that family.

**Stopping a scan.** The candidates that are stored stay. `tether scan retry` runs the other fits.

**In a recipe.** A `scan run` step with a fit that was not stored fails. When `tether run --resume`
runs the step again, it makes a new scan with new names. To run only the missing fits, use
`tether scan retry`.

### Example — two conditions, two state counts

```console
$ tether scan run exp.tether "WT and mutant" --each-condition --nstates 2,3 --seed 1
exp.tether: 3 of 4 fits stored
  WT_vbconhmm_K2: WT, 2 states, 6946.85 (ELBO), 40 molecules, 2.1 s
  WT_vbconhmm_K3: WT, 3 states, 6973.46 (ELBO), best, 40 molecules, 2.6 s
  Mutant_vbconhmm_K2: Mutant, 2 states, 5120.18 (ELBO), best, 31 molecules, 1.8 s
  Mutant, vbconhmm, 3 states: fit failed (see the job)
tether scan run: Mutant_vbconhmm_K3 failed (job 5f0c1d9ab2e4): the sidecar timed out
```

The numbers above are an example, not a reference result. The warning line on stderr is left out.

## `tether scan retry`

```text
tether scan retry [-h] [--job ID] [--max-restarts N] [--sidecar-timeout SECONDS]
                  [--sidecar-python PATH]
                  project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project of the scan. |
| `--job ID` | every fit that was not stored | Run only this job. ID is its id, or the first characters of it. Give it again for more. |

The other options are those of [`tether scan run`](#tether-scan-run). Without `--job`, the command
runs each scan fit that failed, was cancelled or interrupted, or did not start. Each fit keeps its
name, its settings and its seed. The stored candidates do not change. The output lists every fit of
the scan.

Each fit takes the version that the scan took. When the set has a later version, or its data
changed, the fit fails, and the message says why. Run a new scan then.

For a set of apparent E, a new correction does not count as such a change, so the fit runs on the
changed traces. Tether does not compare it with the earlier fits of the scan. It marks a fit as
`best` only among the fits of the same traces, so one family can have two. When a family has fits
of different traces, a fit that is alone with its traces has no `best`. To compare all the state
counts, run a new scan.

### Example — run the failed fit again

```console
$ tether scan retry exp.tether --job 5f0c1d9ab2e4 --sidecar-timeout 3600
exp.tether: 1 of 1 fits stored
  WT_vbconhmm_K2: WT, 2 states, 6946.85 (ELBO), 40 molecules, 2.1 s
  WT_vbconhmm_K3: WT, 3 states, 6973.46 (ELBO), best, 40 molecules, 2.6 s
  Mutant_vbconhmm_K2: Mutant, 2 states, 5120.18 (ELBO), 31 molecules, 1.8 s
  Mutant_vbconhmm_K3: Mutant, 3 states, 5133.72 (ELBO), best, 31 molecules, 4.4 s
```

## `tether scan list`

```text
tether scan list [-h] [--json] project [analysis_set]
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | each one | The name or the id of the set. |
| `--json` | off | Print one JSON document in place of the text. |

The command opens the project read-only and takes no lock. It lists each stored candidate of each
version of the set, under one line for each group of fits that can be compared.

**The rank.** Tether ranks a fit only among the fits of one group. They have the same version,
condition, family, type of score and clip range, and they read the same data. The rank counts the
fits of all scans. So it can differ from the `best` of `tether scan run`, which counts the fits of
one scan. A fit that cannot be ranked says why.

Two groups can differ only in their data, for example when a fit was run again after a trace
changed. The line of each group then gives the start of the checksum of its data.

**The marks.** `ACTIVE` marks the active fit of its version or its condition. `stale` gives each
reason that a candidate is stale. A stale candidate cannot be selected. `no parity evidence` is the
mark that [`tether scan run`](#tether-scan-run) prints.

### Example — one family, three state counts

```console
$ tether scan list exp.tether WT
WT, version 1: 3 candidate(s)
  whole version, vbconhmm (ELBO), clip -1 to 2
    all_vbconhmm_K1: 1 states, 6110.2, rank 3
    all_vbconhmm_K2: 2 states, 6973.46, rank 1, ACTIVE
    all_vbconhmm_K3: 3 states, 6946.85, rank 2
```

The numbers above are an example, not a reference result.

## `tether scan report`

```text
tether scan report [-h] -o FILE [--set-version N] [--condition NAME] [--json]
                   project analysis_set
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `-o FILE`, `--output FILE` | *(required)* | The report to write. The name must end in `.json`. A PNG image goes beside it. |
| `--set-version N` | the latest | Refuse unless N is the latest version of the set. |
| `--condition NAME` | the whole version | The fits of this condition, by its label, its condition ID or its condition group. |
| `--json` | off | Print one JSON document in place of the text. |

The report holds each candidate that a person can choose from, with its score, its rank, its states
and its marks. Each state has its mean E, its standard deviation and its population. The value
`sd_source` says where the standard deviations come from: the model, or the frames of each state.
It is the file that `tether scan select` writes, but with no selected fit. The command does not
write the project.

Beside the JSON file, Tether writes a PNG image with the same name, such as `fits.png`. It shows the
data of each candidate with its states, and the score against the number of states for each group.

Tether never replaces a report, because it can be the evidence of an approval. When one of the two
files is there, the new report gets the next free name, such as `fits-2.json` and `fits-2.png`. When
the files already hold the same comparison, Tether writes nothing and prints the name.

## `tether scan select`

```text
tether scan select [-h] --report FILE [--set-version N] [--condition NAME]
                   [--by NAME] [--json]
                   project analysis_set candidate
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that stores the set. |
| `analysis_set` | *(required)* | The name or the id of the set. |
| `candidate` | *(required)* | The name of the candidate, as `tether scan list` prints it. |
| `--report FILE` | *(required)* | The report to write as the evidence. The name must end in `.json`. A PNG image goes beside it. |
| `--set-version N` | the latest | Refuse unless N is the latest version of the set. |
| `--condition NAME` | the whole version | The fits of this condition, by its label, its condition ID or its condition group. |
| `--by NAME` | your login name | The name of the person who selects the fit. |
| `--json` | off | Print one JSON document in place of the text. |

The candidate becomes the [active fit](reference/tether-format.md#active-fits) of the version, or of
one condition of it. The selection is the approval step `fit.select`
([ADR-0102](adr/0102-a-batch-run-stops-at-an-approval-step-or-applies-a-recipe-policy.md)). So the
project records the name of the person and the checksums of the report and of its PNG image.

Another selection for the same version and condition replaces the active fit. The earlier candidate
stays. Each result that was made from it becomes stale. The command holds the lock of the project
for a short time.

**In a recipe.** A `scan select` step names no candidate, and Tether refuses one that does. A fit
can have another name in another project, so the policy names what to select:

- `best-score` takes the best score of one `family`,
- `model` takes the fit of one `family` with `n_states` states.

With no policy, the run stops with exit code `4`, and a person selects the fit. A step that finds a
current active fit keeps it. So `tether run --resume` goes on after the selection.

### Example — select the fit with two states

```console
$ tether scan select exp.tether WT all_vbconhmm_K2 --report runs/fits.json --by "A. Curator"
exp.tether: the active fit is all_vbconhmm_K2, selected by A. Curator
  whole version, vbconhmm (ELBO), clip -1 to 2
    all_vbconhmm_K1: 1 states, 6110.2, rank 3
    all_vbconhmm_K2: 2 states, 6973.46, rank 1, ACTIVE
    all_vbconhmm_K3: 3 states, 6946.85, rank 2
Report: runs/fits.json
```

## `tether results`

List, show and export the [result snapshots](reference/tether-format.md#result-snapshots) of a
project. A result is the record of one exported figure. It says what the figure was drawn from, and
it holds the data tables and the checksum of each file. One subcommand has three forms:

| Form | What it does |
|---|---|
| [`tether results list`](#tether-results-list) | Prints one line for each result. |
| [`tether results show`](#tether-results-show) | Prints the record of one result. |
| [`tether results export`](#tether-results-export) | Writes the data tables and the record of one result to a folder. |

**The project does not hold the figures.** It holds the data tables and the record. So no form
writes a PDF, SVG or PNG file. Keep the files of the first export. The record has the SHA-256 of
each one, so you can check that a file is the one of the result.

Each form opens the project read-only and takes no lock. A stale result stays in the list, and you
can show and export it.

**Exit codes:**

- `0`: the command is done.
- `1`: the command failed. For example, a stored table does not match its checksum. A subset export
  has the record of a result but not its tables, so its result cannot be exported.
- `2`: bad command-line arguments, or a refusal. Nothing was written.

## `tether results list`

```text
tether results list [-h] [--json] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that has the results. |
| `--json` | off | Print one JSON document in place of the text. |

Each line gives the number of the result, its plot, its analysis set and the time of the figure. A
stale result has `STALE` and the reason.

## `tether results show`

```text
tether results show [-h] [--json] project result
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that has the result. |
| `result` | *(required)* | The number of the result. |
| `--json` | off | Print one JSON document in place of the text. |

A figure [reads one project](reference/exports.md#a-figure-of-a-set-reads-one-project). When the
analysis set has molecules in other projects, a line for each series that leaves some out gives
their number. It does so for each stored result, whatever version of Tether made it.

With `--json`, the key `record` holds the stored record with all its keys
([result snapshots](reference/tether-format.md#result-snapshots)). The key
`molecules_in_other_projects` has the label and the number of each series. The number is `null`
when it is [not known](reference/exports.md#a-figure-of-a-set-reads-one-project).

### Example — one result

```console
$ tether results show exp.tether 3
result 3: population_apparent_e_histogram, WT version 1, 2026-12-27T21:10:42+00:00
  res-6b2d9e4f8a1c4735b0d6e2f9a8c3b517, saved by A. Curator, 2026-12-27T21:10:43.512201+00:00
  series WT: 371 molecules
  figure pdf: fig2.pdf, 18344 bytes, sha256 5d0c…
  table data: fig2.csv, 2210 bytes, sha256 91fe…
  provenance: fig2.provenance.json, 4120 bytes, sha256 c37a…
  footer: The plot shows apparent E. …
```

The checksums and the footer are cut here. The command prints them whole.

## `tether results export`

```text
tether results export [-h] -o FOLDER [--json] project result
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | The `.tether` project that has the result. |
| `result` | *(required)* | The number of the result. |
| `-o FOLDER`, `--output FOLDER` | *(required)* | The new folder to write to. |
| `--json` | off | Print one JSON document in place of the text. |

The command writes each data table with the name and the exact bytes of the first export. It also
writes `result-<number>.json`, the stored record. Tether makes the folder and refuses one that is
there already.

### Example — write the tables of a result

```console
$ tether results export exp.tether 3 -o tables
exp.tether: result 3
  table data: tables/fig2.csv
  record: tables/result-3.json
  The project does not hold the figure files; the record names them.
```

## `tether compute-feature-values`

Compute the feature values of every molecule of a project. The quality ranker and the
similar-trace search read them. In the application, **Compute now** runs the same command on the
open project. It is in the **Ranker** dock and in the **Similar traces** dock. The extraction
page runs it too, with the option **Compute the feature values after the extraction**.

```text
tether compute-feature-values [-h] [--missing-only] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project of the molecules. |
| `--missing-only` | off | Write nothing when every molecule has its values already. |

The values come from the background-subtracted traces. Each trace is cut to its analysis
window, and rejected molecules are included, because the ranker learns from them. The project
keeps one table of values. So when any molecule has no values, the command computes the values
of every molecule again. Tether writes the table only at the end, so a command that stops
writes nothing.

A change of an analysis window removes the table, because its values no longer match the
window. Run the command again after such a change.

**Exit codes:**

- `0`: Tether wrote the values, or `--missing-only` found nothing missing.
- `1`: the read or the write failed, for example because the project is locked or an analysis
  window changed during the command.
- `2`: Tether refused the command before any write. It refuses a project that cannot be opened,
  a project with no molecules and a project with no background-subtracted traces.

### Example — compute the values of a new project

```console
$ tether compute-feature-values exp.tether
exp.tether: computed the feature values of 184 molecules
$ tether compute-feature-values exp.tether --missing-only
exp.tether: every molecule has its feature values; nothing written
```

## `tether metadata`

Show, or give, the metadata of the movies of a project. The metadata are the frame time, the
pixel size and the channel roles (which half is the donor). Each value has an **origin**:

- `file`: Tether read it from the movie. The sources are the ImageJ `finterval`, the ImageJ
  pixel size in µm and the channel crops of an imported `.tmap`.
- `user`: a person gave it. A native extraction records the channel roles as `user`, because
  `--donor-side` names the donor half.
- `unknown`: there is no value.

A frame time is **verified** only when it comes from the file, or when you confirm it in a second
call. A value that you type stays not verified until you confirm it. The Analyze section, `tether
save-composition` and `tether open-composition` permit rates in s⁻¹ only when the frame time of
each movie of the plot is verified. Without that, the rates are per frame.

```text
tether metadata [-h] [--movie MOVIE_ID] [--frame-time SECONDS] [--pixel-size UM]
                [--confirm-frame-time] [--json]
                project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | *(required)* | Path to the `.tether` project. |
| `--movie MOVIE_ID` | the only movie | The movie to change. It is required when the project has more than one movie. |
| `--frame-time SECONDS` | none | Give the frame time, in seconds (origin `user`, not verified). |
| `--pixel-size UM` | none | Give the pixel size, in µm per pixel (origin `user`). |
| `--confirm-frame-time` | off | Mark the frame time of the movie as verified. Tether refuses it in the same call as `--frame-time`. |
| `--json` | off | Print the records as JSON in place of text. |

With no option, the command changes nothing and prints each movie. A value of `0` means unknown.
Tether keeps the values beside the `/movies` table. `/movies.frame_time` keeps the value from
the file ([`.tether` file format](reference/tether-format.md#movies-one-row-per-source-movie)).

**Exit codes**: see the `tether metadata` column of the [exit-code table](#exit-codes).

### Example — give a frame time, then confirm it

```console
$ tether metadata run.tether --frame-time 0.1
mov-…:
  frame time: 0.1 s (user, not verified)
  pixel size: 0 um (unknown)
  channel roles: user
$ tether metadata run.tether --confirm-frame-time
```

## `tether export`

Write the results of one or more `.tether` projects to files that another tool can read. The
command has three forms. Each form calls one function of `tether.project.export`. So the file is
the same file that the function writes for the same settings. The
[Exports reference](reference/exports.md) tells what each file contains.

| Form | Writes | Function |
|---|---|---|
| `tether export table` | one CSV row per molecule | `export_molecule_table_csv` |
| `tether export traces` | the Deep-LASI donor and acceptor trace matrix | `export_deeplasi_txt` |
| `tether export subset` | a smaller `.tether` without the movie | `export_subset_tether` |

These rules apply to all three forms:

- **The project is only read.** The export takes no lock on it. It does not change the project
  or its `<file>.lock` file. You can export a project that another user has open.
- **Every export writes a provenance file.** Its name is the name of the export with
  `.provenance.json` added. It records the Tether version, the source project and the settings
  ([what the provenance file records](reference/exports.md#provenance-file)).
- **An existing file is kept.** If the export or its provenance file exists, the export stops
  with exit code `1`. The message tells you to give `--overwrite`.
- **`subset` does not replace a project that another writer holds.** A subset is a project. So
  with `--overwrite`, `tether export subset` holds the writer lock of the destination project
  while it writes, as the application's export does.
    - If another writer holds that project, the export stops with exit code `1` before it
      writes. A Tether window that has the project open is such a writer, and so is a batch run.
    - The message names the holder:
      `out.tether.lock is locked: held by ana@lab-pc (pid 4242, acquired 2026-12-06T09:30:00+00:00)`.
      The project and its lock file stay as they were.
    - If another writer takes the lock over while the export runs, the export stops before it
      replaces the project: `out.tether.lock lock ownership changed before publish`.
    - When no writer holds the project, the export replaces it and then releases the lock. A
      `<file>.lock.guard` file stays beside the project, as after every writer lock.
- **An input project is never a destination.** An output path that is the project itself, or a
  hard link to it, stops the export with exit code `1`:
  `subset out_path movie.tether is the source project; refusing to overwrite`.
    - With several projects, Tether checks every export and provenance file against every
      project that you gave, before the first export starts. A match stops the command with exit
      code `1`, and nothing is written.
    - So `movie.tether` and `movie-subset.tether` exported into one folder cannot replace the
      second project with the subset of the first, not even with `--overwrite`.
    - Tether refuses the `<file>.lock` file of a project that you gave in the same way.
- **Two exports never share a file.** Two outputs or provenance files that are hard links to one
  existing file stop the command with exit code `1` before the first export. This is also true
  with `--overwrite`, because the second export would replace the file of the first. `subset`
  replaces its `.tether` file with a new one, which breaks the link. So for `subset`, Tether
  compares only the provenance files.
- **Several projects go into a folder.** Give several projects, and `-o` names a folder. Tether
  makes the folder if necessary, and names each export after its project: `<project>.csv`,
  `<project>-donc-accc-w.txt` or `<project>-subset.tether`.
    - Two projects with the same file name would write the same export. Names that differ only in
      uppercase and lowercase count as the same. That command stops with exit code `2` before it
      writes a file.
    - A project that fails does not stop the others. The command then exits `1`.
- **Each export prints one line,** the number of molecules and the path:
  `Exported 412 molecule(s) -> molecules.csv`.

**Exit codes**: see the `tether export` column of the [exit-code table](#exit-codes). The three
forms share one set of exit codes.

### Example — the molecule table of every project after a batch run

> **Make the folder first.** If the pattern matches only one project, `-o` names the file to
> write, unless it is an existing folder.

```bash
mkdir tables
tether export table projects/*.tether -o tables
```

```powershell
# Windows PowerShell has no shell glob expansion for native commands
mkdir tables
tether export table (Get-ChildItem projects\*.tether) -o tables
```

With two projects, the output is one line for each project:

```console
Exported 412 molecule(s) -> tables/movie_010.csv
Exported 455 molecule(s) -> tables/movie_011.csv
```

## `tether export table`

Write one CSV row per molecule: the stored per-molecule fields and the apparent-E summary
([Molecule-table CSV](reference/exports.md#1-molecule-table-csv)). The table includes rejected
molecules, with `reject` in the `curation_label` column. The command prints the
[apparent-E warning](#the-apparent-e-warning) on stderr.

```text
tether export table [-h] -o OUTPUT [--overwrite]
                    [--intensity-quantity {corrected,raw}]
                    [--exclude-rejected] [--spreadsheet-safe]
                    projects [projects ...]
```

| Argument | Default | Meaning |
|---|---|---|
| `projects` | *(required, one or more)* | One or more `.tether` projects to read. |
| `-o OUTPUT`, `--output OUTPUT` | *(required)* | The `.csv` file to write. With several projects, or an existing folder, it is a folder with one `<project>.csv` per project (note 1). |
| `--overwrite` | off | Replace an existing output file and its provenance file. |
| `--intensity-quantity {corrected,raw}` | `corrected` | Which trace layer to read (`intensity_quantity`). |
| `--exclude-rejected` | off | Leave rejected molecules out of the table (`include_rejected=False`). |
| `--spreadsheet-safe` | off | Write a `'` before each text cell that a spreadsheet can read as a formula (`spreadsheet_safe=True`, note 2). |

**Notes**

1. Tether creates the folder if it is absent.
2. Without this option, each text cell is written as it is stored. A spreadsheet can then read a
   tag such as `=pilot` or `-1 state` as a formula. A script can read either form
   ([text that a spreadsheet reads as a formula](reference/exports.md#text-that-a-spreadsheet-reads-as-a-formula)).

```console
$ tether export table movie.tether -o molecules.csv
Exported 412 molecule(s) -> molecules.csv
```

## `tether export traces`

Write the per-frame donor and acceptor traces as a Deep-LASI trace matrix
([Deep-LASI trace matrix](reference/exports.md#2-deep-lasi-trace-matrix-txt)). `-o` always names
a folder. The file in it is named `<project>-donc-accc-w.txt`. Tether refuses an `-o` that ends
in `.txt` and does not exist yet, with exit code `2`, because it is almost certainly a file name.
The matrix leaves out rejected molecules.

```text
tether export traces [-h] -o OUTPUT [--overwrite]
                     [--intensity-quantity {corrected,raw}]
                     [--include-rejected] [--molecule-key KEY]
                     projects [projects ...]
```

| Argument | Default | Meaning |
|---|---|---|
| `projects` | *(required, one or more)* | One or more `.tether` projects to read. |
| `-o OUTPUT`, `--output OUTPUT` | *(required)* | The folder to write one `<project>-donc-accc-w.txt` in for each project. Tether creates it if it is absent. |
| `--overwrite` | off | Replace an existing output file and its provenance file. |
| `--intensity-quantity {corrected,raw}` | `corrected` | Which trace layer to read (`intensity_quantity`). |
| `--include-rejected` | off | Keep rejected molecules (`include_rejected=True`). |
| `--molecule-key KEY` | every molecule | Export only this molecule. Give the flag again for each further molecule (`molecule_keys`). |

> **Export one movie at a time when the movies of a project have different lengths.** All
> molecules in one file share one frame axis. So give the `--molecule-key` values of one movie.
> Otherwise the export stops with exit code `1` and names the frame ranges.

```console
$ tether export traces movie.tether -o traces
Exported 382 molecule(s) -> traces/movie-donc-accc-w.txt
```

## `tether export subset`

Write a self-contained `.tether` project of the selected molecules, without the movie
([Subset `.tether`](reference/exports.md#3-subset-tether)). It leaves out rejected molecules and
the raw traces.

```text
tether export subset [-h] -o OUTPUT [--overwrite] [--include-rejected]
                     [--include-raw] [--molecule-key KEY]
                     [--curator-alias PREFIX]
                     projects [projects ...]
```

| Argument | Default | Meaning |
|---|---|---|
| `projects` | *(required, one or more)* | One or more `.tether` projects to read. |
| `-o OUTPUT`, `--output OUTPUT` | *(required)* | The `.tether` file to write. With several projects, or an existing folder, it is a folder with one `<project>-subset.tether` per project (note 1). |
| `--overwrite` | off | Replace an existing output file and its provenance file, only when no other writer holds that project (note 2). |
| `--include-rejected` | off | Keep rejected molecules (`include_rejected=True`). |
| `--include-raw` | off | Also embed the raw and background traces (`include_raw=True`). |
| `--molecule-key KEY` | every molecule | Export only this molecule. Give the flag again for each further molecule (`molecule_keys`). |
| `--curator-alias PREFIX` | names are kept | Replace each stored user name with `PREFIX-1`, `PREFIX-2` and so on (`curator_alias`). With several projects, each copy numbers its own names. |

**Notes**

1. Tether creates the folder if it is absent.
2. Tether holds the writer lock of the destination project while it writes. Another writer that
   holds it stops the export with exit code `1`, and the message names the holder
   ([the rules of `tether export`](#tether-export)). If a Tether of yours stopped on this
   computer while it held the lock, the message also names
   [`tether lock recover`](#tether-lock-recover).

```console
$ tether export subset movie.tether -o accepted.tether
Exported 382 molecule(s) -> accepted.tether
```

To share a copy without your user name, give a prefix:

```bash
tether export subset movie.tether -o shared.tether --curator-alias curator
```

A blank prefix fails the export of that project. So does a prefix that contains a user name
stored in the project. Tether then writes no file for that project, still exports the other
projects and exits `1`.

## `tether apertures`

Write the aperture and background report of one movie before the run. It is the report that
the **Apertures and background** view of the Prepare page saves
([Check the apertures before the run](how-to/extract-traces.md#check-the-apertures-before-the-run)).
The command previews the movie as the extraction would run it. It writes nothing to a project.
It calls the same two functions as the page. So for the same inputs the two write the same files.

```text
tether apertures [-h] --json FILE [--png FILE] [--profile FILE] [--map FILE | --tmap FILE]
                 [--window PX] [--disk-radius PX] [--ring-inner PX] [--ring-outer PX]
                 [--molecule N] [--overwrite] movie
```

| Argument | Default | Meaning |
|---|---|---|
| `movie` | *(required)* | The dual-channel movie. |
| `--json FILE` | *(required)* | The JSON report to write: the options, the aperture geometry, the counts, every spot with its mark, and the preview traces of each `--molecule`. |
| `--png FILE` | none | A PNG of the mean frame with the aperture and the background ring of every spot, coloured by mark. |
| `--profile FILE` | none | An [extraction profile](#extraction-profiles) with the options. Without one, the default options. |
| `--map FILE` | none | A channel map file for the registration. Without `--map` or `--tmap`, a native fit. |
| `--tmap FILE` | none | A Deep-LASI `.tmap` for the registration. |
| `--window PX` | the profile's | The aperture / crop-box side length, odd. |
| `--disk-radius PX` | the profile's | The radius of the signal aperture. |
| `--ring-inner PX` | the profile's | The inner radius of the background ring. |
| `--ring-outer PX` | the profile's | The outer radius of the background ring. |
| `--molecule N` | none | A molecule whose preview traces the report carries. Give it again for more. |
| `--overwrite` | off | Replace an existing report. Without it the command refuses. An output that is one of the inputs (the movie, the profile, the `--map` or the `--tmap` file, also through a symlink or a hard link) is refused even with it, and so are `--json` and `--png` naming one file. |

For example:

```sh
tether apertures movie.tif --json apertures.json --png apertures.png --profile profile.json --molecule 0
```

Each spot of the report has a mark:

- `at-edge`: its crop leaves the donor or the acceptor channel, so the run skips it.
- `overlap`: its aperture overlaps the aperture of its nearest molecule.
- `no-partner`: the `partner-in-both` rule skips it, because no acceptor spot is near it.
- `ok`: none of these.

The command prints the counts. It exits `0` when it wrote the report. It exits `1` when the
review failed, for example when the preview stopped before the traces. It exits `2` when it
refused the options, an existing output, or an output that is an input or the other output.

## `tether package`

Write, check and verify the deposit package of one or more projects. A *package* is one folder.
It holds the projects and each source movie and map file that they record. It also holds a
`manifest.json` with the SHA-256 of each file, and a `README.txt`
([ADR-0166](adr/0166-a-package-is-a-folder-of-copied-files-and-one-manifest-of-their-paths-checksums-and-links.md)).
[`tether deposit`](#tether-deposit) sends a package to Zenodo. The command has three forms:

| Form | What it does |
|---|---|
| [`tether package check`](#tether-package-check) | Checks the sources and the size of the package before it is written. It writes only its report. |
| [`tether package create`](#tether-package-create) | Writes the package into a new folder. |
| [`tether package verify`](#tether-package-verify) | Reads a written package again and lists each problem. |

These rules apply to all the forms:

- **No form sends anything to a network**, and no form changes a project.
- **Check first.** `tether package check` gives the report of each source that stops the
  package. `tether package create` refuses a package that is not complete and writes nothing.
- **Give the map files.** A project records only the name and the checksum of each map file
  that its calibration used. Give each map file with `--map`.
- **Give the figure files.** A project records only the name, the size and the checksum of each
  figure file of a result. To put these files in the package, give each one with `--figure`.
- **A recipe can run each form.** A `package check` or `package verify` step that finds a
  problem fails, for the reason that the form exits `3`.

## `tether package create`

Write the package of the projects into a new folder. Tether copies each project, each source
movie and each map file byte for byte. It then writes `manifest.json` and `README.txt`. Before it
writes, Tether plans the package. A plan with a missing source, or with a source whose project
records no checksum, is refused, and nothing is written.

```text
tether package create [-h] -o OUTPUT [--map FILE] [--analysis-set SET/vN] [--result N]
                      [--figure FILE] [--download] project [project ...]
```

| Argument | Default | Meaning |
|---|---|---|
| `projects` | required | One `.tether` project or more: the `project [project ...]` of the usage line. |
| `-o OUTPUT`, `--output OUTPUT` | required | The folder of the package. It must not exist. |
| `--map FILE` | none | A map file that a calibration of the projects used. Give `--map` once for each file. |
| `--analysis-set SET/vN` | none | Also put version `N` of the analysis set `SET` in the package. `SET` is its name or its id. Give the option once for each version. |
| `--result N` | none | Also put result snapshot `N` in the package, by its number or its id. Give the option once for each result. |
| `--figure FILE` | none | A figure file or the provenance file that the export of a result of the package wrote. Give the option once for each file. |
| `--download` | off | Also read each file that a cloud provider keeps as a placeholder. The read downloads the file. |

The output gives the folder, the number of files, the bytes and the SHA-256 of `manifest.json`.
`tether deposit` binds a draft to that SHA-256.

**Cloud placeholders.** To write a package, Tether reads each file, and to read a
[placeholder](#tether-package-check) is to download it. So without `--download`, Tether refuses a
package that has a placeholder. It names each one with the bytes that the read downloads, exits
`2` and writes nothing. The placeholder can be a project, a map file, a source or a frame file of
a `.vsi` source. A `.vsi` source has one line, with the bytes of the movie and all its frame files.

To download the files and write the package, give `--download`. In a recipe step, set `download`
to `true`. When a project is a placeholder, Tether does not read it, so it cannot name the
sources of that project ([#2204](https://github.com/bioedca/tether/issues/2204)).

**Analysis sets and results.** A package can also hold the frozen version of an
[analysis set](reference/tether-format.md#analysis-sets), or a result snapshot with its data
tables and its analysis set. Give the project that stores it. Tether then adds each project that
takes part in the set, from the path that the first project records. If a project moved, give its
new path as a `project` too.

Tether refuses a project that does not have each molecule, each movie and each data table of the
record. A copy of some molecules is such a project. The output has a `note` line when the data
changed after the set was frozen, or when the result is stale. A note does not stop the package.
In a recipe step, the fields are `analysis_sets` and `results`
([#1853](https://github.com/bioedca/tether/issues/1853)).

**Figure files.** A project does not hold the figure files of a result, nor the
`.provenance.json` file of its export. To put them in the package, give each one with `--figure`.
Tether compares the SHA-256 of the file with the checksums of the results of the package. So you
can move or rename the file, but not change it. In the package, the file has the name that the
export gave it, and a link to its result.

Tether refuses a file with another checksum, and the message names the file. A `note` line names
each file of a result that you did not give, and the package is still written. In a recipe step,
the field is `figure_files` ([#2432](https://github.com/bioedca/tether/issues/2432)).

**Exit codes:**

- `0`: Tether wrote the package.
- `1`: the package could not be written. Tether removes the part that it wrote.
- `2`: bad command-line arguments, a folder that exists, a project that is not readable, or a
  package that is not complete. Also a cloud placeholder without `--download`. Also an analysis
  set or a result that no given project has. Also a file for `--figure` that no result of the
  package records. Nothing was written.

### Example — write the package of two projects

```console
$ tether package create exp1.tether exp2.tether --map beads.npz -o exp-package
Wrote the package exp-package: 9 files, 3214800640 bytes
  manifest SHA-256: 6f1d0c3a9e8b7f2a4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3
```

### Example — write the package of a result

```console
$ tether package create day1.tether --result 3 --figure fig2.pdf --figure fig2.provenance.json -o result-package
Wrote the package result-package: 14 files, 3215312896 bytes
  manifest SHA-256: 1c0f5a7e9b3d2468ace013579bdf02468ace13579bdf02468ace013579bdf024
```

## `tether package check`

Check the package of the projects before it is written. Tether reads each source and compares
its SHA-256 with the checksum that its project records. It also compares the size and the number
of files with the limits of one Zenodo record, and says what to do above a limit. Tether does
not divide one data set over several records. The check writes only its report.

```text
tether package check [-h] [--map FILE] [--analysis-set SET/vN] [--result N]
                     [--figure FILE] [--download] [--report FILE] [--json]
                     project [project ...]
```

| Argument | Default | Meaning |
|---|---|---|
| `projects` | required | One `.tether` project or more: the `project [project ...]` of the usage line. |
| `--map FILE` | none | A map file that a calibration of the projects used. Give `--map` once for each file. |
| `--analysis-set SET/vN` | none | Also put version `N` of the analysis set `SET` in the package. `SET` is its name or its id. Give the option once for each version. |
| `--result N` | none | Also put result snapshot `N` in the package, by its number or its id. Give the option once for each result. |
| `--figure FILE` | none | A figure file or the provenance file that the export of a result of the package wrote. Give the option once for each file. |
| `--download` | off | Also read each file that a cloud provider keeps as a placeholder. The read downloads the file. |
| `--report FILE` | none | Write the JSON report to `FILE`. |
| `--json` | off | Print the JSON report instead of the text lines. |

The text names each file that is missing or that Tether cannot read. It also names each source
whose project records no checksum and each source with another checksum. A source that changed
during the check is in the last group. The text then gives the size, the number of files and
the limits. Above a limit, it gives the advice. The JSON report holds the same data and the
advice ([#952](https://github.com/bioedca/tether/issues/952)).

**Cloud placeholders.** A provider such as OneDrive can keep a file in the cloud, with only a
placeholder on this computer. To read the file is to download it. So the check does not read a
placeholder: it names each one with the bytes that the read downloads, and it exits `3`. To
download and check these files, give `--download`. An earlier report that is a placeholder is
not read either: without `--download`, the check refuses that path for `--report`
([#1899](https://github.com/bioedca/tether/issues/1899)).

**Changed data.** The text has a `note` line when the data changed after an analysis set was
frozen, or when a result is stale. In the JSON report, the field `notes` lists these notes. The
list is empty when nothing changed and each file of each result was given. A note does not stop
the package and does not change the exit code
([#2431](https://github.com/bioedca/tether/issues/2431)).

**Figure files.** The check takes the same `--figure` files as
[`tether package create`](#tether-package-create). Each file of a result that you did not give is
in a `note` line too ([#2432](https://github.com/bioedca/tether/issues/2432)).

**The limits are an estimate.** Tether compares the package with the limits that Zenodo
documented on the date in the output. Zenodo can change them, and your draft can have more
storage. The check does not read the storage of a draft.

**Exit codes:**

- `0`: each source is present and has the checksum that its project records. A package above a
  limit also exits `0`, and the output gives the advice.
- `1`: the report could not be written.
- `2`: bad command-line arguments, or a map file that is the map of no calibration. Also an
  analysis set or a result that no given project has. Also a file for `--figure` that no result of
  the package records. Also a report path that names an existing
  file other than an earlier report.
- `3`: a file is missing, cannot be read or is a placeholder that was not read. Also a source
  that has no recorded checksum or another checksum.

## `tether package verify`

Read a written package again. Tether reads `manifest.json`, then compares the size and the
SHA-256 of each file with the manifest. It also compares the links of each file with the project
copies in the package. An analysis set, a result and a data table must be the ones that the copies
store. A figure file must have the checksum that its result records. It writes nothing.

```text
tether package verify [-h] [--json] package
```

| Argument | Default | Meaning |
|---|---|---|
| `package` | required | The folder of the package. |
| `--json` | off | Print one JSON object: the folder, the SHA-256 of `manifest.json`, `whole` and the list of problems. |

**Exit codes:**

- `0`: the package is whole.
- `1`: a file of the package could not be read.
- `2`: bad command-line arguments, or a folder that is not a package that this Tether reads.
- `3`: the package has a problem. One line names each problem. A `README.txt` that is not UTF-8
  is a problem too.

## `tether deposit`

Send a package to Zenodo, and publish it. The command has six forms. Four of them are service
commands, and a recipe step can name them. `tether deposit publish` and `tether deposit token` are
not. So no recipe can publish ([#958](https://github.com/bioedca/tether/issues/958)), and no recipe
can change a token.

| Form | What it does |
|---|---|
| [`tether deposit draft`](#tether-deposit-draft) | Makes a draft for a package, or continues one, records it in the project and sets its metadata. |
| [`tether deposit upload`](#tether-deposit-upload) | Sends each file of the package that the draft does not hold complete. |
| [`tether deposit reconcile`](#tether-deposit-reconcile) | Compares the files of the draft with the files of the package. It changes nothing. |
| [`tether deposit status`](#tether-deposit-status) | Prints each deposit of the project, and stores a publication that Zenodo shows. |
| [`tether deposit publish`](#tether-deposit-publish) | Publishes a draft. **A publication cannot be undone.** |
| [`tether deposit token`](#tether-deposit-token) | Keeps, tests or removes the Zenodo token of a site on this computer. |

> **Warning.** A publication cannot be undone. Zenodo keeps a published record and its files,
> and its DOI is permanent. Test the whole deposit on the sandbox site first, with `--sandbox`.

These rules apply to all the forms:

- **The site.** `--sandbox` sends to the sandbox site, `https://sandbox.zenodo.org`. A sandbox
  record is a test and never a publication: its DOI does not resolve, and the project never
  gives a citation for it. Without `--sandbox`, the form sends to `https://zenodo.org`. The
  first output line of each form names the site, and so does each error line.
- **The token.** Tether reads the personal access token of the site from the variable
  `ZENODO_TOKEN`, or else from the credential store of the operating system
  ([#954](https://github.com/bioedca/tether/issues/954)). The token needs the scopes
  `deposit:write` and `deposit:actions`. No output and no recipe holds the token. Without a
  token, the form exits `2` and sends nothing. [`tether deposit token`](#tether-deposit-token)
  puts a token in the credential store.
- **The project records each draft.** A draft is bound to the SHA-256 of the `manifest.json` of
  its package. `upload`, `reconcile` and `publish` send only to a draft that the project holds
  on the site, bound to the package that you give.
- **One upload or publication at a time.** `draft`, `upload` and `publish` hold the writer
  lock of the project for the whole command. If another writer holds the lock, the form exits
  `1` before it sends a request. So close the project in the application first.
- **The metadata.** `tether deposit draft` reads the deposit metadata from a JSON file
  ([#955](https://github.com/bioedca/tether/issues/955)). A file with an error sends nothing.
  When the files are embargoed or restricted, the form prints a notice: the metadata of the
  record stays public.
- **The printed commands.** A form can print the command to run next, or the one that recovers
  from a failure. You can paste each one as it is, because its paths are quoted for your shell.
- **Escaped text.** The text output and the errors escape each character that cannot be printed
  in a stored value or an answer of Zenodo.
- **No test sends to Zenodo.** The tests of these forms replay recorded answers.

## `tether deposit draft`

Make a Zenodo draft for the package and record it in the project. The draft gets the
`manifest.json` of the package first, which binds it to the package. Then Tether sets the
metadata of the draft from the metadata file. Run the form again to continue the draft: without
`--deposit-id`, Tether uses the latest draft that the project holds for the package on the site.

```text
tether deposit draft [-h] --metadata FILE [--deposit-id ID] [--sandbox] project package
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project that records the deposit. |
| `package` | required | The folder of the package. |
| `--metadata FILE` | required | The deposit metadata file (JSON): the title, the authors, the description, the licence and the access. |
| `--deposit-id ID` | none | Continue this draft. Without it, the latest draft that the project holds for the package on the site, or a new draft. |
| `--sandbox` | off | Send to the sandbox site, a test that is never a publication. |

Tether takes the writer lock first, and then chooses the draft. So a second command for the same
package continues the draft of the first one, and does not make another.

Tether records the draft before it sends the metadata. If Zenodo then refuses the metadata, the
project still holds the draft. Run the form again to set the metadata.

**Exit codes:**

- `0`: the project records the draft, and its metadata is set.
- `1`: Zenodo refused a request, the network failed, or the project could not record the draft.
  The message gives the deposit id of a draft that Zenodo made.
- `2`: bad command-line arguments, a metadata file with an error or a missing token. Or a
  deposit id that the project holds as published or for another package. Nothing was sent.

## `tether deposit upload`

Send each file of the package that the draft does not hold complete. Tether keeps each complete
file. It deletes the copy of a file that is not complete and sends the file again from its
start. The files of the draft are the checkpoint: after a stop, run the form again, and Tether
sends only the files that are not complete. Progress lines go to stderr.

```text
tether deposit upload [-h] [--deposit-id ID] [--sandbox] project package
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project that records the draft. |
| `package` | required | The folder of the package. |
| `--deposit-id ID` | none | The draft. Without it, the latest draft that the project holds for the package on the site. |
| `--sandbox` | off | Send to the sandbox site, a test that is never a publication. |

Tether holds the writer lock of the project for the whole upload, and refreshes it while it
sends. If another writer takes the lock, the upload stops. The draft keeps the files that it
holds complete.

**Exit codes:**

- `0`: the draft holds each file of the package complete, and no other file.
- `1`: Zenodo refused a request, the network failed, or another writer holds the lock.
- `2`: bad command-line arguments, a missing token, or no draft of the package in the project.
- `3`: the upload ran, and the draft is not whole. It holds a file that is not in the package.

## `tether deposit reconcile`

Compare the files of the draft with the files of the package, by size and MD5. Tether changes
nothing and takes no lock.

```text
tether deposit reconcile [-h] [--deposit-id ID] [--sandbox] [--json] project package
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project that records the draft. |
| `package` | required | The folder of the package. |
| `--deposit-id ID` | none | The draft. Without it, the latest draft that the project holds for the package on the site. |
| `--sandbox` | off | Read the sandbox site. |
| `--json` | off | Print one JSON object: the site, the deposit id and the lists of files. |

**Exit codes:**

- `0`: the draft is whole.
- `1`: Zenodo refused a request, or the network failed.
- `2`: bad command-line arguments, a missing token, or no draft of the package in the project.
- `3`: the draft is not whole. One line names each file that is not complete, missing or not in
  the package.

## `tether deposit status`

Print each deposit of the project on the site. A published row needs no request, because a
published record never changes. Tether reads each draft on Zenodo. This is how the project gets a
publication whose answer was lost.

When Zenodo shows a draft as published, give its package with `--package`. Tether then compares
each file of the record with the file of the package, by size and MD5, as `tether deposit
reconcile` does for a draft. It stores the publication only when the record holds the package and
no other file. Without the package, Tether stores nothing, because the draft could have changed on
the Zenodo website before it was published.

```text
tether deposit status [-h] [--deposit-id ID] [--package PACKAGE] [--sandbox] [--json] project
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project. |
| `--deposit-id ID` | none | Print only this deposit. |
| `--package PACKAGE` | none | The package folder of a draft that Zenodo shows as published. |
| `--sandbox` | off | Read the deposits of the sandbox site. |
| `--json` | off | Print one JSON object: the site, and for each deposit its row, what Zenodo shows and any error. |

If Zenodo gives the state of a deposit but not the list of its files, the output names the error.
It also shows the state that Zenodo gave, with the DOI of a published record. Tether stores
nothing until it has compared the files. In the JSON output, `remote.files_error` holds the error
and `remote.doi` the DOI.

A published record on the production site prints its citation. `tether status` also shows the
deposit state of the project.

**Exit codes:**

- `0`: Tether read each deposit.
- `1`: a deposit could not be read, or its publication could not be checked or stored. Tether
  still reads the other deposits.
- `2`: bad command-line arguments, a missing token, or a deposit id that the project does not
  hold.

## `tether deposit publish`

Publish a draft of the project. **A publication cannot be undone.** No recipe can run this
form.

The deposit id is the confirmation. The project must hold it as a draft on the site, bound to
the package. The draft must hold each file of the package complete, and no other file.

Just before the request, Tether reads the draft again. A draft whose metadata or files changed during
the check is not published, and neither is one whose project lock another writer took. Then
Tether sends one publish request and reads the record again. It stores the record in the
project with its DOI and its citation data.

```text
tether deposit publish [-h] [--sandbox] project package deposit_id
```

| Argument | Default | Meaning |
|---|---|---|
| `project` | required | The `.tether` project that records the draft. |
| `package` | required | The folder of the package. |
| `deposit_id` | required | The deposit id of the draft, as `tether deposit draft` printed it. |
| `--sandbox` | off | Publish on the sandbox site: a test that is never a publication. |

Tether never sends the publish request again by itself. If the answer is lost, Tether reads the
record again a few times. If Zenodo does not show it as published, the form exits `1` and prints
the `tether deposit status` command to run later. Do not publish again before that.

**Exit codes:**

- `0`: Zenodo published the record, and the project stores it.
- `1`: Zenodo refused the publication, did not confirm it, or the project could not store it.
  The message says which, and what to do next.
- `2`: bad command-line arguments, no deposit id or a missing token. Or a deposit id that is
  not a draft of this project for the package on the site. Nothing was sent.

### Example — a deposit on the sandbox, from the draft to the publication

```console
$ tether deposit draft exp.tether exp-package --metadata metadata.json --sandbox
Site: sandbox (https://sandbox.zenodo.org), a test and never a publication
Made the draft 1021; the project records it, and its metadata is set
  manifest SHA-256: 6f1d0c3a9e8b7f2a4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3
  next: tether deposit upload exp.tether exp-package --deposit-id 1021 --sandbox
$ tether deposit upload exp.tether exp-package --sandbox
Site: sandbox (https://sandbox.zenodo.org), a test and never a publication
The draft 1021 holds each file of the package complete
  files: 9
  warning: a publication cannot be undone
  next: tether deposit publish exp.tether exp-package 1021 --sandbox
$ tether deposit publish exp.tether exp-package 1021 --sandbox
Site: sandbox (https://sandbox.zenodo.org), a test and never a publication
Published the draft 1021: 10.5072/zenodo.1021, https://sandbox.zenodo.org/records/1021
  A publication cannot be undone. The project stores the record.
  This is a test on the sandbox site: its DOI does not resolve.
```

## `tether deposit token`

Keep, test or remove the personal access token of your Zenodo account on this computer. Each site
has its own account and its own token. The form reads no project.

```text
tether deposit token [-h] [--sandbox] {store,test,remove}
```

| Argument | Default | Meaning |
|---|---|---|
| `action` | required | `store`, `test` or `remove`. |
| `--sandbox` | off | The token of the sandbox site. Without it, the token of `zenodo.org`. |

- `store` asks for the token at a prompt that does not show what you type or paste. It keeps the
  token in the credential store of the operating system, in place of the earlier token of the site.
  On a terminal that cannot hide the token, it asks for nothing and exits `2`.
- `test` asks Zenodo for one deposit of the account. Nothing changes on Zenodo. Zenodo does not say
  which scopes a token has, so a token without the scope `deposit:actions` passes this test.
- `remove` removes the token of the site from the credential store. The token stays valid on
  Zenodo until you delete it in your account.

**The token is never an argument.** The history of a terminal keeps each command line, and another
program can read it. The form refuses a token on the command line, also after `--token`, and its
error does not repeat it. In that case, delete the token in your Zenodo account and make a new one.

When the variable `ZENODO_TOKEN` is set, Tether uses its token for either site, and the output says
so. `store` and `remove` do not change the variable.

**Exit codes:**

- `0`: the action is done.
- `1`: the credential store refused the request, or Zenodo refused the token or gave no answer.
- `2`: bad command-line arguments, a text that cannot be a token, or no token to test.

### Example — keep the token of the sandbox site

```console
$ tether deposit token store --sandbox
Token of sandbox.zenodo.org (it does not show):
Site: sandbox (https://sandbox.zenodo.org), a test and never a publication
The token is in the macOS Keychain.
$ tether deposit token test --sandbox
Site: sandbox (https://sandbox.zenodo.org), a test and never a publication
Zenodo accepts the token. It does not say which scopes the token has.
```

## `tether lock recover`

Remove the writer lock of a path when a Tether process of yours held it on this computer and that
process no longer runs. A process that is killed while it writes leaves such a lock. The lock then
refuses the next writer, for example `tether extract --overwrite` or
`tether export subset --overwrite`. The refusal of these two commands names this command. For a
path that starts with `-`, write `--` before the path, as the refusal does:
`tether lock recover -- -result.tether`.

```text
tether lock recover [-h] path
```

| Argument | Default | Meaning |
|---|---|---|
| `path` | required | The `.tether` project, or a path that a command writes, such as the output of `tether extract`. |

Tether takes the lock only when the lock names this computer and your login, and the process that
it names no longer runs. Before Tether takes the lock, it reads the lock again. It refuses a lock
that changed after the first read.

When `path` is a project, Tether records the takeover in the project, as the **Recover** button
of the application does. Then it releases the lock, so the file `<path>.lock` is gone. Later,
`Project.read_lock_takeovers()` reads the record
([The project is locked](troubleshooting.md#the-project-is-locked-by-another-user-or-machine)).

> **Note.** The record is part of the project. A retry of `tether extract` or
> `tether export subset` with `--overwrite` replaces the project together with its takeover
> record. After that, only the `WARNING` line of the log shows the takeover. To keep the record,
> copy the project before the retry.

When `path` holds no project, Tether only removes `<path>.lock`. This is the case for an output
that the stopped command did not write, and for a map file. The output line then says why
Tether wrote no takeover record. The file `<path>.lock.guard` stays. Tether never removes it.

Sometimes Tether cannot read the file at `path`, for example because of its permissions or a
damaged disk. Or the file is a project that this Tether cannot write, such as one of a newer
version. Tether then still releases the lock. It names the holder that it removed, says that it
wrote no takeover record, and exits with code `1`.

Tether refuses these locks, and it writes nothing:

- a lock of a Tether that still runs on this computer. Close that Tether, or wait for it to
  finish.
- a lock of another computer or of another user, also a stale one. For a project, the
  application can take over a stale lock after a typed confirmation
  ([The project is locked](troubleshooting.md#the-project-is-locked-by-another-user-or-machine)).
- a corrupt lock, such as one with damaged bytes, whose holder is unknown.

> **Warning.** Do not delete a `.lock` file by hand. The lock of a Tether that still runs
> protects the file that it writes.

Tether also writes the recovery to the `tether.project.lock` log, at the level `WARNING`. When no
log is set up, Python writes that line to stderr.

**Exit codes:**

- `0`: Tether removed the lock. It also recorded the takeover, or `path` is not a project.
- `1`: the command failed. Tether could not read, take or release the lock, or another writer
  took the lock after the recovery. Or it could not write the takeover record. Tether then
  still releases the lock. The message names the step that failed.
- `2`: Tether refused before any write. It refuses bad arguments, a path with no lock and each
  lock in the list above. It also refuses a lock that changed after the first read.

### Example — recover the lock of a stopped extraction

```console
$ tether extract movie.tif -o movie.tether --overwrite
tether extract: movie.tether.lock is locked: held by ana@LAB-PC (pid 41213, acquired 2026-12-11T09:14:02.511870+00:00)
  that Tether process no longer runs on this computer; to recover the lock: tether lock recover movie.tether
$ tether lock recover movie.tether
lock recover on movie.tether: took it from ana@LAB-PC (pid 41213, acquired 2026-12-11T09:14:02.511870+00:00) for ana@LAB-PC (pid 41377)
movie.tether: removed the lock of ana@LAB-PC (pid 41213, acquired 2026-12-11T09:14:02.511870+00:00), a Tether process of yours on this computer that no longer runs
  recorded the takeover in movie.tether
  a retry with --overwrite replaces the project together with this record; the WARNING line of the tether.project.lock log stays
  released the lock: movie.tether.lock is gone
```

The first line after `tether lock recover` is the line of the log, on stderr. Then run the
extraction again.

## Sync-conflict copies beside a project

OneDrive and SharePoint can leave a second copy of a file when two computers save it at the same
time. Tether does not prevent these copies. It finds them and tells you. Tether checks each
project that a command opened at these times:

- after `tether extract` or `tether reextract` writes its project,
- after `tether batch` finishes,
- after `tether import`, when at least one of its movies is in the project, added or already
  there,
- after `tether deeplasi-import` writes its projects,
- when `tether info`, `tether metadata`, `tether status`, `tether export`, `tether hand-off` or
  `tether return-leg` reads a project.

It looks for files beside the project in the two documented naming forms:
`<stem>-<COMPUTERNAME>.tether` and `<stem> (<...>).tether`. A match adds one warning line to
stderr:

```text
  warning: 1 possible OneDrive/SharePoint conflict copy beside movie.tether: movie-DESKTOP-AB12.tether. Tether does not merge or delete it; compare and reconcile by hand.
```

The warning is advisory. It does not change the exit code. Tether does not open, merge, rename or
delete the copy. The warning goes to stderr, so the `tether info --json` document on stdout does
not change.

Some file names hold a character that cannot be printed, such as a line break or a terminal
control sequence. Every command above shows such a name escaped in this line, the same way, as
`tether batch` shows the name of a recorded movie. A line break shows as `\n`, and the escape
character shows as `\x1b`, as in `movie-\x1b[2J.tether`. So the name cannot split the line in
two or act on the terminal. A printable name is shown as it is.

The match is by file name only. So Tether also lists a project that you named
`movie-donoronly.tether` on purpose, and you can ignore the line for it. The application shows
the same text in the Browser when you open the project.

## The apparent-E warning

No `tether` command applies the leakage factor α or γ to what it fits or summarizes. So these
commands read apparent E:

- `tether idealize`, when it fits or refits a model,
- `tether scan run` and `tether scan retry`, when a fit is stored,
- `tether batch`, when it idealizes a movie,
- `tether export table`, which writes the apparent-E summary,
- `tether run`, when a step of the recipe fits a model in this run.

Apparent E is not corrected for bleedthrough and γ, so its values cannot be compared between
setups. After it finishes, each of these commands adds one warning line to stderr:

```text
  warning: This analysis reads apparent E, which is not corrected for bleedthrough (α) or γ, so its values cannot be compared between setups. From apparent E to corrected E: see docs/how-to/apply-corrections.md.
```

The warning is advisory. It does not change stdout or the exit code. A command that fitted
nothing, such as `tether idealize --stale-only` with no stale model, prints no warning. A
`tether idealize` that fails prints none either, even when it refit a model before the failure.
With `--each-condition`, it prints the warning when it saved a model, also when another one failed.

`tether batch` also writes the mode into its JSONL structured log. The record of each
idealization that finished carries `"analysis_mode": "apparent"`. A skipped, failed or deferred
idealization fitted nothing in that run, so its record has no mode.

`tether run` prints the warning once, as soon as a step ends that fitted a model in this run.
That is an `idealize` step that fitted or refit a model, an `idealize --each-condition` step that
saved one, or a `batch` step that idealized a movie.
A scan step that stored a candidate counts too. Such a step counts also when it failed after the fit. For example, its checkpoint could
not be written, or another movie of the batch failed.

A step that fitted nothing does not count, such as an `idealize` step with `stale_only` that
found no stale model. Nor does a step whose command failed, just as a `tether idealize` that
fails prints none. A step skipped as done before does not count either: the run that did it
printed the warning.

If stderr cannot take the warning line, `tether run` ignores the error. The recipe goes on with
its next step, and its exit code does not change.

The Analyze section of the application shows the same sentence above each plot of apparent E,
after the corrections too. It links the guide where the command line names its file. Its
**Go to corrections** button opens Curate and correct.
[Correct a dataset for leakage (α) and gamma (γ)](how-to/apply-corrections.md) leads from
apparent E to corrected E.

## Service commands

Each command of the table below is the command-line route of one *service command*
([ADR-0100](adr/0100-service-commands-are-the-one-way-to-run-an-action.md)). A service command
is the one implementation of an action ([why](#why-the-command-line-runs-service-commands)). The
command line only reads your options into the *request* of the command, runs the command and
prints the result.

The table comes from the registry in `tether.services.registry`. A test fails if the two differ:

<!-- service-commands:begin (made from tether.services.registry; do not edit) -->
| Command | Request | Result | What it does |
|---|---|---|---|
| `tether extract` | `tether.services.extract.ExtractRequest` (version 1) | `tether.services.extract.ExtractResult` | extract traces from a dual-channel movie into a .tether project |
| `tether reextract` | `tether.services.reextract.ReextractRequest` (version 1) | `tether.services.reextract.ReextractResult` | extract a movie of a .tether project again, as a new trace generation |
| `tether batch` | `tether.services.batch.BatchRequest` (version 1) | `tether.services.batch.BatchResult` | run the extract -> correct -> idealize pipeline over many movies |
| `tether import` | `tether.services.import_movies.ImportRequest` (version 1) | `tether.services.import_movies.ImportResult` | append movies to a .tether project with extraction, and print their sources |
| `tether idealize` | `tether.services.idealize.IdealizeRequest` (version 1) | `tether.services.idealize.IdealizeResult` | fit the molecules of a .tether project, or refit its stale models |
| `tether idealize --each-condition` | `tether.services.condition_fits.ConditionFitsRequest` (version 1) | `tether.services.condition_fits.ConditionFitsResult` | fit each condition of a .tether project separately, as a model of its own |
| `tether set create` | `tether.services.analysis_sets.SetCreateRequest` (version 1) | `tether.services.analysis_sets.SetChangeResult` | make an analysis set with no member in a .tether project |
| `tether set edit` | `tether.services.analysis_sets.SetEditRequest` (version 1) | `tether.services.analysis_sets.SetChangeResult` | change the name or the settings of an analysis set |
| `tether set add` | `tether.services.analysis_sets.SetAddRequest` (version 1) | `tether.services.analysis_sets.SetChangeResult` | add molecules of one or more .tether projects to an analysis set |
| `tether set remove` | `tether.services.analysis_sets.SetRemoveRequest` (version 1) | `tether.services.analysis_sets.SetChangeResult` | remove molecules or a project from an analysis set |
| `tether set group` | `tether.services.analysis_sets.SetGroupRequest` (version 1) | `tether.services.analysis_sets.SetChangeResult` | put conditions of an analysis set in a group that is analyzed as one |
| `tether set replicates` | `tether.services.analysis_sets.SetReplicatesRequest` (version 1) | `tether.services.analysis_sets.SetChangeResult` | give the movies of an analysis set their biological replicates from a CSV file |
| `tether set relink` | `tether.services.analysis_sets.SetRelinkRequest` (version 1) | `tether.services.analysis_sets.SetChangeResult` | give an analysis set the new path of a project that moved |
| `tether set freeze` | `tether.services.analysis_sets.SetFreezeRequest` (version 1) | `tether.services.analysis_sets.SetFreezeResult` | freeze an analysis set as its next version |
| `tether set show` | `tether.services.analysis_sets.SetShowRequest` (version 1) | `tether.services.analysis_sets.SetShowResult` | print an analysis set, its counts and its versions, or list the sets |
| `tether scan run` | `tether.services.scan.ScanRequest` (version 1) | `tether.services.scan.ScanResult` | fit an analysis set with each of several model families and state counts |
| `tether scan retry` | `tether.services.scan.ScanRetryRequest` (version 1) | `tether.services.scan.ScanResult` | run again the fits of model scans that were not stored |
| `tether scan list` | `tether.services.scan_compare.ListFitsRequest` (version 1) | `tether.services.scan_compare.FitListResult` | list the scan candidates with their scores, their ranks and the active fit |
| `tether scan report` | `tether.services.scan_compare.ReportFitsRequest` (version 1) | `tether.services.scan_compare.FitReportResult` | write the comparison of the scan candidates to a report |
| `tether scan select` | `tether.services.scan_compare.SelectFitRequest` (version 1) | `tether.services.scan_compare.SelectFitResult` | select a scan candidate as the active fit of an analysis-set version |
| `tether results list` | `tether.services.snapshots_read.ResultsListRequest` (version 1) | `tether.services.snapshots_read.ResultsListResult` | list the result snapshots of a .tether project |
| `tether results show` | `tether.services.snapshots_read.ResultsShowRequest` (version 1) | `tether.services.snapshots_read.ResultsListResult` | print the record of a result snapshot |
| `tether results export` | `tether.services.snapshots_read.ResultsExportRequest` (version 1) | `tether.services.snapshots_read.ResultsExportResult` | write the data tables and the record of a result snapshot to a folder |
| `tether compute-feature-values` | `tether.services.feature_values.ComputeFeatureValuesRequest` (version 1) | `tether.services.feature_values.ComputeFeatureValuesResult` | compute the feature values that the ranker and the similar-trace search read |
| `tether map` | `tether.services.maps.MapCreateRequest` (version 1) | `tether.services.maps.MapCreateResult` | make a channel map file (.npz) from a bead video or image, with its report |
| `tether map check` | `tether.services.maps.MapCheckRequest` (version 1) | `tether.services.maps.MapCheckResult` | check whether a map file may register a movie (the reuse check) |
| `tether map show` | `tether.services.maps.MapShowRequest` (version 1) | `tether.services.maps.MapShowResult` | print the record of a map file |
| `tether approve` | `tether.services.approve.ApproveRequest` (version 1) | `tether.services.approve.ApproveResult` | record that a person approved a step that needs a person |
| `tether finish-review` | `tether.services.review.FinishReviewRequest` (version 1) | `tether.services.review.FinishReviewResult` | finish the corrected review: store a review snapshot (ANALYSIS_READY) |
| `tether calibration-changed` | `tether.services.correction_events.CalibrationChangedRequest` (version 1) | `tether.services.correction_events.CalibrationChangedResult` | send calibration evidence changes when the applied correction version is stale |
| `tether calculate-again` | `tether.services.correction_events.CalculateAgainRequest` (version 1) | `tether.services.correction_events.CalculateAgainResult` | calculate the correction factors again after the evidence changed |
| `tether correct run` | `tether.services.correction_commands.CorrectRunRequest` (version 1) | `tether.services.correction_commands.CorrectPassResult` | run the correction pass over a .tether project under its writer lock |
| `tether correct report` | `tether.services.correction_commands.CorrectReportRequest` (version 1) | `tether.services.correction_commands.CorrectReportResult` | write the report of a correction review page (JSON and PNG) |
| `tether correct bleedthrough` | `tether.services.correction_commands.CorrectBleedthroughRequest` (version 1) | `tether.services.correction_commands.CorrectBleedthroughResult` | set and confirm the bleedthrough factor of a condition with its source |
| `tether correct contributor` | `tether.services.correction_commands.CorrectContributorRequest` (version 1) | `tether.services.correction_commands.CorrectContributorResult` | exclude a gamma contributor with a reason, or include it again |
| `tether correct override` | `tether.services.correction_commands.CorrectOverrideRequest` (version 1) | `tether.services.correction_commands.CorrectPassResult` | apply a manual alpha and gamma to a condition whose correction failed |
| `tether correct approve` | `tether.services.correction_commands.CorrectApproveRequest` (version 1) | `tether.services.correction_commands.CorrectApproveResult` | approve the correction factors as a frozen correction version |
| `tether correct apply` | `tether.services.correction_commands.CorrectApplyRequest` (version 1) | `tether.services.correction_commands.CorrectApplyResult` | apply the approved correction version to the molecules |
| `tether save-composition` | `tether.services.compositions.SaveCompositionRequest` (version 1) | `tether.services.compositions.SaveCompositionResult` | save a plot composition of the plot builder to a file (no trace data) |
| `tether open-composition` | `tether.services.compositions.OpenCompositionRequest` (version 1) | `tether.services.compositions.OpenCompositionResult` | open a saved plot composition and name each series that cannot be found |
| `tether plot` | `tether.services.exports.PlotRequest` (version 1) | `tether.services.exports.PlotResult` | draw a saved plot composition and write it as a PDF, SVG or PNG file |
| `tether hand-off` | `tether.services.handoff.HandOffRequest` (version 1) | `tether.services.handoff.HandOffResult` | write the molecules of a .tether project to an SMD file for standalone tMAVEN |
| `tether return-leg` | `tether.services.handoff.ReturnLegRequest` (version 1) | `tether.services.handoff.ReturnLegResult` | read what a tMAVEN return leg changes, and write the changes a person names |
| `tether deeplasi-import` | `tether.services.deeplasi.DeepLasiImportRequest` (version 1) | `tether.services.deeplasi.DeepLasiImportResult` | import the Deep-LASI acquisitions of a folder into a .tether project |
| `tether label reject` | `tether.services.curation.LabelRejectRequest` (version 1) | `tether.services.curation.LabelRejectResult` | reject a molecule of a .tether project with a reason, or give its reject another |
| `tether mark-photobleach` | `tether.services.bleach_windows.MarkPhotobleachRequest` (version 1) | `tether.services.bleach_windows.MarkPhotobleachResult` | end each molecule's analysis window at its photobleach, as the P key does |
| `tether finish-curation` | `tether.services.curation_finish.FinishCurationRequest` (version 1) | `tether.services.curation_finish.FinishCurationResult` | record that the curation of a movie is finished, and its undecided rule |
| `tether reopen-curation` | `tether.services.curation_finish.ReopenCurationRequest` (version 1) | `tether.services.curation_finish.FinishCurationResult` | return a movie whose curation is finished to curation |
| `tether package create` | `tether.services.package.PackageCreateRequest` (version 1) | `tether.services.package.PackageCreateResult` | write the deposit package of one or more .tether projects into a new folder |
| `tether package check` | `tether.services.package.PackageCheckRequest` (version 1) | `tether.services.package.PackageCheckResult` | check the sources and the size of a deposit package before it is written |
| `tether package verify` | `tether.services.package.PackageVerifyRequest` (version 1) | `tether.services.package.PackageVerifyResult` | read a written deposit package again and list each problem |
| `tether deposit draft` | `tether.services.deposit.DepositDraftRequest` (version 1) | `tether.services.deposit.DepositDraftResult` | make or continue the Zenodo draft of a package and set its metadata |
| `tether deposit upload` | `tether.services.deposit.DepositUploadRequest` (version 1) | `tether.services.deposit.DepositUploadResult` | upload each file of a package that its Zenodo draft does not hold complete |
| `tether deposit reconcile` | `tether.services.deposit.DepositReconcileRequest` (version 1) | `tether.services.deposit.DepositReconcileResult` | compare the files of a Zenodo draft with the files of its package |
| `tether deposit status` | `tether.services.deposit.DepositStatusRequest` (version 1) | `tether.services.deposit.DepositStatusResult` | read the deposits of a project on Zenodo, and store a publication it shows |
<!-- service-commands:end -->

A request is plain data with one text form. The text form is a JSON object with the command
name, the version of the request and every field. For example, `tether extract movie.tif -o
movie.tether` sends this request. The text form is one line. It is broken here to fit the page.
A break between two parts of JSON does not change it:

```json
{"command":"extract","fields":{"acceptor_movie":null,"acceptor_recipe":null,"adapter":null,"bg_window":10,
"channel_layout":null,
"channel_layout_acceptor_rect":null,"channel_layout_donor":null,
"channel_layout_donor_rect":null,"coloc_distance":3.0,"colocalization":"partner-in-both",
"condition":null,"confirm_optics":false,"count_only":false,"detection_block":50,"detection_mode":null,"detection_threshold":null,
"disk_radius":3.0,"donor_recipe":null,"donor_side":"left","frame_steps":null,"frame_time":null,"map_frame_steps":null,
"map_optics":null,"map_path":null,
"min_separation":null,"movie":"movie.tif","output":"movie.tether","overwrite":false,
"pair_tol":2.0,"prealign":"translation","prealign_high_sigma":20.0,
"prealign_low_sigma":1.0,"prealign_upsample":10,"refuse_over_gate":false,"ring_inner":6.0,"ring_outer":8.0,
"rms_gate":0.5,"tdat":null,"tmap":null,"window":21},"version":1}
```

The field names are the option names with `_` for `-`, apart from a few. The channel layout
options take the names of their profile fields, such as `channel_layout_donor` for
`--layout-donor`. The `--pair` option of `tether batch` is `pairs`: one list of the paths of
every pair, the donor movie first in each.

Both requests also hold the fields of an
[extraction profile](#extraction-profiles), and `--profile` sets them. The file itself is not
part of the request. So a request holds every value that it ran with. Two `tether batch` flags
are positive fields: `--no-idealize` is `"idealize": false`, and `--no-defer` is
`"defer_if_unavailable": false`. A recipe file, which [`tether run`](#tether-run) reads, is a
list of these requests.

## Exit codes

| Code | `tether extract` | `tether batch` | `tether info` | `tether metadata` | `tether export` |
|---|---|---|---|---|---|
| `0` | extraction completed | every requested stage ran for every movie, or `--dry-run` printed its plan | every project was read | the records were printed, after any change | every export was written |
| `1` | extraction failed (`ExtractionError`), or the `--profile` could not be used | at least one movie had a failed stage, or the output directory or the log could not be written (note 1) | at least one project could not be read | a refused change or an unreadable project (note 2) | at least one export failed, or the output path could not be checked or its folder made (note 3) |
| `2` | bad command-line arguments (argparse) | bad command-line arguments (argparse), **or** a refusal to start (note 4) | bad command-line arguments (argparse) | bad command-line arguments (argparse), **or** `--frame-time` and `--confirm-frame-time` in one call | bad command-line arguments (argparse), **or** a refusal to start (note 5) |
| `3` | never returned | no movie failed, and at least one requested stage was deferred for at least one movie | never returned | never returned | never returned |

**Notes**

1. A failed stage gives `1` whether or not a stage was also deferred.
2. The refused changes are these:
    - no movie to choose,
    - an unknown movie,
    - a value that is not finite and positive,
    - nothing to confirm,
    - a locked file.
3. An export fails for these reasons:
    - the project could not be read,
    - the output exists, and `--overwrite` was not given,
    - an output is an input project or its lock file,
    - two outputs or provenance files are one file (hard links),
    - another writer holds the destination project of `subset --overwrite`, or took its lock
      over during the export,
    - the function refused the selection.
4. `tether batch` refuses to start for these reasons:
    - invalid sidecar-supervision values or extraction options,
    - a `--profile` that could not be used,
    - `--tdat` beside a detection choice,
    - `--tmap` beside `--map`,
    - `--tmap` or `--map` beside a layout option or a profile `channel_layout`,
    - a `--condition` or a `--frame-time` that Tether cannot record,
    - a movie argument that gives no movie,
    - two input movies that no folder name tells apart.
5. `tether export` refuses to start for these reasons:
    - two projects that map to one export,
    - `-o` a file where a folder is needed,
    - a `.txt` `-o` for `traces`.

`tether status` has a code `3` of its own, for a `--require` stage that is not ready. Its codes
are in [its section](#tether-status). `tether idealize` has a code `3` of its own, for a sidecar
that cannot start. Its codes are in [its section](#tether-idealize). `tether correct run` has codes `3`
and `5` of its own, for a withheld correction and a total correction failure. Its codes are in
[its section](#tether-correct-run).

The two forms of `tether scan` have the same code `3` as `tether idealize`. Their codes are in
[their section](#tether-scan).

The forms of `tether package` and `tether deposit` have a code `3` of their own. It is for a
problem that the form found, such as a missing source or a draft that is not whole. Their codes
are in [their sections](#tether-package).

`tether` with no subcommand prints its help and exits `0`. An unknown subcommand or top-level flag
exits `2`.

**Exit code `2` means that no movie was processed.** Either argparse refused the command line
before any subcommand handler ran, or `tether batch` or `tether export` refused to start. On both
paths, Tether reads nothing and writes no project or export. So it is safe to fix the arguments
and run the command again.

**Exit code `1` means that the command *ran*.**

- From `tether extract`, it is a clean one-line error on stderr, never a traceback. An unhandled
  traceback from any subcommand is a bug. Report it. An option value that Tether itself refuses,
  such as an even `--window`, is also this error.
- From `tether export`, it is one such line for each failed project. Tether still exports the
  other projects.
- From `tether batch`, it means that the run finished and at least one movie has a failed stage.
  Fix those movies and run the same command again to resume the rest. It also means that
  `tether batch` could not create `--out-dir` or write the log. It then prints one line on stderr
  that names the path.

> **Run the batch again when `tether batch` exits `3`.** The projects are not finished. When the
> sidecar is unavailable at the start of the run, the default is to *defer* idealization. The run
> records the stage as `deferred`, which is not `failed`. It exits `3` after extraction and
> correction only. The report prints a `Deferred:` line with the stage and the number of movies.
>
> Run the same command again when the sidecar is available. The checkpoint of each stage then
> resumes only the idealization. Or give `--no-defer`, so that an unavailable sidecar fails each
> movie (exit `1`).
>
> `1` comes before `3`: a run with a failed movie exits `1`, also when the idealization of another
> movie was deferred. A stage that you did not ask for is not deferred. So a run with
> `--no-idealize` exits `0` when every movie was extracted and corrected. The last line of the
> report names the exit code and its meaning. `tether batch --help` lists the four codes.

**Where to look for what failed.** `tether batch` prints its end-of-run summary to **stdout**.
The summary gives the detail for each movie and each stage. The JSONL structured log that the run
writes to `<out-dir>/batch-log.jsonl` holds the same detail. stderr carries these lines:

- the [progress lines](#progress-while-the-batch-runs), none with `--quiet`,
- the [apparent-E warning](#the-apparent-e-warning), when the run idealized a movie,
- the path of the log,
- startup refusals.

If you capture the streams separately, the complete failure detail of each movie is in stdout and
in the log. The progress lines on stderr are for watching the run.

### Exit code `4`: a person must approve a step

Code `4` has one meaning in every `tether` command: the run stopped before a step that needs a
person, because nothing approved that step. [`tether run`](#tether-run) returns it.
`tether batch` never returns it. It applies its `--policy` rule to the map and accepts the
estimated correction factors, as it does now
([ADR-0102](adr/0102-a-batch-run-stops-at-an-approval-step-or-applies-a-recipe-policy.md)).

The codes that have one meaning in every command:

- `0`: the command completed.
- `1`: the command ran, and at least one item failed.
- `2`: bad command-line arguments, or a refusal to start.
- `4`: the run stopped at an approval step, and nothing failed.

The approval steps are: accept a map, confirm the bleedthrough factor α, approve γ and select the
active fit. A command that stops with `4` writes one message to stderr. The message gives these
items:

- the step and its subject,
- the report that is the evidence,
- the command that approves the step, or for the active fit the command that selects a fit,
- the command that continues the run.

Tether keeps the work done before the stop, and the continued run does not do it again. A run
that has a failed item and also stopped exits `1`. A code that this list does not name has the
meaning that the table of its command gives.

## Background

### Why `--stale-only` refits a whole model

A consensus VB-HMM or an ebFRET model is one fit over all its molecules. So
`tether idealize --stale-only` refits every molecule of a model that has a stale molecule, not
only the stale ones.

### Why the command line runs service commands

A service command is the one implementation of an action. The command line uses it now. The
desktop application and recipe files will use the same commands as their sections move onto
them. So the command line, the application and a recipe cannot do different things for the same
input.

### Why a `.tdat` and a detection flag are refused together

`--tdat` and `--detection-mode`/`--detection-threshold` set the same two values. If Tether took
both, one of them would win with no message. So Tether refuses the combination before it reads a
movie.
