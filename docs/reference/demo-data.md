---
description: "The synthetic demo dataset of the demo videos: its eight movies, bead movie and truth table, how to make the files, and their license."
---

<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Demo data

**Who this page is for.** Anyone who wants to use the data that the demo videos show, or to know
what is in it. It assumes that you know what a donor, an acceptor and a FRET state are. To make the
files, you also need a copy of the Tether source and its Python environment.

The demo dataset is synthetic. A script of the Tether source makes each file, and no file shows a
real sample. The constructs Demo-A and Demo-B do not exist. Use the dataset to learn Tether or to
show it. Do not use it as evidence that an analysis is correct.
[Validation & benchmarks](../validation.md) gives that evidence.

## The files

| File | Number | Content |
|---|---|---|
| `Demo-A_Ligand_0nM_001.tif` and seven more movies | 8 | Two movies for each condition, 100 molecules in each movie. |
| `Demo-beads.tif` | 1 | A movie of a bead slide, for the channel map. Each of its 110 beads shows in the two halves. |
| `demo-data-truth.csv` | 1 | The truth table. It has one row for each of the 800 molecules. |
| [`demo-data-manifest.json`](demo-data-manifest.json) | 1 | The size and the SHA-256 checksum of each other file. |

All the files together have about 860 MB.

## The conditions

The dataset has two factors, the construct and the ligand. Together they give four conditions.
Tether reads the condition from the name of each movie. The concentration of 100 nM is only a
label.

| Condition | Construct | Ligand | Mean time in the low state | Mean time in the high state |
|---|---|---|---|---|
| `Demo-A_Ligand_0nM` | Demo-A | no ligand | 3.0 s | 1.5 s |
| `Demo-A_Ligand_100nM` | Demo-A | with ligand | 1.5 s | 3.0 s |
| `Demo-B_Ligand_0nM` | Demo-B | no ligand | 6.0 s | 3.0 s |
| `Demo-B_Ligand_100nM` | Demo-B | with ligand | 3.0 s | 6.0 s |

- With the ligand, a molecule is in the high state for two thirds of the time. With no ligand, it
  is there for one third of the time.
- Demo-B changes its state two times more slowly than Demo-A.

The measured mean times can be a little different. The movie ends or a dye bleaches before some of
the visits to a state end.

## The molecules

Each movie has these molecules:

| Kind in the truth table | Number | What the trace shows |
|---|---|---|
| `static` | 40 | One FRET state. |
| `dynamic` | 40 | Changes between the two FRET states, with one or more changes before the first dye bleaches. |
| `bleaching-in-steps` | 5 | Two molecules in one spot. Each color bleaches in two steps. |
| `one-dye` | 5 | A donor with no acceptor. The acceptor trace shows only leakage. |
| `blinking-noise` | 5 | An acceptor that goes dark and comes back, with strong noise. |
| `brightness-change` | 5 | Two times more signal from one frame on, with no change of FRET. |

The last four kinds are problem traces. They show what to reject when you
[curate traces](../how-to/curate-traces.md).

With its default settings, Tether finds 86 to 96 of the 100 molecules in each movie. It misses some
dim molecules that are near bright ones. It finds molecules of each kind in each movie.

## The values

| Value | In the dataset |
|---|---|
| Frame | 512 x 256 pixels. The donor half is at the left and the acceptor half is at the right. |
| Length of a movie | 400 frames, 0.1 s for each frame. The file records the frame time. |
| Length of the bead movie | 50 frames |
| FRET states | 0.3 and 0.7 |
| Leakage factor (α) | 0.08 |
| Gamma factor (γ) | 0.7 |
| Background | 100 counts for each pixel |
| Noise | Poisson noise in each pixel |
| Bleaching | Each dye bleaches in one step at a random time, except in `bleaching-in-steps`. About 9 in 10 acceptors bleach before the end of the movie. |
| Acceptor half | Moved by 2 pixels right and 1 pixel up, turned by 0.3° and scaled by 1.003. |

## The truth table

Frames count from 0. A bleach frame is the first frame without the light of that dye. Positions are
in pixels from the top left pixel of the half, which is at 0, 0.

| Column | Meaning |
|---|---|
| `movie` | The name of the movie file. |
| `molecule` | The number of the molecule in its movie, from 1. It is not the number that Tether gives. |
| `condition`, `construct`, `ligand_nM` | The condition and its two factors. |
| `kind` | The kind, as in [The molecules](#the-molecules). |
| `fret_states` | The FRET states. For a dynamic molecule, the first value is the state in frame 0. Empty for `one-dye`. |
| `fret_change_frames` | The first frame after each change of the FRET state, until the first dye bleaches. |
| `donor_bleach_frames`, `acceptor_bleach_frames` | The bleach frame of each dye. Empty if the dye does not bleach in the movie, or if there is no acceptor. |
| `brightness_change_frame` | The first frame with more signal. Only for `brightness-change`. |
| `donor_x`, `donor_y` | The position in the donor half. |
| `acceptor_x`, `acceptor_y` | The position in the acceptor half. |

If the donor bleaches first, the acceptor gets no more energy. Its own bleach frame then does not
show in the trace.

## Make the files

1. Get a copy of the Tether source and set up its environment.
   [Set up a development environment](https://github.com/bioedca/tether/blob/main/CONTRIBUTING.md#set-up-a-development-environment)
   gives the steps.
2. Make sure that the disk has 1 GB of free space.
3. In the folder of the source, run this command. The last word is the name of a new folder for
   the files.

   ```sh
   python scripts/make_demo_dataset.py demo-dataset
   ```

The command takes about one minute. With the versions of NumPy and tifffile in `conda-lock.yml`, it
makes the same bytes on Linux, macOS and Windows.

To check that, run the command with `--check`. It makes the files again in memory, compares them
with the manifest of the source, and writes nothing:

```sh
python scripts/make_demo_dataset.py --check
```

[`scripts/make_demo_dataset.py`](https://github.com/bioedca/tether/blob/main/scripts/make_demo_dataset.py)
has each value of the dataset in one table at its top.

## License

The files that the script makes have the license
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), the same as the demo videos. You can
copy, change and share them, also for commercial use. Give this credit:

> Tether synthetic demo dataset © 2026 The Tether Authors, licensed under CC BY 4.0.

The script has the license of Tether, GPL-3.0-or-later.
