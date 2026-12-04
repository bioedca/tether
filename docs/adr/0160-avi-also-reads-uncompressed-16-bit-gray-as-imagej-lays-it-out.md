<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0160 — AVI also reads uncompressed 16-bit gray, laid out as ImageJ reads it

- **Status:** accepted; amends the 16-bit gray refusal of
  [ADR-0154](0154-tether-reads-avi-with-its-own-reader-and-only-uncompressed-8-bit-gray.md), whose
  other decisions govern unchanged
- **Date:** 2026-11-28
- **Deciders:** bioedca (Decision Desk card `decide-1500`, 2026-11-27 15:17Z, option "16-bit gray,
  uncompressed only"; for the row order, card `decide-1500-rows`, 2026-11-28 18:32Z, option "Follow
  ImageJ (bottom-up, 4-byte padded rows)", with no Fiji check required; recorded on #1500)
- **PRD anchor:** §7.1 FR-EXTRACT, Appendix A (input formats), FR-WORKFLOW-8
- **Milestone:** M20
- **Issue:** [#1500](https://github.com/bioedca/tether/issues/1500)
- **Builds on:** [ADR-0154](0154-tether-reads-avi-with-its-own-reader-and-only-uncompressed-8-bit-gray.md)

## Context and problem statement

ADR-0154 reads AVI only as uncompressed 8-bit gray. PRD Appendix A reads "AVI, lossless files
only", and a 16-bit acquisition saved as AVI is refused although no value in it was lost. The
maintainer chose the forms that Tether adds on #1500: **uncompressed 16-bit gray, in addition to
8-bit gray**. FFV1 and every other codec, lossless or lossy, stay refused, so no decoder and no
package enters the base lock.

16-bit gray has no layout in the AVI or `BITMAPINFOHEADER` references. A 16-bit `BI_RGB` DIB is
RGB 5-5-5 color by definition, so a 16-bit gray AVI is named by a FourCC. Which FourCCs, with
which byte order, row order and row padding, does Tether read?

## Decision drivers

- **Refuse rather than guess** (PRD Appendix A, ADR-0154). A layout that a reader could take two
  ways is a picture shown upside down without any error.
- **Agree with the reader that lab users open the same file in.** ImageJ/Fiji is that reader.
- **No new package and no lock change** (the maintainer's decision).
- **Every value as stored.** A 16-bit pixel is not scaled, shifted or clipped.

## What the sources say (retrieved 2026-11-28)

- **ImageJ `AVI_Reader`** (GitHub `imagej/ImageJ`, `master`, `ij/plugin/AVI_Reader.java`, whose
  latest change entry is 2017-04-21) reads two FourCCs as 16-bit uncompressed gray:
  `NO_COMPRESSION_Y16 = 0x20363159` (`'Y16 '`, "a name for 16-bit uncompressed grayscale") and
  `NO_COMPRESSION_MIL = 0x204c494d` (`'MIL '`, Matrox Imaging Library). Its `unpackShort` takes the
  low byte first (little-endian). Its row stride is `((biWidth * biBitCount + 31) / 32) * 4`, so
  each row is padded to 4 bytes. The `Y16`/`MIL` case does not set `dataTopDown`, which defaults
  to false, and the sign of `biHeight` is dropped for every format. So **ImageJ reads these rows
  bottom-up whatever the sign of the height.** In the same reader the 8-bit `Y800`, `Y8` and
  `GREY` case sets `dataTopDown = true`. ImageJ reads a 16-bit `BI_RGB` DIB as neither gray nor
  color: it refuses it ("Unsupported: 16 bits/pixel").
- **ImageJ `AVI_Writer`** (`ij/plugin/filter/AVI_Writer.java`, `master`) writes no 16-bit AVI:
  "16-bit and 32-bit (float) images are converted to 8-bit".
- **Linux V4L2** defines `V4L2_PIX_FMT_Y16` (`'Y16 '`) as 16-bit gray with the least significant
  byte first, and notes that the precision may be less than 16 bits (kernel documentation,
  `pixfmt-y16`). That is a camera buffer format, not an AVI layout.
- **FFmpeg 6.1.1** (Ubuntu `6.1.1-3ubuntu5`, run here): asked for `rawvideo` `gray16le` in AVI,
  it warns "gray16le rawvideo cannot be written to avi, output file will be unreadable" and writes
  a 16-bit `BI_RGB` DIB that its own `ffprobe` reports as `rgb555le`. Given an AVI whose
  `biCompression` is `Y16`, `MIL` or FFmpeg's NUT tag `Y1\0\x10`, it reports the codec and the
  pixel format as unknown. FFmpeg therefore neither writes nor reads a 16-bit gray AVI.

## Considered options

1. **`Y16` and `MIL`, little-endian, rows bottom-up and padded to 4 bytes, as ImageJ reads them,
   and a negative height refused** (chosen; the maintainer chose the ImageJ row order on card
   `decide-1500-rows`, 2026-11-28, over options 2 and the other choices on that card: the ImageJ
   order with a Fiji check, and refusing 16-bit gray for now).
2. **`Y16` and `MIL`, top-down and unpadded**, the rule for FourCC formats that Tether already
   applies to `Y800` (ADR-0154). Every frame of a file that ImageJ shows the right way up would
   be shown upside down to the ImageJ user, and the other way round.
3. **The DIB rule: bottom-up for a positive height and top-down for a negative one.** This
   agrees with ImageJ only for a positive height. With a negative height the file says top-down
   and ImageJ reads it bottom-up, so one of the two readers is wrong without either saying so.
4. **Read a 16-bit `BI_RGB` DIB as gray.** It is RGB 5-5-5 color by the DIB definition, and that
   is what FFmpeg writes for `gray16le`. Reading it as gray would make one file mean two
   pictures.

## Decision outcome

Chosen option: **1**.

- A video stream whose `biCompression` is `Y16` or `MIL` (any letter case) with `biBitCount` 16
  is read as 16-bit gray. Each pixel is the little-endian 16-bit value, and the reader's
  `pixel_type` is `'<u2'`. Rows are stored bottom-up and each is padded to a multiple of 4 bytes.
  The frame chunk must hold exactly `stride x height` bytes, so a writer that stored the rows
  unpadded is refused by its frame size rather than read skewed.
- A **negative height** under these FourCCs is refused. It declares top-down rows, which ImageJ
  reads bottom-up, and Tether will not choose between them.
- `Y16`/`MIL` with any other bit count is refused ("labels N-bit pixels as Y16").
- A 16-bit `BI_RGB` DIB stays refused as color (`InvalidPixelError`). FFmpeg's `gray16le`
  output is such a file, and it is committed as a refusal fixture.
- FFmpeg's NUT tag `Y1\0\x10` is not added: no AVI writer that we found uses it, and FFmpeg does
  not read it from an AVI either. It stays an unknown codec.
- Values are never scaled. A 12-bit camera that stores its counts in 16-bit words gives those
  counts, as for TIFF.
- Everything else in ADR-0154 is unchanged: one video stream, file order, OpenDML parts, every
  refusal, and metadata that is all `unknown`.

### The test files

- `tests/fixtures/avi/gray_y16_37x23x8.avi`, written by `tests/_avi_synth.py`: `Y16`, 8 frames of
  37 x 23 over the full 0..65535 range, rows of 74 bytes padded to 76. Its reference TIFF is the
  seeded frames themselves (`uint16`, tifffile 2026.6.1), **not** a second reader's decode: no
  second reader here decodes a 16-bit gray AVI. To keep the check from resting only on Tether's
  writer agreeing with Tether's reader, a test also reads the file's bytes without the adapter
  and checks them against ImageJ's layout (little-endian, first stored row the bottom one,
  2 bytes of padding a row). A read of the committed file in Fiji would give an independent
  reader's check; it has not been run, and the maintainer did not require it (`decide-1500-rows`).
- `tests/fixtures/avi/gray16le_rgb555.avi`, written by FFmpeg 6.1.1 from `gray16le`: refused as
  16-bit color.

### Consequences

- Good: a 16-bit gray AVI in the layout that ImageJ reads opens with its full range, and Tether
  shows the picture that Fiji shows.
- Good: no new package and no lock change.
- Bad / trade-off: a 16-bit gray AVI from a writer that stores `Y16` rows top-down, as a V4L2
  buffer is laid out, opens upside down in Tether and in ImageJ alike. No header field tells the
  two apart. A writer that also stores them unpadded is refused by its frame size whenever the
  width is odd.
- Bad / trade-off: the 16-bit reading is checked against ImageJ's source code and not against a
  second decoder, because none runs here.
- Bad / trade-off: FFV1, HuffYUV and the other lossless codecs stay refused (the maintainer's
  decision). The user exports the movie again without compression, or to TIFF.

## More information

- `src/tether/io/avi.py`, `tests/test_movie_avi.py`, `tests/_avi_synth.py`,
  `scripts/make_avi_fixtures.py`; `tests/fixtures/PROVENANCE.md` has the files, the tools and
  their versions.
- [Movie containers](../reference/movie-containers.md#avi) is the user reference.
