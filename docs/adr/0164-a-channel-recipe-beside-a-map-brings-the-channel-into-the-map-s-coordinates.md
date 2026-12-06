<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0164 — A channel recipe beside a map brings the channel into the map's coordinates

- **Status:** accepted
- **Date:** 2026-12-05
- **Deciders:** bioedca (issue #1436 approved; Decision Desk card `fence-adr-0164` of 2026-12-05
  added this record to Sprint B1's fence; the record itself is approved on the merge card at the
  pull request's head)
- **PRD anchor:** §7.1 (FR-EXTRACT), Appendix E stages 1 and 10
- **Milestone:** M20
- **Issue:** [#1436](https://github.com/bioedca/tether/issues/1436); relates to
  [ADR-0157](0157-frame-steps-run-on-the-whole-frame-before-the-split.md) (frame steps before the
  split)

## Context and problem statement

The per-channel recipes of #910 (rotate in 90° steps, flip, move by whole pixels, crop) run on one
channel's image after the cut, but they live in the channel layout of #908, and extraction refuses
a layout beside a `.tmap` or a saved Tether map. A user with a map therefore cannot turn or flip
one channel against the other, for example for a mirror in one emission path. ADR-0157 added frame
steps before the split that work with a map; this record covers the steps *after* the split, beside
a map.

A map's transform is a polynomial between the two channel images that its cut gives, in the pixel
coordinates of those images. When a channel carries a recipe, in which coordinates is that transform
applied, which recipes can stand beside a map, and what does a project record?

## Decision drivers

- With no recipe, the bytes read and every number are those of today (the frozen extraction numbers
  do not move).
- The issue's test: a movie whose acceptor is flipped or turned against the map's channel, extracted
  with the inverse recipe on that channel, gives the same molecules and traces as the movie that is
  not.
- A recipe must never shift the map's coordinates without an error; a silent misregistration is the
  worst outcome, because it gives plausible traces of the wrong pixels.
- No resampling; one set of operations (#910) with an exact inverse of every point.
- Everything that later re-reads a movie's pixels through its stored `/movies` geometry keeps
  working with no knowledge of the recipe (the reasoning of ADR-0157).
- No HDF5 schema change.

## Considered options

1. **The recipe runs after the map's cut, and the map's transform is read between the channel images
   after the recipes.** The recipe brings the movie's channel into the orientation the map was made
   in.
2. The map's transform is read between the channel images *before* the recipes: each detected point
   is moved back with `to_original`, through the transform, and forward again with `to_view`.
3. Allow a layout beside a map, so that the layout's recipes apply.

## Decision outcome

Chosen option: **1**. Option 2 makes a recipe scientifically inert for registration: the transform
would still pair the pixels the map was made on, so a movie whose acceptor is flipped against the map
would still be registered as flipped, which is the very case the issue exists for. Option 3 gives
two sources of one cut, which is why the refusal exists; it stays for a layout that sets its own cut.

### Which recipes stand beside a map

Under option 1 the transform reads the channel images after the recipes as if they were the map's
channel images, so each recipe must keep its channel at the size of the map's channel. A recipe
beside a map may therefore only turn and flip its channel: a quarter turn of a square channel, a half
turn, and flips. A crop or a move would shift the origin of the coordinates the map was fitted in,
and a quarter turn of a channel that is not square would change its size; each is refused, and the
message names the recipe and the map's channel geometry with its size. Because a move leaves pixels
with no source until a crop removes them, any recipe that keeps the channel's size and every pixel
gives the pixels of turns and flips alone, so the size check is the whole rule.

Without a map the native fit is made on the channel images after the recipes, so a recipe there may
also crop or move, and the two images after the recipes must have one size, as a layout's must.

### Where the recipes run

The recipes run after whatever made the cut: a map's channel geometry, a layout's (whose own recipes
run first), or a whole file of a movie pair. The frame steps of ADR-0157 run before all of it. For
each channel, `/movies` stores the cut and the recipe folded into one rotate → flip → crop geometry
of the stored frame (`after_the_cut`, then `through_frame_steps`), which gives the same pixels as the
steps, the cut and the recipe in turn. A count with `--count-only` and a map uses a copy of the map
whose channel geometry is folded the same way, which is equivalent under option 1.

### A map is read through its own channel geometry, whatever made it

A map's channel geometry is what gives its channel images, and its transform is read between those
images. A recipe beside a map therefore turns the movie's channel into the orientation of *the map's
own channel image*. A native fit with recipes is made on the channel images after the recipes, so the
map it writes to `/calibration` has the recipes folded into its channel geometry: it reads the images
it was fitted on, and a map file saved from it does too. A movie stored like the one that map was
fitted on then takes no recipe beside it. The alternative, a native map that keeps the bare cut and
needs the recipe given again whenever it is used, would make the map wrong when used alone and would
need a map-file field for its recipes (a format version, ADR-0128) that the issue does not ask for.

Two places had to follow from that:

- **A re-extraction reuses a recorded recipe only on the same cut.** A recipe means a turn of the
  image of the cut it was given for, so the profile records that cut with it (`donor_cut`,
  `acceptor_cut`, as recipe text of the stored frame with the frame steps folded in, as `/movies`
  stores geometry). `reextract_movie` without a recipe for a channel reuses the recorded one, and
  refuses it, naming both cuts, when this run cuts that channel elsewhere. The case this catches is
  a movie extracted natively with a recipe and then re-extracted with the map that fit made, whose
  geometry already holds the recipe: applied again it would turn the channel twice and misregister
  it silently. New frame steps are caught the same way: a mirror of the whole frame keeps the
  map's crop but moves the pixels it reads, so the cut is compared in the stored frame. The user
  gives the recipe again for the new cut, `none` there. A reused `none` has no turn, so it binds
  to no cut.
- **The guard of #909 is kept as it is, and a map whose channels read the same pixels is
  refused for one movie.** The guard takes a map whose two channel geometries are equal for a pair
  map. A native pair fit with a recipe on one channel folds it into that channel's geometry, so the
  two differ, and a map file does not record that it was made for a pair. Such a map cannot be told
  from the map of one camera frame whose acceptor path is mirrored or turned: on frames of one
  channel's size both read the same pixels in both channels. Taking it for a pair map would accept
  that mirrored map on a pair and misregister it silently, so the guard does not change: the map is
  refused for its pair, and the message says to extract the pair with its recipe and no map. On one
  movie, a map whose two channels read the very same pixels of its frame is refused, since it never
  splits one frame. Telling the two kinds of map apart would need a pair field in the map file.

### What a project records

- The profile of each movie (`/settings/extraction/movies@<movie_id>`) stores
  `channel_recipes: {"donor": "<text>", "acceptor": "<text>", "donor_cut": "<text>",
  "acceptor_cut": "<text>"}` whenever a recipe was given for either channel, `none` included:
  each channel's recipe, `"none"` for a channel without one, and the cut each ran on. The first
  extraction of a project keeps it in `/settings/extraction@profile_json` too. A run given no recipe
  writes no key, so its profile is the one of today. This is a key of a JSON attribute; the HDF5
  layout does not change.
- `/calibration` keeps the map as it was given: its transform and its channel geometry, which are
  the coordinates the map was made in.
- `reextract_movie` without a recipe for a channel uses that channel's recorded recipe again, on
  the same cut only (above); a recipe given replaces it, and `none` clears it.
- Like the frame steps, the recipes describe how one movie was acquired, not how to extract, so they
  are not fields of an extraction profile.

### Consequences

- Good: a movie whose channel is mirrored or turned against its map gives the same molecules and
  traces as the movie that is not, with a map file, a `.tmap`, the native fit and a movie pair; the
  synthetic tests show this exactly.
- Good: with no recipe every geometry and every number is as before, and nothing that reads
  `/movies` geometry changes.
- Bad: a recipe beside a map cannot crop or move a channel, even where the user knows the map was
  made on a cropped channel; the map is then remade from that movie's beads, or the frame steps of
  ADR-0157 do the crop before the cut.
- Bad: a re-extraction that changes the cut, with a new map, a new layout or new frame steps, asks
  for the recipes again instead of reusing them.
- Bad: the map that a native fit of a movie pair makes with a recipe is refused as a map file, for
  its pair as for one movie (above); the pair is extracted again with its recipe and no map.
- Bad: a pair map whose channel geometries differ by a crop offset, not a turn, reads as two regions
  of one frame and is not caught by the same-pixels check; only a pair field in the map file would
  catch it.
- Neutral: Tether does not detect a channel turned against its map by itself, and turns that are not
  a multiple of 90° are out of scope.

## More information

Code: `src/tether/imaging/recipe.py` (`after_the_cut`, `fit_channel_recipes`) and
`src/tether/project/extract.py`. Options: `--donor-recipe` and `--acceptor-recipe` of
`tether extract`, `tether reextract` and `tether batch` (`docs/cli.md`). Tests:
`tests/test_channel_recipes_with_map.py`. The GUI's geometry controls are a separate issue.
