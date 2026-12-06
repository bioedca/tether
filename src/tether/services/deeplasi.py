# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Deep-LASI import, as the application's wizard runs it (#1504, PRD §7.8).

The application's **New project from Deep-LASI data** wizard reconstructs a project from a
folder of legacy Deep-LASI files *without re-extraction*. The wizard plans what to do with
each acquisition ([`tether.gui.deeplasi_wizard`][]) and its executor
([`tether.gui.deeplasi_executor`][]) runs the plan; each read of the files and each project
write goes through this module (ADR-0100):

* [`discover_acquisitions`][] groups the files of a folder into acquisitions and pairs each
  to its movie ([`tether.io.intake.discover_acquisitions`][]). It reads no file content.
* [`reconstruct_acquisition`][] decodes one acquisition and writes a round-trip project with
  [`reconstruct_project`][tether.project.reconstruct.reconstruct_project]: movie
  *provenance* (hashed from the raw ``.tif``, never re-extracted), the ``.mat``
  pre-integrated traces, the recovered donor/acceptor coordinates, the ``.tdat``
  correction factors, and the SMD-curated selection.
* [`append_acquisition`][] decodes one acquisition the same way and appends it to an
  existing project with
  [`add_reconstruction_to_project`][tether.project.reconstruct.add_reconstruction_to_project]
  under the project's writer lock, so a re-analysis of several acquisitions builds one
  project (#1668, ADR-0117).
* [`import_analysis_only`][] writes the movie-less, coordinate-less degraded project of an
  SMD or a bare ``.txt`` with
  [`import_analysis_only_project`][tether.project.analysis_import.import_analysis_only_project].

**Coordinate source (the one place the plan's choice can degrade).** The ``.mat``
coordinates are aligned to the export's traced molecules by construction. The ``.tdat``
``ParticlesColocalized`` may span *more* molecules than the export traces (the export is a
colocalized subset), and [`tether.io.recover.recover_coordinates`][] deliberately does not
align the two. So a ``"tdat"`` choice is honoured only when the ``.tdat`` molecule count
already matches the export (an identity alignment — the real-bundle case where the export
covers the full colocalized set); otherwise the import falls back to the export-aligned
``.mat`` coordinates and records a warning, rather than fabricate a ``.tdat``→traced join.
On validated UCKOPSB data the two sources are coordinate-identical
(``tests/test_recover.py``), so the fallback is faithful; a general ``.tdat``→traced
alignment is future work in [`tether.io.recover`][].

Like [`tether.services.movie_import`][], these are plain functions and not registered
service commands: none has a command-line subcommand. The command-line route of the
Deep-LASI import is #1704. The core is imported only when a function runs.
"""

from __future__ import annotations

import hashlib
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from pathlib import PurePath

    import numpy as np

    from tether.imaging.extract import MovieMetadata
    from tether.io.deeplasi import DeepLasiExport
    from tether.io.intake import AcquisitionFileSet, DiscoveryResult
    from tether.io.recover import RecoveredCoordinates, SmdCoordinateMatch
    from tether.io.tdat import Tdat, TdatCorrections
    from tether.project.analysis_import import AnalysisOnlyImportSummary
    from tether.project.reconstruct import ReconstructionSummary

__all__ = [
    "Reconstruction",
    "append_acquisition",
    "discover_acquisitions",
    "import_analysis_only",
    "reconstruct_acquisition",
]

#: 1 MiB streaming read for the movie hash — matches ``tether.project.extract._hash_movie``.
_HASH_CHUNK = 1 << 20


@dataclass(frozen=True)
class Reconstruction:
    """What [`reconstruct_acquisition`][] wrote.

    ``summary`` is the importer's
    [`ReconstructionSummary`][tether.project.reconstruct.ReconstructionSummary];
    ``coordinate_source`` the coordinate source actually used (``"tdat"`` or ``"mat"``);
    ``warnings`` the non-fatal advisories of the import, such as a coordinate-source
    fallback.
    """

    summary: ReconstructionSummary
    coordinate_source: str
    warnings: tuple[str, ...] = ()


def discover_acquisitions(directory: str | PurePath, *, recursive: bool = False) -> DiscoveryResult:
    """Group the Deep-LASI files of ``directory`` into acquisitions (PRD §7.8).

    This is [`tether.io.intake.discover_acquisitions`][]: purely filename-based, so it
    reads no file content.
    """
    from tether.io.intake import discover_acquisitions as _discover  # noqa: PLC0415

    return _discover(directory, recursive=recursive)


# --------------------------------------------------------------------------- #
# movie provenance (hashed from the .tif, never re-extracted)
# --------------------------------------------------------------------------- #


def _hash_file(path: Path) -> tuple[str, int, float]:
    """Stream a SHA-256 over ``path`` and return ``(hex, size, mtime)``.

    The content hash is the movie's identity and seeds every ``molecule_key``; mirrors
    the private ``tether.project.extract._hash_movie`` (the import needs the same
    provenance, but must not re-run the extraction pipeline).
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    stat = path.stat()
    return digest.hexdigest(), int(stat.st_size), float(stat.st_mtime)


def _movie_metadata(path: Path) -> MovieMetadata:
    """Build a [`MovieMetadata`][tether.imaging.extract.MovieMetadata] from a raw ``.tif``.

    Reconstruction imports the Deep-LASI *pre-integrated* traces and never re-opens the
    movie for pixels, so only its provenance is recovered: the content hash, frame count
    (must equal ``export.n_frames``), and on-disk geometry/dtype for the ``/movies`` row.
    This replicates the ``MovieMetadata`` assembly in
    [`tether.project.extract.extract_movie`][] without running the extraction, and
    leaves the channel geometry / calibration unset (reconstruction reuses the legacy
    traces, so no split calibration is needed).
    """
    from tether.imaging.extract import MovieMetadata  # noqa: PLC0415
    from tether.io.movie import open_movie  # noqa: PLC0415

    sha256, file_size, mtime = _hash_file(path)
    with open_movie(path) as reader:
        n_frames = len(reader)
        height = reader.height
        width = reader.width
        pixel_dtype = str(reader.dtype)
        byteorder = reader.byteorder
        frame_time = reader.frame_time or 0.0
    return MovieMetadata(
        movie_id=f"mov-{uuid4().hex}",
        sha256=sha256,
        n_frames=n_frames,
        height=height,
        width=width,
        uri=str(path),
        pixel_dtype=pixel_dtype,
        byteorder=byteorder,
        frame_time=float(frame_time),
        file_size=file_size,
        mtime=mtime,
    )


# --------------------------------------------------------------------------- #
# decoding one acquisition
# --------------------------------------------------------------------------- #


def _resolve_coordinates(
    coordinate_source: str, export: DeepLasiExport, tdat: Tdat | None
) -> tuple[RecoveredCoordinates, tuple[str, ...]]:
    """Return the reconstruction coordinates and any advisories (honours the chosen source).

    Honours a ``"tdat"`` choice only when the ``.tdat`` colocalized-molecule count
    already matches the export (identity alignment); otherwise — or when the ``.tdat`` is
    not two-colour donor/acceptor — falls back to the export-aligned ``.mat`` coordinates
    with a surfaced warning, never fabricating a ``.tdat``→traced join (module docstring).
    """
    from tether.io.recover import recover_coordinates  # noqa: PLC0415

    if coordinate_source == "tdat" and tdat is not None:
        try:
            tdat_coords = recover_coordinates(tdat=tdat)
        except (ValueError, KeyError) as exc:
            # A non-two-colour .tdat raises ValueError; a degenerate one (declared
            # ChannelsWithData but an empty ParticlesColocalized) raises KeyError. Either
            # way the mandatory .mat coordinates are the honest fallback (never fabricated).
            fallback = (
                f"requested .tdat coordinates could not be recovered ({exc!r}); used the "
                "export-aligned .mat coordinates instead"
            )
            return recover_coordinates(mat=export), (fallback,)
        if tdat_coords.n_molecules == export.n_molecules:
            return tdat_coords, ()
        mismatch = (
            f"requested .tdat coordinates span {tdat_coords.n_molecules} colocalized "
            f"molecules but the export has {export.n_molecules} traced molecules; the "
            ".tdat→traced alignment is not yet supported — used the export-aligned .mat "
            "coordinates instead (identical on validated UCKOPSB data)"
        )
        return recover_coordinates(mat=export), (mismatch,)
    return recover_coordinates(mat=export), ()


def _match_reference(
    fileset: AcquisitionFileSet, export: DeepLasiExport
) -> tuple[np.ndarray, np.ndarray, int]:
    """Return the corrected donor/acceptor reference traces + frame count for the SMD match.

    A Deep-LASI ``video*.hdf5`` SMD reproduces the exported ``-donc-accc-w`` series
    **exactly** — which is the bare ``.txt`` — so when a ``.txt`` is present (and covers
    the same molecule set as the export) it is the reference: an exact match under the
    matcher's tight default tolerance. The ``.mat`` ``donc``/``accc`` carry a ~5e-6
    storage difference from the SMD, so they are only the fallback (and may under-match a
    trace). Both artifacts are row-aligned with the export, so either yields export
    molecule indices — the index-pairing key ``reconstruct_project`` marks curated.
    """
    from tether.io.deeplasi import read_deeplasi_txt  # noqa: PLC0415

    if fileset.txt is not None:
        txt = read_deeplasi_txt(fileset.txt)
        if txt.n_molecules == export.n_molecules:
            return txt.donor_corrected, txt.acceptor_corrected, txt.n_frames
    return export.donor_corrected, export.acceptor_corrected, export.n_frames


def _curated_match(
    fileset: AcquisitionFileSet, export: DeepLasiExport, recovered: RecoveredCoordinates
) -> SmdCoordinateMatch:
    """Align a curated SMD selection to the recovered coordinates by intensity match.

    Re-resolves each SMD row to its acquisition molecule (§7.8 index-pairing key) against
    the exact-match reference traces (`_match_reference`); frames are clipped to the
    common extent so the two trace sets align. Unmatched SMD rows are reported by the
    matcher, never guessed.
    """
    import numpy as np  # noqa: PLC0415

    from tether.idealize import read_smd  # noqa: PLC0415
    from tether.io.recover import match_smd_to_coordinates  # noqa: PLC0415

    smd = read_smd(fileset.smd)
    donor_ref, acceptor_ref, n_frames = _match_reference(fileset, export)
    t = min(n_frames, smd.n_frames)
    reference = np.stack([donor_ref[:, :t], acceptor_ref[:, :t]], axis=-1)
    return match_smd_to_coordinates(smd.raw[:, :t, :], reference, recovered)


def _read_tdat_best_effort(path: Path | None) -> tuple[Tdat | None, tuple[str, ...]]:
    """Decode a ``.tdat`` for its corrections / coordinates, degrading on an unreadable one.

    [`read_tdat`][tether.io.tdat.read_tdat] eagerly validates the detection mode (raising on the
    unported Deep-LASI ``findPart`` modes 4/5) and the MCOS leaves, yet a reconstruction
    from the ``.mat`` needs the ``.tdat`` only for its correction factors (and, when the
    plan chose it, coordinates — themselves ``.mat``-backed when the ``.tdat`` can't supply
    them). So an undecodable ``.tdat`` must **not** sink an otherwise-reconstructable
    acquisition: degrade to no corrections (apparent-E, ADR-0003) + the ``.mat``
    coordinates, surfacing a warning rather than failing the whole acquisition.
    """
    from tether.io.tdat import read_tdat  # noqa: PLC0415

    if path is None:
        return None, ()
    try:
        return read_tdat(path), ()
    except (ValueError, KeyError, OSError) as exc:
        warning = (
            f"the .tdat could not be decoded ({exc!r}); reconstructed from the .mat "
            "without its correction factors (apparent-E)"
        )
        return None, (warning,)


def _destination_lock(out: Path, *, overwrite: bool) -> AbstractContextManager[Any]:
    """Hold ``out``'s writer lock when an import may replace it (#346, ADR-0112).

    Yields the publish check to pass on, or ``None`` when ``overwrite`` is off and the
    import may only create a new file. A project another writer holds, the application's
    own open session included, is refused rather than replaced.
    """
    from tether.project.lock import publish_lock  # noqa: PLC0415

    if not overwrite:
        return nullcontext()
    return publish_lock(out)


# --------------------------------------------------------------------------- #
# the imports
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Decoded:
    """One acquisition decoded for a reconstruction: what both writers take."""

    export: DeepLasiExport
    movie: MovieMetadata
    coordinates: RecoveredCoordinates
    corrections: TdatCorrections | None
    curated: SmdCoordinateMatch | None
    warnings: tuple[str, ...]


def _decode(fileset: AcquisitionFileSet, coordinate_source: str) -> _Decoded:
    """Decode ``fileset`` for a reconstruction; raise `ValueError` without a movie and a .mat."""
    from tether.io.deeplasi import read_deeplasi_mat  # noqa: PLC0415

    if fileset.movie is None or fileset.mat is None:
        raise ValueError(
            f"{fileset.key!r} cannot reconstruct: needs a movie and a .mat "
            f"(movie={fileset.movie is not None}, mat={fileset.mat is not None})"
        )
    export = read_deeplasi_mat(fileset.mat)
    tdat, tdat_warnings = _read_tdat_best_effort(fileset.tdat)
    recovered, coord_warnings = _resolve_coordinates(coordinate_source, export, tdat)
    curated = _curated_match(fileset, export, recovered) if fileset.smd is not None else None
    return _Decoded(
        export=export,
        movie=_movie_metadata(fileset.movie),
        coordinates=recovered,
        corrections=tdat.corrections if tdat is not None else None,
        curated=curated,
        warnings=tdat_warnings + coord_warnings,
    )


def reconstruct_acquisition(
    fileset: AcquisitionFileSet,
    out: Path,
    *,
    coordinate_source: str,
    categories: tuple[str, ...] = (),
    overwrite: bool = False,
    detect_photobleach: bool = True,
) -> Reconstruction:
    """Reconstruct the acquisition ``fileset`` into the project ``out``, without re-extraction.

    Needs a movie and a ``.mat``; raises `ValueError` without them. ``coordinate_source``
    is ``"tdat"`` or ``"mat"`` (module docstring); an undecodable ``.tdat`` degrades to
    no correction factors (apparent-E) with a warning. ``categories`` seed the
    condition's category list. ``overwrite`` replaces an existing ``out`` under its writer
    lock; without it an existing file is refused. The write is atomic, so a failure
    leaves no partial project.
    """
    from tether.project.reconstruct import reconstruct_project  # noqa: PLC0415

    decoded = _decode(fileset, coordinate_source)
    with _destination_lock(out, overwrite=overwrite) as guard:
        summary = reconstruct_project(
            out,
            export=decoded.export,
            movie=decoded.movie,
            coordinates=decoded.coordinates,
            corrections=decoded.corrections,
            curated_match=decoded.curated,
            categories=categories,
            detect_photobleach=detect_photobleach,
            overwrite=overwrite,
            publish_guard=guard,
        )
    return Reconstruction(
        summary=summary,
        coordinate_source=decoded.coordinates.source,
        warnings=decoded.warnings,
    )


def append_acquisition(
    fileset: AcquisitionFileSet,
    project: Path,
    *,
    coordinate_source: str,
    categories: tuple[str, ...] = (),
    detect_photobleach: bool = True,
) -> Reconstruction:
    """Append the acquisition ``fileset`` to the existing project ``project`` (#1668).

    Decodes the files as [`reconstruct_acquisition`][] does, then appends the
    acquisition as a new movie with
    [`add_reconstruction_to_project`][tether.project.reconstruct.add_reconstruction_to_project]
    while holding the project's writer lock
    ([`publish_lock`][tether.project.lock.publish_lock]). A project another writer holds is
    refused with [`LockedError`][tether.project.lock.LockedError], whose message names the
    holder. Its correction factors and photobleach detection apply to its own molecules
    only, and ``categories`` are added after the names the condition already has
    (ADR-0117).

    The append is all or nothing: a failure, in the decoding or in the write, leaves the
    project byte for byte as it was. A movie the project already holds, by id or by
    content, is refused with `ValueError`.
    """
    from tether.project.lock import publish_lock  # noqa: PLC0415
    from tether.project.reconstruct import add_reconstruction_to_project  # noqa: PLC0415

    decoded = _decode(fileset, coordinate_source)
    with publish_lock(project) as guard:
        summary = add_reconstruction_to_project(
            project,
            export=decoded.export,
            movie=decoded.movie,
            coordinates=decoded.coordinates,
            corrections=decoded.corrections,
            curated_match=decoded.curated,
            categories=categories,
            detect_photobleach=detect_photobleach,
            publish_guard=guard,
        )
    return Reconstruction(
        summary=summary,
        coordinate_source=decoded.coordinates.source,
        warnings=decoded.warnings,
    )


def import_analysis_only(
    fileset: AcquisitionFileSet,
    out: Path,
    *,
    categories: tuple[str, ...] = (),
    overwrite: bool = False,
) -> AnalysisOnlyImportSummary:
    """Import the SMD, else the bare ``.txt``, of ``fileset`` as an analysis-only project.

    Raises `ValueError` when the file set has neither. ``categories`` and ``overwrite``
    are as for [`reconstruct_acquisition`][]; the write is atomic.
    """
    from tether.idealize import read_smd  # noqa: PLC0415
    from tether.io.deeplasi import read_deeplasi_txt  # noqa: PLC0415
    from tether.project.analysis_import import import_analysis_only_project  # noqa: PLC0415

    if fileset.smd is not None:
        source: object = read_smd(fileset.smd)
        source_name = fileset.smd.name
    elif fileset.txt is not None:
        source = read_deeplasi_txt(fileset.txt)
        source_name = fileset.txt.name
    else:
        raise ValueError(
            f"{fileset.key!r} cannot import analysis-only: no SMD or .txt intensity source"
        )
    with _destination_lock(out, overwrite=overwrite) as guard:
        return import_analysis_only_project(
            out,
            source=source,  # type: ignore[arg-type]  # SMDData | DeepLasiTraces, narrowed above
            source_name=source_name,
            categories=categories,
            overwrite=overwrite,
            publish_guard=guard,
        )
