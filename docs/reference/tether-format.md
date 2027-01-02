---
description: "The HDF5 layout of a .tether project file, so that you can read it with h5py, another language or a script that must work across releases."
---

# The `.tether` project file format

**Who this page is for.** Anyone who has a `.tether` file and wants to read it with plain `h5py`
or in another language. It is also for a script that must keep working across Tether releases. It
assumes that you can run a Python script and that you know what an HDF5 group and a dataset are.

This page is the reference for the **internal** layout of a project file only. It calls that HDF5
layout the **store**, and it uses "project file" for the `.tether` file itself. What Tether
*writes out* (the SMD-HDF5 hand-off, CSV and Parquet tables, plot exports) is a separate surface.
[Exports (files, columns, units)](exports.md) describes it.

A `.tether` file is an ordinary HDF5 file. There is no proprietary container and no separate index
file. The only compression is stock gzip on the bulk arrays.

The format has **two layers**, and they carry different guarantees:

- The **frozen skeleton** is the 14 group paths (the root and the 13 top-level groups), the six
  compound `table` dtypes and the three root attributes. One place declares it:
  `src/tether/io/schema.py`. A machine-checked copy of it is committed as
  `schema/schema_frozen.json`. This site serves that file, unchanged, as
  [`tether-schema.json`](tether-schema.json), so each version of these pages links to the schema
  of the same version. `scripts/dump_schema.py` generates that manifest. It runs
  `tether.io.schema.build_manifest` against a throwaway `create_project` store, so it cannot drift
  from the code. Where this page and that manifest disagree about the skeleton, **the manifest is
  right and this page is a bug**.
- A pipeline stage writes everything else *later*: `/traces/*`, `/patches/*`, `/settings/*`,
  `/idealization/{model}`, `/features/table`, `/conditions/categories`, `/movies/layouts`,
  `/calibration/*` and `/models/*`. This is additive data for each record, and the module that
  writes it declares it. None of it is in the manifest, so the manifest cannot arbitrate it. The
  writer named in each section below is the authority. Note the `/*`: the **container groups**
  that hold this data are part of the frozen skeleton, and only their contents are additive.

Every claim below names the module, constant or writer behind it.

## How to read this page

Each table of stored fields has the same six columns, in this order:

| Column | What it holds |
| --- | --- |
| **Field** | The name of the field, attribute, member or dataset. |
| **Type** | The stored type, in the notation of [Type notation used below](#type-notation-used-below). |
| **Shape** | `scalar`, or the shape of the value, such as `(2,)`. |
| **Unit** | The unit of a number: frames, seconds, pixels, bytes, count, trace intensity, pixel value or dimensionless. A dash means that the value is text, a code or an identifier. |
| **Empty value** | The value that the field holds when it has no data, such as `""`, `NaN` or `-1`. **absent** means that the field or the dataset can be missing. A dash means that no empty value is documented. |
| **Meaning** | What the value is, in at most 25 words. A longer note is in the numbered notes below the table. |

**Trace intensity** is the unit of `/traces`. Tether records no physical unit or gain for it (see
[`/traces`](#traces-the-integrated-intensity-arrays)).

Some tables list paths, states, codes or writers, not fields. Their header names their columns.

A warning before a table gives a fact that can change a number that you publish, or that can make
a reader fail. The [Background](#background) section at the end gives the reasons behind some of
the layout.

## Opening a store

```python
import h5py

with h5py.File("experiment.tether", "r") as f:
    assert f.attrs["format"] == "tether-project"
    print(int(f.attrs["schema_version"]))          # 6
    mols = f["/molecules/table"][:]                # a structured (compound) array
    print(mols["molecule_key"][0].decode("utf-8")) # vlen UTF-8 reads back as bytes
```

Tether's own validation entry point is `tether.io.schema.assert_is_compatible_project(path)`. It
checks these conditions, in this order:

1. The file is readable HDF5.
2. The root `format` attribute is `tether-project`.
3. A `schema_version` stamp exists.
4. The frozen top-level skeleton is present. So Tether rejects a foreign *or truncated* HDF5 file
   and does not silently accept it.
5. That version is not newer than the running app.

It returns the on-disk `schema_version`. The order matters when you diagnose a rejection. A file
with no stamp fails on the stamp before Tether inspects the skeleton.

String fields are HDF5 **variable-length UTF-8** (`h5py.string_dtype(encoding="utf-8")`, the
[`_str()`](https://github.com/bioedca/tether/blob/main/src/tether/io/schema.py) helper in
`src/tether/io/schema.py`). h5py returns them as `bytes`, so decode them yourself.

## What is frozen, and what that means for your reader

The whole group skeleton was declared in advance and stamped with a version when the schema was
frozen. After that it is **additive-only**
([ADR-0005](../adr/0005-m0-schema-freeze.md)). The freeze covers these items:

- The 14 group paths listed on this page.
- The six compound `table` datasets, including **field order**. A compound dtype's on-disk layout
  is positional, so a new field can only be *appended*.
  [`_diff_compound`](https://github.com/bioedca/tether/blob/main/src/tether/io/schema.py) in
  `src/tether/io/schema.py` requires the golden field sequence to stay an exact prefix of the
  current one.
- The dtype and the sub-array shape of each field.
- The `maxshape` of each table. All six are `(None,)`: 1-D and resizable.
- The presence and the type of the three root attributes, and the *values* of `format` and
  `schema_version`.

Machine checks enforce these rules, not review. The `schema-guard` CI job
(`.github/workflows/schema-guard.yml`) runs `python scripts/dump_schema.py --check`. That check
fails a removal, a rename, a reorder or a retype. It passes an added group, dataset, attribute or
*trailing* table field.

This page does not restate the release **policy** behind those rules.
[What each release may change](../stability.md#what-each-release-may-change) sets out which
release types can touch what.
[The `.tether` on-disk format](../stability.md#2-the-tether-on-disk-format) lists which parts of
this page are a promise and not only a description.

If you write your own reader:

> **Tolerate what you do not recognize.** Read compound tables **by field name**, never by
> positional index or by a hard-coded record size. Ignore fields, datasets, groups and attributes
> that you do not know, because a later Tether release can add them without a `schema_version`
> bump.

You can rely on the **frozen skeleton** above for as long as `schema_version` stays `6`. The group
paths, the field names, dtypes and order of the eight tables, and the three root attributes stay
unchanged. `app_version` is the exception: it is present only in a file whose writer stamped it
(see the root group section below). That is exactly the set that `schema-guard` enforces against
the writer.

The additive payloads further down (`/traces/*`, `/patches/*`, `/settings/*`,
`/idealization/{model}`, `/features/table`, `/calibration/*`) are **documented convention, not
part of the freeze**. Their **container groups are part of it**. `/traces`, `/patches`,
`/settings`, `/idealization`, `/features`, `/calibration` and `/models` are all in the golden's
`groups` list. They are also in
[`_CONTAINER_GROUPS`](https://github.com/bioedca/tether/blob/main/src/tether/io/schema.py)
(`src/tether/io/schema.py`). So `assert_is_compatible_project` rejects a file that is missing any
one of them as not a project. Each one is a **required** group that your reader can rely on, also
when it is empty.

Only what is *inside* them is not arbitrated. `build_manifest` inspects a freshly created, empty
store, so none of those child names is in the golden. `diff_manifest` never compares them. So a
rename or a retype of one passes `schema-guard` with `schema_version` unchanged. In practice they
have been additive. `/features/table` carries its own `feature_schema_version`, so its columns can
change without a change to the store's `schema_version`.

Pin your reader to the writer module named in each section, and treat a missing or unfamiliar
payload as normal.

`schema_version` is now **`6`** (`SCHEMA_VERSION`, `src/tether/io/schema.py`).
Version 2 added the `/generations` table ([ADR-0136](../adr/0136-a-new-extraction-of-a-movie-is-a-new-trace-generation.md)),
version 3 the `/sources` table ([ADR-0140](../adr/0140-a-source-registry-records-each-source-file-and-what-was-derived-from-it.md)),
and version 4 the `/calibration_windows` table ([ADR-0156](../adr/0156-a-trace-s-calibration-window-is-stored-apart-from-its-analysis-window.md)).
A store stamped `1` has none of them, a store stamped `2` has no `/sources` table, and a store
stamped `3` has no `/calibration_windows` table.

Version 5 adds no table ([ADR-0167](../adr/0167-schema-version-5-marks-the-records-that-a-re-extraction-uses-again.md)). It marks a store whose movie profiles can hold
`frame_steps` or `channel_recipes` (see `/settings` below). A re-extraction uses these records
again. An older Tether would drop them, so version 5 makes it refuse the store.

Version 6 adds the `/deposits` table, the deposit records of the project on Zenodo
([ADR-0166](../adr/0166-a-package-is-a-folder-of-copied-files-and-one-manifest-of-their-paths-checksums-and-links.md)).
A store stamped `5` or lower has no `/deposits` table and no deposit.

Each is still a complete project, and it reads as one source record for each movie. A store
stamped `1` also reads as generation 1 of each of its movies. The first write that adds a
table also adds every other table of version 6 and stamps the store `6`. A write that records
`frame_steps` or `channel_recipes` stamps it `6` too. Each command of Tether writes on a staged
copy. Its publish keeps the file as it was beside it, as `<stem>.v<n>-backup.tether` (`n` is the
version it had).

[Project file compatibility](../stability.md#project-file-compatibility) tells what a bump means
for a file that you already hold. It also tells what a non-additive change must carry before it
is allowed. The [deprecation policy](../stability.md#deprecation-policy) on the same page tells
how a covered name is retired.

Two properties are worth knowing before you build on the format:

- The store is a **superset of SMD**, the tMAVEN interchange model
  ([ADR-0002](../adr/0002-smd-superset-round-trip.md)). Every SMD concept has a place here. The
  store also holds the coordinates, patches, corrections and provenance that SMD has no slot for.
  So round-trip fidelity is a property of the data model, not of a converter.
- The `<file>.lock` single-writer marker is a separate **lock file**. It is not part of the HDF5
  schema (the module docstring of `src/tether/io/schema.py`), and `create_project` never writes
  it.

## A freshly created project is nearly empty

`tether.io.schema.create_project(path)` writes the whole skeleton and nothing else: 15 top-level
groups, eight **zero-row** compound tables and three root attributes. Everything else on this page
is *data* that a specific pipeline stage writes later. Do not treat the *size* of the file as a
format property. The same skeleton measures 12,950 bytes under HDF5 2.0.0 and 13,164 bytes under
1.14.x. Only the structure is fixed.

The `/traces` and `/patches` **groups** always exist. They are part of the validated skeleton
([`_CONTAINER_GROUPS`](https://github.com/bioedca/tether/blob/main/src/tether/io/schema.py)), and
Tether rejects a file that is missing one as not a project. Do not assume that anything is
*inside* them. No `/traces/*` or `/patches/*` dataset, no `/features/table` and no
`/idealization/{model}` is sure to be there.

| Path | In a fresh store | First written by |
|---|---|---|
| `/movies/table`, `/molecules/table`, `/conditions/table`, `/labels/table`, `/generations/table`, `/sources/table`, `/calibration_windows/table`, `/deposits/table` | yes, 0 rows | `create_project` (`src/tether/io/schema.py`) |
| `/calibration`, `/traces`, `/patches`, `/idealization`, `/settings`, `/features`, `/models` | yes, empty groups | `create_project` |
| `/calibration/<calibration_id>/…` | no | `write_calibration` (`src/tether/imaging/calibrate.py`) |
| `/movies` and `/molecules` rows, `/movies/layouts/<movie_id>`, `/traces/*`, `/patches/*`, `/settings/extraction`, `/generations` rows | no rows / absent | `write_extraction` (`src/tether/imaging/extract.py`) |
| `/generations/archive/<movie_id>/<generation>` | absent | `write_generation` (`src/tether/imaging/extract.py`), run by `reextract_movie` (`src/tether/project/extract.py`) |
| `/movies/metadata/<movie_id>` | absent | `extract_movie` (`src/tether/project/extract.py`). `tether.project.movie_metadata` changes it. |
| `/idealization/{model}` | no | `write_idealization_model` (`src/tether/project/idealize.py`) |
| `/labels` rows | 0 rows | `set_curation_label` (`src/tether/project/labels.py`) |
| `/labels/reject_log` | absent | `reject` / `unreject` (`src/tether/project/labels.py`) |
| `/settings/leakage`, `/settings/gamma`, `/settings/correction`, `/settings/batch` | no | `tether.project.leakage` / `.gamma` / `.correct` / `.batch` |
| `/conditions` rows, `/conditions/categories/<condition_id>`, `/settings/condition_audit` | 0 rows / absent | `tether.project.conditions` |
| `/settings/molecule_audit` | absent | `set_category` / `clear_category` / `set_analysis_window` / `reset_analysis_window` (`src/tether/project/molecule_edits.py`) |
| `/settings/lock_takeovers` | absent | `record_takeover` (`src/tether/project/lock_takeovers.py`), which the application calls after a Recover or a Take over |
| `/features/table` | no | `compute_features` (`src/tether/project/features.py`). Each writer of an analysis window can delete it (note 1). |
| `/settings/analysis_only` | no | `import_analysis_only_project` (`src/tether/project/analysis_import.py`) |
| `/settings/jobs`, `/settings/recorded_inputs`, `/settings/stale_marks` | absent | `submit_job` / `record_inputs` / `set_stale_marks` (`src/tether/project/jobs.py`) |
| `/sources` rows | 0 rows | `register_source` / `relink_source` (`src/tether/project/sources.py`) and the checksum job (`src/tether/services/sources.py`) |
| `/calibration_windows` rows | 0 rows | `set_calibration_window` / `reset_calibration_window` (`src/tether/project/calibration_windows.py`) |
| `/deposits` rows | 0 rows | `record_draft` / `record_publication` (`src/tether/project/deposits.py`) |
| `/settings/correction_transitions` | absent | `send_event` (`src/tether/project/correction_states.py`) |
| `/settings/gamma_contributors`, `/settings/gamma_contributor_decisions` | absent | `compute_gamma` (`src/tether/project/gamma.py`) / `set_gamma_contributor` (`src/tether/project/gamma_contributors.py`) |
| `/settings/approvals` | absent | `record_approval` (`src/tether/project/approvals.py`), which `tether approve` and a recipe policy call |
| `/settings/leakage_factors` | absent | `set_leakage_factor` / `confirm_leakage_factor` (`src/tether/project/leakage_factors.py`), and `rekey_condition` (`src/tether/project/conditions.py`) for a re-key's destination |
| `/settings/correction_versions` | absent | `approve_correction_version` (`src/tether/project/correction_versions.py`) |
| `/settings/review_snapshots` | absent | `finish_review` (`src/tether/project/review_snapshots.py`), which **Finish review** and `tether finish-review` call |
| `/settings/curation_finishes` | absent | `finish_curation` / `reopen_curation` (`src/tether/project/curation_finishes.py`), which **Finish curation**, **Reopen curation**, `tether finish-curation` and `tether reopen-curation` call |
| `/settings/analysis_sets`, `/settings/analysis_set_versions`, `/settings/analysis_set_projects` | absent | `save_analysis_set` / `freeze_analysis_set` / `link_project` and `relink_project` (`src/tether/project/analysis_sets.py`) |
| `/settings/result_snapshots`, `/settings/result_snapshot_tables` | absent | `save_result_snapshot` (`src/tether/project/snapshots.py`), which `export_result` (`src/tether/services/snapshots.py`) calls |
| `/settings/scan_candidates/<name>` | absent | `write_scan_candidate` (`src/tether/project/scan.py`), which `tether scan run` and `tether scan retry` call |
| `/settings/active_fits` | absent | `select_active_fit` (`src/tether/project/scan_active.py`) |
| `/models/<condition_id>` | no | `record_model_reference` (`src/tether/project/model_artifact.py`) |

**Notes**

1. Each writer of an analysis window deletes `/features/table` when it changes a row that the
   table holds. The [`/features`](#features-the-ml-feature-cache) section names these writers.

`write_extraction` is not the only writer of `/molecules` rows and `/traces`. Four shipped
provenances give a populated store, and they differ in what they fill in. The rest of this page
describes the native-extraction case unless it says otherwise:

| Store provenance | Writer | What differs |
|---|---|---|
| Native extraction | `write_extraction` (`src/tether/imaging/extract.py`) | The fullest record: `/movies` rows, coordinates, all six `/traces` layers and `/patches`. The layers and `/patches` exist only for a movie with at least one molecule (note 1). |
| Deep-LASI reconstruction | `reconstruct_project` (`src/tether/project/reconstruct.py`) | The same `/movies`, `/molecules`, `/traces` and `/patches` layout, because it also goes through `write_extraction`. The trace values are copied from the legacy `.mat` file, and no calibration is written (note 2). |
| Analysis-only import | `import_analysis_only_project` (`src/tether/project/analysis_import.py`) | No `/movies` rows, `movie_id = ""`, and `donor_xy`/`acceptor_xy` `NaN`. `/patches` is empty, and only the two background-subtracted (`corrected`) `/traces` layers exist. |
| Subset export | `export_subset_tether` (`src/tether/project/export.py`) | A new store whose `/molecules` rows are copied verbatim, so `movie_id` survives as a **dangling** key. It has no `/movies` rows and only the `corrected` `/traces` layers, unless `include_raw=True`. |

**Notes**

1. [`/traces`](#traces-the-integrated-intensity-arrays) describes the case of a movie that gives
   no molecules.
2. The trace values are the legacy `.mat` series, copied verbatim. They are **not** an integration
   that this build performed. `reconstruct_project` never calls `write_calibration`, so
   `/calibration` stays empty whatever the caller passes. The GUI wizard is the only shipped
   caller, and no `tether` subcommand reconstructs. The wizard also leaves the calibration key and
   the channel geometry unset
   ([`_movie_metadata`](https://github.com/bioedca/tether/blob/main/src/tether/services/deeplasi.py),
   `src/tether/services/deeplasi.py`). So in practice `/movies.calibration_id` is `""` and the
   crop, rotation and flip fields are all zero.

`create_project` opens the file with `track_order=True` and creates every skeleton group with it.
The later `/settings/*`, `/calibration/<id>` and `/conditions/categories` writers do the same, so
those links are stored in creation order.

The promise is **not** for the whole store.
`write_idealization_model` (`src/tether/project/idealize.py`) creates the
`/idealization/<name>` group of each model, and the `priors` subgroup inside it, without
`track_order`. The copy in
[`_copy_idealization`](https://github.com/bioedca/tether/blob/main/src/tether/project/export.py)
(`src/tether/project/export.py`) does the same. Their members fall back to the default HDF5 order.
In both cases `h5py.Group.visit` iterates **alphabetically**.

## Type notation used below

The Type column uses the canonical names of `schema/schema_frozen.json`. The manifest drops byte
order, so that it is the same on every platform
([`_canonical_scalar`](https://github.com/bioedca/tether/blob/main/src/tether/io/schema.py)):

- `i1`, `i4` and `i8` are signed integers of 1, 4 and 8 bytes. `u1` is an unsigned integer of
  1 byte.
- `f4` is a 32-bit float, and `f8` is a 64-bit float.
- `bool` is a NumPy boolean.
- `str:utf-8` is a variable-length UTF-8 string.

`src/tether/io/schema.py` declares the little-endian spellings `<i4`, `<i8` and `<f8`, and `i1`,
which has no byte order. The rows of an attribute use the short names `int`, `float`, `str` and
`bool`, as the manifest does for the root attributes.

## `/` — the root group

Three attributes. `create_project` always writes `format` and `schema_version`. It stamps the
third **by default, but the third is optional** (see below):

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `format` | `str` | scalar | — | — | `tether-project` (`FORMAT_TAG`). Frozen: the name, the type **and the value**. |
| `schema_version` | `int` | scalar | — | — | `6` (`SCHEMA_VERSION`). Frozen: the name, the type **and the value**, and the value never goes down. |
| `app_version` | `str` | scalar | — | absent | The writing Tether version, such as `0.8.1.dev16+g…`. Frozen: the name and the type only. |

`app_version` is provenance, not structure. What is frozen is the **writer's** declaration, not
every file. `create_project(path, stamp_app_version=False)` leaves the attribute out, and
`assert_is_compatible_project` never looks for it. So a store without it is valid. Read it as
`f.attrs.get("app_version")`, and never reject a file because it is absent.
[The `.tether` on-disk format](../stability.md#2-the-tether-on-disk-format) section of the
stability page gives the policy, and why the manifest leaves out the *value*.

Subset exports stamp four **more** root attributes on the destination file:
`tether_subset_of`, `tether_subset_created_utc`, `tether_subset_include_raw` and
`tether_subset_n_molecules` (`src/tether/project/export.py`). This is the additive rule in
practice: expect root attributes that you do not know.

## `/movies` — one row per source movie

Group holding `/movies/table`, a resizable 1-D compound dataset (`MOVIES_DTYPE`, 20 fields).
`write_extraction` appends one row for each movie. `extract_movie` writes the first row of a new
project, and `add_movie_to_project` (`src/tether/project/extract.py`) appends each later movie. A
Deep-LASI acquisition goes in through `reconstruct_project` and `add_reconstruction_to_project`
(`src/tether/project/reconstruct.py`).

Re-appending an existing `movie_id` is refused. `add_movie_to_project` also refuses a movie
whose `sha256` is already in a row, and `write_extraction` refuses any molecule whose
`molecule_key` is already in `/molecules`
([ADR-0117](../adr/0117-a-movie-is-appended-to-a-project-once-under-its-writer-lock.md)).
For a new trace generation, `write_generation` updates the movie's row in place
with the new inputs and keeps its `frame_time`. The previous row stays in
[the generation archive](#generations-the-trace-generations-of-each-movie).

`file_size`, `mtime` and `offline_flag` are the **metadata-only fast signature**. This check for
relocation and staleness reads no bytes of the movie, so it never hydrates a cloud placeholder.

> **Do not take the frame interval of a Deep-LASI reconstruction from `frame_time`.** The
> reconstruction builds this row from the raw TIFF, and the shipped `.tdat`/`.mat` decode reads
> no `FrameTime`. So a reconstructed store does **not** keep a Deep-LASI timebase. With the shipped
> writers, a `frame_time` of `0.0` means that the TIFF had no usable ImageJ `finterval` tag (note
> 1).

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `movie_id` | `str:utf-8` | scalar | — | — | The movie's identity in this store. The CLI writes `mov-<uuid4>` (`src/tether/project/extract.py`). |
| `uri` | `str:utf-8` | scalar | — | `""` (unknown) | The path of the source movie, as text, relative to the folder of the project file (note 2). |
| `sha256` | `str:utf-8` | scalar | — | — | The 64-character hex SHA-256 of the whole movie file ([`_hash_movie`](https://github.com/bioedca/tether/blob/main/src/tether/project/extract.py)). For a cellSens `.vsi` movie it also covers the `.ets` files that hold the frames ([ADR-0153](../adr/0153-a-cellsens-vsi-movie-s-checksum-covers-its-frame-files.md)). It seeds every `molecule_key`. |
| `file_size` | `i8` | scalar | bytes | — | `Path.stat().st_size`. |
| `mtime` | `f8` | scalar | seconds since the POSIX epoch | — | `Path.stat().st_mtime`. |
| `offline_flag` | `i1` | scalar | — | `0` | A cloud-placeholder or offline marker. It is reserved, and every shipped writer leaves it `0`. |
| `n_frames` | `i4` | scalar | frames | — | The frame count of the movie, validated `>= 1`. |
| `height` | `i4` | scalar | pixels | — | The full-frame height. |
| `width` | `i4` | scalar | pixels | — | The full-frame width: the whole frame, before the two-channel split. |
| `pixel_dtype` | `str:utf-8` | scalar | — | — | The on-disk pixel dtype string, such as `>u2` (`src/tether/io/movie.py`). |
| `byteorder` | `str:utf-8` | scalar | — | — | `>` (big-endian) or `<` (little-endian). |
| `frame_time` | `f8` | scalar | seconds per frame | `0.0` (unknown) | The frame interval, from the ImageJ `finterval` tag of the movie TIFF (note 1). |
| `head_tail_hash` | `str:utf-8` | scalar | — | `""` | A reserved partial-content digest for the fast signature. No shipped writer sets it. |
| `calibration_id` | `str:utf-8` | scalar | — | `""` (Deep-LASI reconstruction) | The join key into `/calibration`. |
| `donor_crop` | `i4` | `(4,)` | pixels | all zero (full frame, or not given) | `[y1, x1, y2, x2]`, the **1-based inclusive** pixel bounds of the donor channel (`src/tether/imaging/split.py`). |
| `acceptor_crop` | `i4` | `(4,)` | pixels | all zero | The same convention, for the acceptor channel. |
| `donor_rotation_deg` | `i4` | scalar | degrees | — | The channel rotation, one of `{0, 90, 180, 270}`. |
| `acceptor_rotation_deg` | `i4` | scalar | degrees | — | The same, for the acceptor channel. |
| `donor_flip` | `i1` | `(2,)` | — | — | The `[vertical, horizontal]` flip flags, `0` or `1`. |
| `acceptor_flip` | `i1` | `(2,)` | — | — | The same, for the acceptor channel. |

**Notes**

1. The writer stores the value that the caller's `MovieMetadata` holds, and the default is `0.0`.
   Both shipped writers take it from the ImageJ `finterval` tag of the movie TIFF, and only when
   that value is finite and positive
   ([`_read_frame_time`](https://github.com/bioedca/tether/blob/main/src/tether/io/movie.py),
   `src/tether/io/movie.py`). In every other case the value is `0.0`. The two writers are
   `tether.project.extract` and the Deep-LASI reconstruction's
   [`_movie_metadata`](https://github.com/bioedca/tether/blob/main/src/tether/services/deeplasi.py)
   (`src/tether/services/deeplasi.py`).
2. A relative `uri` is relative to the folder that holds the project file. It is not relative
   to the folder that a command ran in. It uses `/` separators, such as `../raw/m.tif`. So the
   movie is found from any working folder. The `uri` is absolute when no relative path exists,
   as for a movie on another Windows drive. It is also absolute when the relative path leads to
   another file, as past a linked folder. Every writer records the `uri` this way
   (`project_movie_uri` in `src/tether/project/sources.py`, #1282). These writers are
   `tether extract`, `tether batch` with and without `--into`, and a new trace generation. The
   Deep-LASI reconstruction is one too. A project written before #1282 can hold the path that
   the extraction was given. That path is relative to the folder the command ran in. So a reader
   looks in the project's folder first. Then it tries the same relative path from the current
   folder. It takes that file only when its size and modification time match the row
   (`src/tether/services/movies.py`). Existing projects are not rewritten.

The group also holds an additive child, `/movies/layouts/<movie_id>`. It records the **channel
layout** that split the movie, and `write_layout_record` in `src/tether/imaging/layout.py` writes
it. Each record is an empty group with attributes only:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `version` | `int` | scalar | — | — | `1`. A reader refuses a newer version (`read_layout_record`). |
| `kind` | `str` | scalar | — | — | `side-by-side`, `top-bottom` or `rectangles`. |
| `donor` | `str` | scalar | — | `""` (for `rectangles`) | The donor half: `left`/`right` or `top`/`bottom`. |
| `acceptor` | `str` | scalar | — | `""` (for `rectangles`) | The acceptor half, in the same words. |
| `donor_rect` | `i4` | `(4,)` | pixels | absent (not `rectangles`) | `[y1, x1, y2, x2]`, 1-based inclusive, for `rectangles` only. |
| `acceptor_rect` | `i4` | `(4,)` | pixels | absent (not `rectangles`) | The same, for the acceptor channel. |

The record states the layout. The crops that it resolved to for this frame size are the
`donor_crop` and `acceptor_crop` fields above. The native `tether extract` path writes one record
for every movie, the default `side-by-side` / `left` included.

Some movies have no record. A
store written before layout records existed has none, and neither has a Deep-LASI
reconstruction. An extraction that took its split from an imported `.tmap` has none either. For
those movies, read the crop fields instead.

The group also holds a second additive child, `/movies/metadata/<movie_id>`. It is one group
with no datasets for each movie. Its attributes record three values, each with its **origin**:
`file` (read from the movie), `user` (given by a person) or `unknown`
(`src/tether/project/movie_metadata.py`). It does not change `frame_time` above, which keeps the
value from the file.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `frame_time` | `float` | scalar | seconds per frame | `0.0` (unknown) | The frame interval in use: the file's value, or the one that the user gave. |
| `frame_time_origin` | `str` | scalar | — | — | `file`, `user` or `unknown`. |
| `frame_time_verified` | `bool` | scalar | — | — | True only for a file value, or after the user confirmed a given value in a separate action (`confirm_frame_time`). Giving a value clears it. |
| `pixel_size_um` | `float` | scalar | micrometers per pixel | `0.0` (unknown) | The ImageJ resolution of the file, or the user's value (note 1). |
| `pixel_size_origin` | `str` | scalar | — | — | `file`, `user` or `unknown`. |
| `channel_roles_origin` | `str` | scalar | — | — | Where the donor and acceptor assignment of `donor_crop`/`acceptor_crop` came from: `file` or `user` (note 2). |

**Notes**

1. Tether uses the ImageJ resolution only when its unit is µm, the pixels are square and the
   resolution is not the `1/1` placeholder.
2. `file` is for an imported `.tmap` or a map file. `user` is for a native extraction
   (`--donor-side`). A re-extraction sets it again from the sources of that run.

`extract_movie` writes the group. Some movies have no group: those of a store written before the
group existed, of a Deep-LASI reconstruction, and of an analysis-only import. Such a row reads
(`read_movie_metadata`) as follows. A positive `frame_time` has origin `file` and is verified,
because that field has only ever been filled from the ImageJ `finterval`. A `frame_time` of `0.0`
is `unknown`. The pixel size and the channel roles are `unknown`.

A re-extraction (`reextract_movie`) writes only a new `channel_roles_origin`. It keeps the
other attributes of the movie, and for a row with no group it reads them by the rule above.

## `/molecules` — one row per molecule

Group holding `/molecules/table` (`MOLECULES_DTYPE`, 21 fields). This table is the spine of the
store. **Row `i` of `/molecules/table`, of every `/traces/*` array and of every `/patches/*` array
is the same molecule.** The join is positional, and
[`_validate_alignment`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/extract.py)
in `src/tether/imaging/extract.py` asserts it.

Later stages change columns of existing rows, and they never change the structure:

- Photobleach detection rewrites `bleach_frames` and `analysis_window`.
- The leakage, gamma and correction stages write `alpha`, `gamma`, `correction_method` and
  `correction_confidence`.
- Curation writes `curation_label`.
- A condition re-key rewrites `condition_id`.
- The setters for one molecule in `src/tether/project/molecule_edits.py` write `category` and
  `analysis_window`.

> **Join data for each row on `molecule_id`, not on `molecule_key`.** `molecule_id` is unique.
> Two molecules can in principle quantize to the same `molecule_key` (see
> [the derivations](#two-sentinels-and-two-derivations-worth-reading-twice) below).

> **Read `correction_method`, not `alpha` or `gamma`, to learn why a factor is `NaN`.** A `NaN`
> factor means that no factor was applied, and there are several reasons for it (notes 4 and 5).

> **Compare `bleach_frames` with `frame_range`, not with `-1`.** After photobleach detection, a
> channel that does not bleach is recorded as the trace end, `frame_range[1]`. `-1` means that
> detection has not run.

> **Do not read a narrowed `analysis_window` as a sign of photobleach detection or curation.** An
> analysis-only import can write a narrowed window (note 7). To tell the cases apart, read
> `/settings/analysis_only` or the `round-trip-unavailable` tag, not the analysis window.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `molecule_id` | `str:utf-8` | scalar | — | — | The stable identity of the row, `mol-<uuid4 hex>`. It is **unique**, so it is the correct join key for data of each row. |
| `molecule_key` | `str:utf-8` | scalar | — | — | The cross-file content identity, a 64-character hex SHA-256. It is the same across runs and platforms (note 1). |
| `movie_id` | `str:utf-8` | scalar | — | `""` (analysis-only import) | The foreign key into `/movies/table`. It **dangles** in a subset export, which carries no `/movies` rows, so check it before you use it. |
| `donor_xy` | `f8` | `(2,)` | pixels | `NaN` (analysis-only import) | The sub-pixel `[x, y]` centroid of the donor (reference channel), in movie pixels of the donor sub-image. |
| `acceptor_xy` | `f8` | `(2,)` | pixels | `NaN` (analysis-only import) | The sub-pixel `[x, y]` acceptor read position: the donor position mapped through the registration map, in movie pixels. |
| `aperture_id` | `i4` | scalar | — | — | The aperture-geometry ID. It is always `0` now (the standard aperture window), and no registry of apertures exists yet. |
| `frame_range` | `i4` | `(2,)` | frames | — | The `[start, stop)` frame indices of the molecule's valid native extent inside the zero-padded trace arrays. |
| `analysis_window` | `i4` | `(2,)` | frames | — | The `[start, stop)` frame indices that are actually analyzed (note 2). |
| `bleach_frames` | `i4` | `(2,)` | frames | `-1` (detection has not run) | The `(donor, acceptor)` first-bleach frames, as absolute frame indices. `-1` is *not* "no bleach" (note 3). |
| `alpha` | `f8` | scalar | dimensionless | `NaN` (no factor applied) | The donor leakage factor α (note 4). |
| `gamma` | `f8` | scalar | dimensionless | `NaN` (no factor applied) | The detection-correction factor γ, with the same `NaN` convention as `alpha` (note 5). |
| `delta` | `f8` | scalar | dimensionless | — | The direct-excitation factor δ. It has no effect in two-color work, and it is written `0.0`. |
| `correction_method` | `str:utf-8` | scalar | — | `""` (before any correction pass) | A closed vocabulary from `src/tether/project/correct.py`: `corrected`, `manual`, `apparent-E (corrections unavailable)` or `apparent-E (user toggle)`. |
| `correction_confidence` | `f8` | scalar | — | `NaN` (before any pass) | A **provenance flag, not a confidence interval**: `1.0` when a real correction was applied, and `0.0` on the apparent-E fallback. |
| `curation_label` | `i4` | scalar | — | `0` (uncurated) | The signed codec `CurationLabel` (`src/tether/project/labels.py`): `0` uncurated, `1` accept, `-1` reject. It mirrors the most recent **human** label only. |
| `category` | `str:utf-8` | scalar | — | `""` (at extraction) | The editable category value of the condition, stored by **name** and independent of accept or reject (note 6). |
| `quality_class` | `f8` | scalar | dimensionless | `NaN` (none) | The read-only output of the ML ranker. No shipped ML path writes it yet. |
| `condition_id` | `str:utf-8` | scalar | — | — | The current foreign key into `/conditions/table`. A re-key rewrites it. |
| `condition_id_provisional` | `str:utf-8` | scalar | — | — | The condition ID derived from the filename, kept verbatim across any re-key. |
| `source_filename` | `str:utf-8` | scalar | — | — | The original acquisition filename that the molecule came from. |
| `tags` | `str:utf-8` | scalar | — | `""` (none) | A comma-joined tag string. The pipeline emits two tags (see below). |

**Notes**

1. The derivations are under
   [Two sentinels and two derivations worth reading twice](#two-sentinels-and-two-derivations-worth-reading-twice).
2. At native extraction the analysis window equals `frame_range`. An SMD import seeds it from the
   analysis window of the source (note 7).
    - Photobleach detection refines it automatically, but *only* while it still equals
      `frame_range`. So an analysis window that is already narrower wins.
    - A curator sets it with `set_analysis_window`. That function clamps the request into
      `frame_range` (bounded by `[0, n_frames]`) by the SMD-import rule
      ([`_resolve_windows`](https://github.com/bioedca/tether/blob/main/src/tether/project/analysis_import.py),
      `src/tether/project/analysis_import.py`). `reset_analysis_window` restores it.
    - There is no "manual" flag. An analysis window set to the whole `frame_range` is under the
      automatic default again.
    - A change to a row that `/features/table` holds deletes that table, because the old features
      came from the old frames.
3. `-1` is the sentinel that Tether writes before photobleach detection. The
   [sentinels](#two-sentinels-and-two-derivations-worth-reading-twice) below tell how to read it.
4. `NaN` means **no factor applied**, which is not the same as "the pass has not run". It has
   these causes:
    - `compute_leakage_alpha` *withholds* the factor when fewer than `min_qualifying_traces`
      molecules give a valid donor-only tail (`src/tether/project/leakage.py`). It then resets the
      processed α rows, and the γ rows that depend on them, to `NaN`.
    - An analysis-only import seeds every row at `NaN` (`src/tether/project/analysis_import.py`).

    `compute_corrected_fret` then stamps `apparent-E (corrections unavailable)` on every molecule
    that can be analyzed (one whose `frame_range` is not empty). It leaves the factor `NaN`. There
    are two exceptions. `apparent_e_only` stamps `apparent-E (user toggle)` instead. A manual
    `alpha_override` or `gamma_override` can complete a usable pair (both effective factors
    finite, and γ > 0). Then it stamps `manual` and **writes the override into this field**.

    So read `correction_method` and `/settings/leakage` (`withheld`) to tell the cases apart,
    never this field.
5. `compute_gamma` withholds the γ of a condition below `min_qualifying_traces`
   (`src/tether/project/gamma.py`), and it resets the processed rows to `NaN`. A leakage
   recomputation that is withheld also resets those rows, because γ was derived from the earlier
   α. A γ pass that withholds stamps `/settings/gamma` with `withheld = True`. A leakage pass that
   withholds removes `/settings/gamma`, and there is no marker that it was invalidated. So read
   `correction_method` and `/settings/gamma`, not this field.
6. `set_category` accepts only a name in the condition's `/conditions/categories/<condition_id>`
   list. `clear_category` writes `""`.
7. In a natively extracted store the analysis window starts equal to `frame_range`, so a narrower
   one does mean photobleach detection or a curator edit. An **analysis-only import** breaks that
   inference.
   [`_normalize_source`](https://github.com/bioedca/tether/blob/main/src/tether/project/analysis_import.py)
   reads the tMAVEN `pre_list` and `post_list` of the SMD.
   [`_build_molecule_rows`](https://github.com/bioedca/tether/blob/main/src/tether/project/analysis_import.py)
   then writes them straight into `analysis_window` (`src/tether/project/analysis_import.py`).

    So a row that was *just imported* can already be narrower than `frame_range`, with
    `bleach_frames` still `-1` and `curation_label` still `0`. The automatic refinement acts only
    on an analysis window that still equals `frame_range`. So a later `compute_photobleach` leaves
    those imported windows alone.

    For example, take a real import of 2 molecules over 40 frames, with `pre_list = [3, 0]` and
    `post_list = [30, 40]`. The rows read `analysis_window` `[3, 30]` and `[0, 40]` against
    `frame_range` `[0, 40]`. `compute_photobleach` reported `n_windows_autoset=1`, so it refined
    only the second row.

### `/molecules/acceptor_detected` — the colocalization flag

A dataset beside the table holds the colocalization flag, one value for each row of
`/molecules/table`, in the same order
([ADR-0127](../adr/0127-colocalization-policy-partner-in-both-by-default-or-donor-anchored.md)):

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `acceptor_detected` | `i1` | `(n_molecules,)` | — | `-1` (not recorded) | `1` when an acceptor spot was detected within `coloc_distance` of the mapped position, and `0` when none was. |

A project extracted before the flag existed has no dataset. A project that later gained
rows can have a dataset shorter than the table. Both read as `-1` for the rows that the dataset
does not cover
([`read_acceptor_detected`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/extract.py)).
A dataset longer than the table is refused on the next append. A Deep-LASI reconstruction
writes `-1`, because its molecules are not detected. A subset export carries the flag of
each molecule that it copies.

The rule of each movie is the `colocalization` key of its profile on
`/settings/extraction/movies` (below). It is `partner-in-both`, under which every kept
molecule has flag `1`, or `donor-anchored`. A profile without the key reads as
`donor-anchored`
([`read_colocalization_policies`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/extract.py)).
Such a profile was written before the rule could be chosen, or by a Deep-LASI
reconstruction.

### Two sentinels and two derivations worth reading twice

**`bleach_frames`.** `-1`
([`_UNDETECTED_FRAME`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/extract.py),
`src/tether/imaging/extract.py`) is what extraction and an analysis-only import write *before
anyone has looked*. It means that the photobleach detector has not run for that row, not that it
ran and found nothing. After `compute_photobleach` (`src/tether/project/photobleach.py`), a
channel that does **not** bleach within the trace is recorded as `frame_range[1]`, the trace end.
So compare with `frame_range`, never with `-1`.

`-1` also survives on a row with no valid native frames, which the detector skips. On a real
40-frame store, one molecule that bleaches and two that do not read
`[[30, 20], [40, 40], [40, 40]]` against `frame_range` `[[0, 40], [0, 40], [0, 40]]`.

**`alpha` and `gamma` NaN.** A NaN factor means that no factor was applied. One cause is the
min-qualifying-traces gate, which withheld it. Another is an analysis-only import, which seeds
every row at NaN (`src/tether/project/analysis_import.py`). The NaN **stays in
`/molecules.alpha` / `.gamma`**. Without a manual override, `compute_corrected_fret` only stamps
`correction_method` / `correction_confidence`.

NaN factors next to `apparent-E (corrections unavailable)` are therefore an *expected*
signature, not corruption. An import carries `/settings/analysis_only`. An α withhold is
recorded in `/settings/leakage` (`withheld`) and a γ withhold in `/settings/gamma` (`withheld`).
A missing factor never becomes a NaN in E (ADR-0003).

E can still be NaN on a frame whose denominator is zero, because the ratio is not defined
there. For apparent E that is a frame with zero total intensity. For corrected E it is a frame
where `I_A,corr + γ·I_D,corr` is zero. So a frame with both channels at zero is NaN in both. But
a frame whose donor and acceptor only cancel can have a finite corrected E.

That per-frame NaN
is not the factor sentinel. The factor NaN is also distinct from the `-1` undetected sentinel
above and from `NO_STATE` ([glossary](../glossary.md#withheld-factor-nan-sentinel)).

**`tags`.** Shipped code emits two tags:

| Tag | Constant | When |
|---|---|---|
| `low-confidence-registration` | `LOW_CONFIDENCE_TAG` (`src/tether/imaging/calibrate.py`) | The registration fit for that molecule exceeded the confidence gate. |
| `round-trip-unavailable` | `ANALYSIS_ONLY_TAG` (`src/tether/project/analysis_import.py`) | On **every** molecule of an analysis-only import, so it is on every row of such a store. |

A curator adds and removes free tags in the application, but not these two, and a tag with a comma is refused ([ADR-0165](../adr/0165-free-tags-share-the-frozen-tags-fields-and-each-edit-is-logged.md)).

**`molecule_key`.** It is the cross-file join key that everything downstream depends on. It is a
pure content hash, with no salt and no run state
([ADR-0016](../adr/0016-extraction-trace-store-layout.md)). The **first extraction** derivation,
from `molecule_key()` in `src/tether/imaging/extract.py`, is:

```python
q = round_half_away(donor_xy / MOLECULE_KEY_QUANTUM_PX).astype(np.int64)  # 0.1 px
payload = f"{movie_sha256}|{int(q[0])}|{int(q[1])}"
key = hashlib.sha256(payload.encode("utf-8")).hexdigest()
```

The quantum of 0.1 pixel absorbs jitter in the float representation. A split or a subset keeps
the stored key. Two molecules can in principle quantize to the same coordinate. Join data for each
row on `molecule_id`.

An **analysis-only import** has no movie and no coordinates, and `molecule_key()` would raise on
its `NaN` `donor_xy`. So it uses a second derivation,
[`_analysis_only_molecule_key`](https://github.com/bioedca/tether/blob/main/src/tether/project/analysis_import.py)
(`src/tether/project/analysis_import.py`). It hashes the source identity, the molecule's row index
and the raw bytes of the donor and acceptor traces. That variant *is* unique by construction.

A later extraction keeps the keys of carried
molecules ([ADR-0136](../adr/0136-a-new-extraction-of-a-movie-is-a-new-trace-generation.md)).
An unmatched site uses quantized raw camera coordinates and appends `|camera` to the hash
payload. It can join a newly found site in another copy across crops and generation numbers.
If the project's history already holds the camera key, the new payload also ends in `|g<n>`.
First-to-later joins use an earlier key carried by the recorded match. Read the stored key.

## `/conditions` — the structured experimental conditions

Group holding `/conditions/table` (`CONDITIONS_DTYPE`, 14 fields). The condition **identity
key** has these parts: construct or variant, dye, ligand and concentration, buffer, temperature
and laser power. `date`, `replicate` and the source file can vary *within* one condition, and
they are not part of the key ([ADR-0033](../adr/0033-condition-identity-and-rekey.md)).
`condition_id` is derived from that key as `cond-<first 12 hex of its sha256>`
(`ConditionKey.condition_id()` in `src/tether/io/filename.py`).

The project file is not part of the identity either: two projects whose `/conditions` rows
carry the same confirmed key hold the same condition
([ADR-0068](../adr/0068-a-project-holds-one-experiment.md)). A key parsed from a filename is
provisional until it is confirmed. The parse gives no buffer, temperature or laser power, so two
provisional keys can agree for two different conditions. Two near-miss filename parses yield
different ids and stay separate by default. Collapsing them requires an explicit confirmed
re-key ([ADR-0033](../adr/0033-condition-identity-and-rekey.md)).

> **Record the unit of `laser_power` yourself.** The store keeps no unit for it, and there is no
> `laser_power_unit` field. The conditions editor only *shows* the value as mW
> ([`_key_summary`](https://github.com/bioedca/tether/blob/main/src/tether/gui/conditions.py),
> `src/tether/gui/conditions.py`).

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `condition_id` | `str:utf-8` | scalar | — | — | `cond-<12 hex>`, the content hash of the identity key. |
| `construct_variant` | `str:utf-8` | scalar | — | — | The construct or variant name. Part of the identity key. |
| `dye` | `str:utf-8` | scalar | — | — | The dye pair label. Part of the identity key. |
| `ligand` | `str:utf-8` | scalar | — | — | The ligand name. Part of the identity key. |
| `ligand_concentration` | `f8` | scalar | the unit in `ligand_concentration_unit` | `NaN` (absent) | The numeric concentration. A `NaN` round-trips back to the same `condition_id`. |
| `ligand_concentration_unit` | `str:utf-8` | scalar | — | — | The unit string for `ligand_concentration`, such as `nM`. Part of the identity key. |
| `buffer` | `str:utf-8` | scalar | — | `""` (note 1) | The buffer description. Part of the identity key. |
| `temperature_c` | `f8` | scalar | degrees Celsius | `NaN` (absent) | The temperature. Part of the identity key (note 1). |
| `laser_power` | `f8` | scalar | not stored (see the warning above) | `NaN` (absent) | The laser power, entered in the conditions editor. Part of the identity key (note 1). |
| `date` | `str:utf-8` | scalar | — | — | The acquisition date. Provenance within the condition, **not** part of the identity key. |
| `replicate` | `str:utf-8` | scalar | — | — | The replicate label. Provenance within the condition, not part of the identity key. |
| `leakage_alpha` | `f8` | scalar | dimensionless | `NaN` (not set) | The leakage factor α of the condition. |
| `leakage_alpha_source` | `str:utf-8` | scalar | — | — | The provenance of `leakage_alpha`: the donor-only sample that it came from. |
| `tags` | `str:utf-8` | scalar | — | — | A free-form tag string. |

**Notes**

1. The filename parser never fills `buffer`, `temperature_c` or `laser_power`. `parse_filename`
   (`src/tether/io/filename.py`) fills only construct or variant, dye, ligand, concentration and
   unit. Its only `ConditionKey(...)` construction sets those five and nothing else. So in a store
   whose conditions came from filename parsing alone, these three fields are `""` or `NaN`. They
   change only through the conditions editor, by a re-key that `/settings/condition_audit` logs.

### A stored condition id after a filename-parser change

A fix to `tether.io.filename` can change the id that a filename parses to. A project written
under the earlier parser keeps the earlier id in `/molecules.condition_id` and
`/molecules.condition_id_provisional`. A rollback to the earlier parser has the same effect in
the other direction.

`sync_conditions` (`src/tether/project/conditions.py`) creates a `/conditions` row for a
stored id only when a molecule's `source_filename` still parses back to that id. If no row
exists for the earlier id and no source filename still parses to it, `sync_conditions` cannot
create the row. It counts the id in `n_unresolved` and leaves it as it is. Tether never
rewrites a stored id on its own.

To find and repair such an id:

1. Call `validate_conditions(path)`. The earlier id appears in `dangling`, with the
   `molecule_key` of each molecule that still refers to it.
2. Build the correct `ConditionKey`. For example, take the key that `parse_filename` now
   gives for one of those molecules' `source_filename`.
3. Call `preview_rekey(path, earlier_id, key)` to see which molecules move, and whether the
   move merges into a condition that already has molecules.
4. Call `rekey_condition(path, earlier_id, key)`. Pass `confirm=True` if the preview reported a
   merge, and give a `reason` such as `"filename parser change"`.

The re-key moves `condition_id` and logs one row in `/settings/condition_audit`.
`condition_id_provisional` keeps the earlier id, as a record of what the filename first gave.

The group also holds an additive child, `/conditions/categories/<condition_id>`. It is one
resizable 1-D vlen-UTF-8 dataset for each condition, with that condition's ordered, editable
category names
([`_write_category_names`](https://github.com/bioedca/tether/blob/main/src/tether/project/conditions.py)
in `src/tether/project/conditions.py`). It appears only after a category list has been set.
Emptying the list resizes the dataset to zero rows, and it does not delete the dataset.

Each of those datasets carries one attribute, `tmaven_class_lookup`. It is the condition's
tMAVEN class to category lookup, stored as a JSON object. Its keys are the classes `"1"`,
`"2"`, and so on. Its values are the category names in list order. Class `0` is not stored.
It always means no category (`""`).

The same writer rewrites the attribute with every list edit, so it never lags the names. The
tMAVEN hand-off and its return leg read it through `read_class_lookup`. The curation hotkeys
follow the same numbering. A list saved before the attribute existed reads as the lookup that its
order defines. A lookup that disagrees with the names beside it is refused
([ADR-0125](../adr/0125-the-tmaven-class-lookup-follows-the-category-list.md)).

A condition can span several projects ([ADR-0068](../adr/0068-a-project-holds-one-experiment.md)),
and each project keeps its own copy of this list. `copy_category_list` in
`src/tether/project/conditions.py` copies one project's list for a condition into another project
that holds the same condition. It keeps the order, so every category keeps its integer code. The
destination's previous list is replaced. An empty source list empties it.

Molecules keep their stored category names, so a name that is not in the new list can stay on a
molecule. `compare_category_lists` reports each category whose name or code differs between the
two projects. Both functions refuse a project that has no `/conditions` row for the condition, and
they name that file in the message.

## `/labels` — the append-only curation log

Group holding `/labels/table` (`LABELS_DTYPE`, 8 fields), with one row for each labeling *event*.
The table is **append-only** and carries full provenance
([ADR-0023](../adr/0023-curation-label-codec-and-labels-log.md)). Rows are never removed or
reordered, and every field except `weight` is immutable. The audit row is written **before** the
`/molecules.curation_label` mirror is updated. So a crash leaves at worst an orphan label row,
never a state change without an audit.

> **Do not cache `weight`.** Each retrain recomputes the whole column in place
> (`recompute_label_weights`, `src/tether/project/weighting.py`).

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `molecule_key` | `str:utf-8` | scalar | — | — | The join key into `/molecules.molecule_key`. It is the cross-file key, so labels survive the split-file merge-back. |
| `labeler` | `str:utf-8` | scalar | — | — | The curator's identity. The default is the OS login, or `unknown`. |
| `timestamp` | `str:utf-8` | scalar | — | — | An offset-aware ISO-8601 time, such as `2026-07-21T00:52:09.949494+00:00` (note 1). |
| `source_file` | `str:utf-8` | scalar | — | — | The source provenance that the caller gave, stored **verbatim**. It is not always a `.tether` name (note 2). |
| `source` | `str:utf-8` | scalar | — | — | A closed vocabulary (`src/tether/project/labels.py`): `human`, `deeplasi-provisional` or `cross-condition-seed`. The last two are provisional cold-start priors. |
| `weight` | `f8` | scalar | dimensionless | — | The effective training weight. Human labels are `1.0`, and provisional weights decay as human labels accrue. |
| `label_value` | `i4` | scalar | — | — | The same signed codec as `curation_label`: `0` uncurated, `1` accept, `-1` reject. |
| `condition_id` | `str:utf-8` | scalar | — | — | The condition that the label is scoped to. |

**Notes**

1. Tether's own writes are in UTC. The writer only requires an explicit offset
   (`set_curation_label`, `src/tether/project/labels.py`), so a merged-in row can carry another
   offset.
2. It only *defaults* to the basename of the `.tether` that is curated (`set_curation_label`,
   `src/tether/project/labels.py`). The Deep-LASI reconstruction seeds its `deeplasi-provisional`
   rows with the acquisition filename instead (`parsed.source_filename`,
   `src/tether/project/reconstruct.py`).

A **reject is a reversible tag that persists, never a deletion**. It carries across files on
`molecule_key`, and it is reversible in one call (`tether.project.labels.unreject`). The
**toggleable** curation filter excludes it (`include_rejected=False` by default).

`tether.project.labels.accept` / `reject` / `unreject` each append one provenance-stamped row to
`/labels/table`. `unreject` appends one only when the molecule really is rejected. On any other
state it is a documented no-op that writes nothing. The GUI shows that reversal as **Un-reject
selected** in the Browser dock, a visible control and not a hidden global shortcut.

Nothing appends a row for a category assignment. `category` lives only on `/molecules`.
No row is ever deleted (a reversal is logged as its own row), but those three wrappers are not
the log's only appenders. `tether.project.reconstruct` records provisional Deep-LASI accept
priors through `set_curation_label`. `tether.project.merge` appends a contributor's human rows
when two projects are merged, matched and de-duplicated. It rewrites the `condition_id` of each
appended row to the owner project's value.

A new row whose `source_file` is the owner project's own file name would count as the owner's
decision. So the merge refuses a file that holds such a row, and it writes nothing. A row that
the owner holds already is skipped as a duplicate.

### `/labels/reject_log` — the reason of each reject

It is a resizable 1-D compound dataset, and it is **append-only**. The first human reject creates
it (`reject`, `src/tether/project/labels.py`), so a fresh store does not have it
([ADR-0104](../adr/0104-a-reject-reason-log-under-labels.md)). Each human reject appends a
`reject` row, and each un-reject appends a `restore` row.

A rejected trace stays in the store: a reject sets `curation_label` to `-1` and deletes
nothing. The log is a record only. The curation filter, the ranker and every analysis
read `/molecules.curation_label` and not the reason. Provisional-source rejects write
no row.

`reject_record_of` returns the `reject` row that joins the molecule's latest human `/labels`
event, when that event is a reject. Otherwise it returns `None`. It also returns `None` for a
store written before this log existed, and when two `reject` rows share that join.

The rows travel with their `/labels` rows. A subset export copies the rows of the exported
molecules. The split-file merge-back (`merge_labels`, `src/tether/project/merge.py`) appends the
rows that join a `/labels` row that it pulls. It appends them under the owner's `condition_id`,
unless the owner already holds them. A second pull of the same file appends nothing.

A join that names two pulled rejects (or two restores) copies no reason, since it cannot say which
one the reason belongs to. An earlier pull can already have copied a reason for that join. Then
the pull copies the other reasons of the join too, so the owner also reads no reason for it.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `molecule_key` | `str:utf-8` | scalar | — | — | The join key into `/molecules.molecule_key`. |
| `event` | `str:utf-8` | scalar | — | — | `reject` or `restore`. |
| `reason` | `str:utf-8` | scalar | — | `""` (on a `restore` row) | A code from the list below. |
| `note` | `str:utf-8` | scalar | — | — | Optional free text: valid UTF-8, with no NUL character. Anything else is refused before the reject or restore is written. |
| `value` | `f8` | scalar | the unit of the score | `NaN` (not a `threshold` reject) | The score threshold of a `threshold` reject. |
| `labeler` | `str:utf-8` | scalar | — | — | Who rejected or restored. The same value as the matching `/labels` row. |
| `timestamp` | `str:utf-8` | scalar | — | — | When. The same value as the matching `/labels` row, so the two rows join on `molecule_key`, `labeler` and `timestamp`. |
| `condition_id` | `str:utf-8` | scalar | — | — | The condition of the matching `/labels` row. |

The reasons are a fixed list, defined once in `REJECT_REASONS`
(`src/tether/project/labels.py`). Any other value is refused before a write.

| Code | Meaning |
|---|---|
| `unspecified` | No reason was given. The default of a reject. |
| `no-anticorrelation` | Donor and acceptor do not anti-correlate. |
| `multiple-molecules` | More than one donor or acceptor in the spot. |
| `artifact` | A blink, spike, drift or other artifact makes the trace unusable. |
| `low-signal` | The signal is too low or too noisy to use. |
| `threshold` | Rejected by a score threshold. The row must carry the threshold in `value`. |
| `other` | Another reason. The row must carry a `note` that says which. |

## `/generations` — the trace generations of each movie

Group holding `/generations/table` (`GENERATIONS_DTYPE`, 9 fields), new in
`schema_version` 2 ([ADR-0136](../adr/0136-a-new-extraction-of-a-movie-is-a-new-trace-generation.md)).
The table is **append-only**, and each extraction of a movie appends one row. `write_extraction`
writes generation 1 of a new movie. `write_generation` writes a later one, and `reextract_movie`
(`src/tether/project/extract.py`) runs it.

The newest generation of a movie is its **active** generation. Its molecules are the movie's rows
of `/molecules`, `/traces` and `/patches`, so every reader of those arrays reads it. A movie with
no row (every movie of a store stamped `1`) reads as its generation 1, and reading writes nothing.
The readers are in `src/tether/io/generations.py`: `read_generations`, `active_generation` and
`read_generation`.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `movie_id` | `str:utf-8` | scalar | — | — | The join key into `/movies.movie_id`. |
| `generation` | `i4` | scalar | — | — | The number of the generation among those of the movie, from `1`. |
| `generation_id` | `str:utf-8` | scalar | — | — | `gen-<uuid4 hex>`, unique in the project. It identifies the movie's `trace_generation` instance in `/settings/recorded_inputs` (ADR-0103). |
| `created_utc` | `str:utf-8` | scalar | — | `""` (note 1) | An ISO-8601 UTC time, such as `2026-11-19T18:02:11Z`. |
| `inputs` | `str:utf-8` | scalar | — | — | A JSON object of the inputs of the extraction (note 2). |
| `n_molecules` | `i4` | scalar | count | — | The molecule count of the generation. |
| `carried_keys` | `str:utf-8` | scalar | — | `[]` (first generation) | A JSON list of the `molecule_key` of each molecule that kept its curation label, category, analysis window and curator tags from the previous generation. |
| `match_px` | `f8` | scalar | pixels | `NaN` (first generation) | The donor distance that decided "did not move" for the carried molecules (`GENERATION_MATCH_PX`, `0.5`). After an exchange of the donor half and the acceptor half, it is the distance from the new donor to the previous acceptor (`EXCHANGED_MATCH_PX`, `2.0`). |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

**Notes**

1. It is `""` for generation 1 of a store stamped `1`. Tether records that generation when the
   store first takes a new generation.
2. The keys of the object are these:
    - `source`: `sha256`, `uri`, `file_size` and `mtime`.
    - `geometry`: the crop, rotation and flip fields of `/movies`.
    - `layout`: the `/movies/layouts` record, or `null`.
    - `map`: `calibration_id`.
    - `colocalization`, and `options` (the movie's settings profile).

When a movie gains a generation, Tether first copies the generation that was active, unchanged,
to `/generations/archive/<movie_id>/<generation>`. The archive holds `movie` (its `/movies` row),
`molecules`, `acceptor_detected`, `traces/<layer>` (cut to the movie's frame count) and
`patches/<layer>`. It also holds `layout` (its `/movies/layouts` record), if the movie had one.

The `<movie_id>` part of that path is the movie ID with `%` written `%25` and `/` written `%2F`.
An ID of only `.` or `..` is written `%2E` or `%2E%2E`. So the IDs `run-a` and `run-a/1` get two
archives, and one is not nested in the other. Any other ID is written as it is
(`tether.io.generations.archive_name`). An archive that an older Tether wrote at the unescaped
path still reads.

Then the rows of the old active generation leave the row-aligned arrays, and the rows of the new
generation are appended **at the end**. So the rows of other movies move up, but they do not
change. An extraction writes an archive once, and it never changes or removes it.

A new generation keeps the movie's `condition_id` when every molecule of the previous
generation had one. When the previous generation has no molecule, the newest archived
generation of the movie that has molecules gives it. A new generation of a project whose
correction state is `ANALYSIS_READY` or `CORRECTED_REVIEW` also appends one row to
`/settings/correction_transitions`, to `CALIBRATION_STALE`, with the actor `policy`.

While an approval is in force (`CALIBRATION_APPROVED`, `CORRECTED_REVIEW`, `ANALYSIS_READY`), a
new generation also appends two marks to `/settings/stale_marks`. One is for the approved
`factor_version` (edge 7), and one is for the applied `correction_version` (edge 8). So *finish
review* refuses until the factors are approved again
([ADR-0136](../adr/0136-a-new-extraction-of-a-movie-is-a-new-trace-generation.md)).

`/generations/label_reviews` is an optional dataset, and it is append-only. The last review row
for a molecule applies:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `molecule_id` | `str:utf-8` | scalar | — | — | The current `molecule_id` of the molecule. |
| `label_event` | `i8` | scalar | — | `-1` (pending review) | The zero-based row index in `/labels/table` of a human accept, a human reject or a confirmation (note 1). |

**Notes**

1. `-1` marks a carried label that is pending review after a clear, or in an exported subset.

A carry-over in `carried_keys` starts pending. It stays out of supervised training until it is
confirmed on the current extraction.

A confirmation (`tether.project.generation_reconcile.confirm_carried`, the reconciliation
page) is one human row of `/labels/table` with the molecule's current label, who
confirmed and when. It does not change the label, and the earlier rows keep the original
curator and time. A confirmed reject that has a reason also gets a copy of its
`/labels/reject_log` row, with who confirmed and when, so the reason stays joined. The
reconciliation of a later generation passes over a confirmation that kept the label, so
the curator shown is still the person who set it.

## `/calibration_windows` — the calibration windows

Group holding `/calibration_windows/table` (`CALIBRATION_WINDOWS_DTYPE`, 8 fields), new in
`schema_version` 4 ([ADR-0156](../adr/0156-a-trace-s-calibration-window-is-stored-apart-from-its-analysis-window.md)). A trace has two windows. Its `/molecules.analysis_window` is
the frames the analysis reads. Its **calibration window** is the `[start, stop)` frames that
`compute_gamma` reads the acceptor-bleach step from, the γ evidence. The module is
`src/tether/project/calibration_windows.py` (`read_calibration_windows`,
`set_calibration_window`, `reset_calibration_window`).

A row of `/molecules` with no stored window has the **default**. It runs from `frame_range[0]`
to the donor's first-bleach frame (`bleach_frames[0]`). When that bleach is not detected, or is
at the first frame, the default is the whole `frame_range`. A γ pass read the same frames before
this table existed. So a store stamped before 4 keeps its γ, and reading writes nothing.

The table is append-only: one row for each change of one `/molecules` row, and the latest row
of a `molecule_id` holds.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `molecule_id` | `str:utf-8` | scalar | — | — | The `/molecules.molecule_id` of the row. |
| `molecule_key` | `str:utf-8` | scalar | — | — | Its `molecule_key`, as the edit named it. |
| `window` | `i4` | `(2,)` | frames | `(-1, -1)` (the default again) | The absolute `[start, stop)`, clamped into the row's `frame_range`. |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name or the policy text. |
| `reason` | `str:utf-8` | scalar | — | `""` | Why the window was set. |
| `timestamp` | `str:utf-8` | scalar | — | — | The ISO-8601 UTC time of the change. |
| `app_version` | `str:utf-8` | scalar | — | — | The Tether version that wrote the row. |

**The two events of G03.** An edit of an analysis window in ANALYSIS_READY is *edit analysis
windows or curation*. The state returns to CORRECTED_REVIEW. The calibration windows and the γ
evidence table do not change.

An edit of a calibration window is *calibration evidence changes*. It is refused in CALIBRATION_APPROVED, where the evidence is frozen. In CORRECTED_REVIEW or
ANALYSIS_READY it makes the calibration stale (CALIBRATION_STALE). When the project has a γ pass,
the same write computes it again with the parameters stamped in `/settings/gamma`.

## `/deposits` — the deposit records

Group holding `/deposits/table` (`DEPOSITS_DTYPE`, 14 fields), new in `schema_version` 6
([ADR-0166](../adr/0166-a-package-is-a-folder-of-copied-files-and-one-manifest-of-their-paths-checksums-and-links.md)).
It has one row for each deposit of the project on Zenodo, found by its `site` and its
`deposit_id`. The module is `src/tether/project/deposits.py` (`read_deposits`, `find_deposit`,
`record_draft`, `record_publication`), and `tether status` lists the rows.

A **draft** row is written when the Zenodo client makes or opens the draft. It holds the deposit
id, so a later run continues that draft. It also holds the SHA-256 of the `manifest.json` that the
draft is bound to, and it has no DOI.

When Tether reads the record as published, the row becomes **published**. It gets the DOI and the
citation values that the record published, and it never changes again. A new version of a Zenodo
record has a new deposit id and a new row. The rows of the earlier versions stay. A row of the
`sandbox` site is a test and never a publication: a sandbox DOI does not resolve, and
`DepositRecord.citation` refuses it.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `deposit_id` | `i8` | scalar | — | — | The deposit id on Zenodo. With `site`, it is unique in the project. |
| `site` | `str:utf-8` | scalar | — | — | `production` or `sandbox`. |
| `state` | `str:utf-8` | scalar | — | — | `draft` or `published`. |
| `manifest_sha256` | `str:utf-8` | scalar | — | — | The lower-case hex SHA-256 of the `manifest.json` of the package that the deposit holds. |
| `doi` | `str:utf-8` | scalar | — | `""` (a draft) | The DOI of the record. |
| `concept_doi` | `str:utf-8` | scalar | — | `""` | The DOI of all versions of the record. |
| `record_version` | `str:utf-8` | scalar | — | `""` | The version text of the record's metadata. |
| `record_url` | `str:utf-8` | scalar | — | `""` | The page of the record on Zenodo. |
| `title` | `str:utf-8` | scalar | — | `""` (a draft) | The title that the record published. |
| `creators` | `str:utf-8` | scalar | — | `""` (a draft) | A JSON list of the names that the record published, each as `Family name, Given names`. |
| `publication_date` | `str:utf-8` | scalar | — | `""` (a draft) | The publication date of the record, `YYYY-MM-DD`. |
| `created_utc` | `str:utf-8` | scalar | — | — | The ISO-8601 UTC time when the project first stored the deposit. |
| `published_utc` | `str:utf-8` | scalar | — | `""` (a draft) | The ISO-8601 UTC time when Tether read the record as published. |
| `app_version` | `str:utf-8` | scalar | — | — | The Tether version that wrote the row. |

**The citation** of a published row (`DepositRecord.citation`) has the form of the DataCite
Metadata Schema 4.4: *Creator (PublicationYear): Title. Version. Publisher. (resourceTypeGeneral).
Identifier*. A semicolon separates the creators. The publisher is `Zenodo`, the resource type is
`Dataset`, and the identifier is the DOI as a `https://doi.org/` link.

**Names.** `creators` holds the names that the user gave for the deposit and that Zenodo
published. A project copied into a later package keeps them.

## `/sources` — the source registry

Group holding `/sources/table` (`SOURCES_DTYPE`, 13 fields), new in `schema_version` 3
([ADR-0140](../adr/0140-a-source-registry-records-each-source-file-and-what-was-derived-from-it.md)).
It has one row for each source file of the project: a movie, the bead video that made a channel
map, or a map image. The registry records where each file is and what it is. It never copies a
raw movie into the project. The module is `src/tether/project/sources.py` (`read_sources`,
`register_source`, `relink_source`), and the checksum job is in `src/tether/services/sources.py`.

A movie with no row (every movie of a store stamped `1` or `2`) reads as one record made from its
`/movies` row. That record has the ID `movie:<movie_id>`, the stored `uri` as its path, and no
calculated checksum. A relative `uri` is read as the movie panel reads it. Reading writes nothing.
The first write that needs the record stores it.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `source_id` | `str:utf-8` | scalar | — | — | `src-<uuid4 hex>`, or `movie:<movie_id>` for a record first made from `/movies`. Unique in the project. |
| `relative_path` | `str:utf-8` | scalar | — | — | The file's path, read against the project file's folder, with `/` separators. A file on another drive keeps its absolute path. |
| `original_name` | `str:utf-8` | scalar | — | — | The file name at registration. |
| `file_size` | `i8` | scalar | bytes | — | The size of the file. |
| `sha256` | `str:utf-8` | scalar | — | `""` (not calculated yet) | The lower-case hex SHA-256 of the file. |
| `adapter` | `str:utf-8` | scalar | — | `""` | The adapter that reads the file. |
| `adapter_version` | `str:utf-8` | scalar | — | `""` | That adapter's version. |
| `role` | `str:utf-8` | scalar | — | — | `movie`, `bead_video` or `map_image`. |
| `acquisition` | `str:utf-8` | scalar | — | `{}` | A JSON object of acquisition values. |
| `movie_id` | `str:utf-8` | scalar | — | `""` (not a movie) | The join key into `/movies.movie_id`, for a movie. |
| `derived_from` | `str:utf-8` | scalar | — | `""` (an original) | The `source_id` of the original that a derived file was made from. |
| `recipe` | `str:utf-8` | scalar | — | `""` (an original) | The recipe that made the derived file from its original. |
| `created_utc` | `str:utf-8` | scalar | — | — | The ISO-8601 UTC time when the row was first stored. |

**The checksum** is calculated by a stored job (`/settings/jobs`, command `source-checksum`)
with one part for each source. It reads in 1 MiB blocks, with progress and cancel. A file
whose checksum differs from the one already known (the registry's or `/movies.sha256`) fails
its part, and nothing is written.

**Only a file can be a source.** `register_source` refuses a folder. A file outside the
project's folder is accepted.

**A source that moved** is linked again with `relink_source` only when the checksums match.
The new file must have the registry's checksum or, for a movie with none, its `/movies.sha256`.
The size stored is the size of the file that was read.

**A file replaced during the read is not stored.** The checksum records the device, inode
and modification time of the file it read, and the bytes read. Just before the write, the
checksum job and `relink_source` check that the path still names that file, with that size
and modification time. If another process replaced the file or wrote into it, the write is
refused (`SourceReplaced`) and nothing is stored. A write that keeps the size and lands
within the filesystem's time resolution is not seen.

On a filesystem that gives no inode number, only the size and modification time are compared.
This is a choice, not a gap to close (#1419). Refusing the write would stop `relink_source` and
the checksum job on such filesystems, for example network shares and exFAT drives. A replacement
with the same size and modification time is then not seen either.

**A copy for sharing** (`export_subset_tether(..., curator_alias=...)`) copies the registry. It
keeps only the file name of a path that is absolute or that steps out of the folder (`..`). A
plain subset stores each path relative to its own folder, so it names the same file. A subset has
no `/movies` rows, so a movie's record takes its `/movies.sha256` with it.

## `/traces` — the integrated intensity arrays

Empty in a fresh store. It holds **up to six** datasets, named
`{donor,acceptor}_{raw,corrected,background}`
([ADR-0016](../adr/0016-extraction-trace-store-layout.md)). `write_extraction` writes all six
**only for a movie that gave at least one molecule**. A movie that colocalized zero molecules
still appends its `/movies` row, but it creates no `/traces` or `/patches` dataset at all
(`if molecules.n_molecules:`, `src/tether/imaging/extract.py`). So a valid, error-free store can
have a populated `/movies` and an entirely empty `/traces`. The other provenances write fewer
layers.

> **Do not assume that all six layers exist.** A movie with no molecules writes none. An
> analysis-only import writes only the two `corrected` layers, and a subset export usually writes
> only those two (notes 2 and 3).

> **Read the valid frames of row `i` from `/molecules.frame_range[i]`.** Do not infer them from
> where the zeros start, because the time axis is zero-padded (note 1).

> **Do not assume a physical unit or a gain for the intensities.** Nothing in the code states a
> calibration, and the meaning of the numbers depends on the provenance of the store (note 4).

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `donor_raw`, `acceptor_raw` | `f4` | `(n_molecules, max_T)` | trace intensity | absent (notes 2 and 3) | The uncorrected aperture sum, before background subtraction. |
| `donor_corrected`, `acceptor_corrected` | `f4` | `(n_molecules, max_T)` | trace intensity | absent (no molecules) | The background-subtracted disk intensity, exactly `raw − background`. |
| `donor_background`, `acceptor_background` | `f4` | `(n_molecules, max_T)` | trace intensity | absent (notes 2 and 3) | The subtracted background: the ring mean of a temporal moving average of the crop, **already scaled by the disk pixel count** `n_psf` (`tether.imaging.aperture`). |

Each dataset that is present has dtype **float32**
([`_TRACE_DTYPE = "<f4"`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/extract.py),
`src/tether/imaging/extract.py`). Each one is chunked and gzip-compressed, with
`maxshape=(None, None)`. Row order matches `/molecules/table` exactly. The time axis unit is
**frames**. The seconds for each frame are only in `/movies.frame_time`.

**Notes**

1. **In a natively appended store, the time axis is zero-padded to the longest movie in that
   store.** Appending a shorter movie leaves zeros past its end. Appending a longer one grows the
   axis and fills the tail of every existing row with zeros
   ([`_append_padded_2d`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/extract.py)).
   A **subset export** instead inherits the width of the *source* store.
   [`_copy_trace_layers`](https://github.com/bioedca/tether/blob/main/src/tether/project/export.py)
   copies `ds[rows]` with the full second dimension of the source dataset
   (`src/tether/project/export.py`). So a subset's width need not match the longest movie behind
   its own molecules, and it has no `/movies` rows to check against.
2. An **analysis-only import** (from a legacy Deep-LASI text or SMD file) writes *only*
   `donor_corrected` and `acceptor_corrected`. The raw and background layers are really absent.
   See [Legacy Deep-LASI import](../io/legacy-import.md).
3. A **subset export** (`export_subset_tether`, `src/tether/project/export.py`) writes only
   `donor_corrected`/`acceptor_corrected`, unless `include_raw=True`, which is **not** the
   default. The raw and background layers travel or are dropped as a set (see
   [Background](#why-the-raw-and-background-layers-travel-together)). Detect it from the
   `tether_subset_include_raw` root attribute.
4. In a natively extracted store the values are aperture sums of raw pixel values
   (`tether.imaging.aperture.integrate_traces`). They are in whatever the source pixel dtype held
   (`/movies.pixel_dtype`, `/movies.byteorder`).
    - In a **Deep-LASI reconstruction** they are the pre-integrated `.mat` series, copied
      verbatim. The aperture integration "is skipped"
      ([`_traces_from_export`](https://github.com/bioedca/tether/blob/main/src/tether/project/reconstruct.py),
      `src/tether/project/reconstruct.py`).
    - In an **analysis-only import** they are the SMD or text series, copied verbatim.

    Only the first is a sum that Tether itself computed.

`tether.project.trace_layers.INTENSITY_QUANTITY_LAYERS` is the single source of truth for which
pair an `intensity_quantity` selects: `corrected` and `raw` only. There is no `background`
quantity.

## `/patches` — the cached image crops

Empty until `write_extraction` runs **on a movie with at least one molecule**. A movie with zero
molecules creates neither dataset, as under `/traces` above.

> **Check the provenance of the store before you read an all-zero patch.** In a Deep-LASI
> reconstruction every patch is a zero placeholder, not an image (note 2). Do not read a zero
> patch as an out-of-frame crop in any store.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `donor` | `f4` | `(n_molecules, window, window)` | pixel value | absent (no molecules, or an analysis-only import) | The cached image crop of each molecule in the donor channel (note 1). |
| `acceptor` | `f4` | `(n_molecules, window, window)` | pixel value | absent (no molecules, or an analysis-only import) | The same, for the acceptor channel. |

**Notes**

1. In a **natively extracted** store each entry is the **temporal mean** image crop for that
   molecule and channel, in `(row, col)` image order. It is centered on the molecule's rounded
   coordinate.
    - [`_mean_patches`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/extract.py)
      (`src/tether/imaging/extract.py`) fills a molecule whose aperture window falls outside the
      frame with zeros. But no such molecule reaches disk.
    - `colocalize` keeps only molecules whose aperture window fits in **both** channels.
      `write_extraction` refuses the whole write if any integrated trace is invalid
      ([`_validate_alignment`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/extract.py):
      "refusing to write an all-zero trace").
    - The default aperture window is 21 pixels (`extract_molecules(..., window=21)`). The value
      actually used is recorded as `/settings/extraction@window`.
2. `reconstruct_project` accepts optional `donor_patches` and `acceptor_patches`.
   [`_resolve_patches`](https://github.com/bioedca/tether/blob/main/src/tether/project/reconstruct.py)
   (`src/tether/project/reconstruct.py`) **fills** an `(n_molecules, 21, 21)` stack **with zeros**
   for whichever is `None`, and the movie link makes the real crops cacheable again later.
    - No shipped caller passes them, because the `reconstruct_project` call of the GUI wizard omits
      both. So in practice the `/patches` of **every** reconstructed store are entirely zero.
    - A real reconstruction of the committed 4-molecule UCKOPSB `.mat` writes `donor` and
      `acceptor` of shape `(4, 21, 21)` float32 with `max() == 0.0`.
    - The native writer rejects out-of-frame crops before they reach disk. So a zero patch is a
      reconstruction placeholder or a really dark in-frame crop.
    - Check the provenance of the store first, and do not infer anything from the pixels.
      `/settings/extraction@profile_json` carries `"source": "m7-deeplasi-reconstruction"` for
      this path.

The two datasets are chunked and gzip-compressed, with `maxshape=(None, window, window)`. Only the
molecule axis grows, because the aperture window is fixed for each project and validated on every
later append. Row order matches `/molecules/table`. A subset export carries both stacks, with only
the rows of the exported molecules. **Analysis-only imports leave `/patches` empty**, because they
have no coordinates.

## `/settings` — provenance of each pipeline stage

Empty until a stage runs. Every child is a **group carrying scalar attributes and no datasets**,
with twenty-three exceptions. `condition_audit`, `molecule_audit`, `tag_audit`, `lock_takeovers`, `jobs`,
`recorded_inputs`, `stale_marks`, `correction_transitions`, `gamma_contributors`,
`gamma_contributor_decisions`, `approvals`, `leakage_factors`, `correction_versions`,
`review_snapshots`, `curation_finishes`, `pending_seeds`, `analysis_sets`, `analysis_set_versions`,
`result_snapshots` and `active_fits` are datasets. `analysis_set_projects` is a group of datasets,
`result_snapshot_tables` is a group of groups of datasets, and `scan_candidates` is a group of model
groups.

| Child | Written by | Lifecycle |
|---|---|---|
| `extraction` | `write_extraction` (`src/tether/imaging/extract.py`) | **Write-once** for each project, and later movies must match the recorded parameters or the write is rejected (note 1). |
| `correction` | `compute_corrected_fret` (`src/tether/project/correct.py`) and `apply_correction_version` (`src/tether/project/correction_versions.py`) | Replaced on each pass. A version that is applied adds the attribute `correction_version` ([correction versions](#correction-versions)). |
| `leakage` | `compute_leakage_alpha` (`src/tether/project/leakage.py`) | Replaced on each pass. |
| `gamma` | `compute_gamma` (`src/tether/project/gamma.py`) | Replaced on each pass. A `compute_leakage_alpha` pass that withholds α **removes** it, so absent means that no γ pass is current (note 2). |
| `batch` | `run_batch` (`src/tether/project/batch.py`) | Replaced on each run. It adds one `<stage>_status` attribute for each stage. |
| `analysis_only` | `import_analysis_only_project` (`src/tether/project/analysis_import.py`) | A marker that the movie round-trip is not available for this store. |
| `condition_audit` | `tether.project.conditions` | A **dataset**: the append-only log of re-keys and merges, created when it is first needed. |
| `molecule_audit` | `tether.project.molecule_edits` | A **dataset**: the append-only log of category and analysis-window edits of molecules, created when it is first needed. |
| `tag_audit` | `tether.project.molecule_edits` and `tether.project.conditions` | A **dataset**: the append-only log of free-tag edits of molecules and conditions, created when it is first needed (ADR-0165). |
| `lock_takeovers` | `tether.project.lock_takeovers` | A **dataset**: the append-only log of each successful lock Recover or Take over, created when it is first needed (ADR-0121). |
| `jobs` | `tether.project.jobs` | A **dataset** with one row for each job, created when it is first needed. A row changes as its job runs. |
| `recorded_inputs` | `tether.project.jobs` | A **dataset**: the append-only identities of the inputs of each record, created when it is first needed. |
| `stale_marks` | `tether.project.jobs` | A **dataset**: the append-only stale marks, created when it is first needed. A mark is never removed. |
| `correction_transitions` | `tether.project.correction_states` | A **dataset**: the append-only transitions of the correction states, created when it is first needed (ADR-0131). |
| `gamma_contributors` | `compute_gamma` (`src/tether/project/gamma.py`) | A **dataset**: the γ evidence table, one row for each examined molecule. Each γ pass replaces it (note 3). |
| `gamma_contributor_decisions` | `tether.project.gamma_contributors` | A **dataset**: the append-only exclusions and inclusions of γ contributors by a person or a recipe policy, created when it is first needed. |
| `leakage_factors` | `tether.project.leakage_factors` | A **dataset**: the append-only versions of the bleedthrough factor α of each condition and their confirmations, created when it is first needed. |
| `correction_versions` | `tether.project.correction_versions` | A **dataset**: the append-only frozen correction versions, one for each approval of the factors, created when it is first needed. |
| `review_snapshots` | `tether.project.review_snapshots` | A **dataset**: the append-only review snapshots, one for each finished review, created when it is first needed ([review snapshots](#review-snapshots)). |
| `curation_finishes` | `tether.project.curation_finishes` | A **dataset**: the append-only finishes and reopens of the curation of each movie, created when it is first needed ([curation finishes](#curation-finishes), ADR-0171). |
| `pending_seeds` | `tether.project.pending_seeds` | A **dataset** with one row for each seed of a condition's ranker, created when it is first needed ([ranker seeds](#ranker-seeds), ADR-0182). The state of a row changes when a model with the seed is saved. |
| `analysis_sets` | `tether.project.analysis_sets` | A **dataset**: the append-only revisions of each analysis set, created when it is first needed ([analysis sets](#analysis-sets), ADR-0178). |
| `analysis_set_versions` | `tether.project.analysis_sets` | A **dataset**: the append-only frozen versions of the analysis sets, created when it is first needed. |
| `analysis_set_projects` | `tether.project.analysis_sets` | A group with one **dataset** for each other project that a set refers to. Linking a moved project again replaces its path. |
| `result_snapshots` | `tether.project.snapshots` | A **dataset**: the append-only result snapshots, one for each exported result, created when it is first needed ([result snapshots](#result-snapshots), ADR-0178). |
| `result_snapshot_tables` | `tether.project.snapshots` | A group with one group `v<version>` for each result snapshot. It holds the data tables of the result, and they are never changed. |
| `scan_candidates` | `tether.project.scan` | A group with one **group** for each candidate of a model scan, created when it is first needed ([candidates of a model scan](#candidates-of-a-model-scan), ADR-0181). A candidate never changes. |
| `active_fits` | `tether.project.scan_active` | A **dataset**: the append-only selections of the active fits, created when it is first needed ([active fits](#active-fits)). |

**Notes**

1. Its child group `movies` gains one attribute for each movie (below).
2. That pass resets the processed `gamma` rows to `NaN`.
3. A `compute_leakage_alpha` pass that withholds α removes it, together with `gamma`.

`/settings/extraction` is the child that most readers need, because it records the integration
geometry behind `/traces` and `/patches`.

> **Do not read the `/settings/extraction` of a Deep-LASI reconstruction as the settings of an
> integration.** Tether writes the same attributes from the standard 21-pixel defaults. They
> "describe the *provenance* of the layers, not a fresh integration this module performed"
> (`src/tether/project/reconstruct.py`). Deep-LASI integrated those traces, not Tether.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `window` | `int` | scalar | pixels | — | The edge of the patch and aperture window. The default is 21. |
| `disk_radius` | `float` | scalar | pixels | — | The radius of the signal disk. |
| `ring_inner` | `float` | scalar | pixels | — | The inner radius of the background annulus. |
| `ring_outer` | `float` | scalar | pixels | — | The outer radius of the background annulus. |
| `bg_window` | `int` | scalar | frames | — | The length of the background moving average. |
| `n_psf` | `int` | scalar | pixels | — | The number of pixels in the disk mask, derived from the radii. |
| `molecule_key_quantum_px` | `float` | scalar | pixels | — | The coordinate quantum of `molecule_key` (`0.1`). |
| `app_version` | `str` | scalar | — | — | The writing Tether version. |
| `profile_json` | `str` | scalar | — | absent (note 1) | The caller's settings profile as JSON, with the `colocalization` rule that the writer stamps from a detected molecule list (ADR-0127). |

**Notes**

1. It is present only when there is a profile or a rule to record.

The stamp describes only the first extraction. So each movie's own settings profile is also
kept on the child group **`/settings/extraction/movies`**. It holds one string attribute for each
movie, named by its `movie_id`, with that movie's profile as JSON. The first movie gets one
too. A movie appended later records its `.tmap` and `.tdat` sources, detection mode and
registration verdict there.

The appends are `add_movie_to_project`
(`src/tether/project/extract.py`) and `add_reconstruction_to_project`
(`src/tether/project/reconstruct.py`). The stamp above does not change.
`read_movie_settings` (`src/tether/imaging/extract.py`) returns the record as
`{movie_id: profile}`. A project written before this record existed has no `movies` child.
It reads as `{}`
([ADR-0117](../adr/0117-a-movie-is-appended-to-a-project-once-under-its-writer-lock.md)).

A profile can hold two records that a re-extraction reads back and uses again. `frame_steps`
holds the frame steps of the movie, and `channel_recipes` holds its channel recipes. The writer
of such a profile stamps the store `5` first, so an older Tether refuses the store
([ADR-0167](../adr/0167-schema-version-5-marks-the-records-that-a-re-extraction-uses-again.md)).

`/settings/condition_audit` is a resizable 1-D compound dataset
([`_audit_dtype`](https://github.com/bioedca/tether/blob/main/src/tether/project/conditions.py) in
`src/tether/project/conditions.py`). It is append-only and never rewritten:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `event` | `str:utf-8` | scalar | — | — | `rekey`, or `merge` when the new condition already holds molecules. |
| `from_condition_id` | `str:utf-8` | scalar | — | — | The condition ID before the event. |
| `to_condition_id` | `str:utf-8` | scalar | — | — | The condition ID after the event. |
| `n_molecules` | `i8` | scalar | count | — | The number of molecules that the event re-keyed. |
| `labeler` | `str:utf-8` | scalar | — | — | Who made the change. |
| `timestamp` | `str:utf-8` | scalar | — | — | An offset-aware ISO-8601 time. |
| `reason` | `str:utf-8` | scalar | — | `""` | The reason that was given. |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

`/settings/molecule_audit` is a resizable 1-D compound dataset with one row for each
`/molecules` row that an edit changed
([`_audit_dtype`](https://github.com/bioedca/tether/blob/main/src/tether/project/molecule_edits.py)
in `src/tether/project/molecule_edits.py`). The row is written **before** the `/molecules` field
changes, and an edit that changes nothing writes no row. Category edits are logged here and
**not** in `/labels`, whose `label_value` is the accept or reject codec.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `event` | `str:utf-8` | scalar | — | — | `set_category`, `clear_category`, `set_analysis_window` or `reset_analysis_window`. |
| `molecule_id` | `str:utf-8` | scalar | — | — | The `molecule_id` of the edited row. |
| `molecule_key` | `str:utf-8` | scalar | — | — | The `molecule_key` of the edited row. |
| `condition_id` | `str:utf-8` | scalar | — | — | The condition of the edited row. |
| `old_category` | `str:utf-8` | scalar | — | `""` (a window row) | The category before the edit. |
| `new_category` | `str:utf-8` | scalar | — | `""` (a window row) | The category after the edit. |
| `old_window` | `i4` | `(2,)` | frames | `[-1, -1]` (a category row) | The `[start, stop)` analysis window before the edit. |
| `new_window` | `i4` | `(2,)` | frames | `[-1, -1]` (a category row) | The `[start, stop)` analysis window after the edit. |
| `labeler` | `str:utf-8` | scalar | — | — | Who made the edit. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the edit was made. |
| `reason` | `str:utf-8` | scalar | — | `""` | The reason that was given. |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

`/settings/tag_audit` is a resizable 1-D compound dataset with one row for each `/molecules` or
`/conditions` row that a tag edit changed
([`_tag_audit_dtype`](https://github.com/bioedca/tether/blob/main/src/tether/project/molecule_edits.py)
in `src/tether/project/molecule_edits.py`, ADR-0165). The row is written **before** the `tags`
field changes, and an edit that changes nothing writes no row. It is append-only.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `event` | `str:utf-8` | scalar | — | — | `add_tag` or `remove_tag`. |
| `target` | `str:utf-8` | scalar | — | — | `molecule` or `condition`: the table of the edited row. |
| `molecule_id` | `str:utf-8` | scalar | — | `""` (a condition row) | The `molecule_id` of the edited row. |
| `molecule_key` | `str:utf-8` | scalar | — | `""` (a condition row) | The `molecule_key` of the edited row. |
| `condition_id` | `str:utf-8` | scalar | — | — | The condition of the edited molecule, or the edited condition. |
| `tag` | `str:utf-8` | scalar | — | — | The tag that was added or removed. |
| `old_tags` | `str:utf-8` | scalar | — | `""` | The comma-joined `tags` value before the edit. |
| `new_tags` | `str:utf-8` | scalar | — | `""` | The comma-joined `tags` value after the edit. |
| `labeler` | `str:utf-8` | scalar | — | — | Who made the edit. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the edit was made. |
| `reason` | `str:utf-8` | scalar | — | `""` | The reason that was given. |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

`/settings/lock_takeovers` is a resizable 1-D compound dataset with one row for each successful
lock takeover
([`_dtype`](https://github.com/bioedca/tether/blob/main/src/tether/project/lock_takeovers.py) in
`src/tether/project/lock_takeovers.py`, ADR-0121). The row is written after the project has been
opened again for writing under the new lock. So a takeover that was refused or that failed writes
no row. It is append-only and never rewritten.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `timestamp` | `str:utf-8` | scalar | — | — | The UTC instant when the new lock was acquired. |
| `action` | `str:utf-8` | scalar | — | — | `recover` or `take_over`. |
| `holder_user` | `str:utf-8` | scalar | — | — | The user of the new lock. |
| `holder_host` | `str:utf-8` | scalar | — | — | The host of the new lock. |
| `holder_pid` | `i8` | scalar | — | — | The process ID of the new lock. |
| `ousted_corrupt` | `u1` | scalar | — | — | `1` when the ousted lock could not be parsed. |
| `ousted_user` | `str:utf-8` | scalar | — | `""` (corrupt lock) | The user of the ousted lock. |
| `ousted_host` | `str:utf-8` | scalar | — | `""` (corrupt lock) | The host of the ousted lock. |
| `ousted_pid` | `i8` | scalar | — | `-1` (corrupt lock) | The process ID of the ousted lock. |
| `ousted_timestamp` | `str:utf-8` | scalar | — | `""` (corrupt lock) | The last acquire or refresh of the ousted lock. |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

### Ranker seeds

A curator can seed the ranker of a condition from the model of another condition.
`/settings/pending_seeds` is a resizable 1-D compound dataset with one row for each seed
([`_dtype`](https://github.com/bioedca/tether/blob/main/src/tether/project/pending_seeds.py) in
`src/tether/project/pending_seeds.py`,
[ADR-0182](../adr/0182-a-ranker-seed-waits-in-the-project-until-a-saved-model-records-it.md)). The
row is written **before** the seed labels in `/labels`. It keeps the seed's record until a saved
model has it, because the first fit after a seed does not always finish. No row is removed.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `condition_id` | `str:utf-8` | scalar | — | — | The condition that was seeded, with the ID that it had at the seed. |
| `source_condition` | `str:utf-8` | scalar | — | — | The condition of the source model. |
| `source_path` | `str:utf-8` | scalar | — | — | The full path of the source model file at the seed. |
| `source_sha256` | `str:utf-8` | scalar | — | — | The SHA-256 of the source model file that was used. |
| `n_labels` | `i8` | scalar | count | — | The number of seed labels. |
| `drifted` | `i1` | scalar | — | `-1` (the check could not run) | `1` when the drift check flagged the seed, `0` when it did not. |
| `drifted_features` | `str:utf-8` | scalar | — | `[]` | A JSON array of the features that drifted. |
| `alpha` | `f8` | scalar | — | — | The family-wise level of the drift check. |
| `override` | `u1` | scalar | — | — | `1` when the curator used a seed that was flagged or could not be checked. |
| `labeler` | `str:utf-8` | scalar | — | — | Who made the seed. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the seed was made. Its rows in `/labels` have the same `timestamp`. |
| `state` | `str:utf-8` | scalar | — | — | `waiting`, `recorded` or `replaced`. |
| `state_utc` | `str:utf-8` | scalar | — | — | When the state was set. |
| `app_version` | `str:utf-8` | scalar | — | — | The Tether version that made the seed. |

A row is `waiting` until a saved model has the seed's record, and then it is `recorded`. Each
earlier waiting row with the same `condition_id` then becomes `replaced`, unless a correction has
taken its labels to another condition.

A row counts for a condition only while a fit would train on one of the seed's labels. That
label is the latest provisional label of a molecule of the condition. A molecule that is accepted
or rejected does not count. Nor does one that waits for a review after a re-extraction, or one with
no feature values. So a row whose labels are not in the file counts for no condition.

A row in each state can count. When a condition is corrected after its model has the record, the
labels go to the corrected condition. The first model of that condition then gets the same record,
and the row stays `recorded`. Where more than one row counts, a model with no seed record gets the
newest `waiting` one. With no `waiting` row, it gets the newest row that counts.

### Jobs, recorded inputs and stale marks

`/settings/jobs` holds one row for each job of the job and dependency coordinator
([ADR-0126](../adr/0126-jobs-and-stale-marks-are-stored-in-the-project.md)). Every field is a
UTF-8 string:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `job_id` | `str:utf-8` | scalar | — | — | 32 hex characters. |
| `command` | `str:utf-8` | scalar | — | — | The command of the job. |
| `request` | `str:utf-8` | scalar | — | — | The service request in its text form (ADR-0100). |
| `state` | `str:utf-8` | scalar | — | — | One of the states in the table below. |
| `parts` | `str:utf-8` | scalar | — | — | A JSON array of the part names. |
| `completed` | `str:utf-8` | scalar | — | — | A JSON array of the complete part names: the checkpoint. |
| `inputs` | `str:utf-8` | scalar | — | — | A JSON object from `"<node key>:<instance id>"` to the identity of that input. |
| `owner` | `str:utf-8` | scalar | — | — | JSON: the `host`, `user`, `pid` and lock `nonce` of the writer that last ran the job. |
| `created_utc` | `str:utf-8` | scalar | — | — | An ISO-8601 UTC time. |
| `started_utc` | `str:utf-8` | scalar | — | `""` (not reached) | An ISO-8601 UTC time. |
| `ended_utc` | `str:utf-8` | scalar | — | `""` (not reached) | An ISO-8601 UTC time. |
| `error` | `str:utf-8` | scalar | — | — | Which part failed, and why. |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

The `state` is one of:

| State | Meaning |
|---|---|
| `queued` | Stored and not started. |
| `running` | A writer session is doing the parts now. |
| `done` | Every part is complete. |
| `failed` | A part raised an error, and `error` says which and why. A retry continues from `completed`. |
| `cancelled` | Stopped by the user, and the complete parts are kept. A retry continues from `completed`. |
| `interrupted` | It was running when its owner stopped. A retry continues from `completed`. |

A stored `running` row can outlive its writer: the lock no longer carries its `nonce`, or its
process on this computer is not running. Such a row is **read** as `interrupted`, and the next
writer stores it so. A reader needs no lock and the file is closed between parts, so a reader
never waits on a job.

`/settings/recorded_inputs` has one row for each direct input of a record of the dependency graph
([ADR-0103](../adr/0103-the-project-dependency-graph-and-the-stale-rules.md)). Tether writes the
row once, when the record is made. `/settings/stale_marks` has one row for each stale mark. A
record with a mark is stale: it stays readable and never supplies a current result. Both datasets
are append-only, and every field of both is a UTF-8 string:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `node`, `instance` | `str:utf-8` | scalar | — | — | The record: its node of the graph and its instance. In `stale_marks`, the record that is stale. |
| `upstream_node`, `upstream_instance` | `str:utf-8` | scalar | — | — | The upstream record that the record was made from. In `stale_marks`, the record that the mark came from. |
| `identity` | `str:utf-8` | scalar | — | — | `recorded_inputs` only: the identity of that input. |
| `edge` | `str:utf-8` | scalar | — | — | `stale_marks` only: the number of the edge of ADR-0103 that the mark crossed. |
| `edited_node`, `edited_instance` | `str:utf-8` | scalar | — | — | `stale_marks` only: the edit that started the mark. |
| `event` | `str:utf-8` | scalar | — | — | `stale_marks` only: the event of that edge. |
| `timestamp` | `str:utf-8` | scalar | — | — | `stale_marks` only: an ISO-8601 UTC time. |
| `app_version` | `str:utf-8` | scalar | — | — | `stale_marks` only: the writing Tether version. |

**What extraction records.** Each extraction that writes a trace generation (`tether extract`,
`tether reextract`, and a movie added to a project) records two rows for it, once. The `node` is
`trace_generation` and the `instance` is the generation's `generation_id`. The two inputs are:

- `source_movie`, instance the `movie_id`, identity the registered `/movies.sha256`.
- `map`, instance the `movie_id`, identity the `calibration_id` that its `/movies` row names.

`tether status` compares these with `/movies` as it is now. A movie's active generation whose
recorded checksum or map differs is stale, with no mark stored. A store written before Tether
recorded them has no rows, and reads as before.

### Correction states

`/settings/correction_transitions` holds one row for each transition of the correction states
([ADR-0131](../adr/0131-the-correction-states-are-a-transition-log-in-the-project.md)). The
present state of a scope is the `to_state` of its last row, and the rows are append-only. Every
field is a UTF-8 string:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `scope` | `str:utf-8` | scalar | — | — | The calibration scope, `project`. |
| `from_state` | `str:utf-8` | scalar | — | — | The state before the transition, such as `GAMMA_REVIEW`. |
| `event` | `str:utf-8` | scalar | — | — | The event, such as `approve`. |
| `to_state` | `str:utf-8` | scalar | — | — | The state after the transition. |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text of the recipe. |
| `detail` | `str:utf-8` | scalar | — | — | A JSON object with the values that the guard read (note 1). |
| `timestamp` | `str:utf-8` | scalar | — | — | An ISO-8601 UTC time. |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

**Notes**

1. The keys are `alpha`, `gamma`, `source`, `factor_version`, `correction_version`,
   `review_snapshot`, `note`, and the `guard` and `action` of the edge. The first row of a project that already held factors also
   has `start_proposal`. When `approve_correction_version` and `apply_correction_version` send
   them, the `factor_version` of `approve` and the `correction_version` of
   `apply correction version` hold the number of a stored
   [correction version](#correction-versions). A transition sent another way, such as one from
   before that version API, can hold a number that no stored version has. The
   `review_snapshot` of `finish review` names the number of a stored
   [review snapshot](#review-snapshots).

A scope with no row is in its start state: `APPARENT_REVIEW`, or `GAMMA_REVIEW` when
`/settings/leakage`, `/settings/gamma` or `/settings/correction` exists. Such a project never
reads as approved. A corrected analysis is refused in every state except `ANALYSIS_READY`, and an
apparent-E analysis is never refused.

### Bleedthrough factor records

`/settings/leakage_factors` holds the bleedthrough (leakage) factor α of each condition as a
record with a source and a version
([#926](https://github.com/bioedca/tether/issues/926)). The symbol is Tether's α, and no
formula changes. A `set` row is one version of a condition's factor, and a `confirm` row confirms
one version. The rows are append-only, so every version stays readable:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `condition_id` | `str:utf-8` | scalar | — | `""` (unassigned) | The condition, as `/molecules.condition_id`. |
| `version` | `i4` | scalar | — | — | The version of the condition's factor: 1, 2, … |
| `action` | `str:utf-8` | scalar | — | — | `set` (a new version) or `confirm` (a confirmation of the version). |
| `alpha` | `f8` | scalar | dimensionless | — | The factor α. |
| `source` | `str:utf-8` | scalar | — | `""` (no source) | `donor-only-sample` (measured on a donor-only sample), `estimated` (estimated from the data), `literature` or `manual` (entered by hand). |
| `reference` | `str:utf-8` | scalar | — | `""` | The reference text of the source, such as the donor-only project or the citation. |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text of the recipe. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the version was set or confirmed (ISO-8601 UTC). |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

A `confirm` row repeats the `alpha`, `source` and `reference` of the version that it confirms.
Its `by`, `actor` and `timestamp` say who confirmed the version and when.

- **Versions.** Each value that is set is a new version, so a change of a confirmed factor
  never changes the confirmed version. The same value, source and reference as the latest
  version make no new version, except the version that a re-key adds (below).
- **The confirm rule.** Only the latest version of a condition can be confirmed. Its `alpha`
  must be finite and in [0, 0.3]. The bound 0.3 is the leakage acceptance ceiling
  (`LEAKAGE_CEILING` in `src/tether/fret/leakage.py`). The version must also have a
  `source` and a `reference` that is not blank. A confirmation also writes one row of
  `/settings/approvals`, step `alpha.confirm`, with the condition as its subject
  (`(unassigned)` for an empty `condition_id`). Both rows are written in one write.
- **The order of the two rows.** The order is for recovery, not atomicity, since an HDF5
  write is not transactional. The approval row is written and flushed first, then the
  `confirm` row. A crash between them leaves at worst an approval with no `confirm` row,
  which confirms nothing. It never leaves a confirmed factor with no approval.
- **How the two rows pair.** The `confirm` row carries the `by`, `actor` and `timestamp` of
  its approval. An `alpha.confirm` approval that no `confirm` row pairs with is not the
  approval of a confirmed factor, so `find_approval` does not return it. That covers an
  approval left by a crash and one recorded on its own. A retry may reuse such an approval
  when the same person retries on the same report. The approval must also be newer than every
  factor row of the condition. The retry then writes only the factor rows, with that
  approval's `timestamp`.
- **The correction state.** The factor of a condition is missing while its latest version is
  absent or not confirmed. In `BLEEDTHROUGH_REQUIRED`, a confirmation moves the state to
  `GAMMA_REVIEW` only once no condition of the molecules has a missing factor. From
  `CALIBRATION_STALE`, `calculate_again` moves it to `BLEEDTHROUGH_REQUIRED` while a factor is
  missing, otherwise to `GAMMA_REVIEW`.
- **Where the record does not decide.** A project that starts in `GAMMA_REVIEW` under the
  start-state rule above can have a missing factor. Any leakage, γ or correction pass before
  the first transition gives that start. No edge leads from there to
  `BLEEDTHROUGH_REQUIRED`. The guards of the state machine read the values that the caller
  passes, not this record. An approval reads it: it is refused while a factor is missing, and
  the refusal names each condition ([#1761](https://github.com/bioedca/tether/issues/1761)).
  It is also refused while a molecule with frames carries an α other than the confirmed α of
  its condition ([#1795](https://github.com/bioedca/tether/issues/1795)). The comparison is
  exact, molecule by molecule, with no tolerance. The refusal names two ways out. One is the
  record's α as a manual α override, then the γ pass again. The other is a confirmed record
  of the applied α.
  An approval freezes the latest record of each condition in its
  [correction version](#correction-versions).
- **After approval.** A write is refused in `CALIBRATION_APPROVED`. In `CORRECTED_REVIEW` and
  `ANALYSIS_READY` it is the evidence-change event, and the state becomes `CALIBRATION_STALE`.
  The event is sent before the write. A text that the file cannot store is refused before
  the event. The event's note names the change requested. It names a version only when it
  confirms a version that the record already holds.
  In `GAMMA_REVIEW` and `CALIBRATION_BLOCKED` a new version must be confirmed in the same write.
- **A re-key.** A re-key or merge of conditions is an evidence change for its destination.
  When the latest version of the destination is confirmed, the re-key first adds a `set` row.
  It is a new version with the same `alpha`, `source` and `reference`, set by the person who
  re-keyed. The destination's factor is then missing until that version is confirmed. The
  rows of the old id stay under it, and nothing is carried over.
- **A re-key and the correction state.** Every re-key leaves its destination's factor
  missing. The state follows it as it follows a write that leaves a version unconfirmed
  ([#1786](https://github.com/bioedca/tether/issues/1786)). A re-key is refused in
  `CALIBRATION_APPROVED`. In `CORRECTED_REVIEW` and `ANALYSIS_READY` the evidence-change event
  goes first, and the state becomes `CALIBRATION_STALE` before any molecule moves. Its note
  names the re-key requested, and its actor is the person who re-keyed. In `GAMMA_REVIEW` and
  `CALIBRATION_BLOCKED` the unconfirmed version may wait. An approval is refused until it is
  confirmed.

The record does not change `/molecules.alpha` or `/settings/leakage`, and no formula changes.

### γ evidence table

`/settings/gamma_contributors` holds one row for each molecule that the last γ pass examined, in
`/molecules` order.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `molecule_key` | `str:utf-8` | scalar | — | — | The molecule. |
| `step` | `i4` | scalar | frames | — | The absolute acceptor-bleach frame. |
| `step_source` | `str:utf-8` | scalar | — | — | Where `step` came from. Today it is always `detector`. |
| `level_window` | `str:utf-8` | scalar | — | — | The level window that averaged the intensities: `half-window` or `whole-segment`. |
| `half_window` | `i4` | scalar | frames | `0` (`whole-segment`) | The half-width of a `half-window` level window. |
| `pre_window` | `i4` | `(2,)` | frames | — | The absolute half-open frame range of the level before the step. |
| `post_window` | `i4` | `(2,)` | frames | — | The absolute half-open frame range of the level after the step. |
| `alpha` | `f8` | scalar | dimensionless | — | The leakage factor that corrected the acceptor levels of the row. |
| `donor_pre` | `f8` | scalar | trace intensity | — | The donor level before the step. |
| `donor_post` | `f8` | scalar | trace intensity | — | The donor level after the step. |
| `acceptor_pre` | `f8` | scalar | trace intensity | — | The leakage-corrected acceptor level before the step. |
| `acceptor_post` | `f8` | scalar | trace intensity | — | The leakage-corrected acceptor level after the step. |
| `delta_donor` | `f8` | scalar | trace intensity | — | ΔI_D. |
| `delta_acceptor` | `f8` | scalar | trace intensity | — | ΔI_A. |
| `ratio` | `f8` | scalar | dimensionless | `NaN` (note 1) | The raw ΔI_A / ΔI_D, with its sign. |
| `gamma` | `f8` | scalar | dimensionless | `NaN` (the gates exclude the row) | The γ of the trace. |
| `gate` | `str:utf-8` | scalar | — | — | The estimator's reason: `ok`, `no-step`, `short-pre`, `short-post`, `degenerate-donor` or `out-of-range`. |
| `included` | `bool` | scalar | — | — | Whether the row is in the median. |
| `reason` | `str:utf-8` | scalar | — | — | The reason of an exclusion (note 1). |
| `by` | `str:utf-8` | scalar | — | — | The kind of author of an exclusion: `estimator`, `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The author of an exclusion. |

**Notes**

1. An excluded row keeps its `ratio`, also when it is negative, zero or above the ceiling. The
   `ratio` is `NaN` only when no step was measured (`no-step`, `short-pre` or `short-post`), or
   when ΔI_D is zero. Then the `reason` is `zero-donor-step`, followed by a semicolon and the
   reason of a person or a policy that excluded the row.

With the stored traces and the row's `alpha`, the windows give each row again. This is also true
after a later leakage pass changes `/molecules.alpha`.

The population γ is the median of the included rows. It is withheld below `min_qualifying_traces`
included rows, so with no decision it is the γ that `compute_gamma` gave before the table.
`/settings/gamma` counts the decisions in `n_excluded`.

`/settings/gamma_contributor_decisions` holds the decisions of people and policies. The latest row
for a `molecule_key` holds, and each γ pass reads it:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `molecule_key` | `str:utf-8` | scalar | — | — | The molecule. |
| `included` | `bool` | scalar | — | — | `True` for an inclusion, and `False` for an exclusion. |
| `reason` | `str:utf-8` | scalar | — | — | The reason. An exclusion needs one. |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the decision was made. |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

`set_gamma_contributor` writes the decision and the new γ pass in one guarded write. An exclusion
needs a reason. An inclusion withdraws a decision but never a gate. The correction state follows
the change:

- In `CALIBRATION_APPROVED` the evidence is frozen and the change is refused.
- In `CORRECTED_REVIEW` and `ANALYSIS_READY` the change is the evidence-change event, and the
  state becomes `CALIBRATION_STALE`.
- In `GAMMA_REVIEW` a withheld γ moves the state to `CALIBRATION_BLOCKED` before the write,
  so a failed event writes nothing. In `CALIBRATION_BLOCKED` a valid γ moves it back to
  `GAMMA_REVIEW` after the write, and the same decision again sends an event that failed.

### Approvals

`/settings/approvals` is a resizable compound dataset with one row for each approval of a step
that needs a person
([ADR-0102](../adr/0102-a-batch-run-stops-at-an-approval-step-or-applies-a-recipe-policy.md),
section 4). Only an approval writes a row, so a policy whose rule does not approve writes none.
The rows are append-only, and every field is a UTF-8 string:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `step` | `str:utf-8` | scalar | — | — | `map.accept`, `alpha.confirm`, `gamma.approve` or `fit.select`. |
| `subject` | `str:utf-8` | scalar | — | — | The map, the condition, or the version of the analysis set and its fitted part ([active fits](#active-fits)). |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text exactly as the recipe gives it. |
| `recipe_sha256` | `str:utf-8` | scalar | — | `""` (no recipe run asked) | The identity of the recipe whose run asked for the approval. |
| `recipe_version` | `str:utf-8` | scalar | — | `0` (no recipe run asked) | The version of that recipe. |
| `report` | `str:utf-8` | scalar | — | — | A JSON object from each evidence file name to its SHA-256: the report's JSON and its PNG images. |
| `timestamp` | `str:utf-8` | scalar | — | — | An ISO-8601 UTC time. |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

An `alpha.confirm` approval counts only with the `confirm` row that pairs with it, as the
bleedthrough factor record above says.

A recipe run (`tether run`) stores a job in `/settings/jobs` for each step that writes a project.
For a step that writes no project, it records progress in the checkpoint of each user. The job's
single part is a JSON object with `recipe_sha256`, `recipe_version` and `step` (the step number).
Jobs written by the current runner also store `run_id` and `attempt_id`, which identify the run
and the step attempt.

`--resume` checks project jobs against the recipe checkpoint in Tether's state for each user. A
step that stopped at an approval step is stored `cancelled`. The cancellation reason holds the
requested step and subject, so that a later approval can identify its recipe.

### Correction versions

`/settings/correction_versions` holds one row for each approval of the correction factors
([#929](https://github.com/bioedca/tether/issues/929)). An approval in `GAMMA_REVIEW` freezes
what the corrected E of the project is made from. It is refused while a condition of the
molecules has no confirmed bleedthrough factor. The same write sends `approve` with the
version as its `factor_version`. Each approval makes a new version, and the rows are
append-only, so no version is changed or deleted. Every field except `version` is a UTF-8
string:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `version` | `i4` | scalar | — | — | The version: 1, 2, … |
| `scope` | `str:utf-8` | scalar | — | — | The calibration scope, `project`. |
| `factors` | `str:utf-8` | scalar | — | — | A JSON object with the frozen factors (note 1). |
| `factors_sha256` | `str:utf-8` | scalar | — | — | The SHA-256 of `factors`, as UTF-8 bytes. |
| `evidence` | `str:utf-8` | scalar | — | — | A JSON object with the frozen γ evidence (note 2). |
| `evidence_sha256` | `str:utf-8` | scalar | — | — | The SHA-256 of `evidence`, as UTF-8 bytes. |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text of the recipe. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the version was approved (ISO-8601 UTC). |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

**Notes**

1. `molecules` maps the `molecule_id` of each molecule with frames to its `molecule_key`,
   `condition_id`, `movie_id`, `alpha`, `gamma` and `method`. `conditions` lists the entry of
   each condition in the form `/settings/correction` records it, for the molecules as the
   version freezes them. Each entry adds `alpha_record`, the latest
   [bleedthrough factor record](#bleedthrough-factor-records) of the condition.
   `trace_generations` maps each movie to its active generation.
2. `contributors` holds the rows of `/settings/gamma_contributors`, and `decisions` the rows
   of `/settings/gamma_contributor_decisions`.

Both JSON objects have sorted keys and no spaces, and a factor that is not finite is `null`.
A read checks both SHA-256 values.

- **What is frozen.** The values are the ones the molecules carry at the approval: the applied
  `/molecules.alpha` and `/molecules.gamma`. The α that γ was measured with is the `alpha` of
  each contributor row. An α override after the γ pass changes the applied α and not that one.
  An approval is refused while a molecule with frames carries no γ, as after a re-extraction.
  The method is `corrected` with a finite α and a γ above 0. It is `manual` where a molecule still carries
  a manual factor that `/settings/correction` records. Otherwise it is
  `apparent-E (corrections unavailable)`. A correction pass with no override would stamp the
  manual molecules `corrected` instead.
- **No names.** The JSON names no person. A row of the JSON whose `by` is `person` has the
  `actor` `null`, and so has the `name` of a person in `set_by` and `confirmed_by`. The table
  that recorded each entry keeps who made it. A subset export with `curator_alias` aliases the
  `actor` of the version row.
- **Applying a version.** `apply_correction_version` applies the version that the last approval
  froze, in `CALIBRATION_APPROVED`. In one write it gives each frozen molecule its frozen
  factors and method. Any other molecule with frames gets
  `apparent-E (corrections unavailable)`. `/settings/correction` is replaced, with the version
  in its attribute `correction_version`. The write sends `apply correction version` with the
  version as its `correction_version`.
- **The applied version.** It is the `correction_version` of `/settings/correction` while the
  molecules still carry the version. Each movie it froze keeps the frozen generation, and each
  molecule it froze keeps its frozen factors and method. Any other molecule with frames stays on
  apparent E. A correction pass writes no `correction_version`. A γ or leakage pass or a new
  generation rewrites the molecules and leaves the stamp, and then no version is applied. A
  store with no row for a frozen movie, such as a subset export, cannot compare generations.
  There a molecule of that movie that the version does not hold means no version is applied.
- **A result of an older version.** `version_efficiency` calculates the corrected E of a
  molecule from a version again, from its frozen factors and the stored traces. The active
  generation of the molecule's movie must be the frozen one. A store with no row for the movie,
  such as a subset export, has no generation to compare and reads its traces as they are.
- **Recorded inputs.** An approval records the active generation of each movie as an input of
  `factor_version` in `/settings/recorded_inputs`. Applying records the generations and the
  factor version as inputs of `correction_version`. So the next version supersedes the stale
  marks of the one it replaces.

### Review snapshots

`/settings/review_snapshots` holds one row for each finished review
([#931](https://github.com/bioedca/tether/issues/931)). In `CORRECTED_REVIEW` a person reviews
the bleach boundaries, the analysis windows and the traces in corrected E. *Finish review* then
stores a snapshot and sends `finish review` to `ANALYSIS_READY`, with the number of the snapshot
as its `review_snapshot`. The rows are append-only:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `snapshot` | `i8` | scalar | — | — | The snapshot: 1, 2, … |
| `scope` | `str:utf-8` | scalar | — | — | The calibration scope, `project`. |
| `snapshot_sha256` | `str:utf-8` | scalar | — | — | The SHA-256 of the correction version and the three versions below (note 1). |
| `correction_version` | `i8` | scalar | — | — | The [correction version](#correction-versions) that is applied. |
| `labels_sha256` | `str:utf-8` | scalar | — | — | The version of the label set: the `curation_label` and `category` of each molecule. |
| `windows_sha256` | `str:utf-8` | scalar | — | — | The version of the `analysis_window` of each molecule. |
| `boundaries_sha256` | `str:utf-8` | scalar | — | — | The version of the `bleach_frames` of each molecule. |
| `n_molecules` | `i8` | scalar | — | — | The number of `/molecules` rows. |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text of the recipe. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the review was finished (ISO-8601 UTC). |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

**Notes**

1. Each version is the SHA-256 of a JSON list with one entry for each `/molecules` row, in the
   order of `molecule_id`. `snapshot_sha256` is the SHA-256 of a JSON object of the four values.
   Each JSON text has sorted keys and no spaces.

- **When it is refused.** The review is finished only in `CORRECTED_REVIEW`, after a correction
  version is applied. It is refused while the approved factor version or the applied correction
  version has a stale mark. Nothing is written then.
- **The snapshot in force.** It is the snapshot that the last `finish review` names, while the
  project is in `ANALYSIS_READY`. A change of a curation label, a category or an analysis window
  in `ANALYSIS_READY` first sends `edit analysis windows or curation` back to
  `CORRECTED_REVIEW`. No snapshot is in force then, and the old one stays stored.
- **The order of the writes.** The snapshot row is written first and the transition second.
  A failed transition leaves a snapshot that no transition names, and it is never in force.
- **Names.** A subset export with `curator_alias` aliases the `actor` of a person.

### Curation finishes

`/settings/curation_finishes` holds one row for each **Finish curation** or **Reopen curation**
of a movie ([#1927](https://github.com/bioedca/tether/issues/1927), ADR-0171). A finish records
what happens to the undecided molecules of the movie. It is in force while it is the last row of
its movie and the `labels_sha256` of the movie is the same now. So an accept, a reject or a clear
of one of the movie's molecules returns the movie to curation. The rows are append-only:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `number` | `i8` | scalar | — | — | The row: 1, 2, … |
| `movie_id` | `str:utf-8` | scalar | — | — | The movie, as `/molecules.movie_id` names it. |
| `event` | `str:utf-8` | scalar | — | — | `finish` or `reopen`. |
| `undecided` | `str:utf-8` | scalar | — | — | `leave_out` (left out of idealization and plots), `keep` (kept), or `none` (no undecided molecule, and each `reopen` row). |
| `n_accepted` | `i8` | scalar | — | — | The accepted molecules of the movie at the time of the row. |
| `n_rejected` | `i8` | scalar | — | — | The rejected molecules of the movie at the time of the row. |
| `n_undecided` | `i8` | scalar | — | — | The undecided molecules of the movie at the time of the row. |
| `labels_sha256` | `str:utf-8` | scalar | — | — | The SHA-256 of the `curation_label` of each molecule of the movie (note 1). |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text of the recipe. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the row was written (ISO-8601 UTC). |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

**Notes**

1. The SHA-256 of a JSON list of `[molecule_id, curation_label]` pairs for the rows of the movie,
   sorted. The JSON text has sorted keys and no spaces.

### Analysis sets

An analysis set names the molecules of one or more projects that are analyzed together
([#934](https://github.com/bioedca/tether/issues/934),
[ADR-0178](../adr/0178-an-analysis-set-is-a-record-of-its-owning-project-with-frozen-versions.md)).
One project, the owner, stores the set. Nothing is written to the other projects.

`/settings/analysis_sets` holds one row for each saved revision of a set, and the last row of a
`set_id` is the set as it is now. `/settings/analysis_set_versions` holds one row for each frozen
version. No row of either dataset is changed or removed:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `set_id` | `str:utf-8` | scalar | — | — | The set, `set-<uuid4 hex>`. |
| `revision` or `version` | `i8` | scalar | — | — | The number of the revision or of the version in its set: 1, 2, … |
| `name` | `str:utf-8` | scalar | — | — | The name of the set when the row was written. |
| `definition` or `document` | `str:utf-8` | scalar | — | — | The set, or the frozen version, as JSON (below). |
| `definition_sha256` or `document_sha256` | `str:utf-8` | scalar | — | — | The SHA-256 of that JSON text. A read checks it. |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text of the recipe. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the row was written (ISO-8601 UTC). |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

Each JSON text has sorted keys and no spaces. A project is named by its reference: `owner`, or
the name of its dataset in `/settings/analysis_set_projects`.

The keys of a `definition`:

| Key | Meaning |
|---|---|
| `mode` | `apparent` or `corrected`: the E that the set is analyzed in. |
| `members` | The `molecule_key` of each member, by project reference. |
| `molecule_filter` | `not_rejected` (the default) or `accepted` (note 2). |
| `scope` | `pooled` or `per_movie`. |
| `kinetic` | `true` when a time or a rate is read from the set. Its movies then need one frame time. |
| `groups` | The `[project reference, condition_id]` pairs of each named condition group. |
| `biological_replicates` | The biological replicate of a movie, by project reference and `movie_id`, for the movies that the user gave one. |

The keys of a `document`:

| Key | Meaning |
|---|---|
| `definition` | The definition that was frozen. |
| `projects` | For each project reference: the applied `correction_version` and its `factors_sha256`, the `review_snapshot` in force and its `review_snapshot_sha256`, and the members that the filter left out (`n_rejected`, `n_undecided`). A value is `null` when the project has none. |
| `movies` | For each movie: `project`, `movie_id`, `generation_id`, `frame_time` in seconds (`null` when it is not known), `frame_time_verified`, `technical_replicate` (note 1) and `biological_replicate` (`null` when the user gave none). |
| `molecules` | For each molecule that passed the filter: `project`, `molecule_id`, `molecule_key`, `movie_id`, `condition_id`, `group` and `window`, the first frame and the frame after the last one. |

**Notes**

1. Each movie is one technical replicate, named by its SHA-256. So a movie that is in two projects
   is one replicate. Traces that were imported with no movie have `null`.
2. The filter reads the label of each molecule. A `molecule_key` is not unique, and an analysis
   selects by key. So a freeze is refused when the filter takes one molecule of a key and leaves out
   another one.

Each dataset of `/settings/analysis_set_projects` holds the ids of the movies of the linked
project. A project with no movie has the ids of its molecules there. Its attributes are:

| Attribute | Type | Meaning |
|---|---|---|
| `artifact_path` | `str` | The path of the project file, relative to the folder of the owner. It is absolute when the file is on another drive. |
| `anchor` | `str` | `movies` or `molecules`: what the ids are. |
| `identity_sha256` | `str` | The SHA-256 of a JSON list of `[movie_id, sha256]` pairs, or of `[molecule_id, molecule_key]` pairs, sorted. |
| `linked_utc` | `str` | When the project was linked, or linked again (ISO-8601 UTC). |

- **The commands.** [`tether set`](../cli.md#tether-set) makes, changes, freezes and shows a set.
- **A moved project.** Tether links the file again only when its `identity_sha256` is the same and
  no other reference names the file.
- **What a version records in the dependency graph.** A version is the instance
  `<set_id>/v<version>` of the node `analysis_set_version`, and its identity is
  `<version>:<document_sha256>`. Its [recorded inputs](#jobs-recorded-inputs-and-stale-marks) are
  the trace generations of its movies. A new version marks each fit and each result that was made
  from an earlier version of the set.
- **Names.** A subset export with `curator_alias` aliases the `actor` of a person, and it keeps
  only the file name of `artifact_path`.

### Result snapshots

A result snapshot says what one exported figure was made from
([#943](https://github.com/bioedca/tether/issues/943),
[ADR-0178](../adr/0178-an-analysis-set-is-a-record-of-its-owning-project-with-frozen-versions.md)).
The project that owns the analysis set stores it.

`/settings/result_snapshots` holds one row for each snapshot. No row is changed or removed:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `version` | `i8` | scalar | — | — | The number of the snapshot in the project: 1, 2, … It is never reused. |
| `snapshot_id` | `str:utf-8` | scalar | — | — | The result, `res-` and 32 hex characters (note 1). |
| `document` | `str:utf-8` | scalar | — | — | The snapshot, as JSON (below). |
| `document_sha256` | `str:utf-8` | scalar | — | — | The SHA-256 of that JSON text. A read checks it. |
| `by` | `str:utf-8` | scalar | — | — | `person` or `policy`. |
| `actor` | `str:utf-8` | scalar | — | — | The person's name, or the policy text of the recipe. |
| `timestamp` | `str:utf-8` | scalar | — | — | When the row was written (ISO-8601 UTC). |
| `app_version` | `str:utf-8` | scalar | — | — | The writing Tether version. |

The JSON text has sorted keys and no spaces. Its keys:

| Key | Meaning |
|---|---|
| `analysis_set` | The `set_id`, the `version` and the `sha256` of the frozen version of the [analysis set](#analysis-sets). It gives the analysis windows and the correction version. |
| `fits` | One entry for each fit that the figure drew (below). The list is empty when the plot reads no fit. |
| `recipe` | What to draw: `plot`, `project`, `series`, `model_name`, `states`, `efficiency` and the `settings` that are not the defaults. `project` is a project reference, as in the analysis set. |
| `settings` | All display settings that the figure was drawn with, the defaults included. |
| `series` | The `label` of each series, and the `molecule_ids` of the molecules that were read for it. |
| `tables`, `figures` | Each data table by its name, and each figure file by its format (note 2). |
| `provenance` | The [provenance file](exports.md#provenance-file) of the export (note 2). |
| `footer` | The full default [footer](exports.md#the-footer-of-a-figure) of the figure. The figure can show another text or none: `footer` in `settings` says so. |
| `created_utc` | The time that the figure and its files carry (ISO-8601 UTC). |

The keys of one entry of `fits`:

| Key | Meaning |
|---|---|
| `project` | The project that holds the fit, by its reference. |
| `model_name`, `model_type`, `nstates`, `intensity_quantity` | The fit, as in [`/idealization`](#idealization-one-subgroup-per-fitted-model). |
| `created_utc`, `app_version` | When the fit was made, and by which Tether version. |
| `inputs_sha256` | The SHA-256 of a JSON list of `[molecule_id, input_provenance_hash]` pairs, sorted. |
| `sha256` | The SHA-256 of `inputs_sha256` with the model type, the number of states, how that number was chosen and the `intensity_quantity`. |

**Notes**

1. The `snapshot_id` is made from the SHA-256 of the `set_id` and the `recipe`. So a second export
   of the same recipe on the same set has the same `snapshot_id` and a new `version`.
2. A file is described by its name with no folder (`file`), its `size` in bytes and its `sha256`.

`/settings/result_snapshot_tables/v<version>/<table name>` holds the bytes of one CSV data table as
a `u1` array with gzip compression. A read checks the `sha256` of the table. So a result stays
readable when its files are gone.

- **What a snapshot records in the dependency graph.** A snapshot is the instance
  `<snapshot_id>/v<version>` of the node `result_snapshot`, and its identity is
  `<version>:<document_sha256>`. Its [recorded inputs](#jobs-recorded-inputs-and-stale-marks) are
  the version of the analysis set and each fit.
- **Stale snapshots.** A new version of the set marks each snapshot of an earlier version. A new fit
  with the name of a drawn fit of the same project marks the snapshot when its `sha256` differs. The
  snapshot stays readable. A new snapshot from an earlier version, or from a fit that was replaced
  since, is marked when it is made.
- **Names.** A subset export with `curator_alias` aliases the `actor` of a person.
- **Subsets.** A subset export has each row of `result_snapshots`. It has the group `v<version>` of
  tables only when it has every molecule of the `series` of that snapshot.

### Candidates of a model scan

A model scan fits a frozen version of an analysis set with several model families and state counts
([`tether scan`](../cli.md#tether-scan),
[#937](https://github.com/bioedca/tether/issues/937), ADR-0181). Each finished fit is one group,
`/settings/scan_candidates/<name>`. A candidate is not a model of `/idealization`. A plot reads one
only when it is an [active fit](#active-fits).

The group has the datasets and the attributes of
[a model](#idealization-one-subgroup-per-fitted-model). Its attribute `type` is the family. It adds
these datasets:

| Dataset | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `project` | `str:utf-8` | `(n_fitted,)` | — | — | The project reference of each molecule: `owner`, or the name of its dataset in `/settings/analysis_set_projects`. |
| `table_mean` | `f8` | `(nstates,)` | dimensionless (E) | `(0,)` (note 1) | The state means, from the lowest to the highest. |
| `table_sd` | `f8` | `(nstates,)` | dimensionless (E) | `(0,)` (note 1) | The standard deviation of each of those states. It is `NaN` for a state with fewer than two frames of data. |
| `table_population` | `f8` | `(nstates,)` | dimensionless | `(0,)` (note 1) | The population of each of those states. |

It adds these attributes:

| Attribute | Type | Meaning |
|---|---|---|
| `scan_id`, `job_id` | `str` | The scan, and the job in `/settings/jobs` that made the candidate. |
| `set_id`, `set_version`, `set_version_identity` | `str`, `int`, `str` | The version of the analysis set, and its identity `<version>:<document_sha256>`. |
| `scope` | `str` | `version` or `condition`. |
| `condition_label` | `str` | The readable name of the condition, or `all`. |
| `condition_group`, `condition_project`, `condition_id` | `str` | The condition group of the set, or the project reference and the condition of a condition in no group. Each is `""` when it does not apply. |
| `tmaven_type` | `str` | The model type that tMAVEN stores, such as `vb Consensus HMM`. |
| `nstates_asked` | `int` | The state count K of the scan. `nstates` is the state count of the fit. |
| `settings` | `str` | The tMAVEN settings that act on the family, with the values that were used, as JSON. |
| `seed` | `int` | The seed of the fit. |
| `score`, `score_type` | `float`, `str` | The score and what it is. `score` is absent when the fit has no finite score. |
| `iterations` | `int` | The iterations of the fit. It is absent for a family for which tMAVEN stores none. |
| `seconds` | `float` | The run time of the fit. |
| `sd_source` | `str` | Whether `table_sd` comes from the model or from the data of each state. |
| `n_molecules_fitted`, `n_frames` | `int` | The molecules and the frames that the fit used. tMAVEN leaves out a trace of fewer than two frames. |

**Notes**

1. The three `table_` datasets are empty for the families `vbfret` and `mlhmm`, because their
   molecules share no states. Their `state_path` counts the states of each molecule on its own.

- **The molecules.** `molecule_id` holds exactly the ids that the version froze for this fit.
- **What a candidate records in the dependency graph.** A candidate is the instance
  `scan_candidates/<name>` of the node `fit`, and its recorded input is the version of the set.
- **When a candidate is stale.** It has a stale mark, its set has a later version, or an
  `input_hash` differs from the one of the molecule now.
- **Copies.** A subset export leaves the candidates behind, because a candidate holds the state
  path of every molecule of its fit.

### Active fits

An *active fit* is the candidate that is in use
([#939](https://github.com/bioedca/tether/issues/939)). A version of an analysis set has one for
its shared model. It has one more for each condition that was fitted separately. Each is selected
on its own. `/settings/active_fits` is a resizable compound dataset with one row for
each selection. The rows are append-only, and the last row of a version and part is the active fit:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `set_version` | `i8` | scalar | — | — | The version number of the analysis set. |
| `set_id` | `str:utf-8` | scalar | — | — | The id of the analysis set. |
| `part` | `str:utf-8` | scalar | — | `""` (the whole version) | The condition group, or the project reference and the condition of a condition in no group. |
| `candidate` | `str:utf-8` | scalar | — | — | The name of the group in `/settings/scan_candidates`. |
| `timestamp` | `str:utf-8` | scalar | — | — | The time of its approval, an ISO-8601 UTC time. |

- **Who selected it.** Each row has one `fit.select` row in [`/settings/approvals`](#approvals),
  with the same time. That row holds the person or the policy, and the checksum of the comparison
  that the selection was based on. Its subject is `<set_id>/v<set_version>`, and for a condition
  `<set_id>/v<set_version>/<part>`. Tether writes the two rows in one step.
- **An approval alone.** A `fit.select` row with no row here names no fit, so it selects nothing.
- **The other candidates.** They stay, and so do the earlier rows. When another candidate takes
  the place of an active fit, each result made from the earlier one gets a stale mark.
- **When it is stale.** An active fit is stale when its candidate is stale. Tether never reads it
  as the current fit then, and a stale candidate cannot be selected. A later version of the set
  has no active fit until one is selected for it.
- **What a plot reads.** The active fit of a shared model is in the list of models of a plot, as
  `scan_candidates/<name>`. A plot counts every molecule of a stale one as stale. The active fit
  of a condition is not in the list, and nor is one of the family `vbfret` or `mlhmm`. A fit that
  another selection replaced is not in the list either. A saved composition can still draw it by its
  name.
- **Copies.** A subset export leaves the active fits behind, because it has no candidates.

## `/idealization` — one subgroup per fitted model

Empty until an idealization runs. Each fit lands in `/idealization/{model_name}`
([ADR-0024](../adr/0024-idealization-store-layout-staleness-and-nstates.md)). It is staged first
as `{model_name}.__writing__` and then swapped in by **delete-then-rename**. The staged group is
complete before the swap, so a real model name never holds a half-written fit.

But the swap itself is **not fully atomic** (see
[Background](#why-the-idealization-swap-is-not-atomic)). The swap removes the old model and then
renames the staged one. A crash between those two steps can leave *only* the `.__writing__` group
and no model at all (`write_idealization_model`, `src/tether/project/idealize.py`). Running the write again
repairs it. A reader should normally skip a name that ends in `.__writing__`. But it must not
treat its presence as proof that a good model exists beside it.

`n_fitted` below is the number of molecules **that this fit covered**. It is *not* the molecule
count of the store, and the rows are *not* in the row order of the store.

> **Join the per-molecule arrays on `molecule_id`, never with a `/molecules/table` row number.**
> Unlike `/traces` and `/patches`, the five arrays of shape `(n_fitted, …)` cover only the
> molecules included in this fit (note 3).

> **Plot and export `frac`, not `pi`.** `pi` is the unnormalized Dirichlet posterior, and it is not
> a probability vector.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `mean` | `f8` | `(nstates,)` | dimensionless (E) | — | The FRET level of each state. Always present. |
| `var` | `f8` | `(nstates,)` | dimensionless | absent (no variances) | The variance of each state, present when the fit produced variances. |
| `tmatrix` | `f8` | `(nstates, nstates)` | count | absent | The unnormalized transition counts. |
| `norm_tmatrix` | `f8` | `(nstates, nstates)` | dimensionless | absent | The row-normalized transition probabilities. |
| `rates` | `f8` | `(nstates, nstates)` | per frame | absent | The rates per frame. |
| `pi` | `f8` | `(nstates,)` | dimensionless | absent | The **unnormalized** Dirichlet posterior. It sums to about the trace count, and it is *not* a probability vector. |
| `frac` | `f8` | `(nstates,)` | dimensionless | absent | The normalized populations. **Use this for plots and exports**, not `pi`. |
| `priors/<name>` | `f8` | `(nstates,)` or `(nstates, nstates)` | — | absent | An optional subgroup of the variational prior hyperparameters (note 1). |
| `idealized` | `f8` | `(n_fitted, n_frames)` | dimensionless (E) | `NaN` (outside the analysis window) | The idealized FRET level of each frame, gzip-compressed. Always present. |
| `state_path` | `i8` | `(n_fitted, n_frames)` | — | `-1` (`tether.idealize.NO_STATE`, outside the analysis window) | The state index of each frame, gzip-compressed. Always present. |
| `molecule_key` | `str:utf-8` | `(n_fitted,)` | — | — | The `molecule_key` of each fitted molecule. Always present. |
| `molecule_id` | `str:utf-8` | `(n_fitted,)` | — | — | The **unique** join key for staleness and export. Always present. |
| `input_hash` | `str:utf-8` | `(n_fitted,)` | — | — | A hash, for each molecule, of everything that the fit consumed (note 2). Always present. |

**Notes**

1. The `priors/` subgroup is not uniformly 1-D. `src/tether/idealize/driver.py` lists the
   canonical member names. `a_prior`, `b_prior`, `beta_prior`, `mu_prior` and `pi_prior` are all
   `(nstates,)`. `tm_prior`, the Dirichlet prior of the transition matrix, is `(nstates, nstates)`.
   Read the shape of each member, and do not size a buffer from `nstates` alone.
2. The paragraphs after these notes describe `input_hash`.
3. The writer sizes these arrays from `len(molecule_keys)` and stamps that count as the group's
   `n_molecules` attribute. A subset export narrows them further. For example, a real store with
   3 molecules, idealized over 2 of them, holds `idealized` of shape `(2, 40)` and
   `n_molecules = 2`.

The difference between `pi` and `frac` is the population model of
[ADR-0041](../adr/0041-population-model-and-ebfret.md).

`input_hash` is a composite hash, for each molecule, of everything that the
fit consumed. It covers the windowed donor and acceptor input, the `intensity_quantity`, the bounds
of the analysis window, and the molecule's **effective applied** α and γ.

The `correction_method` string is *not* folded into the digest itself. `input_provenance_hash`
passes it through
[`_effective_factors`](https://github.com/bioedca/tether/blob/main/src/tether/project/idealize.py)
(`src/tether/project/idealize.py`). That function maps every apparent-E method to the identity
`(α = 0, γ = 1)`, and only the resulting pair is hashed. The apparent-E methods are `""`,
`apparent-E (corrections unavailable)` and `apparent-E (user toggle)`.

So a row that moves between those three methods keeps the **same** `input_hash` (see
[Background](#why-an-apparent-e-method-does-not-change-input_hash)). If you fold the method string
in yourself, you will falsely mark live idealizations stale. A real correction change makes
exactly the dependent idealizations stale again, with a scope for each factor
([ADR-0029](../adr/0029-idealization-correction-provenance-hash-and-per-factor-staleness.md)).

The group attributes are these. `type`, `nstates`, `dtype` (the idealized quantity, such as
`FRET`), `intensity_quantity`, `nstates_selected_by`, `app_version` and `created_utc`.
`n_molecules` is the **fitted** count, `n_fitted` above, not the molecule count of the store.
`elbo` and `elbo_by_nstates` (a JSON string) are present when the fitter produced them.

`condition_id` and `condition_label` (strings) are present when the fit was made for one condition.
They give the ID and the readable label that the condition had at the fit. A refit of the model
keeps them. A fit of the whole project or of several conditions does not have them. Nor does an
imported model, or a model from an earlier version of Tether.

These names are all reserved, and the `extra_attrs` of a caller cannot override them
([`_RESERVED_MODEL_ATTRS`](https://github.com/bioedca/tether/blob/main/src/tether/project/idealize.py)).

## `/features` — the ML feature cache

Empty until `compute_features` runs, which writes `/features/table`. It is a resizable 1-D
compound dataset of **11 fields**: two ID columns, then **exactly one column for each
`tether.ml.features.FEATURE_NAMES` entry**, in that order.
`n_frames` is a member of that feature list, not a separate column beside it. It is the only
**integer** feature, the only entry in
[`_INT_FEATURES`](https://github.com/bioedca/tether/blob/main/src/tether/project/features.py), and
the other eight features are `f8`
([`_feature_table_dtype`](https://github.com/bioedca/tether/blob/main/src/tether/project/features.py),
`src/tether/project/features.py`). Undefined features are `NaN`, never fabricated.

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `molecule_id` | `str:utf-8` | scalar | — | — | The molecule. |
| `molecule_key` | `str:utf-8` | scalar | — | — | The `molecule_key` of the molecule. |
| `n_frames` | `i8` | scalar | frames | — | The length of the analysis window. |
| `total_intensity` | `f8` | scalar | trace intensity | `NaN` (undefined) | The mean total signal of each frame, `mean(D + A)`. |
| `snr` | `f8` | scalar | dimensionless | `NaN` (undefined) | The total-intensity signal-to-noise ratio, `mean(D + A) / std(D + A)`. |
| `fret_mean` | `f8` | scalar | dimensionless | `NaN` (undefined) | The mean apparent FRET efficiency over the window. |
| `fret_var` | `f8` | scalar | dimensionless | `NaN` (undefined) | The population variance of the apparent FRET efficiency. |
| `anticorr_lag0` | `f8` | scalar | dimensionless | `NaN` (undefined) | The zero-lag Pearson correlation of donor and acceptor. A negative value means anti-phase. |
| `anticorr_lag1_magnitude` | `f8` | scalar | dimensionless | `NaN` (undefined) | The absolute value of `r[+1]`, the lag-1 value of the normalized cross-correlation. |
| `neighbor_distance` | `f8` | scalar | pixels | `NaN` (no neighbor) | The distance from the donor spot to the nearest other donor spot in the same movie. |
| `aperture_overlap` | `f8` | scalar | — | `NaN` (undefined) | `1.0` when the aperture of that nearest neighbor overlaps this molecule's aperture, else `0.0`. |

The dataset attributes are `app_version`, `created_utc`, `intensity_quantity`, `n_molecules`,
`feature_names` and `feature_schema_version`. `feature_names` is a JSON list, and it is the
authoritative column order. `feature_schema_version` is **a second, independent version number**
(`FEATURE_SCHEMA_VERSION`, now `1`). It governs the cache layout only, and it is not the
store's `schema_version`. The table is a cache that can be computed again, so a mismatch is a
prompt to compute it again, not a migration.

Each row comes from that molecule's traces, sliced to its `analysis_window`. A later
window change makes the row stale. So each writer below deletes the whole table when it
changes the window of a row that the table holds. It deletes the table before it writes the
new window. The readers then raise "run compute_features first".

| Writer | Module |
|---|---|
| `set_analysis_window`, `reset_analysis_window` | `src/tether/project/molecule_edits.py` |
| `compute_photobleach` (the auto window) | `src/tether/project/photobleach.py` |
| `apply_reconcile` (an accepted tMAVEN window edit) | `src/tether/project/handoff.py` |

A writer that changes no featured window keeps the table. An SMD analysis import
(`import_analysis_only_project`) also seeds windows, but it builds a new store. The
store that it publishes has no feature table, also when it replaces a project that had one.

## `/calibration` — the channel registration maps

Empty until `write_calibration` runs. Each map lands under `/calibration/<calibration_id>`, which
`/movies.calibration_id` references, and it is **write-once** for each ID. It has two direction
subgroups, `ref_to_moving` and `moving_to_ref`. Each one holds four float64 datasets: `a` and `b`
(the polynomial coefficient vectors), and `norm_xy` and `norm_uv` (the `(3, 3)` normalization
matrices).

The group attributes record the scalar provenance:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `reference_channel` | `int` | scalar | — | — | The reference channel of the map. |
| `moving_channel` | `int` | scalar | — | — | The channel that the map moves. |
| `rms_residual` | `float` | scalar | pixels | — | The RMS residual of the fit. |
| `n_control_points` | `int` | scalar | count | — | The number of control points. |
| `gate_px` | `float` | scalar | pixels | — | The residual gate that the fit was judged against. |
| `degree` | `int` | scalar | — | — | The degree of the polynomial. |
| `low_confidence` | `bool` | scalar | — | — | True when `rms_residual` is above `gate_px`. |
| `source` | `str` | scalar | — | — | `native` or `imported`. |
| `provenance_json` | `str` | scalar | — | — | The provenance of the map, as JSON. |

The group also holds the geometry attributes of each channel, which
[`_write_geometry_attrs`](https://github.com/bioedca/tether/blob/main/src/tether/imaging/calibrate.py)
(`src/tether/imaging/calibrate.py`) writes.

## `/models` — a reference to each condition's model file

`/models` exists in every store because the schema freeze declared it in advance. The quality
ranker itself is **not** in the project. It is a standalone portable model file that travels with
a *condition* across many experiment files (`src/tether/ml/persistence.py`, ADR-0035). The
project only records **where that file is and which version of it the project last saw**.

The project keeps one group for each condition, which
[`record_model_reference`](https://github.com/bioedca/tether/blob/main/src/tether/project/model_artifact.py)
(`src/tether/project/model_artifact.py`, ADR-0119) writes. The group is empty until a model is
saved for a condition that the project holds. `/models/<condition_id>` is a group with no datasets
and these attributes:

| Field | Type | Shape | Unit | Empty value | Meaning |
|---|---|---|---|---|---|
| `reference_version` | `int` | scalar | — | — | The layout version of this group (`MODEL_REFERENCE_VERSION`, now `1`), independent of the store's `schema_version`. |
| `condition_id` | `str` | scalar | — | — | The condition, the same as the group name. |
| `artifact_path` | `str` | scalar | — | — | The model file, as an absolute path on the computer that saved it. |
| `artifact_sha256` | `str` | scalar | — | — | The SHA-256 of the model file at that save. Compare it with the file to see whether the model changed since. |
| `n_retrains` | `int` | scalar | count | — | The model's retrain count at that save. |
| `model_updated_utc` | `str` | scalar | — | — | The model's last fit time, in ISO-8601 UTC. |
| `recorded_utc` | `str` | scalar | — | — | When this reference was written, in ISO-8601 UTC. |
| `app_version` | `str` | scalar | — | — | The Tether version that wrote it. |

A later save replaces the attributes of that condition's group. A project keeps one
reference for each condition. The model file has its own single-writer lock: `<model>.lock`
beside it, the same record as a project's `.lock`. The condition's owner-curator
holds it while they retrain and save.

The reference has no user or host field. Its `artifact_path` is an absolute path. A path can
still name a user or a host, such as a home folder or a network share. If you share a project or a
subset of it, keep the model under a neutral folder.

Subset export copies the group verbatim (`src/tether/project/export.py`). A missing
`/models` child means "no model recorded". An `artifact_path` that does not exist on
the reader's computer is normal: the file can be on another computer or in a synced
folder.

## Background

### Why the raw and background layers travel together

A subset export keeps or drops the raw and background layers as one set, on purpose. The relation
`corrected = raw − background` is exact. So if a subset kept the background layer, the raw layer
could be reconstructed from it. That would defeat the invariant that a subset carries no movie
data.

### Why an apparent-E method does not change input_hash

The three apparent-E methods map to the same identity factors, so a row that moves between them
keeps its `input_hash` on purpose. The corrected E that such a row would feed is never displayed.
So nothing that it feeds is stale.

### Why the idealization swap is not atomic

HDF5 has no atomic rename-over inside a file. So `write_idealization_model` must delete the old
model before it renames the staged one, and a crash can fall between the two steps.

## Where to look next

- [Legacy Deep-LASI import](../io/legacy-import.md): what Tether reads *in*, and which legacy
  artifacts carry coordinates.
- [Architecture decisions](../adr/README.md): the record behind every rule on this page, notably
  [ADR-0005](../adr/0005-m0-schema-freeze.md) (the freeze),
  [ADR-0016](../adr/0016-extraction-trace-store-layout.md) (traces, patches and `molecule_key`)
  and [ADR-0024](../adr/0024-idealization-store-layout-staleness-and-nstates.md) (the
  idealization layout).
- [`tether-schema.json`](tether-schema.json) (`schema/schema_frozen.json` in the repository): the
  machine-checked manifest of the frozen skeleton (14 group paths, six compound tables, three
  root attributes). It is the tiebreaker if this page ever disagrees with it *about those*. It says
  nothing about the additive payloads. For those, the writer module named in each section is the
  authority.
