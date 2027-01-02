# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lazy, memory-mapped reader for the big-endian TIRF movie TIFF (PRD §5.2, App A).

The reference acquisitions are multi-page TIFFs — 512×512, 16-bit **big-endian**
(byteorder ``>``), uint16, ~1700 frames, ≈0.9 GB uncompressed (PRD Appendix A).
[`MovieReader`][] backs frame access with a `numpy.memmap`, so a single
frame is an O(1) slice into the OS page cache and the whole movie **never
materializes in RAM** — the ``trace → movie`` leg of the round-trip is a
``memmap`` seek + slice (PRD §5.2).

Big-endian is preserved end to end: ``tifffile.memmap`` maps the file with its
on-disk ``>u2`` dtype, so frame values read correctly with **no eager
byte-swap** (which would defeat the O(1) map). Frames are returned in on-disk
byte order; downstream math that wants native order converts per frame. The
[`MovieReader.byteorder`][] property surfaces the on-disk order so callers can
decide.

Only uncompressed, contiguous movies are memory-mappable (the reference format,
Appendix A); a compressed or tiled TIFF raises a clear `ValueError` rather
than silently loading the stack. A codec that can be lossy (JPEG and its kin) is refused
with [`tether.io.adapters.LossyCodecError`][], which names the codec, and a pixel
that is not one real intensity sample (RGB, a palette index, a complex number)
with [`tether.io.adapters.InvalidPixelError`][]; both are `ValueError`s.

A TIFF that the map cannot serve, because its frames are compressed without loss or are
in separate pieces, can be converted (the convert step, ADR-0186). The converted copy is a
TIFF that this reader maps, and it names its original in a [`Conversion`][] record.
[`TiffPageSource`][] reads the original for that step, one page at a time.

This reader is the first adapter of the movie registry ([`TIFF_ADAPTER`][],
[`tether.io.adapters`][]): it satisfies [`tether.io.adapters.MovieSource`][], and
[`open_movie`][] reaches it through [`tether.io.adapters.select_adapter`][], so a
file that is not a TIFF is refused with the list of containers Tether reads.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import re
import struct
import threading
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import tifffile

from tether.io.adapters import (
    InvalidPixelError,
    LossyCodecError,
    MetadataValue,
    MovieAdapter,
    MovieMetadata,
    UnsupportedContainerError,
    open_movie_source,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from os import PathLike
    from types import TracebackType

__all__ = [
    "CONVERSION_VERSION",
    "EXTRACTED_CONTAINERS",
    "TIFF_ADAPTER",
    "Conversion",
    "MovieReader",
    "TiffPageSource",
    "open_movie",
]

# TIFF compression schemes that can discard information. Conversion cannot recover
# values that a lossy stream lost, and the Compression tag does not say whether a
# given stream used a lossless mode (JPEG 2000, JPEG XL, WebP and LERC all have
# one), so the reader refuses each of them by name rather than guess, and rather
# than with the generic "not memory-mappable" message.
_LOSSY_COMPRESSION = frozenset(
    {
        "OJPEG",
        "JPEG",
        "JPEG_99",
        "ALT_JPEG",
        "JPEG_LOSSY",
        "JPEGXR",
        "JPEGXR_NDPI",
        "JPEG2000",
        "JPEG_2000_LOSSY",
        "APERIO_JP2000_YCBC",
        "APERIO_JP2000_RGB",
        "JPEGXL",
        "JPEGXL_DNG",
        "WEBP",
        "WEBP_DEPRECATED",
        "LERC",
    }
)

# Pixel kinds that are one real intensity sample: unsigned, signed and float.
_VALID_PIXEL_KINDS = frozenset("uif")

# What tifffile calls an axis of time points, or of pages that the file gives no name.
_FRAME_AXES = frozenset("TIQ")

# The OME units of a frame time and of a pixel size, in seconds and in micrometres.
_OME_TIMES_S = {"ns": 1e-9, "\u00b5s": 1e-6, "ms": 1e-3, "s": 1.0, "min": 60.0, "h": 3600.0}
_OME_LENGTHS_UM = {"pm": 1e-6, "nm": 1e-3, "\u00b5m": 1.0, "mm": 1e3, "cm": 1e4, "m": 1e6}

_TIFF_MAGIC = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")

#: The first bytes of the ImageDescription of a converted movie (ADR-0186).
_CONVERSION_START = '{"tether_conversion":'

CONVERSION_VERSION = 1
"""The version of the [`Conversion`][] record that this Tether writes and reads."""


@dataclasses.dataclass(frozen=True)
class Conversion:
    """What a converted movie says about its original (ADR-0186).

    The convert step writes it into the ImageDescription tag of the TIFF it makes, and an
    extraction of that TIFF stores it in the source registry.
    ``original_name`` is a file name with no folder, because the file can be published.
    ``original_size`` and ``original_sha256`` are the original's bytes, and
    ``original_adapter`` the reader that read it. ``recipe`` is the conversion and its
    parameters, as the registry stores them. ``frame_time`` (seconds) and
    ``pixel_size_um`` are the values the original's file records, or ``None``.
    """

    original_name: str
    original_size: int
    original_sha256: str
    original_adapter: str
    recipe: str
    frame_time: float | None = None
    pixel_size_um: float | None = None

    def __post_init__(self) -> None:
        """Refuse a record that does not name one file by its name, size and checksum."""
        name = self.original_name
        if not isinstance(name, str) or not name.strip(". ") or re.search(r"[/\\\x00]", name):
            raise ValueError(f"original_name must be a file name with no folder, not {name!r}")
        if type(self.original_size) is not int or self.original_size < 0:
            raise ValueError(f"original_size must be a number of bytes, not {self.original_size!r}")
        if not re.fullmatch(r"[0-9a-f]{64}", str(self.original_sha256)):
            raise ValueError("original_sha256 must be a lower-case SHA-256")
        if not isinstance(self.original_adapter, str):
            raise ValueError("original_adapter must be a text")
        if not isinstance(self.recipe, str) or not self.recipe:
            raise ValueError("recipe must be a text that is not empty")
        for field in ("frame_time", "pixel_size_um"):
            value = getattr(self, field)
            if value is not None and not (
                type(value) is float and math.isfinite(value) and value > 0
            ):
                raise ValueError(f"{field} must be a finite number above zero, not {value!r}")

    def to_description(self) -> str:
        """Return the ImageDescription text: one line of ASCII JSON."""
        record = {"version": CONVERSION_VERSION, **dataclasses.asdict(self)}
        return _CONVERSION_START + json.dumps(record, sort_keys=True) + "}"

    @classmethod
    def from_description(cls, text: str) -> Conversion | None:
        """Read the record from an ImageDescription; ``None`` when the text is not one.

        Raises `ValueError` for a record that is damaged or that a newer Tether wrote.
        """
        if not text.startswith(_CONVERSION_START):
            return None
        try:
            record = json.loads(text)["tether_conversion"]
            version = record.pop("version")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ValueError("the record of its conversion is damaged") from exc
        if version != CONVERSION_VERSION:
            raise ValueError(
                f"the record of its conversion is version {version!r}, and this Tether reads "
                f"version {CONVERSION_VERSION}; use a newer Tether"
            )
        try:
            return cls(**record)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"the record of its conversion is damaged: {exc}") from exc


class MovieReader:
    """Lazy, memory-mapped reader for a multi-page TIRF movie TIFF.

    Open with [`open_movie`][] (or directly) and read frames with
    [`frame`][]; the backing `numpy.memmap` is exposed as [`data`][]
    for advanced lazy slicing. Use as a context manager (or call [`close`][])
    to drop the reader's reference to the map once done; the OS reclaims it when
    no frame views remain (see [`close`][]).

    Frames are returned as ``(height, width)`` views in the movie's on-disk byte
    order ([`byteorder`][]); reads are O(1) and never copy the whole stack.
    """

    def __init__(self, path: str | PathLike[str]) -> None:
        self._path = Path(path)
        # Read geometry / byte order / frame time once from the TIFF directory,
        # then release that handle; lazy frame access uses a separate memmap.
        with tifffile.TiffFile(self._path) as tif:
            _check_pixels(self._path, tif.pages[0])
            series = tif.series[0]
            shape = tuple(int(x) for x in series.shape)
            if len(shape) != 3:
                raise ValueError(
                    f"{self._path}: expected a 3-D movie (frames, height, width), "
                    f"got shape {shape} (axes {series.axes!r})."
                )
            self._shape: tuple[int, int, int] = shape  # type: ignore[assignment]
            # ``tif.byteorder`` is the authoritative on-disk order ('<' or '>');
            # ``series.dtype`` is reported in *native* order, so it cannot be used
            # for the on-disk dtype.
            self._byteorder = ">" if tif.byteorder == ">" else "<"
            self._conversion = _read_conversion(self._path, tif)
            if self._conversion is None:
                self._frame_time = _read_frame_time(tif)
                self._pixel_size_um = _read_pixel_size_um(tif)
            else:
                self._frame_time = self._conversion.frame_time
                self._pixel_size_um = self._conversion.pixel_size_um
        if series.dtype.kind not in _VALID_PIXEL_KINDS:
            raise InvalidPixelError(
                f"{self._path}: pixel type {series.dtype} is not a real intensity "
                "(a movie pixel must be an unsigned or signed integer, or a float)."
            )
        try:
            self._data: np.memmap = tifffile.memmap(self._path, mode="r")
        except (ValueError, MemoryError) as exc:
            raise ValueError(
                f"{self._path} is not memory-mappable; the lazy reader needs an "
                "uncompressed, contiguous TIFF (the reference movie format, PRD "
                "Appendix A)."
            ) from exc
        # Defensive parity check: the memmap is laid out from the series geometry,
        # so a disagreement means tifffile mapped a different shape than it
        # reported (e.g. a malformed / non-contiguous file it failed to reject) —
        # serving frames from it would silently return wrong data.
        if self._data.shape != self._shape:
            raise ValueError(
                f"{self._path}: memory-map shape {self._data.shape} does not match "
                f"the TIFF series geometry {self._shape}; refusing to serve frames."
            )
        # Take the dtype from the map itself so it carries the true on-disk byte
        # order ('>u2' for the reference movie) and matches every frame view.
        self._dtype = self._data.dtype
        self._closed = False

    # --- geometry & metadata -------------------------------------------------

    @property
    def path(self) -> Path:
        """The movie's filesystem path."""
        return self._path

    @property
    def shape(self) -> tuple[int, int, int]:
        """``(n_frames, height, width)``."""
        return self._shape

    @property
    def n_frames(self) -> int:
        """Number of frames (pages) in the movie."""
        return self._shape[0]

    @property
    def height(self) -> int:
        """Frame height in pixels."""
        return self._shape[1]

    @property
    def width(self) -> int:
        """Frame width in pixels."""
        return self._shape[2]

    @property
    def dtype(self) -> np.dtype:
        """On-disk pixel dtype (e.g. big-endian ``>u2`` for the reference movie)."""
        return self._dtype

    @property
    def pixel_type(self) -> str:
        """The on-disk pixel type as a NumPy dtype string (``'>u2'`` for the reference movie)."""
        return self._dtype.str

    @property
    def metadata(self) -> MovieMetadata:
        """The acquisition metadata, each value with its origin.

        The frame time is read from the ImageJ ``finterval`` tag ([`frame_time`][])
        and the pixel size from the ImageJ resolution ([`pixel_size_um`][]). A converted
        movie gives both from its record ([`conversion`][]). Each is ``"unknown"`` without
        it. This adapter reads no channel names, so those are ``"unknown"``.
        """
        ft, px = self._frame_time, self._pixel_size_um
        return MovieMetadata(
            frame_time=MetadataValue.from_file(ft) if ft is not None else MetadataValue.unknown(),
            pixel_size=MetadataValue.from_file(px) if px is not None else MetadataValue.unknown(),
        )

    @property
    def byteorder(self) -> str:
        """On-disk byte order: ``'>'`` (big-endian) or ``'<'`` (little-endian)."""
        return self._byteorder

    @property
    def frame_time(self) -> float | None:
        """Seconds per frame if the TIFF declares it (ImageJ ``finterval``), else None.

        The reference movies carry no frame-time tag, and no shipped importer
        supplies one either: the ``.tdat``/``.mat`` decode reads no ``FrameTime``
        ([`tether.io.tdat`][], [`tether.io.deeplasi`][]). This tag is therefore the
        only source ``/movies.frame_time`` has: a store built from those legacy files
        still reads the value off the raw movie TIFF the reconstruction points at, so
        it carries a real interval whenever that TIFF declares a finite, positive
        ``finterval``. Anything else — no tag, or a value that is unparseable,
        non-finite or non-positive — is rejected by `_read_frame_time` and
        collapses to the ``0.0`` "unknown" default.
        """
        return self._frame_time

    @property
    def pixel_size_um(self) -> float | None:
        """Micrometres per pixel if the TIFF declares it (ImageJ resolution), else None.

        Read from the first page's ``XResolution``/``YResolution`` (pixels per unit)
        when the ImageJ ``unit`` is micrometres and the pixels are square; any other
        unit, a non-square or non-positive resolution, absent tags, the ``1/1``
        placeholder, or no ImageJ metadata gives ``None`` (a default resolution is not
        a pixel size).
        """
        return self._pixel_size_um

    @property
    def conversion(self) -> Conversion | None:
        """What the file says about its original when the convert step made it (ADR-0186).

        ``None`` for any other TIFF. The frame time and the pixel size of a converted movie
        are the ones its original's file records, kept in this record.
        """
        return self._conversion

    @property
    def data(self) -> np.memmap:
        """The lazy ``(n_frames, H, W)`` memory map backing the movie.

        Slicing it (``reader.data[10:20]``) reads only the touched bytes; it
        never copies the full stack into RAM.
        """
        self._check_open()
        return self._data

    # --- frame access --------------------------------------------------------

    def frame(self, index: int) -> np.ndarray:
        """Return frame ``index`` as a ``(height, width)`` view — O(1), no copy.

        Supports negative indices (numpy convention). The returned array shares
        memory with [`data`][] and stays in the movie's on-disk byte order.
        """
        self._check_open()
        n = self._shape[0]
        if not -n <= index < n:
            raise IndexError(f"frame {index} out of range for a {n}-frame movie")
        return self._data[index]

    def read_frames(self, start: int, stop: int) -> np.ndarray:
        """Return frames ``start`` to ``stop - 1`` as a ``(stop - start, H, W)`` view.

        The result is a slice of [`data`][], so only the touched bytes are read and
        nothing is copied. ``0 <= start <= stop <= n_frames`` is required; there are
        no negative indices here, so an off-by-one cannot wrap to the movie's end.
        """
        self._check_open()
        n = self._shape[0]
        if not 0 <= start <= stop <= n:
            raise IndexError(
                f"frame range [{start}, {stop}) is not inside a {n}-frame movie "
                "(need 0 <= start <= stop <= n_frames)"
            )
        return self._data[start:stop]

    def __len__(self) -> int:
        return self._shape[0]

    def __iter__(self) -> Iterator[np.ndarray]:
        """Yield frames lazily, one O(1) memmap view at a time."""
        self._check_open()
        for i in range(self._shape[0]):
            yield self._data[i]

    # --- lifecycle -----------------------------------------------------------

    def close(self) -> None:
        """Release our reference to the memory map (idempotent).

        Drops the reader's strong reference rather than force-closing the
        underlying ``mmap``: a frame returned by [`frame`][] is a *view* into
        the map, and closing the map out from under a live view is a
        use-after-free (garbage reads or a crash on Windows). The OS map is
        reclaimed once the reader and any outstanding frame views are gone.
        """
        if not self._closed:
            self._closed = True
            self._data = None  # type: ignore[assignment]

    def __enter__(self) -> MovieReader:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _check_open(self) -> None:
        if self._closed:
            raise ValueError(f"MovieReader for {self._path} is closed")

    def __repr__(self) -> str:
        n, h, w = self._shape
        return (
            f"{type(self).__name__}({self._path.name!r}, frames={n}, "
            f"height={h}, width={w}, dtype={self._dtype.str!r})"
        )


class TiffPageSource:
    """A TIFF movie that cannot be mapped, read one page at a time for the convert step.

    The frames of such a file are compressed without loss, in tiles, or in separate strips.
    It is a [`tether.io.adapters.MovieSource`][], but no registered reader opens it:
    extraction reads the map of a converted copy (ADR-0186). Opening it decodes no frame
    and checks every page, so a file that would lose or invent a pixel is refused first:

    * a codec that can be lossy, or a pixel that is not one real intensity sample, on any
      page ([`tether.io.adapters.LossyCodecError`][], [`tether.io.adapters.InvalidPixelError`][]);
    * more than one image series, a page in another file, pages that are not all of one
      size and pixel type, or pages that the file calls channels or focal planes;
    * a file that ends before its last page, because the frames after that place are lost;
    * a converted copy that another program stored in another form, because a second
      conversion would name the copy as the original;
    * a page whose stored pieces are missing or end after the end of the file. The decoder
      would fill those pixels with zeros.
    """

    def __init__(self, path: str | PathLike[str]) -> None:
        self._path = Path(path)
        self._tif: tifffile.TiffFile | None = tifffile.TiffFile(self._path)
        try:
            self._open(self._tif)
        except BaseException:
            self.close()
            raise

    def _open(self, tif: tifffile.TiffFile) -> None:
        first = tif.pages[0]
        _check_pixels(self._path, first)
        made = _read_conversion(self._path, tif)
        if made is not None:
            raise ValueError(
                f"{self._path}: this file is itself a converted copy of {made.original_name}, "
                "changed by another program; convert the original"
            )
        try:
            n_series = len(tif.series)
        except RuntimeError as exc:  # a page lists other pieces than the first page
            raise ValueError(
                f"{self._path}: the pages of the file do not agree ({exc}); it may be damaged"
            ) from exc
        if n_series != 1:
            raise ValueError(
                f"{self._path}: the file holds {n_series} image series (pages of more "
                "than one size, pixel type or codec), so it is not one movie"
            )
        series = tif.series[0]
        shape = tuple(int(x) for x in series.shape)
        if len(shape) != 3 or len(series.pages) != shape[0]:
            raise ValueError(
                f"{self._path}: expected a 3-D movie (frames, height, width) with one page for "
                f"each frame, got shape {shape} (axes {series.axes!r}) in {len(series.pages)} "
                "page(s)"
            )
        # ImageJ files are exempt: a plain movie is often saved there as slices or channels.
        if series.axes[0] not in _FRAME_AXES and not tif.is_imagej:
            raise ValueError(
                f"{self._path}: the file says that its pages are not time points (axes "
                f"{series.axes!r}, where C is channels and Z is focal planes), so it is not one "
                "movie"
            )
        if not _chain_ends(tif):
            raise ValueError(
                f"{self._path}: the file ends before its last page, so frames are missing; it "
                "may be an incomplete copy"
            )
        if series.dtype.kind not in _VALID_PIXEL_KINDS:
            raise InvalidPixelError(
                f"{self._path}: pixel type {series.dtype} is not a real intensity "
                "(a movie pixel must be an unsigned or signed integer, or a float)."
            )
        size = self._path.stat().st_size
        self._pages: list[tifffile.TiffPage] = []
        for number, entry in enumerate(series.pages):
            if entry is None or entry.parent is not tif:
                raise ValueError(
                    f"{self._path}: frame {number} is in another file (a multi-file OME-TIFF); "
                    "give one file that holds every frame"
                )
            # A page of a long movie is read as a copy of the first page's tags; read its own.
            page = tif.pages.get(entry.index, aspage=True)
            _check_pixels(self._path, page)
            if page.shape != shape[1:] or page.dtype != series.dtype:
                raise ValueError(
                    f"{self._path}: frame {number} is {page.shape} {page.dtype}, not "
                    f"{shape[1:]} {series.dtype}"
                )
            pieces = tuple(zip(page.dataoffsets, page.databytecounts, strict=False))
            raw = page.compression == 1 and page.bitspersample == page.dtype.itemsize * 8
            # The decoder would fill a tile or strip that the page does not list with zeros.
            if (
                len(pieces) < math.prod(page.chunked)
                or any(o <= 0 or n <= 0 or o + n > size for o, n in pieces)
                or (raw and sum(n for _o, n in pieces) < page.nbytes)
            ):
                raise ValueError(
                    f"{self._path}: some pixels of frame {number} are not in the file; it may "
                    "be an incomplete copy"
                )
            self._pages.append(page)
        self._shape: tuple[int, int, int] = shape  # type: ignore[assignment]
        order = ">" if tif.byteorder == ">" else "<"
        self._dtype = np.dtype(series.dtype).newbyteorder(order)
        frame_time, pixel_size = _read_frame_time(tif), _read_pixel_size_um(tif)
        if tif.is_ome:
            frame_time, pixel_size = _read_ome_scales(tif.ome_metadata)
        self._metadata = MovieMetadata(
            frame_time=_from_file(frame_time), pixel_size=_from_file(pixel_size)
        )

    @property
    def path(self) -> Path:
        """The movie's filesystem path."""
        return self._path

    @property
    def shape(self) -> tuple[int, int, int]:
        """``(n_frames, height, width)``."""
        return self._shape

    @property
    def n_frames(self) -> int:
        """The number of frames."""
        return self._shape[0]

    @property
    def pixel_type(self) -> str:
        """The on-disk pixel type as a NumPy dtype string, for example ``'>u2'``."""
        return self._dtype.str

    @property
    def metadata(self) -> MovieMetadata:
        """The frame time and the pixel size that the file's ImageJ or OME metadata records."""
        return self._metadata

    def read_frames(self, start: int, stop: int) -> np.ndarray:
        """Decode frames ``start`` to ``stop - 1``, in the movie's on-disk byte order.

        Raises `IndexError` for a range outside the movie, and `ValueError` for a frame that
        cannot be decoded whole.
        """
        if self._tif is None:
            raise ValueError(f"TiffPageSource for {self._path} is closed")
        if not 0 <= start <= stop <= self.n_frames:
            raise IndexError(
                f"frame range [{start}, {stop}) is not inside a {self.n_frames}-frame movie "
                "(need 0 <= start <= stop <= n_frames)"
            )
        frames = np.empty((stop - start, *self._shape[1:]), dtype=self._dtype)
        for i in range(start, stop):
            frames[i - start] = self._decode(i)
        return frames

    def _decode(self, number: int) -> np.ndarray:
        try:
            with _decoder_errors() as errors:
                # One worker, so that the decoder reports its errors in this thread.
                frame = self._pages[number].asarray(maxworkers=1)
            if errors:
                raise ValueError(errors[0])
        except Exception as exc:  # each codec raises its own errors
            raise ValueError(f"{self._path}: frame {number} cannot be decoded: {exc}") from exc
        if frame.shape != self._shape[1:] or frame.dtype != self._dtype.newbyteorder("="):
            raise ValueError(
                f"{self._path}: frame {number} was decoded as {frame.shape} {frame.dtype}, not "
                f"{self._shape[1:]} {self._dtype.newbyteorder('=')}"
            )
        return frame

    def close(self) -> None:
        """Release the file (idempotent)."""
        if self._tif is not None:
            self._tif.close()
            self._tif = None

    def __enter__(self) -> TiffPageSource:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def _from_file(value: float | None) -> MetadataValue[float]:
    """Return a metadata value read from the file, or the unknown value for ``None``."""
    return MetadataValue.unknown() if value is None else MetadataValue.from_file(value)


@contextmanager
def _decoder_errors() -> Iterator[list[str]]:
    """Collect the errors that tifffile logs in this thread.

    Since 2026.11.12 it fills a strip or tile that decodes to too few pixels, and it logs an
    error where an earlier version raises one.
    """
    errors: list[str] = []
    thread = threading.get_ident()

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.thread == thread:
                errors.append(record.getMessage())

    handler, log = Collect(logging.ERROR), logging.getLogger("tifffile")
    log.addHandler(handler)
    try:
        yield errors
    finally:
        log.removeHandler(handler)


def _chain_ends(tif: tifffile.TiffFile) -> bool:
    """Answer whether the last page that was found says that no page follows it.

    Each page directory holds the place of the next one, and 0 in the last. tifffile stops
    without an exception at a place that is outside the file.
    """
    form, file = tif.tiff, tif.filehandle
    place = tif.pages[len(tif.pages) - 1].offset
    file.seek(place)
    (entries,) = struct.unpack(form.tagnoformat, file.read(form.tagnosize))
    file.seek(place + form.tagnosize + entries * form.tagsize)
    return file.read(form.offsetsize) == bytes(form.offsetsize)


def _read_ome_scales(text: str | None) -> tuple[float | None, float | None]:
    """Return the seconds per frame and the micrometres per pixel of an OME-TIFF.

    Each is ``None`` when the file does not say it, gives a unit that is not in the tables
    here, or gives a pixel that is not square.
    """
    try:
        images = ET.fromstring(text or "").findall(".//{*}Pixels")
    except ET.ParseError:
        return None, None
    if len(images) != 1:
        return None, None

    def scale(name: str, units: dict[str, float], default: str) -> float | None:
        factor = units.get(images[0].get(f"{name}Unit", default).replace("\u03bc", "\u00b5"))
        try:
            value = float(images[0].get(name, "")) * (factor or math.nan)
        except ValueError:
            return None
        return value if math.isfinite(value) and value > 0 else None

    x = scale("PhysicalSizeX", _OME_LENGTHS_UM, "\u00b5m")
    y = scale("PhysicalSizeY", _OME_LENGTHS_UM, "\u00b5m")
    square = x is not None and y is not None and math.isclose(x, y, rel_tol=1e-6)
    return scale("TimeIncrement", _OME_TIMES_S, "s"), x if square else None


def _read_conversion(path: Path, tif: tifffile.TiffFile) -> Conversion | None:
    """Return the record of a converted movie, or ``None`` for any other TIFF."""
    try:
        return Conversion.from_description(tif.pages[0].description)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def _check_pixels(path: Path, page: tifffile.TiffPage) -> None:
    """Refuse a codec that can be lossy, or a pixel that is not one real intensity sample.

    The checks read the first page's tags only; they run before the series is
    built, so a refusal names the cause instead of a later shape mismatch.
    """
    codec = getattr(page.compression, "name", str(page.compression))
    if codec in _LOSSY_COMPRESSION:
        raise LossyCodecError(
            f"{path}: the frames are stored with the {codec} codec, which can be lossy. "
            "The TIFF tags do not show that this file used a lossless mode, so Tether "
            "refuses it rather than guess. Export the movie again without compression "
            "from the original acquisition; if the compression was lossy, no conversion "
            "of this file can recover the discarded intensity values."
        )
    if page.photometric == tifffile.PHOTOMETRIC.PALETTE:
        raise InvalidPixelError(
            f"{path}: the pixels are palette (color-map) indices, not intensities."
        )
    if page.samplesperpixel != 1:
        raise InvalidPixelError(
            f"{path}: each pixel has {page.samplesperpixel} samples (for example RGB); "
            "a movie frame must hold one intensity sample per pixel."
        )


def _read_frame_time(tif: tifffile.TiffFile) -> float | None:
    """Best-effort seconds-per-frame from ImageJ ``finterval``; None if absent/invalid.

    Requires a **finite, positive** interval: a non-finite value (``inf``/``nan``,
    e.g. from a corrupt ``finterval`` such as the literal string ``"inf"``) is
    rejected here at the metadata boundary rather than propagated as a poisoned
    seconds axis to downstream consumers (``float("inf") > 0`` is ``True``, so the
    bare ``> 0`` test alone would let it through).
    """
    meta = tif.imagej_metadata or {}
    val = meta.get("finterval")
    if val is None:
        return None
    try:
        ft = float(val)
    except (TypeError, ValueError):
        return None
    return ft if math.isfinite(ft) and ft > 0 else None


#: ImageJ ``unit`` spellings that mean micrometres.
_MICROMETRE_UNITS = frozenset({"um", "micron", "microns", "\u00b5m", "\u03bcm", "\\u00B5m"})


def _resolution_tag(page: tifffile.TiffPage, name: str) -> tuple[int, int] | None:
    """Return a resolution tag as raw ``(numerator, denominator)``; None if absent/invalid."""
    tag = page.tags.get(name)
    if tag is None:
        return None
    try:
        num, den = (int(v) for v in tag.value)
    except (TypeError, ValueError):
        return None
    return (num, den) if num > 0 and den > 0 else None


def _read_pixel_size_um(tif: tifffile.TiffFile) -> float | None:
    """Best-effort micrometres per pixel from an ImageJ TIFF; None if absent/invalid.

    The raw ``XResolution``/``YResolution`` tags are read, not
    ``TiffPage.resolution``, which reports ``(1, 1)`` when the tags are absent. A
    ``1/1`` pair is also taken as absent: it is the placeholder a writer fills in
    when it was given no resolution, so it is not a pixel size from the file.
    """
    meta = tif.imagej_metadata or {}
    if str(meta.get("unit", "")).strip() not in _MICROMETRE_UNITS:
        return None
    page = tif.pages[0]
    x_tag = _resolution_tag(page, "XResolution")
    y_tag = _resolution_tag(page, "YResolution")
    if x_tag is None or y_tag is None or x_tag == y_tag == (1, 1):
        return None
    x_res, y_res = x_tag[0] / x_tag[1], y_tag[0] / y_tag[1]
    if not (math.isfinite(x_res) and math.isclose(x_res, y_res, rel_tol=1e-6)):
        return None
    return 1.0 / x_res


def _is_tiff(head: bytes) -> bool:
    """Answer whether ``head`` starts with a TIFF or BigTIFF header, in either byte order."""
    return head[:4] in _TIFF_MAGIC


TIFF_ADAPTER = MovieAdapter(
    name="TIFF",
    extensions=(".tif", ".tiff"),
    sniff=_is_tiff,
    open=MovieReader,
)
"""The built-in adapter for uncompressed multi-page TIFF, the first in the registry."""

EXTRACTED_CONTAINERS: tuple[str, ...] = (
    TIFF_ADAPTER.name,
    "ND2",
    "CZI",
    "cellSens VSI",
    "SIF",
    "SIRA",
    "AVI",
)
"""The names of the adapters whose movies extraction reads (#1388, ADR-0149; #1390; #1398;
#1497; #1498; #1499).

[`tether.io.frames.open_extraction_movie`][] refuses a movie of any other adapter, and a
folder or a pattern given to ``tether batch`` contributes only the files of these
readers. An adapter enters this list once its movies extract to the same traces as
their TIFF export.
"""


def open_movie(path: str | PathLike[str]) -> MovieReader:
    """Open ``path`` as a lazy [`MovieReader`][], through the adapter registry.

    The registry chooses the adapter ([`tether.io.adapters.select_adapter`][]), so a
    file that is not a TIFF raises [`tether.io.adapters.UnsupportedContainerError`][]
    with the list of containers Tether reads. The callers of this function use the
    TIFF reader's memory map ([`MovieReader.data`][]), so a source from another adapter
    is refused here. Extraction and the movie panel do not call it: they read every
    reader in [`EXTRACTED_CONTAINERS`][] through [`tether.io.frames`][] (#1388).
    """
    source = open_movie_source(path)
    if not isinstance(source, MovieReader):
        source.close()
        raise UnsupportedContainerError(
            f"{path}: this container opens, but this step reads only TIFF; "
            "export the movie to uncompressed TIFF."
        )
    return source
