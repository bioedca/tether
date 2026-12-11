<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0168 — A map file that carries the pair flag is format 4

- **Status:** accepted
- **Date:** 2026-12-11
- **Deciders:** bioedca (Decision Desk card `decide-b3-1725` of 2026-12-11 chose format 4 for a
  pair map only; card `b3-1725-adr-0168` of 2026-12-11 added this record to the fence of Sprint
  B3; the record itself is approved on its own card at the head of the pull request)
- **PRD anchor:** §7.1 (FR-EXTRACT, registration), Appendix E stage 10 (map persistence)
- **Milestone:** M20
- **Issue:** [#1725](https://github.com/bioedca/tether/issues/1725); amends
  [ADR-0128](0128-the-map-file-carries-a-format-version-and-a-reader-refuses-a-newer-one.md) and
  [ADR-0164](0164-a-channel-recipe-beside-a-map-brings-the-channel-into-the-map-s-coordinates.md)

## Context and problem statement

A native fit on a movie pair with a channel recipe folds the recipe into the geometry of that
channel (ADR-0164). So the two channel geometries of its map differ. Only the provenance of the map
says that it is a pair map: `movie_pair: true` under `channel_recipes`. ADR-0164 kept the map file
at format 3, because ADR-0128 raises the version only for a new array.

A Tether that reads format 3 but is older than #1436 identifies a pair map by equal geometries
alone. It reads such a map with no warning. It refuses the map for the pair that it was fitted on.
It accepts the map for one movie and cuts both channels from that one file with no error.
`tether map check` also reports the map as usable.

How does a map file make an older reader refuse a field that changes whether the map may be used,
when that field is a key of the provenance and not an array?

## Decision drivers

- An older reader must not use a pair map for one movie. A silent misregistration gives plausible
  traces of the wrong pixels.
- A map of one camera frame must stay readable by each reader of format 3. Nothing in that map
  changed.
- The version rule of ADR-0128 stays the one mechanism. A reader refuses a version newer than its
  own.
- The map files that builds of `main` wrote since #1708 must still read, with their flag.
- No pickled object enters a map file (ADR-0014).

## Considered options

1. **Format 4 only for a map that carries the pair flag.** A new array holds the flag. Each other
   map stays format 3.
2. **Format 4 for every new map file.** Each new file has the new array.
3. **No new version.** A new array holds the flag, and the file stays format 3.

## Decision outcome

Chosen option: **1**, by the maintainer's decision on the Decision Desk (card `decide-b3-1725`).
Only the map that an older reader uses incorrectly becomes unreadable to it. Option 2 makes each
format-3 reader refuse a map of one frame, which it can use safely. Option 3 does not change what
an older reader does, because a reader skips an array that it does not know.

### The file

- `MAP_FORMAT_VERSION` is `4`, the newest version that this build reads. The reader still reads
  versions 0 to 3 and refuses version 5 and newer (ADR-0128).
- The pair flag is `movie_pair: true` under `channel_recipes` in the provenance of the map. Any
  other value, or no record, is no flag.
- A map that carries the flag is written at version 4. The file has the new array `movie_pair`, a
  0-d `int64` with the value `1`.
- Each other map is written at version 3, with no new array. A map from a bead file pair has two
  equal geometries and no flag, so it stays version 3. Each reader of version 3 identifies it by its
  geometries.
- The reader refuses a version-4 file that does not have `movie_pair`. It also refuses a value that
  is not one integer, `0` or `1`. The message names the file.

### Which source decides

In a file of version 4, the array decides. The reader writes its value into `movie_pair` under
`channel_recipes` of the map that it loads, and keeps the other keys of the record. A value of `0`
with no record leaves the provenance as the file holds it. In a file of version 3 or older, the
provenance decides, as before this record. So a pair map that a build of `main` wrote at version 3
since #1708 is still a pair map.

### The project and an exported map

`/calibration` keeps the provenance of the map, with the flag. So a map that is saved again from
the project carries the flag and is version 4 again. The `map_file` record in `/calibration` keeps
the version of the file that the extraction read. A `MapAsset` that is not read from a file takes
the version that it is written at.

### The rule

A key that decides whether a map may be used counts as a field under the version rule of ADR-0128.
This applies also when the key is in `provenance_json` and not in an array of its own. A change
that adds such a key gives the key an array and raises the version, for the maps that carry it.

### Consequences

- Good: a Tether that reads version 3 refuses a pair map with a recipe and says why. It no longer
  uses that map for one movie.
- Good: a map of one camera frame is still version 3. Each reader of version 3 uses it as before.
- Good: the version-3 pair maps that builds of `main` wrote since #1708 still read as pair maps.
- Bad: a user with a Tether that reads only version 3 cannot use a pair map with a recipe, also on
  the pair that it was fitted on. They update Tether, or make the map again without a recipe.
- Bad: two versions are written, so the version of a file depends on the map. A reader must read
  the version of each file, as ADR-0128 already requires.
- Neutral: no tagged release is affected. `v1.0.0-rc3` has no `--map` option and does not check
  the version.

## More information

Code: `src/tether/imaging/calibrate.py` (`MAP_FORMAT_VERSION`, `save_map`, `load_map`),
`src/tether/imaging/map_asset.py` (`MapAsset.format_version`, `save_map_asset`) and
`src/tether/project/extract.py` (the pair-map check). Tests: `tests/test_map_file.py`,
`tests/test_map_asset.py` and `tests/test_channel_recipes_with_map.py`. The CodeRabbit review of
PR #1708 found the case (review 6208775333). The map-file section of `docs/cli.md` gives the
versions.
