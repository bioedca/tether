<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0166 — A package is a folder of copied files and one manifest of their paths, checksums and links

- **Status:** accepted
- **Date:** 2026-12-11
- **Deciders:** bioedca (issue #951 approved on the Decision Desk on 2026-12-11, card
  `approve-charter-b3`; card `b3-951-adr-0166`, option `copy`, added this record to Sprint
  B3's fence and chose how a project goes into a package; the record itself is approved on its
  card at the pull request's head)
- **PRD anchor:** §7.14 (FR-DEPOSIT-1, FR-DEPOSIT-2, FR-DEPOSIT-6), §5 (data model)
- **Milestone:** M21
- **Issue:** [#951](https://github.com/bioedca/tether/issues/951)

## Context and problem statement

A deposit needs the full dependency set of an analysis: the projects, the raw movies, the map
files and their sources (FR-DEPOSIT-1). A project that holds only local paths is not a complete
deposit. A reader must also connect each result with its raw movie, and check each file, also
without Tether. What is the form of a package, what does its manifest hold, and how does a later
version of the manifest stay readable?

## Decision drivers

- **Each file can be checked by any tool.** A reader who does not have Tether checks each file
  with a SHA-256 tool.
- **No raw file is left out silently** (FR-DEPOSIT-2). A source that is not found or that has no
  recorded checksum stops the package.
- **A fixed order.** Two packages of the same data have equal manifests apart from the time.
- **No private data in the manifest.** Tether adds no absolute path and no user name to it.
- **Room for later kinds.** Analysis sets and result snapshots (#1853, after #934 and #943) enter
  without a change of the manifest of a package that has none of them.
- **The project keeps the deposit data of #955 and #957** in a place that this record states, so
  that the two issues can run at the same time.

## Considered options

- **A. A folder of copied files with one JSON manifest.**
- **B. One archive file (zip or tar) that holds the files and the manifest.**
- **C. A manifest of the local paths and checksums, with no copies.**

## Decision outcome

Chosen option: **A**, implemented in `src/tether/project/package.py` (`plan_package`,
`write_package`, `read_manifest`, `verify_package`).

C is the "local paths alone" that FR-DEPOSIT-1 rejects. B hides each file inside one archive. A
reader must then download the whole archive to read or check one file, and a change of one file
makes a new archive.

### The layout

The package is one folder with `manifest.json`, `README.txt` and these folders:

| Folder | What it holds | Entry kinds |
|---|---|---|
| `projects/` | The Tether project files | `project` |
| `movies/` | The raw movies, and the frame files of a `.vsi` movie beside it | `movie`, `movie_frame` |
| `map-sources/` | The bead videos and the map images of the source registry, each `.vsi` one with its frame files | `bead_video`, `map_image`, `movie_frame` |
| `maps/` | The map files that the calibrations used | `map` |
| `analysis-sets/` | The frozen analysis sets (#1853) | `analysis_set` |
| `results/` | The result snapshots (#1853) | `result_snapshot` |

Each file is at `<folder>/<first 12 hex characters of its SHA-256>/<its file name>`. Two
files with the same name do not collide, and one file that two projects use is in the package
one time. The frame files of a `.vsi` file keep their place in its `_<name>_` folder, so its
content checksum (ADR-0153) stays the same. `README.txt` says in plain words what each folder
holds, and only the folders that the package has.

### The manifest (version 1)

`manifest.json` is UTF-8 JSON with sorted keys and an indent of 2. It has these keys:

- `format`: `tether-package`.
- `version`: `1`.
- `created_utc`: the time of the write, the only value that changes between two packages of the
  same data.
- `tether_version`: the version of the Tether that wrote the package.
- `readme`: the text of `README.txt`.
- `entries`: one entry for each file except the manifest and the README, in path order.

An entry has `path` (relative, with `/`, with no `..`), `kind`, `size` (bytes), `sha256` (of the
bytes of the file) and `links`, a list in a fixed order. A link has a `rel`:

- `source`: the file is the file of a record of the source registry (#912, ADR-0140). The link
  names the `project` entry and the `source_id`. A derived file also gives `derived_from` (the
  source id of its original) and `recipe`, as the registry records them. The registry's checksum,
  or for a movie the `/movies` checksum of its extraction, is the identity of the file.
- `part_of`: a `movie_frame` file is a part of the `.vsi` file that `entry` names: a movie, a
  bead video or a map image.
- `calibration`: a `map` file is the map file of the `calibration_id` of the `project` entry,
  with its `map_id` (ADR-0146).

Tether adds no absolute path and no user name to the manifest. A source id, a calibration id
and a file name are not user names. A `recipe` is the text that the registry records, copied as
it is, so it holds only what the code that wrote it put in it. No production code writes a
recipe yet; the first one (#1502) writes the conversion and its parameters, and it must keep
paths and user names out of that text.

### The version rule

A reader reads each manifest version up to its own. It refuses a newer version, and the message
gives both versions. It also refuses an unknown kind, an unsafe or repeated path, and an entry
that has no size, checksum or links. A writer writes the lowest version that holds the entries
of the package, as #1725 decides for a map file.

The version goes up only for a change that an older reader would read wrongly: a new `rel`, a
key with a new meaning or a new check. A new key that an older reader can ignore does not change
it. Version 1 already names the kinds `analysis_set` and `result_snapshot`.

### Plan, write and verify

`plan_package(projects, map_files=...)` reads each project and lists each file with the checksum
that its copy must have. It copies nothing, so the check of #952 can read the plan first. A
source that is not at its path is `missing`. A source whose checksum the project never recorded,
or recorded as a value that is not a SHA-256, is `unverified`: the checksum job of ADR-0140
calculates it. The checksum names a folder of the package, so no other value may build a path.
Of two map files with the same content, the first in path order goes in. A project records only
the name and the checksum of a map file, so the caller gives the map files. A map file that no
calibration used is refused, and a calibration whose map file is not given is `missing`.

`write_package(plan, output)` writes a complete plan only, into a new folder. It copies each
file and reads its SHA-256 in the same pass. A copy that does not have the checksum that its
project records stops the write. The manifest is written last and in one step, so a folder
without it is not a package. On an error or a cancel, the folder is removed; if the removal
fails, the error says so. A process that is killed leaves a folder without a manifest: remove
it, then write again.

`verify_package(package)` reads the package again. It returns each problem: a package with no
project, a listed file that is missing, is a link and not a copy, or has another size or
checksum, a file of the folder that is not listed, a README that is not the text of the
manifest, and a link that the project copy in the package does not confirm. A source whose
project copy records no checksum is a problem too. A `part_of` link holds only when the frame
folder of the `.vsi` file that it names holds the file. The original of a derived file must be
in the package too. Each source and each calibration map that a project copy records must be
an entry. An empty result means that the package is whole.

### How a project goes into the package

Each project is copied byte for byte (card `b3-951-adr-0166`, option `copy`). A reader then
opens the project with its movie rows, its registry and its jobs, and the missing-movie prompt
(#638) links each movie again by its checksum. Two packages of the same data have the same project
checksums, and each `source` link is checked against the registry of the copy itself.

A project file can hold the path of a file outside its folder, with `..` steps or as an absolute
path on another drive (ADR-0140). It can also hold the names of its curators. `README.txt` says
so. The other option was the copy for sharing of #620. It holds no private path and no user name.
But it has no movie rows, and it records the time it was made, so its checksum changes at each
build. Also, a project with no image crops has no copy for sharing.

### Analysis sets and result snapshots (#1853)

A frozen analysis set (#934) or a result snapshot (#943) enters as one file entry of its kind in
its folder, with a link of rel `source` or of a new rel to the entries that it was made from. The
issue #1853 states those links. A package that holds neither has the manifest of this record. If
the issue needs a new rel, only a package that holds such an entry gets version 2.

### Where a project keeps the deposit data (#955, #957)

- **The deposit metadata record (#955).** The authors, title, licence, funding, access and
  related records of the next deposit are kept in `/settings/deposit_metadata`. It is additive
  data under the frozen `/settings` container (ADR-0126), created when it is first written. The
  skeleton and `SCHEMA_VERSION` do not change. The record holds the authors that the user
  gives. The published rows of the deposit records keep the names that a record published
  (amendment of 2026-12-12).
- **The deposit records (#957).** A new table `/deposits/table` holds one row for each deposit
  record of the project: the deposit id, the DOI, the record version, the SHA-256 of
  `manifest.json`, the site (`sandbox` or `production`), the state (`draft` or `published`) and
  the time. It is a structural change, so it comes with the next `SCHEMA_VERSION`, an
  `upgrade_skeleton` step and a regenerated golden schema (PRD §5.4). The amendment of
  2026-12-12 gives the fields of the table.

A change of either place is a dated amendment of this record.

### Consequences

- Good: a reader checks each file with a SHA-256 tool, and Tether checks each link too.
- Good: no source is left out silently, and a source that changed stops the write.
- Good: #952, #953, #955, #957 and #1853 build on one layout and one manifest.
- Bad: a package copies the raw movies, so it needs as much free space as the movies.
- Neutral: a package is a folder. The upload of #953 sends its files, and Tether makes no
  archive.

## Amendment, 2026-12-12 — the deposit table keeps what a citation needs (#957)

The section "Where a project keeps the deposit data" above names seven values for
`/deposits/table`. A citation of the data set needs more. The DataCite Metadata Schema 4.4 gives
the form *Creator (PublicationYear): Title. Version. Publisher. (resourceTypeGeneral).
Identifier*, so a citation needs the authors and the title. The metadata record of #955 holds them
for the next deposit only, and the user can change it after a publication. So each published row
keeps the values that its record published (card `b3-957-adr-0166`).

The table comes with `schema_version` 6 (`DEPOSITS_DTYPE`; the module is
`src/tether/project/deposits.py`). It has one row for each deposit, found by its site and its
deposit id, with these fields:

- `deposit_id`, `site`, `state` and `manifest_sha256`, as above.
- `doi`, `concept_doi` (the DOI of all versions of the record), `record_version` and
  `record_url`. A sandbox DOI does not resolve, so the URL is the link of a sandbox record.
- `title`, `creators` (a JSON list of names in the Zenodo form `Family name, Given names`) and
  `publication_date`: what the record published. They are empty for a draft.
- `created_utc` and `published_utc` in place of the one time, and `app_version`, as each table
  of the store has.

Tether writes a draft row when it makes or opens the draft, so a later run continues it. The row
becomes published when Tether reads the record as published, and a published row never changes
again. A new version of a record has a new deposit id and a new row, and the earlier rows stay.
A sandbox row is a test and never a publication, so it has no citation.

**Names.** Since #957, the published rows of `/deposits/table` also hold names: the creators
that the user gave and that Zenodo published. A project that goes into a later package keeps
them. The README of a package already says that a project file can hold names.

## Amendment, 2026-12-24 — the project keeps only the last metadata record (#1989)

The section "Where a project keeps the deposit data" above puts the deposit metadata record in
`/settings/deposit_metadata`. The first form of that dataset (#955) was append-only: each save
added a row. So an author whom the user removed from the record stayed in the earlier rows. A
package copies a project byte for byte, so a published package held that name too. The
maintainer decided on 2026-12-13 that the project keeps only the last record (card
`b3-1989-earlier-rows`, answer `last`).

`save_deposit_metadata` now replaces the record in place, as the jobs table of ADR-0126 is
changed in place. The dataset has one row, and its fields, its type and `SCHEMA_VERSION` do not
change. A project that already holds more rows keeps them until the next save, which leaves
only the last record.

**The bytes of the file.** A replacement alone is not enough. HDF5 (2.1.0, the locked version)
keeps such a string in a block with other strings. It frees the space of a replaced string and
does not clear it. In a check on 2026-12-24, a plain replacement of a record of 25 authors
(2.7 kB) left names of them in the file. So a save writes spaces of the same length over each
old record, and opens the file again for each step, so that HDF5 uses only the block of that
record. No text of an earlier record is then in the bytes of the file. The tests search the
bytes for records from 0.3 kB to 50 kB.

**A save that stops.** The new record first goes in a row of its own at the end. The old rows are
then written over, the record is put in the first row, and the other rows are removed. The last
row that has text is the record, so a save that stops at any step leaves the new record or the one
before. The next save removes what is left of the others.

**A copy for sharing.** With `curator_alias`, a copy for sharing (#620) leaves the record out,
because its authors are real names. A deposit does not use that copy.

Consequence: the project holds no history of the record. The deposit table keeps what each
published record said (amendment of 2026-12-12).

## Amendment, 2026-12-26 — the entries of analysis sets and result snapshots (#1853)

The section "Analysis sets and result snapshots (#1853)" above left the links of these entries to
the issue. They need new rels and one new kind, so a package that holds such an entry has manifest
version 2. A package with none of them has the manifest of version 1, with the same text as before.

**The files.** A project stores a frozen version and a result snapshot as a JSON text with its
SHA-256 (ADR-0178). The file of the entry is that text, byte for byte. So the SHA-256 of the entry
is the one that the project stores, and the one that a result names for its analysis set. The file
name is `<set id>-v<version>.json` or `<snapshot id>-v<version>.json`.

A result also has data tables, which the project stores too. Each one is a CSV file in `results/`
with the new kind `result_table`. The figure files are not in the project, so they are not in the
package. The snapshot has their names, sizes and checksums.

**The links.** Each entry of the three kinds has links with these rels:

| Rel | On | What it names |
|---|---|---|
| `record` | `analysis_set`, `result_snapshot` | The `project` entry that stores the record. With `set_id`, `set_version` and `name`, or with `snapshot_id` and `snapshot_version` |
| `member` | `analysis_set`, `result_snapshot` | A `project` entry that takes part in the set, or that the figure shows, with its `ref` in the set, and the `owner`: the `project` entry that gives the `ref` its meaning |
| `movie` | `analysis_set`, `result_snapshot` | A movie of the molecules: the `project` entry and the `source_id` of its source registry (#912) |
| `analysis_set` | `result_snapshot` | The `entry` of the analysis set that the result was made from |
| `result` | `analysis_set` | The `entry` of a result of the package that was made from the set |
| `table` | `result_table` | The `entry` of the result, with the name of the `table` |

The `name` of a set is text that a user typed, copied as it is. The record holds no name of a
curator and no path. The label of a replicate and the names of the exported files are in it as the
user gave them.

**The plan.** `plan_package` takes the frozen versions and the results by name or by id. Each
project of the set enters the package, also when the caller gave only the project that stores the
set. A project that moved is known by the checksum of its link (ADR-0178). A result brings its
analysis set. The package is refused when a project does not have each molecule, each movie and
each data table of a record. A copy of some molecules (§5.4) is such a project. Data that changed
after the freeze, and a stale result, are reported and do not stop the package. The record states
what was analyzed, and the project copy states what the project holds now.

**The verify.** `verify_package` plans these entries again from the project copies in the package.
An entry must have the kind, the checksum and the links of that plan. Each entry of that plan must
be in the manifest. An entry that no project copy stores is a problem.

## Amendment, 2027-01-01 — the figure files of a result (#2432)

The amendment of 2026-12-26 above leaves the figure files out, because a project does not hold
them. FR-DEPOSIT-1 names the figures as a part of the full dependency set. A result snapshot
records the name, the size and the SHA-256 of each figure file and of the provenance file of the
export. So the caller gives the files, as for a map file, and the checksum decides which result a
file belongs to.

**The entries.** A figure file is an entry of the new kind `result_figure`, and the provenance
file is one of the new kind `result_provenance`. Both are in `results/`. The file name is the one
that the snapshot records, also when the user renamed the file, because the provenance file names
the figures. Each entry has one link for each result of the package that records the file:

| Rel | On | What it names |
|---|---|---|
| `figure` | `result_figure` | The `entry` of the result, with the `format` of the figure, such as `svg` |
| `provenance` | `result_provenance` | The `entry` of the result |

**The version.** An older reader refuses the two kinds. So a package that holds such an entry has
manifest version 3. A package with none of them has the manifest that it had before, of version 1
or 2, with the same text. The README says that the figure files are not in the package only when
none is.

**The plan.** `plan_package` takes the files in `figure_files`. It refuses a file whose checksum
no result of the package records, and the message names the file. While a project or a record was
not read, the plan names that problem and not the file. A given file that cannot be read stops
the package, as a map file does. A file of a result that was not given is in the notes of the
plan, and the package is still written. The project cannot say where the file is, and the user
can have deleted it.

**The verify.** `verify_package` plans the entries of these files from the snapshots in the
project copies. An entry must have the kind, the checksum and the links of that plan. A file of
that plan that is not in the manifest is no problem.
