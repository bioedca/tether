<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0167 — Schema version 5 marks the records that a re-extraction uses again

- **Status:** accepted
- **Date:** 2026-12-11
- **Deciders:** bioedca (Decision Desk card `decide-b3-1726`, option b, answered 2026-12-11 01:42
  UTC; card `b3-1726-adr-0167` of 2026-12-11 added this record to the fence of Sprint B3; the
  record itself is approved on its own card at the pull request's head)
- **PRD anchor:** §5 (data model), §5.4 (a newer file does not open)
- **Milestone:** M20
- **Issue:** [#1726](https://github.com/bioedca/tether/issues/1726); relates to
  [ADR-0157](0157-frame-steps-run-on-the-whole-frame-before-the-split.md) (frame steps),
  [ADR-0164](0164-a-channel-recipe-beside-a-map-brings-the-channel-into-the-map-s-coordinates.md)
  (channel recipes) and
  [ADR-0136](0136-a-new-extraction-of-a-movie-is-a-new-trace-generation.md) (the backup of a
  version step)

## Context and problem statement

The profile of each movie, `/settings/extraction/movies@<movie_id>`, holds two records that a
re-extraction reads back and uses again. `frame_steps` holds the frame steps of the movie
(ADR-0157). `channel_recipes` holds its channel recipes (ADR-0164). Each is a key of a JSON
attribute, so neither record changed `schema_version`.

A Tether that knows only version 4 takes such a project as appendable. When it re-extracts the
movie beside a map, it cuts at the bare cut of the map. It publishes a generation without the
correction and writes a profile without the record. A re-extraction reads only the profile of the
movie, so a later Tether does not use the record again. The generation record of each extraction
keeps the whole profile in its inputs (`options`, `tether.io.generations.generation_inputs`), but
a re-extraction does not read it from there. The archive group of a generation keeps the molecules
and the traces, and no profile.

`docs/stability.md` says that anything an older app cannot safely ignore is not additive. How
does a project protect these records from a writer that does not know them?

## Decision drivers

- The rule of `docs/stability.md`: what an older app cannot safely ignore goes behind the refusal
  of a newer `schema_version` (PRD §5.4).
- The builds that exist now must be protected, not only the builds that carry a new check.
- No new mechanism, and no rewrite of old data.
- An append, a re-extraction and `tether batch --into` go through the same two writers.

## Considered options

- **A. A project attribute names the features that a writer must know**, or a minimum writer
  version, and `assert_appendable` checks it. The superseded profile is archived with its
  generation.
- **B. A `schema_version` step.** A project whose movie profiles hold one of the two records gets
  version 5.
- **C. A statement only.** `docs/stability.md` and `docs/compatibility.md` say that a write by an
  older app drops these records.

## Decision outcome

Chosen option: **B**, by the answer of the maintainer on card `decide-b3-1726`. The code is in
`src/tether/io/schema.py` (`SCHEMA_VERSION`, `REEXTRACTION_RECORDS_SINCE`) and
`src/tether/imaging/extract.py` (`_stamp_reextraction_records`).

Option A protects only the builds that carry the check, so no build that exists now. Option C
leaves the loss in place. Option B uses a refusal that each build has had since v0.0.0: a Tether
refuses a file whose `schema_version` is above its own `SCHEMA_VERSION` (`assert_compatible`).

### The step

- Version 5 adds no table, no group and no field. `_RICH_TABLES_SINCE` does not change, so a
  store stamped 4 or older stays a complete project.
- `create_project` stamps each new project with version 5, as at each earlier step.
- `write_extraction` and `write_generation` call `_stamp_reextraction_records` before they write a
  profile. When the profile holds `frame_steps` or `channel_recipes`, it runs `upgrade_skeleton`.
  That function stamps the store with the current version.
- The generation record of each write also stamps the store (`append_record`). The rule above
  does not depend on it.
- Each command of Tether runs the writers on a staged copy (`guarded_project_write`). The publish
  that raises the stamp first keeps the file as it was beside it, as `<stem>.v4-backup.tether`
  (ADR-0136). A script that calls a writer on the project file itself keeps no copy, as at each
  earlier step.
- `schema/schema_frozen.json` is regenerated with the new version.

### The superseded profile

The archive group of a superseded generation gets no copy of the profile. The generation record
already keeps the whole profile in its inputs, and a build that does not know the records cannot
re-extract a project of version 5. So the record needs no second copy.

### Consequences

- Good: a Tether that knows only version 4 or older refuses a project with these records. So it
  cannot publish a generation without the correction.
- Good: no data is rewritten, and an older project opens in this build as before.
- Bad / trade-off: an older build also cannot open such a project to read it. Before v1.0.0, each
  user can update.
- Bad / trade-off: each append or re-extraction by this build stamps version 5 through its
  generation record, also without such a record. So an older build refuses a project after any
  extraction write by this build.
- Bad / trade-off: a project that a build of `main` wrote with one of the records before this
  change has version 4. It keeps version 4 until this build writes an extraction into it. No
  tagged release can open that project, because `v1.0.0-rc3` has `SCHEMA_VERSION` 1.
- Follow-up: a later record that a re-extraction uses again takes a step in the same way. The
  deposit records of #957 raise the version again (charter #1851).
- Gates: `schema-guard` on the regenerated golden, and the tests below.

## More information

PRD §5.4 and the section "Project file compatibility" of `docs/stability.md`. Tests:
`tests/test_schema.py` (the step adds no structure, and a build of version 4 refuses the file),
`tests/test_extract.py` (which profiles stamp the store), `tests/test_frame_steps.py` and
`tests/test_channel_recipes_with_map.py` (a re-extraction stamps and backs up a project of
version 4, and a build of version 4 refuses it), `tests/test_project_append.py` (the same for an
append) and `tests/test_calibration_windows.py`.
