<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0186 — The convert step writes a lossless TIFF that names its original

- **Status:** accepted
- **Date:** 2027-01-02
- **Deciders:** bioedca (the acceptance criteria of #1502, card `decide-1502`, 2026-11-27; this
  record is decided on its own card on the Decision Desk)
- **PRD anchor:** §7 (FR-WORKFLOW-8), §7.1 FR-EXTRACT, Appendix A (input formats)
- **Milestone:** M20
- **Issue:** [#1502](https://github.com/bioedca/tether/issues/1502)
- **Builds on:**
  [ADR-0113](0113-one-movie-reader-interface-an-adapter-registry-and-a-rule-for-reader-packages.md)
  (the reader interface),
  [ADR-0140](0140-a-source-registry-records-each-source-file-and-what-was-derived-from-it.md)
  (the source registry) and
  [ADR-0149](0149-extraction-reads-every-registered-reader-through-read-frames.md) (the
  extraction read)

## Context and problem statement

FR-WORKFLOW-8 names five steps that prepare a movie: convert, crop, rotate, flip and translate.
Crop, rotate, flip and translate are parameters of the extraction, and they write no movie. Convert
is the one step that writes a file. The source registry has had the fields `derived_from` and
`recipe` for such a file since ADR-0140, and no code writes them.

Extraction reads TIFF, CZI, ND2, VSI, SIF, SIRA and AVI movies today. So few originals are left
that a reader of Tether can decode and that extraction cannot read. In practice they are TIFF
files whose frames are compressed without loss, in tiles or in separate strips. The guide now
sends the user to Fiji for such a file. No checksum then connects the copy with the original, and
the project does not know that the copy is a copy.

Which movies does the convert step take, what does it write, and how does a project learn the
original of a converted movie?

## Decision drivers

- **No information is lost, or nothing is written** (#1502).
- **The copy gives the same frames** as the original, bit for bit, in the same pixel type.
- **The registry holds one record of the copy** with `derived_from` and `recipe` (#1502), also when
  the extraction runs later, on another computer or in a batch.
- **The original is never changed.**
- **No path and no user name** in a text that a package publishes (ADR-0166).
- **No change of the project file's format.**

## Considered options

1. **A lossless TIFF copy that holds a record of its original.** The extraction of the copy reads
   that record and writes the registry (chosen).
2. **A TIFF copy and a second file beside it** that holds the record.
3. **A conversion into a project:** the command writes the copy and the registry rows together.
4. **No file:** the extraction copies the frames of a compressed TIFF into its temporary file, as
   ADR-0149 does for an ND2 movie.

## Decision outcome

Chosen option: **1**, in `src/tether/imaging/convert.py` (`plan_conversion`, `convert_movie`).

Option 2 loses the record when a user moves only the movie. Option 3 needs a project, and a movie
is usually converted before its project exists. Option 4 is simpler for the user, and it stays
possible. But it writes no derived file, so it does not do what #1502 asks: a readable copy to
keep, and a record of what it was made from.

### What can be converted

- A TIFF that the memory map of ADR-0113 cannot serve: its frames are compressed without loss, in
  tiles or in separate strips.
- A movie of a registered reader that extraction does not read. There is none today. A reader that
  is added later can enter here before its extraction is checked.

The step refuses each other file with a message:

- a movie that extraction reads directly. It needs no conversion, and a second copy of it has no
  use;
- a codec that can be lossy (JPEG, JPEG 2000, JPEG XR, JPEG XL, WebP, LERC), as ADR-0113 does;
- a pixel that is not one real intensity (color, a palette index, a complex number);
- a TIFF that is not one movie: more than one series, more than three axes, a page of another shape
  or pixel type, or an OME-TIFF in several files;
- a page with missing or damaged data;
- a converted copy that another program compressed again. Its original is the file to convert.

### What is written

The copy is an uncompressed TIFF with its frames one after another. It has the same frames, the
same pixel type and the same byte order as the original. It is a BigTIFF when the movie is near
4 GB. **There is no option for the pixel type, the codec or a part of the movie**, so no option can
lose information.

The step writes the copy under a temporary name. It calculates the SHA-256 of the frames while it
reads them, then reads the copy as extraction will and calculates it again. Only an equal copy gets
its own name. Before the write the step checks the free space. It never replaces a file. It opens
the original for reading only, and it stops if the original changed during the conversion. After a
refusal, an error or a cancel, no file is left.

### The record in the copy

The ImageDescription tag of the first page holds one JSON object, `tether_conversion`:

| Key | Value |
|---|---|
| `version` | `1` |
| `original_name` | The file name of the original, without a folder |
| `original_size`, `original_sha256` | Its size in bytes and its SHA-256 |
| `original_adapter` | The reader that read it, such as `TIFF` |
| `recipe` | The recipe text (below) |
| `frame_time`, `pixel_size_um` | The values that the original records, or `null` |

The **recipe** is one JSON object with sorted keys: `step` (`convert`), `version` (`1`),
`container` (`TIFF`), `compression` (`none`), `pixel_type` (such as `<u2`) and `shape` (frames,
height, width). Neither text holds a path, a user name, a time or the version of Tether. So the
same original gives a copy with the same bytes and the same checksum each time with one version of
the TIFF library.

A later Tether that adds a key with a new meaning writes a higher `version`. A reader refuses a
version that it does not know, and a record that is damaged. It does not read such a file as an
original, because the project would then lose the connection without a message.

### What the extraction records

The extraction of a converted movie (one movie, or one file of a movie pair) writes two records
into `/sources/table`:

- **The copy.** This is the record that the movie has today. It gets `derived_from` (the
  `source_id` of the original), `recipe` (the text from the copy), its size and its checksum.
- **The original.** It has the role `movie`, the name, size, checksum and reader from the copy, and
  an empty `movie_id`, because no movie of the project was extracted from it. Two copies of one
  original share one such record.

`/movies.uri` and `/movies.sha256` name the copy, because its frames were read. The condition and
`/molecules.source_filename` come from the name of the original. So the name of the copy does not
change the condition.

The extraction looks for the original beside the copy and then in the folder above it. A file is
the original only when its name, size and checksum agree. If the original is not there, its record
gets the path beside the copy, and the project lists it as missing. **Link again** then finds it by
its checksum (ADR-0140). The extraction itself does not need the original. A package (ADR-0166)
does, and it stops with a message while the original is missing.

The registry has each of these fields since `schema_version` 3. So no field, no type and no version
of the project file changes.

### The command

`tether convert MOVIE -o OUTPUT.tif`, the service command `convert` and a recipe step run the same
code. The service can first give the size of the copy and refuse without a write
(`conversion_plan`). It reports progress and takes a cancel, which the window needs (#1941).

## Consequences

- Good: a compressed or tiled TIFF is read without another program, and the project knows its
  original.
- Good: `derived_from` and `recipe` have their first writer, and a package can check the connection.
- Good: a later reader can enter the convert step before its extraction is checked.
- Bad: the copy needs as much room as the movie without compression, and the user keeps two files.
- Bad: an original in another folder is listed as missing until the user links it again, because
  the copy does not name a folder.
- Neutral: the set of movies to convert is small today: compressed, tiled and scattered TIFF files.
- Neutral: a copy that another program wrote has no record. It reads as an original, as before.
