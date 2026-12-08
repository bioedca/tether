# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Execute a Deep-LASI re-analysis :class:`WizardPlan` (M7, PRD §7.8 / §9 M7).

Drives :func:`tether.gui.deeplasi_executor.execute_plan` over hand-built plans on the
committed UCKOPSB fixtures — the same acquisition exercised by ``test_reconstruct`` and
``test_analysis_import`` — proving the executor half of the M7 wizard (§11 M7 PR #5):

* a ``reconstruct`` plan entry decodes the ``.mat`` + ``.tdat`` + SMD and writes a
  round-trip-ready project, its movie provenance **hashed from the raw ``.tif``** (the
  ``molecule_key`` join key proves the real hash was used, not a stub);
* an ``analysis_only`` entry imports a coordinate-less SMD / ``.txt`` as the degraded,
  round-trip-disabled project;
* the plan's ``"tdat"`` coordinate choice falls back to the export-aligned ``.mat``
  coordinates (with a surfaced warning) when the ``.tdat`` colocalized count exceeds the
  export's traced count — never a fabricated alignment;
* the run is fail-soft (a bad acquisition is recorded, the batch continues) unless
  ``raise_on_error`` is set;
* in the one-project layout (#1668) the plan's reconstructions go into one project, each
  acquisition's molecules and traces equal to the project it writes alone, each append
  under the writer lock, and a failed one leaves the project byte for byte as it was.

The real ``…010`` movie is the ~0.9 GB acquisition and is not committed, so a tiny
synthetic ``.tif`` with the export's frame count stands in — reconstruction imports the
already-integrated legacy traces and never re-opens the movie for pixels, so only the
movie's provenance (hash + frame count + geometry) is needed (cf. ``test_reconstruct``).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("numpy")
pytest.importorskip("tifffile")

import h5py
import tifffile

import tether.io.deeplasi as deeplasi_io
import tether.io.recover as recover_io
import tether.io.tdat as tdat_io
import tether.project.reconstruct as reconstruct_module
from tether.gui.deeplasi_executor import execute_plan
from tether.gui.deeplasi_wizard import PlannedAcquisition, ProjectLayout, WizardMode, WizardPlan
from tether.imaging.extract import molecule_key
from tether.io.deeplasi import DeepLasiTraces, read_deeplasi_mat
from tether.io.intake import AcquisitionFileSet
from tether.io.recover import RecoveredCoordinates
from tether.io.tdat import read_tdat
from tether.project import conditions, lock
from tether.project.analysis_import import read_analysis_only_marker
from tether.project.correct import METHOD_APPARENT_UNAVAILABLE
from tether.services import deeplasi as deeplasi_service

_FIXTURES = Path(__file__).parent / "fixtures"
_MAT = _FIXTURES / "deeplasi_export_slice.mat"
_TXT = _FIXTURES / "deeplasi_traces_slice.txt"
_TDAT = _FIXTURES / "tdat_coloc_slice.tdat"
_SMD4 = _FIXTURES / "smd_4mol.hdf5"

_CATEGORIES = ("dynamic", "static", "noise")


# --------------------------------------------------------------------------- #
# helpers — build a plan directly + a stand-in movie
# --------------------------------------------------------------------------- #


def _write_movie(
    path: Path, n_frames: int, *, height: int = 8, width: int = 8, value: int = 0
) -> Path:
    """A tiny uncompressed big-endian ``>u2`` stand-in for the (uncommitted) …010 movie.

    ``value`` fills the frames, so two stand-ins can differ in content (a project holds a
    movie's content once).
    """
    data = np.full((n_frames, height, width), value, dtype=">u2")
    tifffile.imwrite(path, data, photometric="minisblack", byteorder=">")
    return path


def _fileset(
    key: str = "recon010",
    *,
    movie: Path | None = None,
    tdat: Path | None = None,
    mat: Path | None = None,
    txt: Path | None = None,
    smd: Path | None = None,
) -> AcquisitionFileSet:
    return AcquisitionFileSet(
        key=key,
        condition_id="uckopsb",
        video_index="010",
        movie=movie,
        tdat=tdat,
        mat=mat,
        txt=txt,
        smd=smd,
    )


def _planned(
    fileset: AcquisitionFileSet,
    mode: WizardMode,
    *,
    coordinate_source: str = "",
    output_name: str | None = None,
    categories: tuple[str, ...] = (),
) -> PlannedAcquisition:
    return PlannedAcquisition(
        fileset=fileset,
        mode=mode,
        coordinate_source=coordinate_source,
        output_name=output_name or f"{fileset.key}.tether",
        categories=categories,
        rationale="test",
        warnings=(),
    )


def _plan(
    *acquisitions: PlannedAcquisition,
    layout: ProjectLayout = ProjectLayout.PER_ACQUISITION,
    project_name: str = "",
) -> WizardPlan:
    return WizardPlan(
        acquisitions=tuple(acquisitions),
        skipped=(),
        unpaired=(),
        ignored=(),
        shared_maps=(),
        layout=layout,
        project_name=project_name,
    )


def _one(*acquisitions: PlannedAcquisition) -> WizardPlan:
    """A plan in the one-project layout, written to ``pooled.tether``."""
    return _plan(*acquisitions, layout=ProjectLayout.ONE_PROJECT, project_name="pooled.tether")


def _read_molecules(path: Path) -> np.ndarray:
    with h5py.File(path, "r") as f:
        return f["molecules"]["table"][:]


def _decode(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


# --------------------------------------------------------------------------- #
# §9 M7 acceptance — a mixed reconstruct + analysis-only batch
# --------------------------------------------------------------------------- #


def test_reconstruct_and_analysis_only_batch(tmp_path: Path) -> None:
    """A plan with both modes writes both projects; each has the right round-trip status."""
    export = read_deeplasi_mat(_MAT)
    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset("recon010", movie=movie, mat=_MAT, tdat=_TDAT, txt=_TXT, smd=_SMD4),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
        categories=_CATEGORIES,
    )
    ao = _planned(_fileset("ao_smd", smd=_SMD4), WizardMode.ANALYSIS_ONLY)

    report = execute_plan(_plan(recon, ao), tmp_path / "out")

    assert report.ok
    assert report.n_ok == 2
    assert report.n_failed == 0

    r, a = report.executed
    # the reconstruct entry → a round-trip-ready project
    assert r.key == "recon010"
    assert r.ok
    assert r.coordinate_source == "mat"
    assert r.reconstruct is not None
    assert r.reconstruct.n_molecules == export.n_molecules == 4
    assert r.reconstruct.n_curated == 1  # only smd_4mol[0] is in the committed first-4 slice
    assert r.reconstruct.n_categories == 3
    assert r.output_path == tmp_path / "out" / "recon010.tether"
    assert r.output_path.exists()
    assert read_analysis_only_marker(r.output_path) is None  # round-trip-capable

    # the analysis-only entry → a degraded, round-trip-disabled project
    assert a.key == "ao_smd"
    assert a.ok
    assert a.analysis_only is not None
    assert a.analysis_only.n_molecules == 4
    assert a.analysis_only.source_kind == "smd"
    marker = read_analysis_only_marker(a.output_path)
    assert marker is not None
    assert marker.round_trip_available is False


def test_reconstruct_with_smd_but_no_txt_still_runs(tmp_path: Path) -> None:
    """The curated-match reference falls back to the ``.mat`` when no ``.txt`` is present.

    Without the exact-match ``.txt`` the SMD cross-checks against the ``.mat`` ``donc``/
    ``accc`` (a ~5e-6 storage difference under the matcher's tight default tolerance), so
    the run must still complete — the curated selection just under-populates, never errors.
    """
    export = read_deeplasi_mat(_MAT)
    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT, smd=_SMD4),  # SMD present, no .txt
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
    )

    report = execute_plan(_plan(recon), tmp_path / "out")

    e = report.executed[0]
    assert e.ok
    assert e.reconstruct is not None
    assert e.reconstruct.n_molecules == 4
    # the .mat reference differs from the SMD by ~5e-6 (> the matcher's atol=1e-6), so the
    # curated selection under-populates to zero — proving why the exact-match .txt matters
    # (with the .txt present the same acquisition curates 1, cf. the batch test).
    assert e.reconstruct.n_curated == 0


def test_movie_metadata_is_hashed_from_the_tif(tmp_path: Path) -> None:
    """The reconstructed molecule_keys key on the real ``.tif`` hash — not a stub value."""
    export = read_deeplasi_mat(_MAT)
    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT), WizardMode.RECONSTRUCT, coordinate_source="mat"
    )

    report = execute_plan(_plan(recon), tmp_path / "out")

    assert report.ok
    expected_sha = hashlib.sha256(movie.read_bytes()).hexdigest()
    mols = _read_molecules(report.executed[0].output_path)
    # molecule_key = sha256(movie_hash | quantized donor_xy): recomputing it with the real
    # tif's hash reproduces every stored key ⇒ the executor hashed the actual movie file.
    expected_keys = [molecule_key(expected_sha, export.donor_xy[i]) for i in range(4)]
    assert [_decode(v) for v in mols["molecule_key"]] == expected_keys


def test_movie_uri_is_recorded_relative_to_the_project_folder(tmp_path: Path) -> None:
    """PRD §5.1: the reconstruction's ``/movies`` ``uri`` is relative to the project (#1282)."""
    export = read_deeplasi_mat(_MAT)
    (tmp_path / "raw").mkdir()
    movie = _write_movie(tmp_path / "raw" / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT), WizardMode.RECONSTRUCT, coordinate_source="mat"
    )

    report = execute_plan(_plan(recon), tmp_path / "out")

    assert report.ok
    with h5py.File(report.executed[0].output_path, "r") as f:
        assert [_decode(v) for v in f["movies"]["table"]["uri"]] == ["../raw/mov.tif"]


# --------------------------------------------------------------------------- #
# coordinate source — honour .tdat where aligned, fall back honestly otherwise
# --------------------------------------------------------------------------- #


def test_tdat_coordinate_source_falls_back_to_mat_when_counts_differ(tmp_path: Path) -> None:
    """The committed ``.tdat`` (250 colocalized) can't align to the 4-molecule export → mat."""
    export = read_deeplasi_mat(_MAT)
    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT, tdat=_TDAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="tdat",
    )

    report = execute_plan(_plan(recon), tmp_path / "out")

    e = report.executed[0]
    assert e.ok
    assert e.coordinate_source == "mat"  # fell back — never fabricated a .tdat→traced join
    assert any(".tdat" in w for w in e.warnings)
    # the stored coordinates are the export-aligned .mat coordinates
    mols = _read_molecules(e.output_path)
    np.testing.assert_array_equal(mols["donor_xy"], export.donor_xy)


def test_tdat_corrections_flow_through_to_apparent_e(tmp_path: Path) -> None:
    """A reconstruct reads the ``.tdat`` corrections; the real fixture's γ=0 → apparent-E."""
    export = read_deeplasi_mat(_MAT)
    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT, tdat=_TDAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
    )

    report = execute_plan(_plan(recon), tmp_path / "out")

    e = report.executed[0]
    assert e.ok
    assert e.reconstruct is not None
    # DefaultGamma=0 in the committed .tdat ⇒ no usable γ ⇒ the apparent-E substrate
    assert e.reconstruct.corrections_applied is False
    mols = _read_molecules(e.output_path)
    assert {_decode(v) for v in mols["correction_method"]} == {METHOD_APPARENT_UNAVAILABLE}
    assert np.isnan(mols["gamma"]).all()


def test_tdat_corrections_are_forwarded_to_reconstruct(tmp_path: Path, monkeypatch) -> None:
    """The executor forwards the ``.tdat``'s ``TdatCorrections`` (not ``None``).

    The committed ``.tdat`` has ``DefaultGamma=0``, so ``corrections_applied`` alone can't
    distinguish "forwarded the corrections" from "forwarded ``None``" (both → apparent-E).
    Capturing the actual keyword proves the flow-through — and that a reconstruct *without*
    a ``.tdat`` forwards ``None``.
    """
    captured: dict[str, object] = {}
    real_reconstruct = reconstruct_module.reconstruct_project

    def spy(output_path, **kwargs):
        captured["corrections"] = kwargs.get("corrections")
        return real_reconstruct(output_path, **kwargs)

    monkeypatch.setattr(reconstruct_module, "reconstruct_project", spy)

    export = read_deeplasi_mat(_MAT)
    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT, tdat=_TDAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
    )
    assert execute_plan(_plan(recon), tmp_path / "out").ok
    passed = captured["corrections"]
    expected = read_tdat(_TDAT).corrections
    assert passed is not None
    assert passed.gamma == expected.gamma == 0.0  # the real .tdat's factors, forwarded
    assert passed.alpha == expected.alpha  # Tether leakage = Deep-LASI beta
    assert passed.deeplasi_beta == expected.deeplasi_beta

    # a reconstruct with no .tdat forwards corrections=None
    captured.clear()
    movie2 = _write_movie(tmp_path / "mov2.tif", export.n_frames)
    recon2 = _planned(
        _fileset("no_tdat", movie=movie2, mat=_MAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
    )
    assert execute_plan(_plan(recon2), tmp_path / "out2").ok
    assert captured["corrections"] is None


def test_tdat_coordinates_used_when_counts_align(tmp_path: Path, monkeypatch) -> None:
    """When the ``.tdat`` colocalized count matches the export, its coordinates are used.

    The committed ``.tdat`` (250 colocalized) never aligns to the 4-molecule export, so the
    ``source == "tdat"`` honoured branch is reached by simulating an aligned ``.tdat``
    coordinate set — proving the plan's choice propagates end-to-end (no fallback warning,
    ``source == "tdat"`` on the summary, the ``.tdat`` coordinates written).
    """
    export = read_deeplasi_mat(_MAT)
    real_recover = recover_io.recover_coordinates

    def fake_recover(*, tdat=None, mat=None, prefer="tdat"):
        if tdat is not None:  # an aligned .tdat: colocalized count == the traced export
            return RecoveredCoordinates(
                donor_xy=export.donor_xy.copy(),
                acceptor_xy=export.acceptor_xy.copy(),
                source="tdat",
            )
        return real_recover(mat=mat, prefer=prefer)

    monkeypatch.setattr(recover_io, "recover_coordinates", fake_recover)

    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT, tdat=_TDAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="tdat",
    )

    e = execute_plan(_plan(recon), tmp_path / "out").executed[0]
    assert e.ok
    assert e.coordinate_source == "tdat"  # honoured, not fallen back
    assert e.warnings == ()  # no fallback advisory
    mols = _read_molecules(e.output_path)
    np.testing.assert_array_equal(mols["donor_xy"], export.donor_xy)


@pytest.mark.parametrize(
    "exc",
    [ValueError("simulated non-two-colour .tdat"), KeyError(1)],
    ids=["ValueError", "KeyError"],
)
def test_unrecoverable_tdat_coordinates_fall_back_to_mat(
    tmp_path: Path, monkeypatch, exc: Exception
) -> None:
    """A ``.tdat`` coordinate recovery raising ``ValueError`` **or** ``KeyError`` → ``.mat``.

    A non-two-colour ``.tdat`` raises ``ValueError``; a degenerate one (declared
    ``ChannelsWithData`` but an empty ``ParticlesColocalized``) raises ``KeyError`` — both
    must fall back to the mandatory ``.mat`` coordinates, not fail the acquisition.
    """
    export = read_deeplasi_mat(_MAT)
    real_recover = recover_io.recover_coordinates

    def fake_recover(*, tdat=None, mat=None, prefer="tdat"):
        if tdat is not None:
            raise exc
        return real_recover(mat=mat, prefer=prefer)

    monkeypatch.setattr(recover_io, "recover_coordinates", fake_recover)

    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT, tdat=_TDAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="tdat",
    )

    e = execute_plan(_plan(recon), tmp_path / "out").executed[0]
    assert e.ok
    assert e.coordinate_source == "mat"
    assert any("could not be recovered" in w for w in e.warnings)


def test_undecodable_tdat_degrades_to_mat_apparent_e(tmp_path: Path, monkeypatch) -> None:
    """An undecodable ``.tdat`` still reconstructs from the ``.mat`` (apparent-E), not fails.

    ``read_tdat`` raises on the unported Deep-LASI ``findPart`` modes 4/5, yet a
    ``.mat``-sourced reconstruct needs the ``.tdat`` only for its corrections — so the
    acquisition must degrade to apparent-E with a surfaced warning, never be recorded as a
    hard failure (it is fully reconstructable from the movie + ``.mat``).
    """

    def boom(_path):
        raise ValueError("Deep-LASI ParticleDetectionMode 4 is not supported")

    monkeypatch.setattr(tdat_io, "read_tdat", boom)

    export = read_deeplasi_mat(_MAT)
    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT, tdat=_TDAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
    )

    e = execute_plan(_plan(recon), tmp_path / "out").executed[0]
    assert e.ok  # reconstructed from the .mat despite the undecodable .tdat
    assert e.reconstruct is not None
    assert e.reconstruct.n_molecules == 4
    assert e.reconstruct.corrections_applied is False  # no corrections → apparent-E
    assert e.coordinate_source == "mat"
    assert any("could not be decoded" in w for w in e.warnings)
    mols = _read_molecules(e.output_path)
    assert {_decode(v) for v in mols["correction_method"]} == {METHOD_APPARENT_UNAVAILABLE}


def test_curated_reference_ignores_a_mismatched_txt(tmp_path: Path, monkeypatch) -> None:
    """A ``.txt`` whose molecule count differs from the export is not used as the reference.

    The SMD match must be against an export-row-aligned reference; a ``.txt`` covering a
    different molecule set is skipped for the ``.mat`` fallback rather than raising in the
    matcher (its row count would not equal ``recovered.n_molecules``).
    """
    export = read_deeplasi_mat(_MAT)
    real_read_txt = deeplasi_io.read_deeplasi_txt

    def fake_read_txt(path):
        t = real_read_txt(path)  # drop a molecule so the .txt count != the export count
        return DeepLasiTraces(
            donor_corrected=t.donor_corrected[:-1], acceptor_corrected=t.acceptor_corrected[:-1]
        )

    monkeypatch.setattr(deeplasi_io, "read_deeplasi_txt", fake_read_txt)

    movie = _write_movie(tmp_path / "mov.tif", export.n_frames)
    recon = _planned(
        _fileset(movie=movie, mat=_MAT, txt=_TXT, smd=_SMD4),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
    )

    e = execute_plan(_plan(recon), tmp_path / "out").executed[0]
    assert e.ok  # the mismatched .txt is ignored; matched against the .mat instead
    assert e.reconstruct is not None
    assert e.reconstruct.n_curated == 0  # .mat reference (~5e-6 diff) → no match under atol


# --------------------------------------------------------------------------- #
# analysis-only source handling
# --------------------------------------------------------------------------- #


def test_analysis_only_from_bare_txt(tmp_path: Path) -> None:
    """A bare Deep-LASI ``.txt`` (no SMD) imports as analysis-only."""
    ao = _planned(_fileset("ao_txt", txt=_TXT), WizardMode.ANALYSIS_ONLY)

    report = execute_plan(_plan(ao), tmp_path / "out")

    e = report.executed[0]
    assert e.ok
    assert e.analysis_only is not None
    assert e.analysis_only.source_kind == "txt"
    marker = read_analysis_only_marker(e.output_path)
    assert marker is not None
    assert marker.round_trip_available is False


def test_analysis_only_prefers_smd_over_txt(tmp_path: Path) -> None:
    """With both an SMD and a ``.txt`` present, the richer SMD source is used."""
    ao = _planned(_fileset("ao_both", smd=_SMD4, txt=_TXT), WizardMode.ANALYSIS_ONLY)

    report = execute_plan(_plan(ao), tmp_path / "out")

    assert report.ok
    assert report.executed[0].analysis_only.source_kind == "smd"


def test_analysis_only_seeds_categories(tmp_path: Path) -> None:
    """The plan's category seeds reach the analysis-only importer."""
    ao = _planned(_fileset("ao", smd=_SMD4), WizardMode.ANALYSIS_ONLY, categories=("a", "b"))

    report = execute_plan(_plan(ao), tmp_path / "out")

    assert report.executed[0].analysis_only.n_categories == 2


# --------------------------------------------------------------------------- #
# output naming + fail-soft / raise semantics
# --------------------------------------------------------------------------- #


def test_output_paths_named_by_plan(tmp_path: Path) -> None:
    """Each project is written at ``output_dir / output_name`` (created if absent)."""
    ao = _planned(
        _fileset("acq1", smd=_SMD4),
        WizardMode.ANALYSIS_ONLY,
        output_name="custom_name.tether",
    )
    out_dir = tmp_path / "nested" / "out"

    report = execute_plan(_plan(ao), out_dir)

    assert report.executed[0].output_path == out_dir / "custom_name.tether"
    assert report.executed[0].output_path.exists()


def test_fail_soft_records_error_and_continues(tmp_path: Path) -> None:
    """One bad acquisition is recorded (no partial output) while the batch continues."""
    export = read_deeplasi_mat(_MAT)
    bad_movie = _write_movie(tmp_path / "bad.tif", export.n_frames + 1)  # wrong frame count
    bad = _planned(
        _fileset("bad", movie=bad_movie, mat=_MAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
    )
    good = _planned(_fileset("good", smd=_SMD4), WizardMode.ANALYSIS_ONLY)

    report = execute_plan(_plan(bad, good), tmp_path / "out")

    assert not report.ok
    assert report.n_failed == 1
    assert report.n_ok == 1
    failed = report.failed[0]
    assert failed.key == "bad"
    assert not failed.ok
    assert "same movie" in failed.error  # reconstruct's frame-mismatch ValueError
    assert not failed.output_path.exists()  # atomic import ⇒ no partial output left behind
    assert report.succeeded[0].key == "good"
    assert report.succeeded[0].output_path.exists()


def test_raise_on_error_propagates_the_first_failure(tmp_path: Path) -> None:
    """``raise_on_error=True`` re-raises instead of recording the failure."""
    export = read_deeplasi_mat(_MAT)
    bad_movie = _write_movie(tmp_path / "bad.tif", export.n_frames + 1)
    bad = _planned(
        _fileset("bad", movie=bad_movie, mat=_MAT),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
    )

    with pytest.raises(ValueError, match="same movie"):
        execute_plan(_plan(bad), tmp_path / "out", raise_on_error=True)


def test_overwrite_guards_then_replaces(tmp_path: Path) -> None:
    """A second run refuses to clobber (fail-soft) until ``overwrite=True``."""
    ao = _planned(_fileset("acq", smd=_SMD4), WizardMode.ANALYSIS_ONLY)

    assert execute_plan(_plan(ao), tmp_path / "out").ok

    clobber = execute_plan(_plan(ao), tmp_path / "out")
    assert not clobber.ok
    assert "FileExistsError" in clobber.failed[0].error

    assert execute_plan(_plan(ao), tmp_path / "out", overwrite=True).ok


def test_empty_plan_is_a_no_op(tmp_path: Path) -> None:
    """A plan with no runnable acquisitions runs nothing and is not ``ok``."""
    report = execute_plan(_plan(), tmp_path / "out")

    assert report.executed == ()
    assert report.n_ok == 0
    assert report.ok is False


# --------------------------------------------------------------------------- #
# the one-project layout (#1668, ADR-0117)
# --------------------------------------------------------------------------- #

_TRACES = tuple(
    f"{c}_{q}" for c in ("donor", "acceptor") for q in ("corrected", "raw", "background")
)
#: The molecule columns that carry the movie's random id; every other column must match.
_PER_FILE = {"molecule_id", "movie_id"}


def _recon(tmp_path: Path, key: str, value: int, **kw) -> PlannedAcquisition:
    """A reconstruct entry over the committed fixtures with its own stand-in movie."""
    export = read_deeplasi_mat(_MAT)
    (tmp_path / "raw").mkdir(exist_ok=True)
    movie = _write_movie(
        tmp_path / "raw" / f"{key}.tif", kw.pop("n_frames", export.n_frames), value=value
    )
    files = {"mat": _MAT, "txt": _TXT, "smd": _SMD4, **kw.pop("files", {})}
    return _planned(
        _fileset(key, movie=movie, **files),
        WizardMode.RECONSTRUCT,
        coordinate_source="mat",
        **kw,
    )


def _labels(path: Path, keys: set[str]) -> list[tuple]:
    with h5py.File(path, "r") as f:
        rows = f["labels"]["table"][:]
    fields = [n for n in rows.dtype.names if n != "timestamp"]
    return sorted(
        tuple(_decode(r[n]) if r.dtype[n].kind in "SOU" else r[n].item() for n in fields)
        for r in rows
        if _decode(r["molecule_key"]) in keys
    )


def test_one_project_holds_each_acquisition_as_its_own_project_would(tmp_path: Path) -> None:
    a = _recon(
        tmp_path, "acq_010", 0, categories=("dynamic", "static", "noise"), files={"tdat": _TDAT}
    )
    b = _recon(tmp_path, "acq_011", 1, categories=("static", "stuck"))

    alone = execute_plan(_plan(a, b), tmp_path / "per")
    one = execute_plan(_one(a, b), tmp_path / "one")

    assert alone.ok and one.ok
    project = tmp_path / "one" / "pooled.tether"
    assert one.projects == (project,)
    assert [e.output_path for e in one.executed] == [project, project]
    assert [e.appended for e in one.executed] == [False, True]
    n = read_deeplasi_mat(_MAT).n_molecules
    with h5py.File(project, "r") as f:
        assert f["movies"]["table"].shape == (2,)
        pooled = f["molecules"]["table"][:]
        pooled_traces = {name: f["traces"][name][:] for name in _TRACES}
    assert pooled.shape == (2 * n,)
    for i, entry in enumerate(alone.executed):
        rows = slice(i * n, (i + 1) * n)
        with h5py.File(entry.output_path, "r") as f:
            own = f["molecules"]["table"][:]
            for name in _TRACES:
                np.testing.assert_array_equal(pooled_traces[name][rows], f["traces"][name][:])
        for column in own.dtype.names:
            if column not in _PER_FILE:
                np.testing.assert_array_equal(pooled[column][rows], own[column], err_msg=column)
        keys = {_decode(k) for k in own["molecule_key"]}
        assert _labels(project, keys) == _labels(entry.output_path, keys)
    condition_id = _decode(pooled["condition_id"][0])
    assert conditions.read_category_list(project, condition_id).categories == (
        "dynamic",
        "static",
        "noise",
        "stuck",
    )


def test_each_append_holds_the_lock_and_a_held_project_is_refused(
    tmp_path: Path, monkeypatch
) -> None:
    project = tmp_path / "out" / "pooled.tether"
    real_append = reconstruct_module.add_reconstruction_to_project
    holders: list[object] = []

    def spy(path, **kwargs):
        holders.append(lock.read_lock(path))
        return real_append(path, **kwargs)

    monkeypatch.setattr(reconstruct_module, "add_reconstruction_to_project", spy)
    a, b, c = (_recon(tmp_path, f"acq_01{i}", i) for i in range(3))

    real_create = deeplasi_service.reconstruct_acquisition
    states: dict[str, bytes] = {}

    def create_then_held(fileset, out, **kwargs):
        done = real_create(fileset, out, **kwargs)
        lock.acquire(out, identity=lock.LockIdentity(host="OTHER", user="bob", pid=999))
        states["held"] = out.read_bytes()
        return done

    monkeypatch.setattr(deeplasi_service, "reconstruct_acquisition", create_then_held)
    refused = execute_plan(_one(a, b), tmp_path / "out")

    assert [e.ok for e in refused.executed] == [True, False]
    assert refused.failed[0].key == "acq_011"
    assert "LockedError" in refused.failed[0].error
    assert "bob@OTHER" in refused.failed[0].error  # the message names the holder
    assert project.read_bytes() == states["held"]
    assert holders == []  # refused before the append began

    monkeypatch.setattr(deeplasi_service, "reconstruct_acquisition", real_create)
    project.unlink()
    lock.lock_path(project).unlink()
    assert execute_plan(_one(a, b, c), tmp_path / "out").ok
    assert len(holders) == 2
    assert all(h is not None for h in holders)  # each append ran with the lock held
    assert lock.read_lock(project) is None  # and released it


def test_a_failed_acquisition_leaves_the_one_project_byte_for_byte(
    tmp_path: Path, monkeypatch
) -> None:
    export = read_deeplasi_mat(_MAT)
    good = _recon(tmp_path, "acq_010", 0)
    bad = _recon(tmp_path, "acq_011", 1, n_frames=export.n_frames + 1)  # wrong frame count
    late = _recon(tmp_path, "acq_012", 2)
    real_append = deeplasi_service.append_acquisition
    seen: list[tuple[str, bytes, bytes]] = []

    def watch(fileset, project, **kwargs):
        before = project.read_bytes()
        try:
            return real_append(fileset, project, **kwargs)
        except Exception:
            seen.append((fileset.key, before, project.read_bytes()))
            raise

    monkeypatch.setattr(deeplasi_service, "append_acquisition", watch)

    report = execute_plan(_one(good, bad, late), tmp_path / "out")

    project = tmp_path / "out" / "pooled.tether"
    assert [e.ok for e in report.executed] == [True, False, True]
    failed = report.failed[0]
    assert failed.key == "acq_011"  # the report names it
    assert failed.output_path == project
    assert "same movie" in failed.error
    ((key, before, after),) = seen
    assert key == "acq_011"
    assert after == before
    with h5py.File(project, "r") as f:
        assert f["movies"]["table"].shape == (2,)
    assert not list((tmp_path / "out").glob("*.tmp"))


@pytest.mark.parametrize("change", ["replace", "remove"])
def test_a_one_project_replaced_between_acquisitions_takes_no_append(
    tmp_path: Path, monkeypatch, change: str
) -> None:
    # #1777: each append takes the writer lock again, so another writer may replace the
    # one project between two acquisitions; no later acquisition is appended to it.
    a, b, c = (_recon(tmp_path, f"acq_01{i}", i) for i in range(3))
    project = tmp_path / "out" / "pooled.tether"
    replacement = tmp_path / "replacement.tether"
    assert execute_plan(_plan(_recon(tmp_path, "other", 7)), tmp_path / "other").ok
    (tmp_path / "other" / "other.tether").replace(replacement)
    expected = replacement.read_bytes()
    real_append = deeplasi_service.append_acquisition
    changed: list[str] = []

    def change_then_append(fileset, target, **kwargs):
        if not changed:
            changed.append(fileset.key)
            with lock.publish_lock(target) as guard:
                guard()
                if change == "replace":
                    replacement.replace(target)
                else:
                    target.unlink()
        return real_append(fileset, target, **kwargs)

    monkeypatch.setattr(deeplasi_service, "append_acquisition", change_then_append)

    report = execute_plan(_one(a, b, c), tmp_path / "out")

    assert changed == ["acq_011"]
    assert [e.ok for e in report.executed] == [True, False, False]
    reason = "was replaced" if change == "replace" else "is no longer there"
    for failed in report.failed:
        assert failed.error.startswith(f"ProjectReplacedError: {project} {reason}")
    if change == "replace":
        assert project.read_bytes() == expected  # the replacement took no acquisition
    else:
        assert not project.exists()


def test_when_the_first_reconstruction_fails_the_next_one_creates_the_project(
    tmp_path: Path,
) -> None:
    export = read_deeplasi_mat(_MAT)
    bad = _recon(tmp_path, "acq_010", 0, n_frames=export.n_frames + 1)
    good = _recon(tmp_path, "acq_011", 1)

    report = execute_plan(_one(bad, good), tmp_path / "out")

    assert [(e.ok, e.appended) for e in report.executed] == [(False, False), (True, False)]
    assert report.projects == (tmp_path / "out" / "pooled.tether",)


def test_the_one_project_is_a_new_project_only(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "pooled.tether").write_bytes(b"someone else's project")
    a, b = _recon(tmp_path, "acq_010", 0), _recon(tmp_path, "acq_011", 1)

    report = execute_plan(_one(a, b), out)

    assert report.n_ok == 0
    assert all("FileExistsError" in e.error for e in report.executed)
    assert (out / "pooled.tether").read_bytes() == b"someone else's project"


def test_analysis_only_writes_its_own_project_in_the_one_project_layout(tmp_path: Path) -> None:
    a = _recon(tmp_path, "acq_010", 0)
    ao = _planned(_fileset("ao_smd", smd=_SMD4), WizardMode.ANALYSIS_ONLY)
    b = _recon(tmp_path, "acq_011", 1)

    report = execute_plan(_one(a, ao, b), tmp_path / "out")

    assert report.ok
    out = tmp_path / "out"
    assert report.projects == (out / "pooled.tether", out / "ao_smd.tether")
    assert read_analysis_only_marker(out / "ao_smd.tether") is not None


def test_the_one_project_layout_needs_a_project_name_of_its_own(tmp_path: Path) -> None:
    a = _recon(tmp_path, "acq_010", 0)
    with pytest.raises(ValueError, match="needs a project name"):
        execute_plan(_plan(a, layout=ProjectLayout.ONE_PROJECT), tmp_path / "out")
    ao = _planned(_fileset("ao", smd=_SMD4), WizardMode.ANALYSIS_ONLY, output_name="Pooled.tether")
    with pytest.raises(ValueError, match="has the output name of ao"):
        execute_plan(_one(a, ao), tmp_path / "out", overwrite=True)
    assert not (tmp_path / "out").exists()
    # With no reconstruction there is no one project, so neither check applies (as the
    # wizard's summary says).
    assert execute_plan(_one(ao), tmp_path / "out").projects == (
        tmp_path / "out" / "Pooled.tether",
    )
    nameless = _plan(ao, layout=ProjectLayout.ONE_PROJECT)
    assert execute_plan(nameless, tmp_path / "out2").ok
