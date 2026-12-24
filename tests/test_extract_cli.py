# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether extract`` CLI + native extraction pipeline (M1 S9 PR-B).

End-to-end structural coverage of :func:`tether.project.extract.extract_movie`
and the ``tether extract`` argparse handler, on a *synthetic* dual-channel
big-endian TIFF (donor/acceptor Gaussians related by a known +1 px translation).
This locks the wiring open_movie -> split -> detect -> prealign+pair -> fit ->
colocalize -> integrate -> write_extraction and that it yields a valid ``.tether``.

The real recall/Pearson/RMS extraction-vs-Deep-LASI acceptance oracle (PRD §8
NFR-VALID(a)) needs the gated full-movie fixture + full Deep-LASI export and lands
in the follow-up PR (S9 PR-C); these synthetic tests deliberately assert
structure/round-trip, not scientific accuracy.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from dataclasses import asdict, fields, replace
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

import h5py  # noqa: E402
import numpy as np  # noqa: E402
import tifffile  # noqa: E402

from tether.cli import build_parser, main  # noqa: E402
from tether.extract_choices import DETECTION_MODES  # noqa: E402
from tether.imaging.calibrate import LOW_CONFIDENCE_TAG  # noqa: E402
from tether.imaging.detect import ParticleDetectionMode  # noqa: E402
from tether.imaging.extract import read_molecules, read_patches, read_traces  # noqa: E402
from tether.imaging.register import PolyTransform2D, TmapChannel  # noqa: E402
from tether.io.generations import read_generations  # noqa: E402
from tether.io.schema import SCHEMA_VERSION, assert_is_compatible_project  # noqa: E402
from tether.project.extract import ExtractionError, ExtractOptions, extract_movie  # noqa: E402

_BG = 80.0
_AMP = 400.0
_SIGMA = 1.5
_SHAPE = (64, 96)  # 48-px-wide halves: room for the default 21-px aperture
_N_FRAMES = 12
_WINDOW = 21  # aperture/crop-box side (default); ring_outer=8 needs window >= 16

# Donor spots live in the left half (full-frame x == within-half x);
# the acceptor copy is +1 px in x in *its* half (full-frame x = within + 48).
_DONOR_CENTERS = np.array([[12.0, 12.0], [24.0, 40.0], [16.0, 52.0]])
_ACCEPTOR_CENTERS = np.array([[61.0, 12.0], [73.0, 40.0], [65.0, 52.0]])


def _as_str(value: object) -> str:
    return value.decode() if isinstance(value, bytes | bytearray) else str(value)


def _gaussian_frame(
    centers: np.ndarray, amplitudes: np.ndarray | None = None, shape: tuple[int, int] = _SHAPE
) -> np.ndarray:
    """One frame of Gaussian spots on a flat background; ``amplitudes`` default ``_AMP``."""
    if amplitudes is None:
        amplitudes = np.full(len(centers), _AMP)
    frame = np.full(shape, _BG, dtype=np.float64)
    rows, cols = np.mgrid[0 : shape[0], 0 : shape[1]]
    for (x, y), amp in zip(centers, amplitudes, strict=True):
        frame += amp * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * _SIGMA**2))
    return frame


def _write_movie(
    path,
    donor_centers=_DONOR_CENTERS,
    acceptor_centers=_ACCEPTOR_CENTERS,
    *,
    acceptor_amp: float = _AMP,
    shape: tuple[int, int] = _SHAPE,
) -> None:
    """Write a synthetic dual-channel big-endian uint16 movie (donor | acceptor).

    Donor spots have amplitude ``_AMP``; acceptor spots ``acceptor_amp`` (default the
    same), so a test can tell a trace read from the acceptor half from one read from
    the donor half.
    """
    amplitudes = np.concatenate(
        [np.full(len(donor_centers), _AMP), np.full(len(acceptor_centers), acceptor_amp)]
    )
    frame = _gaussian_frame(np.vstack([donor_centers, acceptor_centers]), amplitudes, shape)
    stack = np.broadcast_to(frame, (_N_FRAMES, *shape))
    be = np.ascontiguousarray(stack, dtype=">u2")
    tifffile.imwrite(path, be, photometric="minisblack", byteorder=">")


def _make_movie(
    tmp_path, *, acceptor_centers=_ACCEPTOR_CENTERS, name=None, acceptor_amp: float = _AMP
) -> object:
    movie = tmp_path / (name or "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif")
    _write_movie(movie, _DONOR_CENTERS, acceptor_centers, acceptor_amp=acceptor_amp)
    return movie


# --- the pipeline ------------------------------------------------------------


def test_extract_movie_creates_valid_project(tmp_path) -> None:
    movie = _make_movie(tmp_path)
    out = tmp_path / "video10.tether"

    summary = extract_movie(movie, out, options=ExtractOptions(window=_WINDOW))

    # A valid, schema-compatible project was written.
    assert out.exists()
    assert assert_is_compatible_project(out) == SCHEMA_VERSION

    # All three colocalized molecules survived the crop-box guardrail.
    assert summary.n_molecules == 3
    assert summary.n_control_points >= 2
    assert summary.low_confidence_registration is False
    assert summary.molecule_tags == ()

    mols = read_molecules(out)
    assert len(mols) == 3
    # Donor coordinates round-trip to the placed centers (snap is exact).
    got = {tuple(np.round(xy).astype(int)) for xy in mols["donor_xy"]}
    expected = {tuple(c.astype(int)) for c in _DONOR_CENTERS}
    assert got == expected
    # Provisional condition id + provenance are populated from the filename
    # (HDF5 string fields round-trip as bytes).
    assert all(_as_str(cid) for cid in mols["condition_id_provisional"])
    assert all(_as_str(name).endswith("_010.tif") for name in mols["source_filename"])
    # Apparent-E substrate: no correction yet (M3).
    assert np.all(np.isnan(mols["alpha"]))
    assert not any(LOW_CONFIDENCE_TAG in _as_str(t) for t in mols["tags"])

    # Traces are zero-padded to the experiment max-T (here == native T).
    traces = read_traces(out)
    assert traces["donor_corrected"].shape == (3, _N_FRAMES)
    assert traces["acceptor_corrected"].shape == (3, _N_FRAMES)

    # Cached curation patches at the requested window.
    patches = read_patches(out)
    assert patches["donor"].shape == (3, _WINDOW, _WINDOW)
    assert patches["acceptor"].shape == (3, _WINDOW, _WINDOW)

    # The registration was persisted and the single movie row links to it; the
    # effective tunables + app version are stamped into /settings/extraction.
    with h5py.File(out, "r") as f:
        assert summary.calibration_id in f["/calibration"]
        movies = f["/movies/table"]
        assert movies.shape[0] == 1
        assert _as_str(movies["calibration_id"][0]) == summary.calibration_id
        assert _as_str(movies["sha256"][0])  # non-empty content hash

        profile = json.loads(_as_str(f["/settings/extraction"].attrs["profile_json"]))
        assert profile["pipeline"] == "native"
        assert profile["registration_source"] == "native"
        assert profile["window"] == _WINDOW
        assert profile["app_version"]  # version stamped (NFR-REPRO)


def test_extract_publish_guard_failure_preserves_existing_output(tmp_path) -> None:
    movie = _make_movie(tmp_path)
    out = tmp_path / "guarded.tether"
    original = b"existing checkpoint"
    out.write_bytes(original)
    guard_called = False

    def reject_publish() -> None:
        nonlocal guard_called
        guard_called = True
        raise RuntimeError("destination lock ownership changed before publish")

    with pytest.raises(ExtractionError, match="lock ownership changed before publish"):
        extract_movie(
            movie,
            out,
            options=ExtractOptions(window=_WINDOW),
            overwrite=True,
            publish_guard=reject_publish,
        )

    assert guard_called
    assert out.read_bytes() == original
    assert list(tmp_path.glob("guarded.tether.*.tmp")) == []


def test_cli_main_extract_succeeds(tmp_path, capsys) -> None:
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"

    rc = main(["extract", str(movie), "-o", str(out), "--window", str(_WINDOW)])

    assert rc == 0
    assert assert_is_compatible_project(out) == SCHEMA_VERSION
    assert "Extracted 3 molecule(s)" in capsys.readouterr().out


def test_cli_extract_warns_about_onedrive_conflict_copies(tmp_path, capsys) -> None:
    # #560 / PRD §5.4: a project the CLI opens that has a sync-conflict sibling gets a
    # stderr warning naming it; the copy is untouched and the exit code is unchanged.
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    onedrive = tmp_path / "out-DESKTOP-AB12.tether"
    numbered = tmp_path / "out (1).tether"
    onedrive.write_bytes(b"copy")
    numbered.write_bytes(b"copy")

    rc = main(["extract", str(movie), "-o", str(out), "--window", str(_WINDOW)])

    assert rc == 0
    err = capsys.readouterr().err
    assert "  warning: 2 possible OneDrive/SharePoint conflict copies beside out.tether:" in err
    assert "out-DESKTOP-AB12.tether" in err
    assert "out (1).tether" in err
    assert onedrive.read_bytes() == b"copy"
    assert numbered.read_bytes() == b"copy"


def test_cli_extract_without_conflict_copies_prints_no_conflict_warning(tmp_path, capsys) -> None:
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"

    rc = main(["extract", str(movie), "-o", str(out), "--window", str(_WINDOW)])

    assert rc == 0
    assert "conflict cop" not in capsys.readouterr().err


# --- error handling ----------------------------------------------------------


def test_extract_refuses_existing_output_without_overwrite(tmp_path, capsys) -> None:
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    out.write_bytes(b"not a project")

    rc = main(["extract", str(movie), "-o", str(out), "--window", str(_WINDOW)])
    assert rc == 1
    assert "output exists" in capsys.readouterr().err

    # --overwrite replaces it with a real project.
    rc = main(["extract", str(movie), "-o", str(out), "--window", str(_WINDOW), "--overwrite"])
    assert rc == 0
    assert assert_is_compatible_project(out) == SCHEMA_VERSION


def test_extract_missing_movie_reports_error(tmp_path, capsys) -> None:
    out = tmp_path / "out.tether"
    rc = main(["extract", str(tmp_path / "nope.tif"), "-o", str(out)])
    assert rc == 1
    assert "movie not found" in capsys.readouterr().err
    assert not out.exists()


def test_overwrite_into_a_missing_directory_reports_error(tmp_path, capsys) -> None:
    # --overwrite takes the destination lock before extraction starts, so a
    # missing parent directory fails there; it is still a one-line error (#346).
    movie = _make_movie(tmp_path)
    out = tmp_path / "missing" / "out.tether"

    rc = main(["extract", str(movie), "-o", str(out), "--window", str(_WINDOW), "--overwrite"])

    assert rc == 1
    assert capsys.readouterr().err.startswith("tether extract: ")
    assert not out.parent.exists()


def test_extract_movie_rejects_bad_option() -> None:
    with pytest.raises(ExtractionError):
        ExtractOptions(donor_side="middle")


def test_extract_subcommand_requires_output() -> None:
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["extract", "movie.tif"])  # missing -o/--output


def test_extract_rejects_even_window(tmp_path, capsys) -> None:
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    rc = main(["extract", str(movie), "-o", str(out), "--window", "20"])
    assert rc == 1
    assert "odd" in capsys.readouterr().err
    assert not out.exists()


def test_extract_rejects_unreadable_movie(tmp_path, capsys) -> None:
    bogus = tmp_path / "bogus_010.tif"
    bogus.write_bytes(b"this is not a tiff")
    out = tmp_path / "out.tether"
    rc = main(["extract", str(bogus), "-o", str(out)])
    assert rc == 1
    assert "could not extract" in capsys.readouterr().err
    assert not out.exists()


def test_extract_rejects_bad_donor_side(tmp_path, capsys) -> None:
    # A bad --donor-side is refused by argparse (usage exit 2, #654) before any file is
    # opened; the library check still refuses it for a programmatic caller.
    with pytest.raises(ExtractionError, match="donor_side"):
        ExtractOptions(donor_side="upside")
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    with pytest.raises(SystemExit) as exc:
        main(["extract", str(movie), "-o", str(out), "--donor-side", "upside"])
    assert exc.value.code == 2
    assert "invalid choice: 'upside'" in capsys.readouterr().err
    assert not out.exists()


def test_detection_choices_match_the_detector_enum() -> None:
    # The CLI choices and ExtractOptions use DETECTION_MODES; the detectors dispatch
    # on ParticleDetectionMode. The two must name the same modes in the same order.
    assert tuple(m.value for m in ParticleDetectionMode) == DETECTION_MODES


def test_extract_too_few_control_points_errors(tmp_path, capsys) -> None:
    # One spot per half -> at most one matched pair -> registration cannot fit.
    movie = tmp_path / "single_010.tif"
    _write_movie(movie, np.array([[16.0, 32.0]]), np.array([[64.0, 32.0]]))
    out = tmp_path / "out.tether"
    rc = main(["extract", str(movie), "-o", str(out)])
    assert rc == 1
    assert "registration failed" in capsys.readouterr().err
    assert not out.exists()


# --- registration branches ---------------------------------------------------


def test_extract_donor_side_right_uses_right_half(tmp_path) -> None:
    # With donor_side="right" the donor channel IS the right half, so the donor
    # coordinates are that half's spots (the acceptor pattern), not the left's.
    movie = _make_movie(tmp_path)
    out = tmp_path / "right.tether"
    summary = extract_movie(movie, out, options=ExtractOptions(donor_side="right"))
    assert summary.n_molecules == 3
    mols = read_molecules(out)
    got = {tuple(np.round(xy).astype(int)) for xy in mols["donor_xy"]}
    right_half = {(int(x - 48), int(y)) for x, y in _ACCEPTOR_CENTERS}  # within-half coords
    assert got == right_half
    assert got != {tuple(c.astype(int)) for c in _DONOR_CENTERS}


def test_extract_similarity_prealign_is_dispatched(tmp_path, monkeypatch) -> None:
    # Verify the similarity branch is actually selected (the test would otherwise
    # pass even if --prealign were ignored and the default translation path ran).
    import tether.project.extract as ext

    called = {}
    real = ext.estimate_similarity_prealign

    def spy(*args, **kwargs):
        called["similarity"] = True
        return real(*args, **kwargs)

    monkeypatch.setattr(ext, "estimate_similarity_prealign", spy)
    movie = _make_movie(tmp_path)
    out = tmp_path / "sim.tether"
    summary = ext.extract_movie(movie, out, options=ExtractOptions(prealign="similarity"))
    assert called.get("similarity") is True
    assert summary.n_molecules == 3


# A uniform ~+2 px x-shift (so the phase-correlation prealign locks on) plus a
# +1 px outlier on one spot: donor + [(+2,0),(+2,0),(+3,0)]. All three still pair,
# but the residual (~0.34 px) exceeds a deliberately tightened gate.
_OVER_GATE_ACCEPTOR = np.array([[62.0, 12.0], [74.0, 40.0], [67.0, 52.0]])


def test_low_confidence_registration_flags_not_drops(tmp_path) -> None:
    movie = _make_movie(tmp_path, acceptor_centers=_OVER_GATE_ACCEPTOR, name="warp_010.tif")
    out = tmp_path / "warp.tether"
    summary = extract_movie(movie, out, options=ExtractOptions(rms_gate=0.2))
    # ADR-0014 contract: an over-gate fit is flagged, never dropped.
    assert summary.low_confidence_registration is True
    assert summary.rms_residual > 0.2
    assert summary.molecule_tags == (LOW_CONFIDENCE_TAG,)
    assert summary.n_molecules == 3
    mols = read_molecules(out)
    assert all(LOW_CONFIDENCE_TAG in _as_str(t) for t in mols["tags"])


# --- imported .tmap registration path (S9 PR-C1; §7.1 "native AND imported") --
#
# The one committed .tmap is the bead map in the Git LFS large tier (the MCOS
# format is impractical to author): test_register.py decodes it, and the last test
# of this block runs it end to end. The required-matrix tests exercise the imported
# branch by reconstructing TmapChannel objects in memory -- the same shape read_tmap
# returns -- encoding the same +1 px map the native fit recovers, and monkeypatching
# the decode at the extract.py seam.


def _synthetic_tmap_channels(
    *, acceptor_rotation=None, acceptor_flip=None
) -> dict[int, TmapChannel]:
    """Decoded-.tmap channels for the synthetic movie: donor=left, acceptor=right.

    The acceptor's reference->channel transform is the +1 px x translation that
    relates the synthetic halves (1-based MATLAB frame), so an imported extraction
    must match the native fit (apply-both parity, §7.1 / §9 M1). Crops are the L/R
    halves of ``_SHAPE`` ([[y1, x1], [y2, x2]] as Deep-LASI stores them).

    ``acceptor_rotation`` / ``acceptor_flip`` default to identity (empty, as the
    real UCKOPSB .tmap stores them); pass another stored value to exercise the
    rotation/flip decode (#559).
    """
    eye = np.eye(3)
    identity = PolyTransform2D(
        a=np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0]),
        b=np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0]),
        norm_xy=eye,
        norm_uv=eye,
    )
    ref_to_acceptor = PolyTransform2D(  # u = x + 1, v = y
        a=np.array([1.0, 1.0, 0.0, 0.0, 0.0, 0.0]),
        b=np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0]),
        norm_xy=eye,
        norm_uv=eye,
    )
    acceptor_to_ref = PolyTransform2D(  # x = u - 1, y = v
        a=np.array([-1.0, 1.0, 0.0, 0.0, 0.0, 0.0]),
        b=np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0]),
        norm_xy=eye,
        norm_uv=eye,
    )
    no_particles = np.zeros((0, 2))
    donor = TmapChannel(
        channel_id=0,
        crop=np.array([[1, 1], [64, 48]]),  # left half
        map_particles=no_particles,
        ref_to_channel=identity,  # reference->reference; unused by the builder
        channel_to_ref=identity,
    )
    acceptor = TmapChannel(
        channel_id=1,
        crop=np.array([[1, 49], [64, 96]]),  # right half
        map_particles=no_particles,
        ref_to_channel=ref_to_acceptor,
        channel_to_ref=acceptor_to_ref,
        rotation=np.array([]) if acceptor_rotation is None else np.asarray(acceptor_rotation),
        flip=np.array([]) if acceptor_flip is None else np.asarray(acceptor_flip),
    )
    return {0: donor, 1: acceptor}


def _stub_tmap(tmp_path) -> object:
    """A stub .tmap file; its bytes are never decoded (read_tmap is monkeypatched)."""
    path = tmp_path / "map.tmap"
    path.write_bytes(b"stub .tmap; decode is monkeypatched at the extract seam")
    return path


def test_extract_imported_tmap_creates_valid_project(tmp_path, monkeypatch) -> None:
    import tether.project.extract as ext

    channels = _synthetic_tmap_channels()
    monkeypatch.setattr(ext, "read_tmap", lambda _path: channels)
    # Acceptor spots at half the donor amplitude, so an acceptor read from the donor
    # half of the chip (a wrong moving-channel crop) shows in the traces (#732).
    movie = _make_movie(tmp_path, acceptor_amp=_AMP / 2)
    tmap = _stub_tmap(tmp_path)
    out = tmp_path / "imported.tether"

    summary = ext.extract_movie(movie, out, tmap=tmap, options=ExtractOptions(window=_WINDOW))

    assert assert_is_compatible_project(out) == SCHEMA_VERSION
    assert summary.registration_source == "imported"
    assert summary.n_molecules == 3
    # An imported bead map is trusted: no sample control points -> unknown residual,
    # so it is never flagged low-confidence (the molecule-domain scatter of a bead
    # map is colocalization, not registration, error -- ADR-0014).
    assert summary.n_control_points == 0
    assert np.isnan(summary.rms_residual)
    assert summary.low_confidence_registration is False
    assert summary.molecule_tags == ()

    mols = read_molecules(out)
    got = {tuple(np.round(xy).astype(int)) for xy in mols["donor_xy"]}
    assert got == {tuple(c.astype(int)) for c in _DONOR_CENTERS}
    assert not any(LOW_CONFIDENCE_TAG in _as_str(t) for t in mols["tags"])

    # Each channel is read from its own half at the .tmap's crop: the acceptor trace
    # of every molecule is half its donor trace, as placed. Read from the donor half,
    # the ratio is about 0.93 instead.
    traces = read_traces(out)
    ratio = traces["acceptor_corrected"].mean(axis=1) / traces["donor_corrected"].mean(axis=1)
    assert ratio.tolist() == pytest.approx([0.5] * 3, rel=0.02)

    # /settings records the imported source + the .tmap filename (NFR-REPRO); the
    # extraction pipeline itself stays native.
    with h5py.File(out, "r") as f:
        # /movies records each channel's own crop ([y1, x1, y2, x2], 1-based
        # inclusive): donor = the left half, acceptor = the right half.
        movie_row = f["/movies/table"][0]
        assert movie_row["donor_crop"].tolist() == [1, 1, 64, 48]
        assert movie_row["acceptor_crop"].tolist() == [1, 49, 64, 96]
        profile = json.loads(_as_str(f["/settings/extraction"].attrs["profile_json"]))
        assert profile["registration_source"] == "imported"
        assert profile["tmap_source"] == "map.tmap"
        assert profile["registration_rms_px"] is None  # NaN -> null
        assert profile["pipeline"] == "native"


def test_imported_tmap_matches_native_apply_both_parity(tmp_path, monkeypatch) -> None:
    # §7.1 / §9 M1: the imported .tmap warps to the same coordinates as a native
    # fit, so the two extractions yield the same molecules.
    movie = _make_movie(tmp_path)
    native_out = tmp_path / "native.tether"
    native = extract_movie(movie, native_out, options=ExtractOptions(window=_WINDOW))

    import tether.project.extract as ext

    monkeypatch.setattr(ext, "read_tmap", lambda _path: _synthetic_tmap_channels())
    imported_out = tmp_path / "imported.tether"
    imported = ext.extract_movie(
        movie, imported_out, tmap=_stub_tmap(tmp_path), options=ExtractOptions(window=_WINDOW)
    )

    assert imported.n_molecules == native.n_molecules == 3
    nat, imp = read_molecules(native_out), read_molecules(imported_out)
    np.testing.assert_allclose(
        np.array(sorted(imp["donor_xy"].tolist())),
        np.array(sorted(nat["donor_xy"].tolist())),
        atol=0.01,
    )
    # The donor-anchored acceptor read positions agree within a sub-pixel tolerance.
    np.testing.assert_allclose(
        np.array(sorted(imp["acceptor_xy"].tolist())),
        np.array(sorted(nat["acceptor_xy"].tolist())),
        atol=0.5,
    )


def test_cli_extract_with_tmap_succeeds(tmp_path, monkeypatch, capsys) -> None:
    import tether.project.extract as ext

    monkeypatch.setattr(ext, "read_tmap", lambda _path: _synthetic_tmap_channels())
    movie = _make_movie(tmp_path)
    tmap = _stub_tmap(tmp_path)
    out = tmp_path / "cli_imported.tether"

    rc = main(
        ["extract", str(movie), "-o", str(out), "--tmap", str(tmap), "--window", str(_WINDOW)]
    )

    assert rc == 0
    assert assert_is_compatible_project(out) == SCHEMA_VERSION
    output = capsys.readouterr().out
    assert "Extracted 3 molecule(s)" in output
    assert "imported from" in output


def test_extract_tmap_not_found_errors(tmp_path, capsys) -> None:
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    rc = main(["extract", str(movie), "-o", str(out), "--tmap", str(tmp_path / "nope.tmap")])
    assert rc == 1
    assert "tmap not found" in capsys.readouterr().err
    assert not out.exists()


def test_extract_undecodable_tmap_errors(tmp_path, monkeypatch, capsys) -> None:
    # A decode failure maps to a clean .tmap-centric ExtractionError (-> exit 1),
    # never a raw traceback, and nothing is written.
    import tether.project.extract as ext

    def _boom(_path):
        raise ValueError("not a Deep-LASI .tmap (no 'm' cell)")

    monkeypatch.setattr(ext, "read_tmap", _boom)
    movie = _make_movie(tmp_path)
    tmap = _stub_tmap(tmp_path)
    out = tmp_path / "out.tether"

    rc = main(["extract", str(movie), "-o", str(out), "--tmap", str(tmap)])
    assert rc == 1
    assert "could not use --tmap" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize(
    "acceptor_rotation", [None, np.array([[90.0]])], ids=["unturned", "turned"]
)
@pytest.mark.parametrize("bad_value", [1.9, 1 + 0.5j], ids=["fraction", "complex"])
def test_extract_non_integral_tmap_crop_errors(
    tmp_path, monkeypatch, capsys, acceptor_rotation, bad_value
) -> None:
    import tether.project.extract as ext

    channels = _synthetic_tmap_channels(acceptor_rotation=acceptor_rotation)
    channels[1] = replace(channels[1], crop=np.array([[bad_value, 49.0], [64.0, 96.0]]))
    monkeypatch.setattr(ext, "read_tmap", lambda _path: channels)
    movie = _make_movie(tmp_path)
    tmap = _stub_tmap(tmp_path)
    out = tmp_path / "out.tether"

    rc = main(["extract", str(movie), "-o", str(out), "--tmap", str(tmap)])
    assert rc == 1
    err = capsys.readouterr().err
    assert "could not use --tmap" in err
    assert "channel 1 crop" in err
    assert not out.exists()


# --- the reason that the window shows (#2198) ----------------------------------


def _refused_tmap(path: Path):
    import tether.project.extract as ext

    with pytest.raises(ext.MapUseError) as refused:
        ext._imported_registration_map(path)
    # The command line keeps the reader's words, and the log keeps the reader's error.
    assert str(refused.value) == f"could not use --tmap {path.name}: {refused.value.__cause__}"
    before, name, reason = refused.value.window_text.partition(f"{path.name}: ")
    assert before == "could not use the Deep-LASI .tmap " and name
    return reason


def _mat_bytes(**variables) -> bytes:
    from io import BytesIO

    from scipy.io import savemat

    out = BytesIO()
    savemat(out, variables)
    return out.getvalue()


@pytest.mark.parametrize(
    "content",
    [
        b"not a map",
        bytes(4096),
        _mat_bytes(x=np.eye(50))[:200],
        _mat_bytes(x=np.eye(3)),
        _mat_bytes(m=np.eye(3)),
    ],
    ids=["text", "zeros", "cut", "other-mat", "no-transforms"],
)
def test_the_window_gives_a_plain_reason_for_a_file_that_is_no_tmap(tmp_path, content) -> None:
    broken = tmp_path / "broken.tmap"
    broken.write_bytes(content)
    assert _refused_tmap(broken) == "the file is damaged or not a Deep-LASI .tmap"


def test_the_window_says_that_a_tmap_is_empty_or_cannot_be_opened(tmp_path) -> None:
    empty = tmp_path / "empty.tmap"
    empty.touch()
    assert _refused_tmap(empty) == "the file is empty"
    folder = tmp_path / "folder.tmap"
    folder.mkdir()
    for path in (folder, tmp_path / "gone.tmap"):
        assert _refused_tmap(path).startswith("the file cannot be opened (")


def test_the_window_says_when_the_file_system_fails_the_read(tmp_path, monkeypatch) -> None:
    import errno

    import tether.project.extract as ext

    def _fail(_path):
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(ext, "read_tmap", _fail)
    reason = _refused_tmap(_stub_tmap(tmp_path))
    assert reason == f"the file cannot be read ({os.strerror(errno.EIO)})"


def test_the_window_gives_a_plain_reason_for_channels_it_cannot_use(tmp_path, monkeypatch) -> None:
    import tether.project.extract as ext

    channels = _synthetic_tmap_channels(acceptor_rotation=np.array([[45.0]]))
    monkeypatch.setattr(ext, "read_tmap", lambda _path: channels)
    tmap = _stub_tmap(tmp_path)
    assert _refused_tmap(tmap) == (
        "Tether cannot use the crop, rotation or flip that it stores for a channel"
    )
    channels[2] = replace(channels[1], channel_id=2)
    assert _refused_tmap(tmap) == "Tether needs a .tmap of two channels, and this file has 3"


# --- imported .tmap rotation/flip (#559) ---------------------------------------
#
# Deep-LASI splits each channel with processImage: rotate (imrotate(I, -Rotation),
# a clockwise turn), then flip ([v, h]), then crop in the rotated/flipped frame. The
# .tmap polynomials live in that processed frame. So a raw movie whose channel is
# stored turned or mirrored, with a .tmap that names the turn, must split back to
# the identity-case halves and give the identity-case molecules.


def _clockwise(image: np.ndarray, rotation_deg: int) -> np.ndarray:
    return np.rot90(image, k=-(rotation_deg // 90))


def _flip(image: np.ndarray, flip: tuple[int, int]) -> np.ndarray:
    if flip[0]:
        image = image[::-1, :]
    if flip[1]:
        image = image[:, ::-1]
    return image


def _stored_region(half: np.ndarray, rotation_deg: int, flip: tuple[int, int]) -> np.ndarray:
    """The raw-frame pixels that rotate-then-flip into ``half`` (the inverse, by hand)."""
    return np.rot90(_flip(half, flip), k=rotation_deg // 90)


def _crop_after(
    raw_shape: tuple[int, int],
    rows: slice,
    cols: slice,
    rotation_deg: int,
    flip: tuple[int, int],
) -> list[int]:
    """1-based inclusive ``[y1, x1, y2, x2]`` of a raw region after rotate-then-flip."""
    wanted = np.zeros(raw_shape, dtype=bool)
    wanted[rows, cols] = True
    moved = _flip(_clockwise(wanted, rotation_deg), flip)
    r, c = np.nonzero(moved)
    return [int(r.min()) + 1, int(c.min()) + 1, int(r.max()) + 1, int(c.max()) + 1]


def _turned_movie_and_channels(
    tmp_path, *, donor: tuple[int, tuple[int, int]], acceptor: tuple[int, tuple[int, int]]
) -> tuple[object, dict[int, TmapChannel]]:
    """A raw movie whose halves are stored turned/mirrored, and the matching .tmap.

    The identity-case frame is the one :func:`_make_movie` writes (acceptor spots at
    half the donor amplitude). Each half is stored in the raw frame as the pixels
    that ``rotate -> flip`` turns back into that half, side by side (donor first),
    on the flat background. The .tmap channels keep the identity-case polynomials
    and carry the rotation, flip and the crop in the rotated/flipped frame.
    """
    amplitudes = np.concatenate(
        [np.full(len(_DONOR_CENTERS), _AMP), np.full(len(_ACCEPTOR_CENTERS), _AMP / 2)]
    )
    frame = _gaussian_frame(np.vstack([_DONOR_CENTERS, _ACCEPTOR_CENTERS]), amplitudes)
    half = _SHAPE[1] // 2
    halves = (frame[:, :half], frame[:, half:])
    stored = [
        _stored_region(h, rot, flip)
        for h, (rot, flip) in zip(halves, (donor, acceptor), strict=True)
    ]
    raw_shape = (max(r.shape[0] for r in stored), sum(r.shape[1] for r in stored))
    raw = np.full(raw_shape, _BG)
    crops = []
    col = 0
    for region, (rot, flip) in zip(stored, (donor, acceptor), strict=True):
        rows, cols = slice(0, region.shape[0]), slice(col, col + region.shape[1])
        raw[rows, cols] = region
        crops.append(_crop_after(raw_shape, rows, cols, rot, flip))
        col += region.shape[1]

    movie = tmp_path / "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif"
    stack = np.broadcast_to(raw, (_N_FRAMES, *raw_shape))
    tifffile.imwrite(
        movie, np.ascontiguousarray(stack, dtype=">u2"), photometric="minisblack", byteorder=">"
    )

    base = _synthetic_tmap_channels()
    channels = {
        cid: replace(
            base[cid],
            crop=np.array([[y1, x1], [y2, x2]]),
            rotation=np.array([[float(rot)]]),
            flip=np.array([list(flip)], dtype=np.uint8),
        )
        for cid, (rot, flip), (y1, x1, y2, x2) in zip((0, 1), (donor, acceptor), crops, strict=True)
    }
    return movie, channels


_IDENTITY = (0, (0, 0))
_TURNS = [
    pytest.param(_IDENTITY, (90, (0, 0)), id="acceptor-rot90"),
    pytest.param(_IDENTITY, (180, (0, 0)), id="acceptor-rot180"),
    pytest.param(_IDENTITY, (270, (0, 0)), id="acceptor-rot270"),
    pytest.param(_IDENTITY, (0, (1, 0)), id="acceptor-flip-v"),
    pytest.param(_IDENTITY, (0, (0, 1)), id="acceptor-flip-h"),
    pytest.param(_IDENTITY, (0, (1, 1)), id="acceptor-flip-vh"),
    pytest.param(_IDENTITY, (90, (1, 0)), id="acceptor-rot90-flip-v"),
    pytest.param((270, (0, 1)), _IDENTITY, id="donor-rot270-flip-h"),
    pytest.param((180, (0, 0)), (90, (0, 1)), id="both-turned"),
]


@pytest.mark.parametrize(("donor", "acceptor"), _TURNS)
def test_extract_imported_tmap_applies_rotation_and_flip(
    tmp_path, monkeypatch, donor, acceptor
) -> None:
    # #559: a .tmap channel with a rotation and/or a flip is applied, not refused,
    # and the extraction recovers the identity-case molecules.
    import tether.project.extract as ext
    from tether.imaging.split import process_image
    from tether.project.oracle import MATCH_TOL_PX, match_coordinates

    identity_channels = _synthetic_tmap_channels()
    monkeypatch.setattr(ext, "read_tmap", lambda _path: identity_channels)
    identity_dir = tmp_path / "identity"
    identity_dir.mkdir()
    identity_out = identity_dir / "identity.tether"
    ext.extract_movie(
        _make_movie(identity_dir, acceptor_amp=_AMP / 2),
        identity_out,
        tmap=_stub_tmap(identity_dir),
        options=ExtractOptions(window=_WINDOW),
    )

    turned_dir = tmp_path / "turned"
    turned_dir.mkdir()
    movie, channels = _turned_movie_and_channels(turned_dir, donor=donor, acceptor=acceptor)
    # The construction is right: each stored channel splits back to its identity half.
    raw = tifffile.imread(movie)[0].astype(np.float64)
    identity_raw = tifffile.imread(identity_dir / movie.name)[0].astype(np.float64)
    for cid, half in ((0, identity_raw[:, :48]), (1, identity_raw[:, 48:])):
        ch = channels[cid]
        got = process_image(
            raw, rotation_deg=ch.rotation_deg, crop=np.asarray(ch.crop).ravel(), flip=ch.flip_vh
        )
        np.testing.assert_array_equal(got, half)

    monkeypatch.setattr(ext, "read_tmap", lambda _path: channels)
    out = turned_dir / "turned.tether"
    summary = ext.extract_movie(
        movie, out, tmap=_stub_tmap(turned_dir), options=ExtractOptions(window=_WINDOW)
    )

    assert summary.registration_source == "imported"
    assert summary.n_molecules == 3
    want, got = read_molecules(identity_out), read_molecules(out)
    for key in ("donor_xy", "acceptor_xy"):
        matches = match_coordinates(want[key], got[key], tol_px=MATCH_TOL_PX)
        assert len(matches) == 3, key
        np.testing.assert_allclose(
            np.array(sorted(got[key].tolist())), np.array(sorted(want[key].tolist()))
        )
    traces = read_traces(out)
    ratio = traces["acceptor_corrected"].mean(axis=1) / traces["donor_corrected"].mean(axis=1)
    assert ratio.tolist() == pytest.approx([0.5] * 3, rel=0.02)

    # /movies records each channel's rotation and flip next to its crop.
    with h5py.File(out, "r") as f:
        row = f["/movies/table"][0]
        assert int(row["donor_rotation_deg"]) == donor[0]
        assert row["donor_flip"].tolist() == list(donor[1])
        assert int(row["acceptor_rotation_deg"]) == acceptor[0]
        assert row["acceptor_flip"].tolist() == list(acceptor[1])
        assert row["acceptor_crop"].tolist() == np.asarray(channels[1].crop).ravel().tolist()


@pytest.mark.parametrize(
    "geometry",
    [
        {"acceptor_rotation": np.array([45.0])},
        {"acceptor_rotation": np.array([90.0, 180.0])},
        {"acceptor_flip": np.array([2, 0])},
        {"acceptor_flip": np.array([1, 0, 1])},
    ],
    ids=["rotation-45", "rotation-two-values", "flip-value-2", "flip-three-values"],
)
def test_extract_imported_tmap_bad_rotation_or_flip_errors(
    tmp_path, monkeypatch, capsys, geometry
) -> None:
    # A stored rotation or flip that processImage could not have applied leaves the
    # split undefined: a clean .tmap-centric error (exit 1), nothing written.
    import tether.project.extract as ext

    channels = _synthetic_tmap_channels(**geometry)
    monkeypatch.setattr(ext, "read_tmap", lambda _path: channels)
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"

    rc = main(["extract", str(movie), "-o", str(out), "--tmap", str(_stub_tmap(tmp_path))])
    assert rc == 1
    err = capsys.readouterr().err
    assert "could not use --tmap" in err
    assert "Rotation" in err or "Flip" in err
    assert not out.exists()


_BEAD_TMAP = Path(__file__).resolve().parent / "fixtures" / "large" / "bead_prealign.tmap"
_BEAD_ORACLE = Path(__file__).resolve().parent / "fixtures" / "bead_prealign_oracle.npz"


@pytest.mark.large
def test_cli_extract_with_committed_bead_tmap(tmp_path, capsys) -> None:
    # #733 IMG-F2: one --tmap run with no monkeypatch, so read_tmap decodes a real file. The
    # acceptor copies sit where the bead oracle's ground-truth similarity puts them, which does
    # not depend on this decode; the similarity fits the map's polynomial to 0.19 px.
    if not _BEAD_TMAP.is_file() or _BEAD_TMAP.read_bytes()[:64].startswith(
        b"version https://git-lfs"
    ):
        pytest.skip("LFS large-tier fixture not materialized (default checkout)")
    oracle = np.load(_BEAD_ORACLE)
    theta = np.deg2rad(float(oracle["gt_rotation_deg"]))
    rot = np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
    donor = np.array([[60.0, 180.0], [150.0, 260.0], [200.0, 330.0]])  # full-frame [x, y]
    # crop-local acceptor -> donor is s*R*a + t, so a = R^T (d - t) / s (row vectors: @ R).
    local = (donor - oracle["donor_crop_offset"] - oracle["gt_translation"]) @ rot
    acceptor = local / float(oracle["gt_scale"]) + oracle["acceptor_crop_offset"]
    movie = tmp_path / "bead_check.tif"
    _write_movie(movie, donor, acceptor, shape=(512, 512))
    out = tmp_path / "bead.tether"

    rc = main(["extract", str(movie), "-o", str(out), "--tmap", str(_BEAD_TMAP)])

    assert rc == 0, capsys.readouterr().err
    mols = read_molecules(out)
    order = np.argsort(mols["donor_xy"][:, 0])
    np.testing.assert_allclose(mols["donor_xy"][order], donor, atol=0.01)
    # acceptor_xy is local to the acceptor channel, whose crop origin in this map is [256, 0].
    np.testing.assert_allclose(mols["acceptor_xy"][order] + [256.0, 0.0], acceptor, atol=0.5)


# --- selectable detection mode + threshold (S9 PR-C3c; PRD §11.2, ADR-0021) --
#
# The three detectors themselves are unit-tested in test_detect.py; here we lock
# that the extraction pipeline *selects* the mode/threshold and records the choice
# into /settings/extraction (NFR-REPRO). The synthetic movie's three clean
# Gaussians are detected identically by all three modes, so the molecule count is
# a stable invariant across modes (the per-detector behaviour differs only on the
# real, textured fixture, exercised by the gated oracle in PR-C3d).


def _extraction_profile(path) -> dict:
    """Read the JSON ``/settings/extraction`` provenance profile from a ``.tether``."""
    with h5py.File(path, "r") as f:
        return json.loads(_as_str(f["/settings/extraction"].attrs["profile_json"]))


def test_extract_default_records_wavelet_mode(tmp_path) -> None:
    # The default pipeline is the historical à trous detector, recorded verbatim.
    movie = _make_movie(tmp_path)
    out = tmp_path / "default.tether"
    summary = extract_movie(movie, out, options=ExtractOptions(window=_WINDOW))
    assert summary.n_molecules == 3
    profile = _extraction_profile(out)
    assert profile["detection_mode"] == "wavelet"
    assert profile["detection_threshold"] is None  # None -> JSON null


@pytest.mark.parametrize("mode", ["intensity", "bandpass"])
def test_extract_alternate_mode_is_recorded(tmp_path, mode) -> None:
    # A non-default mode + explicit threshold round-trips into /settings and still
    # produces a valid project with the same three synthetic molecules.
    movie = _make_movie(tmp_path)
    out = tmp_path / f"{mode}.tether"
    summary = extract_movie(
        movie,
        out,
        options=ExtractOptions(window=_WINDOW, detection_mode=mode, detection_threshold=0.4),
    )
    assert assert_is_compatible_project(out) == SCHEMA_VERSION
    assert summary.n_molecules == 3
    profile = _extraction_profile(out)
    assert profile["detection_mode"] == mode
    assert profile["detection_threshold"] == pytest.approx(0.4)


def test_extract_detection_mode_threshold_reach_the_detector(tmp_path, monkeypatch) -> None:
    # Prove the selected mode/threshold actually flow to the detector (the test
    # would otherwise pass even if _detect_channels ignored the options and ran
    # the default). Spy on the dispatch seam and capture its kwargs.
    import tether.project.extract as ext

    calls = []
    real = ext.detect_spots_by_mode

    def spy(image, **kwargs):
        calls.append(kwargs)
        return real(image, **kwargs)

    monkeypatch.setattr(ext, "detect_spots_by_mode", spy)
    movie = _make_movie(tmp_path)
    out = tmp_path / "spy.tether"
    ext.extract_movie(
        movie,
        out,
        options=ExtractOptions(detection_mode="bandpass", detection_threshold=0.7),
    )
    # Called once per half (donor + acceptor), both with the selected mode/threshold.
    assert len(calls) == 2
    assert all(c["mode"] == "bandpass" for c in calls)
    assert all(c["threshold"] == pytest.approx(0.7) for c in calls)


def test_extract_rejects_bad_detection_mode(tmp_path, capsys) -> None:
    # Programmatic: a bad mode fails fast with a clean ExtractionError.
    with pytest.raises(ExtractionError, match="detection_mode"):
        ExtractOptions(detection_mode="quantum")
    # Via the CLI argparse refuses it at parse time (usage exit 2, #654), as for
    # --donor-side.
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    with pytest.raises(SystemExit) as exc:
        main(["extract", str(movie), "-o", str(out), "--detection-mode", "quantum"])
    assert exc.value.code == 2
    assert "invalid choice: 'quantum'" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("bad", ["-0.1", "1.0", "1.5"])
def test_extract_rejects_out_of_range_detection_threshold(tmp_path, capsys, bad) -> None:
    # The detectors' domain is [0, 1); the boundary 1.0 and either side are refused.
    with pytest.raises(ExtractionError, match="detection_threshold"):
        ExtractOptions(detection_threshold=float(bad))
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    rc = main(["extract", str(movie), "-o", str(out), "--detection-threshold", bad])
    assert rc == 1
    assert "detection_threshold" in capsys.readouterr().err
    assert not out.exists()


def test_cli_detection_mode_threshold_flags_flow(tmp_path) -> None:
    # The CLI flags reach /settings/extraction end-to-end.
    movie = _make_movie(tmp_path)
    out = tmp_path / "cli_mode.tether"
    rc = main(
        [
            "extract",
            str(movie),
            "-o",
            str(out),
            "--window",
            str(_WINDOW),
            "--detection-mode",
            "intensity",
            "--detection-threshold",
            "0.55",
        ]
    )
    assert rc == 0
    profile = _extraction_profile(out)
    assert profile["detection_mode"] == "intensity"
    assert profile["detection_threshold"] == pytest.approx(0.55)


# --- imported .tdat detection-mode/threshold auto-apply (S9 PR-C3c-decode-A/B) --
#
# A movie carries no record of which findPart method/threshold detected it; a
# sibling Deep-LASI .tdat does (temp/ParticleDetectionMode + the per-channel MCOS
# DetectionThreshold). --tdat reads both and applies them, so a native
# re-extraction matches how the data was actually detected (NFR-REPRO). The
# .tdat-decode itself is unit-tested in test_tdat.py; here we lock the extract
# wiring + provenance for both a plain-leaf .tdat (mode only, no MCOS blob) and the
# committed MCOS-carrying fixture (mode + decoded threshold).

_TDAT_FIXTURE = Path(__file__).parent / "fixtures" / "tdat_coloc_slice.tdat"
_TDAT_FIXTURE_THRESHOLD = 0.330097  # reference (donor) channel DetectionThreshold


def _write_tdat(path, *, mode_code: float = 2.0) -> object:
    """Write a minimal .tdat carrying only ``temp/ParticleDetectionMode`` (no MCOS).

    Enough for the detection-settings reader (mode 2 == intensity); with no MCOS
    ``Channel`` blob the decoded threshold is ``None``. The heavier
    coordinate/correction/threshold decode is covered in test_tdat.py.
    """
    with h5py.File(path, "w") as f:
        temp = f.create_group("temp")
        ds = temp.create_dataset("ParticleDetectionMode", data=np.array([[mode_code]]))
        ds.attrs["MATLAB_class"] = np.bytes_("double")
    return path


def test_extract_tdat_applies_decoded_mode(tmp_path) -> None:
    # A .tdat with ParticleDetectionMode == 2 (intensity) overrides the default
    # wavelet; the applied mode is reported and recorded with its provenance.
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat", mode_code=2.0)
    out = tmp_path / "tdat.tether"
    summary = extract_movie(movie, out, tdat=tdat, options=ExtractOptions(window=_WINDOW))
    assert assert_is_compatible_project(out) == SCHEMA_VERSION
    assert summary.n_molecules == 3
    assert summary.detection_mode == "intensity"
    profile = _extraction_profile(out)
    assert profile["detection_mode"] == "intensity"
    assert profile["tdat_source"] == "data.tdat"
    # This .tdat carries no MCOS ``Channel`` blob, so no threshold is decoded: the
    # detector keeps its faithful default and None is recorded, not a fabricated
    # value. (The MCOS-carrying case is test_extract_tdat_applies_decoded_threshold.)
    assert profile["detection_threshold"] is None


def test_extract_tdat_preserves_caller_threshold(tmp_path) -> None:
    # A plain-leaf .tdat (no MCOS blob) supplies only the mode, decoding
    # threshold=None, so a caller-supplied threshold must SURVIVE the apply, not be
    # wiped to None -- guarding the ``else`` branch of the _apply_tdat_detection
    # threshold conditional against a regression that nulled it on the .tdat path.
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat", mode_code=2.0)  # intensity
    out = tmp_path / "keep.tether"
    summary = extract_movie(
        movie, out, tdat=tdat, options=ExtractOptions(window=_WINDOW, detection_threshold=0.3)
    )
    assert summary.detection_mode == "intensity"  # mode comes from the .tdat
    profile = _extraction_profile(out)
    assert profile["detection_mode"] == "intensity"
    assert profile["detection_threshold"] == pytest.approx(0.3)  # caller's threshold kept
    assert profile["tdat_source"] == "data.tdat"


def test_extract_tdat_applies_decoded_threshold(tmp_path) -> None:
    # An MCOS-carrying .tdat (the committed UCKOPSB fixture) supplies BOTH the mode
    # and the mapping-reference channel's decoded DetectionThreshold; the threshold
    # overrides the caller's and is recorded with its provenance (NFR-REPRO).
    movie = _make_movie(tmp_path)
    out = tmp_path / "tdat_threshold.tether"
    summary = extract_movie(
        movie,
        out,
        tdat=_TDAT_FIXTURE,
        options=ExtractOptions(window=_WINDOW, detection_threshold=0.3),  # overridden by the .tdat
    )
    assert summary.detection_mode == "intensity"
    profile = _extraction_profile(out)
    assert profile["detection_mode"] == "intensity"
    assert profile["detection_threshold"] == pytest.approx(_TDAT_FIXTURE_THRESHOLD)
    assert profile["tdat_source"] == "tdat_coloc_slice.tdat"


def test_extract_accepts_zero_detection_threshold(tmp_path) -> None:
    # 0.0 is the inclusive lower bound of the detectors' [0, 1) domain: it must be
    # ACCEPTED (locks `0.0 <=`, not `0.0 <`). The round-trip uses the default wavelet
    # mode (where the threshold is inert-but-recorded), so it is detector-independent.
    ExtractOptions(detection_threshold=0.0)  # must not raise
    movie = _make_movie(tmp_path)
    out = tmp_path / "zero.tether"
    extract_movie(movie, out, options=ExtractOptions(window=_WINDOW, detection_threshold=0.0))
    assert _extraction_profile(out)["detection_threshold"] == 0.0


def test_cli_extract_with_tdat_succeeds(tmp_path, capsys) -> None:
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat", mode_code=3.0)  # bandpass
    out = tmp_path / "cli_tdat.tether"
    rc = main(
        ["extract", str(movie), "-o", str(out), "--window", str(_WINDOW), "--tdat", str(tdat)]
    )
    assert rc == 0
    output = capsys.readouterr().out
    assert "Extracted 3 molecule(s)" in output
    assert "detection: mode 'bandpass' from" in output
    assert _extraction_profile(out)["detection_mode"] == "bandpass"


def test_extract_tdat_mode_reaches_the_detector(tmp_path, monkeypatch) -> None:
    # Prove the .tdat-decoded mode actually flows to the detector, not just the
    # provenance dict (the spy seam mirrors the --detection-mode flow test).
    import tether.project.extract as ext

    calls = []
    real = ext.detect_spots_by_mode
    monkeypatch.setattr(
        ext, "detect_spots_by_mode", lambda image, **kw: (calls.append(kw), real(image, **kw))[1]
    )
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat", mode_code=2.0)
    ext.extract_movie(movie, tmp_path / "spy.tether", tdat=tdat)
    assert len(calls) == 2  # donor + acceptor halves
    assert all(c["mode"] == "intensity" for c in calls)


def test_cli_tdat_and_detection_mode_are_mutually_exclusive(tmp_path, capsys) -> None:
    # --tdat and --detection-mode both set the detection method; combining them is
    # ambiguous and refused (exit 1, nothing written).
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat")
    out = tmp_path / "out.tether"
    rc = main(
        ["extract", str(movie), "-o", str(out), "--tdat", str(tdat), "--detection-mode", "wavelet"]
    )
    assert rc == 1
    assert "cannot be combined with --tdat" in capsys.readouterr().err
    assert not out.exists()


def test_cli_tdat_and_detection_threshold_are_mutually_exclusive(tmp_path, capsys) -> None:
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat")
    out = tmp_path / "out.tether"
    rc = main(
        ["extract", str(movie), "-o", str(out), "--tdat", str(tdat), "--detection-threshold", "0.3"]
    )
    assert rc == 1
    assert "cannot be combined with --tdat" in capsys.readouterr().err
    assert not out.exists()


def test_extract_tdat_not_found_errors(tmp_path, capsys) -> None:
    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    rc = main(["extract", str(movie), "-o", str(out), "--tdat", str(tmp_path / "nope.tdat")])
    assert rc == 1
    assert "tdat not found" in capsys.readouterr().err
    assert not out.exists()


def test_extract_tdat_unsupported_mode_errors(tmp_path, capsys) -> None:
    # A .tdat saved with findPart mode 4 (local-variance, which Deep-LASI itself
    # cannot run; ADR-0143) is refused with a clean .tdat-centric error -- never
    # silently mis-detected.
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat", mode_code=4.0)
    out = tmp_path / "out.tether"
    rc = main(["extract", str(movie), "-o", str(out), "--tdat", str(tdat)])
    assert rc == 1
    err = capsys.readouterr().err
    assert "could not use --tdat" in err
    assert "not supported" in err
    assert "local-variance" in err
    assert not out.exists()


def test_extract_tdat_mode5_detects_with_zmw(tmp_path) -> None:
    # A .tdat saved with findPart mode 5 decodes to the ZMW detector, and the
    # re-extraction runs and records that mode (ADR-0143).
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat", mode_code=5.0)
    out = tmp_path / "zmw.tether"
    summary = extract_movie(movie, out, tdat=tdat, options=ExtractOptions(window=_WINDOW))
    assert summary.detection_mode == "zmw"
    profile = _extraction_profile(out)
    assert profile["detection_mode"] == "zmw"
    assert profile["tdat_source"] == "data.tdat"
    (generation,) = read_generations(out)
    assert generation.inputs["options"]["detection_mode"] == "zmw"


def test_extract_cli_detection_mode_zmw_is_recorded(tmp_path) -> None:
    # `tether extract --detection-mode zmw` runs the mode-5 detector and records it.
    movie = _make_movie(tmp_path)
    out = tmp_path / "cli_zmw.tether"
    rc = main(["extract", str(movie), "-o", str(out), "--detection-mode", "zmw"])
    assert rc == 0
    assert _extraction_profile(out)["detection_mode"] == "zmw"


def test_extract_tdat_composes_with_tmap(tmp_path, monkeypatch) -> None:
    # --tdat (detection) and --tmap (registration) are independent and compose: the
    # run imports registration from the .tmap AND the detection mode from the .tdat.
    import tether.project.extract as ext

    monkeypatch.setattr(ext, "read_tmap", lambda _path: _synthetic_tmap_channels())
    movie = _make_movie(tmp_path)
    tdat = _write_tdat(tmp_path / "data.tdat", mode_code=2.0)
    out = tmp_path / "both.tether"
    summary = ext.extract_movie(
        movie, out, tmap=_stub_tmap(tmp_path), tdat=tdat, options=ExtractOptions(window=_WINDOW)
    )
    assert summary.registration_source == "imported"
    assert summary.detection_mode == "intensity"
    profile = _extraction_profile(out)
    assert profile["tmap_source"] == "map.tmap"
    assert profile["tdat_source"] == "data.tdat"


# --- every flag and every default reaches the extraction (#744) ---------------
#
# `tether extract` is the only user surface for the ten flag-backed ExtractOptions
# fields (docs/reference/parameters.md), so the step from argparse to ExtractOptions
# in tether.cli._run_extract is where a flag or a default can be lost. Most tests
# above build ExtractOptions directly; these go through tether.cli.main and read
# back, from /settings/extraction, the options that the extraction applied.

# (flag, value typed on the command line, ExtractOptions field, value it must record).
# Every value differs from the field's default, and the synthetic movie still
# extracts with it.
_FLAG_CASES = [
    ("--donor-side", "right", "donor_side", "right"),
    ("--detection-mode", "intensity", "detection_mode", "intensity"),
    ("--detection-threshold", "0.4", "detection_threshold", 0.4),
    ("--window", "19", "window", 19),
    ("--min-separation", "5", "min_separation", 5.0),
    ("--detection-block", "10", "detection_block", 10),
    ("--prealign", "similarity", "prealign", "similarity"),
    ("--pair-tol", "3", "pair_tol", 3.0),
    ("--coloc-distance", "2.5", "coloc_distance", 2.5),
    ("--rms-gate", "0.75", "rms_gate", 0.75),
]


def _recorded_options(path) -> dict:
    """The ExtractOptions fields as ``/settings/extraction`` recorded them."""
    profile = _extraction_profile(path)
    return {f.name: profile[f.name] for f in fields(ExtractOptions)}


@pytest.mark.parametrize(
    ("flag", "arg", "field", "value"), _FLAG_CASES, ids=[case[0] for case in _FLAG_CASES]
)
def test_each_extract_flag_reaches_the_extraction(tmp_path, flag, arg, field, value) -> None:
    """A non-default value given on the command line is the value the extraction applied.

    The whole recorded option set is compared, not only the one field: the flag must
    move its own field and no other, so a flag wired to its neighbour's field fails too.
    """
    assert getattr(ExtractOptions(), field) != value, f"{flag}: the case must leave the default"
    movie = _make_movie(tmp_path)
    out = tmp_path / "flag.tether"

    rc = main(["extract", str(movie), "-o", str(out), flag, arg])

    assert rc == 0, f"tether extract {flag} {arg} failed on the synthetic movie"
    assert _recorded_options(out) == asdict(replace(ExtractOptions(), **{field: value})), (
        f"tether extract {flag} {arg} did not reach ExtractOptions.{field} unchanged"
    )


def test_cli_donor_side_right_reads_the_donor_from_the_right_half(tmp_path) -> None:
    """``--donor-side right`` swaps the channels, so the donor spots are the right half's.

    A value lost on the way to ExtractOptions gives the left half as donor, which is a
    project with every FRET efficiency inverted and no error (docs/cli.md).
    """
    movie = _make_movie(tmp_path)
    out = tmp_path / "right.tether"

    assert main(["extract", str(movie), "-o", str(out), "--donor-side", "right"]) == 0

    got = {tuple(np.round(xy).astype(int)) for xy in read_molecules(out)["donor_xy"]}
    right_half = {(int(x - 48), int(y)) for x, y in _ACCEPTOR_CENTERS}  # within-half coords
    assert got == right_half


def test_extract_with_no_flags_applies_the_extract_options_defaults(tmp_path) -> None:
    """With no option on the command line the extraction applies ``ExtractOptions()``.

    The argparse defaults in tether.cli are literals of their own, and _run_extract
    always passes them, so the dataclass default is never used on this surface. A
    changed argparse literal therefore changes every CLI extraction; this fails then.
    """
    movie = _make_movie(tmp_path)
    out = tmp_path / "defaults.tether"

    assert main(["extract", str(movie), "-o", str(out)]) == 0

    assert _recorded_options(out) == asdict(ExtractOptions())


def test_cli_warns_on_stderr_when_the_registration_exceeds_the_gate(tmp_path, capsys) -> None:
    """An over-gate registration exits 0, so the stderr warning is the only signal.

    docs/cli.md: extraction "still exits 0, but a warning goes to stderr". The same
    movie under a gate it meets prints no warning, so the line is conditional.
    """
    movie = _make_movie(tmp_path, acceptor_centers=_OVER_GATE_ACCEPTOR, name="warp_010.tif")

    rc = main(["extract", str(movie), "-o", str(tmp_path / "over.tether"), "--rms-gate", "0.2"])

    captured = capsys.readouterr()
    assert rc == 0  # ADR-0014: an over-gate fit is flagged, never failed
    assert "Extracted 3 molecule(s)" in captured.out
    assert "exceeds the 0.2 px gate" in captured.err
    assert LOW_CONFIDENCE_TAG in captured.err
    assert "exceeds" not in captured.out

    rc = main(["extract", str(movie), "-o", str(tmp_path / "in.tether"), "--rms-gate", "5"])

    captured = capsys.readouterr()
    assert rc == 0
    assert "exceeds" not in captured.err


# --- the destination writer lock (#346, ADR-0112) ----------------------------

_HOLDER_SCRIPT = """
import sys
from tether.project import lock

held = lock.acquire(sys.argv[1])
print(held.nonce, flush=True)
sys.stdin.readline()
lock.release(sys.argv[1], held)
"""

_UNGUARDED_SCRIPT = """
import sys
from tether.project.extract import ExtractionError, ExtractOptions, extract_movie

try:
    extract_movie(sys.argv[1], sys.argv[2], options=ExtractOptions(window=21), overwrite=True)
except ExtractionError as exc:
    print(exc)
    sys.exit(3)
"""

_CLI_SCRIPT = """
import sys
from tether.cli import main

sys.exit(main(["extract", sys.argv[1], "-o", sys.argv[2], "--window", "21", "--overwrite"]))
"""


def _run_child(script: str, *args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", script, *map(str, args)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_second_process_cannot_replace_a_project_another_process_holds(tmp_path) -> None:
    """Writer A holds ``p.tether``; extraction in process B fails instead of replacing it.

    The true-subprocess regression for the clobber #249 only reproduced conceptually:
    before #346, process B's ``extract_movie(..., overwrite=True)`` published a new
    inode over the project process A held open, and A's later writes went to the
    orphaned file. Both of B's routes now fail and leave A's file and lock untouched.
    """
    from tether.project import lock

    movie = _make_movie(tmp_path)
    out = tmp_path / "p.tether"
    extract_movie(movie, out, options=ExtractOptions(window=_WINDOW))
    # The inode number alone: on main the canonical identity helper does not exist yet.
    original = os.stat(out).st_ino

    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLDER_SCRIPT, str(out)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        nonce = holder.stdout.readline().strip()
        assert nonce, holder.stderr.read() if holder.stderr else ""

        unguarded = _run_child(_UNGUARDED_SCRIPT, movie, out)
        assert unguarded.returncode == 3, unguarded.stderr
        assert "needs its writer lock" in unguarded.stdout

        cli = _run_child(_CLI_SCRIPT, movie, out)
        assert cli.returncode == 1, cli.stderr
        assert "is locked" in cli.stderr

        assert os.stat(out).st_ino == original
        held = lock.read_lock(out)
        assert held is not None
        assert held.nonce == nonce
        assert list(tmp_path.glob("p.tether.*.tmp")) == []
    finally:
        if holder.poll() is None:
            holder.communicate("\n", timeout=30)

    assert lock.read_lock(out) is None
    # Once A releases, B's locked overwrite publishes a new file and releases its lock.
    cli = _run_child(_CLI_SCRIPT, movie, out)
    assert cli.returncode == 0, cli.stderr
    assert os.stat(out).st_ino != original
    assert lock.read_lock(out) is None


def test_extract_refuses_an_unguarded_overwrite_before_any_work(tmp_path, monkeypatch) -> None:
    from tether.project import extract as extract_module

    movie = _make_movie(tmp_path)
    out = tmp_path / "out.tether"
    out.write_bytes(b"existing project")

    def _no_movie_io(*_a, **_k):
        raise AssertionError("an unguarded overwrite must be refused before the movie opens")

    monkeypatch.setattr(extract_module, "open_extraction_movie", _no_movie_io)
    with pytest.raises(ExtractionError, match="needs its writer lock"):
        extract_movie(movie, out, options=ExtractOptions(window=_WINDOW), overwrite=True)
    assert out.read_bytes() == b"existing project"


def test_unguarded_new_path_publish_never_replaces_a_file_that_appeared(tmp_path) -> None:
    """Without a guard, a path another writer created during the build is not replaced."""
    from tether.project._guarded_publish import publish_staged_project
    from tether.project.lock import PublishGuardRequiredError

    stage = tmp_path / "stage.tmp"
    stage.write_bytes(b"new project")
    out = tmp_path / "out.tether"
    out.write_bytes(b"appeared meanwhile")

    with pytest.raises(PublishGuardRequiredError):
        publish_staged_project(stage, out, publish_guard=None)
    assert out.read_bytes() == b"appeared meanwhile"
    assert stage.read_bytes() == b"new project"

    out.unlink()
    publish_staged_project(stage, out, publish_guard=None)
    assert out.read_bytes() == b"new project"
    assert not stage.exists()


def test_publish_without_hard_links_never_replaces_a_file_that_appeared(
    tmp_path, monkeypatch
) -> None:
    """Where os.link fails, an exclusive create still refuses a path that appeared."""
    from tether.project import _guarded_publish
    from tether.project.lock import PublishGuardRequiredError

    stage = tmp_path / "stage.tmp"
    stage.write_bytes(b"new project")
    out = tmp_path / "out.tether"

    def no_links_and_a_racing_writer(src, dst):
        Path(dst).write_bytes(b"appeared meanwhile")
        raise PermissionError(1, "hard links not supported")

    monkeypatch.setattr(_guarded_publish.os, "link", no_links_and_a_racing_writer)
    with monkeypatch.context() as m:
        # Model the other writer arriving after any absence check: a check-then-replace
        # would now replace its file.
        m.setattr(_guarded_publish.os.path, "lexists", lambda _p: False)
        with pytest.raises((FileExistsError, PublishGuardRequiredError)):
            _guarded_publish.publish_staged_project(stage, out, publish_guard=None)
    assert out.read_bytes() == b"appeared meanwhile"
    assert stage.read_bytes() == b"new project"

    def no_links(src, dst):
        raise PermissionError(1, "hard links not supported")

    out.unlink()
    monkeypatch.setattr(_guarded_publish.os, "link", no_links)
    _guarded_publish.publish_staged_project(stage, out, publish_guard=None)
    assert out.read_bytes() == b"new project"
    assert not stage.exists()


def test_publish_without_hard_links_holds_the_destination_lock(tmp_path, monkeypatch) -> None:
    """A writer holding the new path's lock stops the no-hard-link publish (#346)."""
    from tether.project import _guarded_publish
    from tether.project import lock as lock_module

    def no_links(src, dst):
        raise PermissionError(1, "hard links not supported")

    monkeypatch.setattr(_guarded_publish.os, "link", no_links)
    stage = tmp_path / "stage.tmp"
    stage.write_bytes(b"new project")
    out = tmp_path / "out.tether"
    foreign = lock_module.acquire(
        out, identity=lock_module.LockIdentity(host="OTHER", user="bob", pid=999)
    )

    with pytest.raises(lock_module.LockError):
        _guarded_publish.publish_staged_project(stage, out, publish_guard=None)
    assert not out.exists()
    assert stage.read_bytes() == b"new project"
    assert lock_module.read_lock(out) == foreign


def test_publish_without_hard_links_keeps_a_successors_file(tmp_path, monkeypatch) -> None:
    """If the lock is stolen and the name published meanwhile, the successor's file stays."""
    from tether.project import _guarded_publish
    from tether.project import lock as lock_module

    def no_links(src, dst):
        raise PermissionError(1, "hard links not supported")

    out = tmp_path / "out.tether"
    real_publish_lock = _guarded_publish.publish_lock

    @contextlib.contextmanager
    def stolen_after_reservation(path):
        with real_publish_lock(path) as guard:

            def steal_then_check() -> None:
                # A successor steals the lock and publishes into the reserved name.
                tmp = tmp_path / "successor.tmp"
                tmp.write_bytes(b"successor project")
                os.replace(tmp, out)
                raise lock_module.LockError("lock ownership changed before publish")

            del guard
            yield steal_then_check

    monkeypatch.setattr(_guarded_publish.os, "link", no_links)
    monkeypatch.setattr(_guarded_publish, "publish_lock", stolen_after_reservation)
    stage = tmp_path / "stage.tmp"
    stage.write_bytes(b"new project")

    with pytest.raises(lock_module.LockError):
        _guarded_publish.publish_staged_project(stage, out, publish_guard=None)
    assert out.read_bytes() == b"successor project"
    assert stage.read_bytes() == b"new project"
