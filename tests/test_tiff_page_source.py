# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A TIFF that cannot be mapped is read page by page, whole or not at all (ADR-0186).

[`TiffPageSource`][tether.io.movie.TiffPageSource] reads the original of a conversion, and
[`Conversion`][tether.io.movie.Conversion] is what the copy says about it (#1502).
"""

from __future__ import annotations

import logging
import zlib
from pathlib import Path

import numpy as np
import pytest

tifffile = pytest.importorskip("tifffile")
pytest.importorskip("imagecodecs")

from tether.io.adapters import InvalidPixelError, LossyCodecError  # noqa: E402
from tether.io.movie import Conversion, MovieReader, TiffPageSource  # noqa: E402

_SHAPE = (9, 20, 24)
_RECORD = Conversion(
    original_name="raw µ.nd2",
    original_size=12,
    original_sha256="ab" * 32,
    original_adapter="ND2",
    recipe='{"step": "convert"}',
    frame_time=0.1,
    pixel_size_um=0.11,
)


def _frames(dtype: str = "<u2") -> np.ndarray:
    frames = np.random.default_rng(1502).integers(0, 255, _SHAPE, dtype=np.uint8)
    return frames.astype(np.dtype(dtype).newbyteorder("=")) * (1 if dtype[1] == "u" else -1)


def _movie(path: Path, frames: np.ndarray, **options: object) -> Path:
    settings = {"compression": "zlib", "photometric": "minisblack", "metadata": None} | options
    tifffile.imwrite(path, frames, **settings)
    return path


@pytest.mark.parametrize(
    "options",
    [
        {"compression": "zlib"},
        {"compression": "lzw", "predictor": True},
        {"compression": "zstd"},
        {"tile": (16, 16)},
        {"tile": (16, 16), "compression": None},
        {"rowsperstrip": 7},
        {"bigtiff": True},
    ],
    ids=["zlib", "lzw-predictor", "zstd", "tiled-zlib", "tiled-raw", "strips", "bigtiff"],
)
@pytest.mark.parametrize("dtype", ["<u2", ">u2", "|u1", "<i2", "<f4"])
def test_each_lossless_layout_reads_bit_for_bit(
    tmp_path: Path, dtype: str, options: dict[str, object]
) -> None:
    frames = _frames(dtype)
    byteorder = ">" if dtype[0] == ">" else "<"
    path = _movie(tmp_path / "raw.tif", frames, byteorder=byteorder, **options)
    with pytest.raises(ValueError, match="not memory-mappable"):
        MovieReader(path)
    with TiffPageSource(path) as source:
        assert (source.shape, source.n_frames, source.pixel_type) == (_SHAPE, 9, dtype)
        got = [source.read_frames(0, 4), source.read_frames(4, 9)]
        with pytest.raises(IndexError, match="not inside"):
            source.read_frames(4, 10)
    assert [part.dtype.str for part in got] == [dtype, dtype]
    assert b"".join(part.tobytes() for part in got) == frames.astype(dtype).tobytes()
    with pytest.raises(ValueError, match="is closed"):
        source.read_frames(0, 1)


def test_the_frame_time_and_the_pixel_size_are_the_files(tmp_path: Path) -> None:
    resolution = (1 / 0.11, 1 / 0.11)
    tags = {"axes": "TYX", "finterval": 0.1, "unit": "um"}
    path = tmp_path / "raw.tif"
    for compression in (None, "zlib"):
        tifffile.imwrite(
            path,
            _frames(),
            imagej=True,
            compression=compression,
            resolution=resolution,
            metadata=tags,
        )
        with (MovieReader if compression is None else TiffPageSource)(path) as source:
            assert source.metadata.frame_time.value == pytest.approx(0.1)
            assert source.metadata.pixel_size.value == pytest.approx(0.11)


@pytest.mark.parametrize("codec", ["jpeg", "jpeg2000", "webp"])
def test_a_codec_that_can_be_lossy_is_refused_on_any_page(tmp_path: Path, codec: str) -> None:
    frames = _frames("|u1")
    color = {"photometric": "rgb"} if codec == "webp" else {}
    lossy = np.repeat(frames[..., None], 3, axis=-1) if color else frames
    path = _movie(tmp_path / "raw.tif", lossy, compression=codec, **color)
    with pytest.raises(LossyCodecError, match="can be lossy"):
        TiffPageSource(path)
    if color:
        return
    with tifffile.TiffWriter(path) as tif:
        for frame, compression in ((frames[0], "zlib"), (frames[1], codec)):
            tif.write(frame, compression=compression, photometric="minisblack", metadata=None)
    with pytest.raises(ValueError, match=r"can be lossy|image series"):
        TiffPageSource(path)


def test_a_file_that_is_not_one_movie_is_refused(tmp_path: Path) -> None:
    path, frames = tmp_path / "raw.tif", _frames("|u1")
    _movie(path, np.repeat(frames[..., None], 3, axis=-1), photometric="rgb")
    with pytest.raises(InvalidPixelError):
        TiffPageSource(path)
    _movie(path, frames[0])
    with pytest.raises(ValueError, match="expected a 3-D movie"):
        TiffPageSource(path)
    _movie(path, frames.reshape(3, 3, 20, 24), metadata={"axes": "TCYX"}, ome=True)
    with pytest.raises(ValueError, match="expected a 3-D movie"):
        TiffPageSource(path)
    with tifffile.TiffWriter(path) as tif:
        for frame in (frames[0], frames[1, :10]):
            tif.write(frame, compression="zlib", photometric="minisblack", metadata=None)
    with pytest.raises(ValueError, match="image series"):
        TiffPageSource(path)


@pytest.mark.parametrize("compression", ["zlib", None])
def test_a_frame_that_is_not_whole_is_refused(tmp_path: Path, compression: str | None) -> None:
    path = _movie(tmp_path / "raw.tif", _frames(), compression=compression, tile=(16, 16))
    with tifffile.TiffFile(path) as tif:
        place = tif.pages[4].tags["TileOffsets"].valueoffset
        offset, size = tif.pages[8].dataoffsets[0], tif.pages[8].databytecounts[0]
    whole = path.read_bytes()
    path.write_bytes(whole[:place] + bytes(4) + whole[place + 4 :])  # a tile with no place
    with pytest.raises(ValueError, match="frame 4 are not in the file"):
        TiffPageSource(path)
    path.write_bytes(whole[: offset + 1])  # an incomplete copy
    with pytest.raises(ValueError):  # noqa: PT011 - the cut can also take a page directory
        TiffPageSource(path)
    if compression:
        path.write_bytes(whole[:offset] + b"\xff" * size + whole[offset + size :])
        with TiffPageSource(path) as source:
            source.read_frames(0, 8)
            with pytest.raises(ValueError, match="frame 8 cannot be decoded"):
                source.read_frames(8, 9)


@pytest.mark.parametrize("compression", ["zlib", None])
@pytest.mark.parametrize(
    "layout", [{"tile": (16, 16)}, {"rowsperstrip": 5}], ids=["tiles", "strips"]
)
def test_a_page_that_lists_too_few_pieces_is_refused(
    tmp_path: Path, compression: str | None, layout: dict[str, object]
) -> None:
    """The decoder fills a tile or strip that the page does not list with zeros."""
    path = _movie(tmp_path / "raw.tif", _frames(), compression=compression, **layout)
    names = (
        ("TileOffsets", "TileByteCounts")
        if "tile" in layout
        else ("StripOffsets", "StripByteCounts")
    )
    whole = path.read_bytes()
    for pages, problem in ((range(9), "frame 0 are not in the file"), ([4], "do not agree")):
        with tifffile.TiffFile(path) as tif:
            tags = [tif.pages.get(n, aspage=True).tags[name] for n in pages for name in names]
        data = bytearray(whole)
        for tag in tags:  # the count of values is 4 bytes into an entry of the page directory
            count = slice(tag.offset + 4, tag.offset + 8)
            assert int.from_bytes(data[count], "little") == tag.count > 3
            # Three stay, because two short values would be read from the entry itself.
            data[count] = (3).to_bytes(4, "little")
        damaged = tmp_path / "damaged.tif"
        damaged.write_bytes(data)
        with pytest.raises(ValueError, match=problem):
            TiffPageSource(damaged)


def test_a_file_that_ends_before_its_last_page_is_refused(tmp_path: Path) -> None:
    """The reader of the pages stops at the end of the file, so the movie only looks shorter."""
    path, frames = tmp_path / "raw.tif", _frames()
    with tifffile.TiffWriter(path) as tif:
        for frame in frames:
            tif.write(frame, compression="zlib", photometric="minisblack", metadata=None)
    with tifffile.TiffFile(path) as tif:
        last = tif.pages[8].offset
        assert last > tif.pages[7].dataoffsets[0]
    with TiffPageSource(path) as source:
        assert source.n_frames == 9
    path.write_bytes(path.read_bytes()[:last])
    with tifffile.TiffFile(path) as tif:
        assert len(tif.pages) == 8
    with pytest.raises(ValueError, match="ends before its last page"):
        TiffPageSource(path)


@pytest.mark.parametrize("layout", [{"tile": (16, 16)}, {}], ids=["tiles", "strip"])
def test_a_piece_that_decodes_to_too_few_pixels_is_refused(
    tmp_path: Path, layout: dict[str, object]
) -> None:
    path = _movie(tmp_path / "raw.tif", _frames(), **layout)
    with tifffile.TiffFile(path) as tif:
        offset, size = tif.pages[4].dataoffsets[0], tif.pages[4].databytecounts[0]
    short = zlib.compress(bytes(100))
    assert len(short) < size
    data = bytearray(path.read_bytes())
    data[offset : offset + len(short)] = short
    path.write_bytes(data)
    with TiffPageSource(path) as source:
        source.read_frames(0, 4)
        with pytest.raises(ValueError, match="frame 4 cannot be decoded"):
            source.read_frames(4, 5)


def test_an_error_that_the_decoder_only_logs_is_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From 2026.11.12 on, tifffile fills a short strip or tile, and logs an error."""
    asarray = tifffile.TiffPage.asarray

    def padded(page: tifffile.TiffPage, **options: object) -> np.ndarray:
        logging.getLogger("tifffile").error("truncated strip padded")
        return asarray(page, **options)

    with TiffPageSource(_movie(tmp_path / "raw.tif", _frames())) as source:
        source.read_frames(0, 1)
        monkeypatch.setattr(tifffile.TiffPage, "asarray", padded)
        with pytest.raises(ValueError, match="frame 0 cannot be decoded: truncated strip padded"):
            source.read_frames(0, 1)


@pytest.mark.parametrize("axes", ["CYX", "ZYX"])
def test_channels_and_focal_planes_are_not_frames(tmp_path: Path, axes: str) -> None:
    path = _movie(tmp_path / "raw.tif", _frames(), metadata={"axes": axes}, ome=True)
    with pytest.raises(ValueError, match="not time points"):
        TiffPageSource(path)
    # ImageJ counts the frames of a plain movie as slices, so there it says nothing.
    _movie(path, _frames(), metadata={"axes": axes}, imagej=True)
    with TiffPageSource(path) as source:
        assert source.n_frames == 9


@pytest.mark.parametrize(
    ("tags", "frame_time", "pixel_size"),
    [
        ({"TimeIncrement": 0.1, "PhysicalSizeX": 0.11, "PhysicalSizeY": 0.11}, 0.1, 0.11),
        (
            {
                "TimeIncrement": 100,
                "TimeIncrementUnit": "ms",
                "PhysicalSizeX": 110,
                "PhysicalSizeXUnit": "nm",
                "PhysicalSizeY": 0.11,
                "PhysicalSizeYUnit": "\u00b5m",
            },
            0.1,
            0.11,
        ),
        ({"PhysicalSizeX": 0.11, "PhysicalSizeY": 0.22}, None, None),
        ({"TimeIncrement": 5, "TimeIncrementUnit": "d", "PhysicalSizeX": 0.11}, None, None),
    ],
    ids=["default-units", "other-units", "not-square", "unknown-unit"],
)
def test_the_scales_of_an_ome_tiff_are_kept(
    tmp_path: Path, tags: dict[str, object], frame_time: float | None, pixel_size: float | None
) -> None:
    path = _movie(tmp_path / "raw.tif", _frames(), metadata={"axes": "TYX"} | tags, ome=True)
    with TiffPageSource(path) as source:
        got = source.metadata
    for value, expected in ((got.frame_time, frame_time), (got.pixel_size, pixel_size)):
        assert value.value == (None if expected is None else pytest.approx(expected))


def _copy(path: Path, description: str) -> Path:
    return _movie(path, _frames(), compression=None, description=description)


def test_a_copy_gives_its_record_back(tmp_path: Path) -> None:
    with MovieReader(_copy(tmp_path / "copy.tif", _RECORD.to_description())) as reader:
        assert reader.conversion == _RECORD
        assert (reader.frame_time, reader.pixel_size_um) == (0.1, 0.11)
    with MovieReader(_copy(tmp_path / "plain.tif", "a movie")) as reader:
        assert reader.conversion is None


def test_a_record_that_cannot_be_read_is_refused(tmp_path: Path) -> None:
    text = _RECORD.to_description()
    for changed, match in [
        (text.replace('"version": 1}', '"version": 2}'), "use a newer Tether"),
        (text.replace('"original_size"', '"original_sizes"'), "damaged"),
        (text.replace('"original_size": 12', '"original_size": -1'), "damaged"),
        (text.replace('"frame_time": 0.1', '"frame_time": NaN'), "damaged"),
        (text.replace("raw", "folder/raw"), "no folder"),
        (text.replace("abab", "ABAB"), "lower-case SHA-256"),
        (text[:-4], "damaged"),
    ]:
        assert changed != text
        with pytest.raises(ValueError, match=match):
            MovieReader(_copy(tmp_path / "copy.tif", changed))


def test_a_copy_that_was_compressed_again_is_not_an_original(tmp_path: Path) -> None:
    path = _movie(tmp_path / "packed.tif", _frames(), description=_RECORD.to_description())
    with pytest.raises(ValueError, match="itself a converted copy of raw"):
        TiffPageSource(path)
