---
description: "What Tether reads from each file of a Deep-LASI analysis, how it converts the coordinates and the correction factors, and which project each set of files gives."
---

# Legacy Deep-LASI import

**Who this page is for.** You import a Deep-LASI data set into Tether. You want to know what
Tether reads from each file, and which project the files give. The page assumes that you know the
file types of Deep-LASI. It does not assume that you know the code of Tether.

This page is a reference. For the steps, see
[Import a Deep-LASI data set](../how-to/import-deep-lasi.md). The last section,
[For contributors](#for-contributors), names the modules, the functions and the tests.

Tether analyzes an existing **Deep-LASI** acquisition *without [extracting](../pipeline.md#extract)
the movie again*. It reads the coordinates and the integrated traces of each molecule from the files.
Then it converts the correction factors and writes a `.tether` project file.

The files that are present decide between two kinds of project:

- **Round-trip-ready**: the project is linked to its movie and holds the coordinates.
- **Analysis-only**: the project holds traces alone.

[Exports](../reference/exports.md) is the counterpart of this page. It describes each file that
Tether writes.

## Coordinate-availability matrix

Of the five legacy files, **only the `.tdat` and the `.mat` carry pixel coordinates**. The `.txt`
and the tMAVEN [SMD](../glossary.md#smd) carry intensities only. A round-trip-ready project needs the
movie and the `.mat`. The `.tdat` is optional.

| Legacy file | Format | Pixel coordinates | Intensity traces | Role in the import |
|---|---|---|---|---|
| Movie `*.tif` | big-endian multi-page TIFF | — (pixels only) | — (raw movie) | Links the molecules to the movie. Its SHA-256 is part of the key of each molecule. |
| [`*.tdat`](../glossary.md#tmap-tdat) | MATLAB v7.3 (HDF5, [MCOS](../glossary.md#tirfdata-mcos-refs)) | **✓** `ParticlesColocalized` (donor = reference channel, acceptor = the one other colocalized channel) | not read | The preferred *native* coordinates, the α and γ, and the detection mode. |
| `DeepLASI_MAT_export_*.mat` | MATLAB v5 | **✓** `fret_pairs` | **✓** raw, background-subtracted and background, donor and acceptor | **The mandatory trace source.** The coordinates when there is no `.tdat`. |
| `…-donc-accc-w.txt` | whitespace text | — | **✓** background-subtracted only | The trace source of an analysis-only project. |
| tMAVEN SMD `*.hdf5` | SMD-HDF5 | — (standalone tMAVEN drops the coordinates that Tether adds) | **✓** background-subtracted, and the curated subset | The trace source of an analysis-only project. In a round-trip-ready project, it gives the curated selection. |

Tether always **recovers the coordinates and never detects them again**. The two sources store them
in different ways:

- The `fret_pairs` of the `.mat` are MATLAB 1-based `[x = col, y = row]`. Tether subtracts 1 to get
  its 0-based `[x, y]`.
- The `ParticlesColocalized` of the `.tdat` are MATLAB 1-based `[row, col] = [y, x]`. Tether *flips*
  the axes to `[x = col, y = row]` and *then* subtracts 1.

Without the `-1`, or without the flip, each molecule is in the wrong place.

Tether uses the `.tdat` coordinates only when they match the molecules of the `.mat` one to one. When
the numbers of molecules differ, it uses the coordinates of the `.mat` and shows a warning. It never
invents a match.

## Correction-factor remap

Deep-LASI stores the leakage factor and the direct-excitation factor under the *opposite* Greek
letters. Tether uses the standard names of the field, and it changes the names during the import. The
order of the corrections is **background → α → δ (= 0) → γ**.

| Physical factor | Tether | Deep-LASI field | On import |
|---|---|---|---|
| Donor→acceptor **leakage** (additive) | **α** | `Beta` | applied — `I_A,corr = I_A − α·I_D` |
| **Direct excitation** of acceptor (additive) | **δ** | `Alpha` | forced inert **0** (its estimator needs the ALEX acceptor-under-acceptor channel) |
| **Detection / QY ratio** (multiplicative) | **γ** | `Gamma` | applied |

> **The naming is inverted. Read each factor by its meaning, not by its letter.** The `Beta` of
> Deep-LASI is the leakage that Tether calls **α**. The `Alpha` of Deep-LASI is direct excitation.
> Tether calls it **δ** and sets it to 0 in the single-laser two-color scheme.
>
> A wrong mapping drops a real leakage correction and shifts every imported FRET efficiency
> ([ADR-0008](../adr/0008-correction-factor-remap.md)). So Tether never uses `Alpha` as its α,
> and it never puts `Beta` into γ.

γ can be unavailable, or 0 or less. An example is a Cy3-only calibration sample, whose `DefaultGamma`
is 0. The project then keeps [apparent E](../glossary.md#apparent-e). Tether does not invent a factor
and does not write a NaN efficiency ([ADR-0003](../adr/0003-apparent-e-never-nan.md)).

## Round-trip vs analysis-only

| | Round-trip | Analysis-only |
|---|---|---|
| Requires | movie + `.mat` (+ optional `.tdat`) | `.txt`, or an SMD beside another file of its acquisition |
| Coordinates | recovered from the `.tdat` or the `.mat` | none (stored as NaN) |
| Movie link | yes | none |
| Trace layers | background-subtracted + raw + background | background-subtracted only |
| Correction factors | α and γ of the `.tdat` | none |
| Curated selection | a provisional label for each molecule that the SMD holds | none (the SMD *is* the curated subset) |
| Mark on each molecule | none | the tag `round-trip-unavailable` |
| Available | idealization, histograms, TDP, kinetics, and the view of the movie | idealization, histograms, TDP, kinetics |
| Not available | the spots on the movie and the image of the overlap view | the movie, the spots and the overlap view |

**A movie with a `.tdat` and no `.mat` gives no project.** Such a set has coordinates, but Tether reads
no traces from a `.tdat`. The import skips it. The same is true of a `.tdat` alone.

### Round-trip reconstruction

Tether copies the traces of the `.mat` and does not integrate them again. It links the project to the
movie ([ADR-0045](../adr/0045-deeplasi-round-trip-reconstruction.md)). The movie must have the same number of frames as the traces.

Three things stay different from a project that Tether extracted:

- The project does not record where each channel is in the frame. So the application shows the movie
  without the spots.
- The 21×21 image patches hold zeros. So the image of the overlap view is black.
- The categories that Deep-LASI gave each molecule are not read. Tether does not fill this gap with a
  guess.

An SMD beside the `.mat` holds the molecules that were selected in Deep-LASI or tMAVEN. Tether finds
each one by its exact intensities and not by its row. It writes a **provisional** accept label for it.
The weight of that label is `w₀/(1 + n_human)`, so it decreases as you label more molecules. It is not
a decision of a curator. The molecule stays undecided until you accept or reject it.

### Analysis-only import

Tether reads the background-subtracted traces from the SMD, or from the `.txt` when there is no SMD
([ADR-0046](../adr/0046-analysis-only-smd-import.md)). The coordinates are absent, and Tether never
writes a false `[0, 0]`. When you open the project, the status bar shows:

```text
coordinates and patches absent; movie round-trip and spot/overlap views unavailable
```

### The wizard, and opening a project live

**Import → Deep-LASI bundle…** in the **Prepare** section opens the wizard **Deep-LASI re-analysis**.
[Import a Deep-LASI data set](../how-to/import-deep-lasi.md) gives its steps.

The wizard reads the names of the files and proposes one mode for each acquisition:

1. **Reconstruct (round-trip)**, when there is a movie and a `.mat`.
2. **Analysis-only**, when there is an SMD or a `.txt`.
3. **Skip**, when there is neither.

By default, all reconstructed acquisitions go together into one new project. You can also write a separate
project for each acquisition. An analysis-only acquisition always gets a project of its own
([ADR-0117](../adr/0117-a-movie-is-appended-to-a-project-once-under-its-writer-lock.md)).

If one acquisition fails, the wizard goes on with the next one. It reports the result of each.
When it wrote exactly one project, Tether opens that project. If the project cannot open, the project
that was open stays open.

## For contributors

This section is for a person who changes the import. Each behavior below has a committed test, which CI
runs on three operating systems. The table names the tests, and this page does not replace them.

The import has layers. The `tether.io.*` readers never write a project file. The `tether.project.*`
writers never use HDF5 directly. They call the schema writers, whose file layout only grows. The
`tether.gui.*` wizard only controls the run.

### The import pipeline at a glance

| Stage | Tether module / entry point | Produces | Evidence |
|---|---|---|---|
| **Intake + pairing** | `tether.io.intake.discover_acquisitions` | `DiscoveryResult` of grouped `AcquisitionFileSet`s | [`tests/test_intake.py`](https://github.com/bioedca/tether/blob/main/tests/test_intake.py), [`tests/test_filename.py`](https://github.com/bioedca/tether/blob/main/tests/test_filename.py) |
| **TIRFdata decode** | `tether.io.tdat.read_tdat` (+ `tether.io.mcos`) | `Tdat`: coordinates + remapped α/γ + detection mode + movie reference | [`tests/test_tdat.py`](https://github.com/bioedca/tether/blob/main/tests/test_tdat.py), [`tests/test_mcos.py`](https://github.com/bioedca/tether/blob/main/tests/test_mcos.py) |
| **Coordinate recovery + SMD cross-check** | `tether.io.recover.recover_coordinates` / `match_smd_to_coordinates` (+ `tether.io.deeplasi`) | `RecoveredCoordinates`, `SmdCoordinateMatch` | [`tests/test_recover.py`](https://github.com/bioedca/tether/blob/main/tests/test_recover.py), [`tests/test_deeplasi.py`](https://github.com/bioedca/tether/blob/main/tests/test_deeplasi.py) |
| **Round-trip reconstruction** | `tether.project.reconstruct.reconstruct_project` | round-trip-ready `.tether` | [`tests/test_reconstruct.py`](https://github.com/bioedca/tether/blob/main/tests/test_reconstruct.py) |
| **Analysis-only import** | `tether.project.analysis_import.import_analysis_only_project` | movie-less analysis-only `.tether` | [`tests/test_analysis_import.py`](https://github.com/bioedca/tether/blob/main/tests/test_analysis_import.py) |
| **Wizard (controller / executor / UI)** | `tether.gui.deeplasi_wizard`, `.deeplasi_executor`, `.deeplasi_wizard_ui` | `WizardPlan` → `ExecutionReport` | [`tests/test_deeplasi_wizard.py`](https://github.com/bioedca/tether/blob/main/tests/test_deeplasi_wizard.py), [`tests/test_deeplasi_executor.py`](https://github.com/bioedca/tether/blob/main/tests/test_deeplasi_executor.py), [`tests/test_deeplasi_wizard_ui.py`](https://github.com/bioedca/tether/blob/main/tests/test_deeplasi_wizard_ui.py) |
| **Open live in the shell** | `tether.gui.shell.TetherShell.import_deeplasi_bundle` / `load_project` | live round-trip or analysis-only project | [`tests/test_shell_load_project.py`](https://github.com/bioedca/tether/blob/main/tests/test_shell_load_project.py) |

### Intake + pairing

`discover_acquisitions(directory)` scans a folder **by filename only**. It reads no contents. It
classifies each file by its *final* suffix, and puts the `.tif`, `.tdat`, `.mat` and `.txt` of one
acquisition together.

The key of the group is `parse_filename(...).stem`. The parser removes three things, so that all four
files give the same key:

- the Deep-LASI prefixes,
- the source `.tif<timestamp>` inside the name,
- the `-donc-accc-w` suffix.

The other file types join a group:

- A `.tmap` map joins every acquisition of the matching condition, as `shared_maps`.
- An SMD `.hdf5` joins by its exact stem, else by an *unambiguous* video index. If neither matches, it
  goes into `DiscoveryResult.unpaired`. An SMD never makes a group of its own.

Each `AcquisitionFileSet` has three properties. `has_coordinate_source` is true with a `.tdat` or a
`.mat`. `round_trip_available` needs a movie **and** a coordinate source. `analysis_only` is true with no
coordinate source.

The `.mat` `movie_name` and the `.tdat` `Channel.FilePath` hold an *embedded* movie reference.
`verify_movie_reference` compares it with the movie of the group **by basename, case-insensitively**. So a
Windows path in a `.mat` also matches on Linux and macOS. The wizard and `tether deeplasi-import` do not
call this check yet.

The readers of the reference return no reference for a missing or unreadable export. The pairing then
uses the stem alone. So one bad file never stops the scan.

### TIRFdata decode

A `.tdat` is a MATLAB v7.3 (HDF5) file. Its `TIRFdata` class instances are in the opaque
`#subsystem#/MCOS` blob. `read_tdat` recovers what the import needs:

- The `ParticlesColocalized` coordinates. It keeps a row only where a molecule is colocalized in every
  participating channel. So the donor rows and the acceptor rows stay aligned by index.
- The `DefaultAlpha`, `DefaultBeta` and `DefaultGamma` scalars. `tether.io.tdat.remap_correction_factors`
  **remaps** them to the names of Tether. `TdatCorrections` keeps the raw values as `deeplasi_alpha`,
  `deeplasi_beta` and `deeplasi_gamma`, so that you can check the remap.
- The particle-detection mode: `wavelet`, `intensity`, `bandpass` or `zmw`. It *refuses* the
  local-variance mode with a `ValueError`. Deep-LASI itself cannot run that mode.
- The embedded movie reference.

The axis order of `ParticlesColocalized` comes from `findPart.m` (`XY = [ty, tx]`). The registration
validation found this order during development. An earlier version assumed no flip and put the row into x.

The decoding of the coordinates and the corrections does not depend on MCOS. Only the detection threshold
and the movie reference need the MCOS graph. A `None` for one of these two is normal and not an error.

Tether reads both MCOS metadata versions: 4 (the laboratory files) and 3 (the public Deep-LASI files).

The decode does **not** read these parts of the `.tdat`:

- the series of each molecule,
- the image patches and the masks,
- `FrameTime`,
- the HMM states and the categories.

### Coordinate recovery + SMD cross-check

`recover_coordinates(tdat=…, mat=…, prefer=…)` gives one `RecoveredCoordinates` model for the two sources.
It holds the donor and the acceptor as `(N, 2)`, in the molecule order of the acquisition. It also names
the source that it used.

- From a `.tdat`, the donor is the reference channel. The acceptor is the single other colocalized channel.
  The function is for two colors only: one channel, or three or more, raises an error.
- From a `.mat`, it uses `donor_xy` and `acceptor_xy` directly.

It does **not** compare the two sources. The `.mat` is often a curated slice with a different molecule
count.

tMAVEN can leave out molecules or change their order, so Tether does not trust the row order of an SMD.
`match_smd_to_coordinates` finds the molecule of each SMD trace by **exact intensity matching** against the
reference traces. Then it attaches the recovered coordinates. It reports a row with no match as
`mapping = -1` and `[nan, nan]`, and it never guesses.

The reference traces and the SMD must be the *same kind* of series. A Deep-LASI SMD stores the
**background-subtracted** `-donc-accc-w` intensities. So the check uses the `donc` and `accc` of the
`.mat`, or the `.txt`. It never uses the raw `don` and `acc`.

### The round-trip writer

`reconstruct_project(output_path, *, export, movie, coordinates=…, corrections=…, …)` **uses the existing
extraction writers** and never writes HDF5 directly. So the frozen schema does not change (ADR-0045). It
maps the series of the `.mat` into layers with no new integration:

- background-subtracted → `intensity`,
- raw → `total`,
- background → `background`.

It writes these parts of the project:

- the linked `/movies` row,
- the `/molecules` rows, with the stable `molecule_key = SHA-256(movie.sha256 + quantized donor_xy)`,
- the six `/traces` arrays and the `/patches`,
- the remapped α and γ and the corrected FRET: `METHOD_MANUAL` when γ > 0, else the apparent-E substrate,
- the photobleach frames of each channel and the automatic analysis window,
- the category vocabulary of the condition, when the caller gives one.

The build is atomic. It writes a temporary file beside the output and calls `os.replace` only on success.
With `overwrite`, it checks the single-writer lock again before it replaces a project. A new output needs no
such check.

The Deep-LASI selection becomes `/labels` events with `source = "deeplasi-provisional"`, at the weight
`w₀/(1 + n_human)`. They are only in `/labels` and never set `/molecules.curation_label`. So the decision of a
person always replaces them.

Two **documented data gaps** stay open, and Tether never fills them with invented data (ADR-0045):

- The NN and HMM category *assignments* of each molecule. Only the category vocabulary can be seeded.
- The real 21×21 image patches. The arrays hold zeros unless the caller supplies them, and the wizard does
  not. No code makes the patches again from the linked movie yet.

### The analysis-only writer

`import_analysis_only_project(output_path, *, source, …)` takes a bare `.txt` or an SMD with no coordinates
(ADR-0046). It writes a project with **no movie**:

- only the background-subtracted (`corrected`) trace layer,
- `donor_xy` and `acceptor_xy` as NaN,
- a `molecule_key` for each molecule,
- `tags = "round-trip-unavailable"` on every molecule,
- an additive `/settings/analysis_only` group, which records the message for the status bar.

The `molecule_key` is a hash of the source id, the row index and the trace bytes. So the keys stay unique and
stable without coordinates.

The GUI reads `read_analysis_only_marker(path)`, which is O(1). **Know what it returns.** It returns the
marker for an analysis-only project. It returns **`None` for a normal project that has its movie**. When the
marker is missing or partial, `round_trip_available` is `False`. So a truncated project file never turns on
the movie views over data with no coordinates.

### The wizard modules

The wizard has three parts, and the first two use no Qt:

- `DeepLasiWizard` holds the plan. `plan_discovery` proposes the mode of each acquisition. Each edit goes
  through a method that raises `WizardError` on a change that the files do not allow.
- `execute_plan` runs the plan that `finalize()` returns. `finalize()` needs at least one acquisition to
  import, and no two outputs with one name. By default, the run goes on after a bad file.
- A `QDialog` shows the two.

`TetherShell.import_deeplasi_bundle` runs the dialog and reports the written paths. With exactly one
project, it calls `TetherShell.load_project`. That method does each read that can fail before it changes the
state of the shell.

The rule for a reconstruction is stricter than `round_trip_available`. It also needs the `.mat`, because the
`.tdat` gives no traces.

### References

- The [product specification](https://github.com/bioedca/tether/blob/main/docs/PRD.md) in the
  repository. It has the input formats, the coordinate-availability matrix and the correction factors. It
  also has the Deep-LASI naming map, the re-analysis workflow and the analysis-only projects.
- **ADR-0008** — Deep-LASI → Tether correction-factor naming remap (β→α, α→δ, γ→γ).
- **ADR-0045** — reconstruct a round-trip-ready `.tether` from Deep-LASI legacy data.
- **ADR-0046** — analysis-only import of a coordinate-less SMD / `.txt` source.
- **ADR-0002** — the `.tether` store is an SMD superset, and round-trip is a data-model property.
- **ADR-0017** — the minimal Deep-LASI `.mat` / `.txt` validation reader and coordinate convention.
