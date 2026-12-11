# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-frame background + Sum integration -> tagged ``.tether`` traces (M1 S8).

Locks the first writer of extraction *data* into a ``.tether``:

* :func:`~tether.imaging.extract.molecule_key` — the cross-file content identity
  (movie ``sha256`` + quantized ``donor_xy``), deterministic and jitter-stable;
* :func:`~tether.imaging.extract.extract_molecules` — donor + acceptor Sum
  integration (reusing the M0.5 ``integrate_traces``) + cached temporal-mean patches;
* :func:`~tether.imaging.extract.write_extraction` — the additive-data writer:
  ``/movies`` + ``/molecules`` (coords, provisional ``condition_id``, imprinted
  registration tags, the apparent-E NaN/-1 substrate) + the six ``/traces`` arrays
  (zero-padded to the experiment-max frame count) + ``/patches`` + ``/settings``,
  all under the M0 schema freeze (proved additive via ``diff_manifest``).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from shutil import copyfile

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from tether.imaging.aperture import aperture_masks  # noqa: E402
from tether.imaging.calibrate import LOW_CONFIDENCE_TAG, RegistrationMap  # noqa: E402
from tether.imaging.coloc import ColocalizedMolecules  # noqa: E402
from tether.imaging.extract import (  # noqa: E402
    MOLECULE_KEY_QUANTUM_PX,
    MoleculeTraces,
    MovieMetadata,
    extract_molecules,
    molecule_key,
    read_molecules,
    read_patches,
    read_traces,
    write_extraction,
    write_generation,
)
from tether.imaging.register import PolyTransform2D  # noqa: E402
from tether.imaging.split import ChannelGeometry  # noqa: E402
from tether.io.filename import parse_filename  # noqa: E402
from tether.io.schema import build_manifest, create_project, diff_manifest, introspect  # noqa: E402
from tether.project import labels  # noqa: E402

_BG = 80.0
_AMP = 300.0
_SHAPE = (64, 64)
_PARSED = parse_filename("Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif")


# --- synthetic fixtures ------------------------------------------------------


def _channel(centers: np.ndarray, *, n_frames: int = 15) -> np.ndarray:
    """A constant-in-time ``(T, H, W)`` channel with a top-hat disk per centre."""
    frame = np.full(_SHAPE, _BG, dtype=np.float64)
    rows, cols = np.mgrid[0 : _SHAPE[0], 0 : _SHAPE[1]]
    for x, y in np.atleast_2d(centers):
        frame[np.hypot(rows - y, cols - x) <= 3] += _AMP  # 29 px disk == aperture disk
    return np.broadcast_to(frame, (n_frames, *_SHAPE)).copy()


def _molecules(donor: np.ndarray, acceptor: np.ndarray | None = None) -> ColocalizedMolecules:
    donor = np.atleast_2d(np.asarray(donor, dtype=np.float64))
    acceptor = donor.copy() if acceptor is None else np.atleast_2d(np.asarray(acceptor, float))
    n = donor.shape[0]
    return ColocalizedMolecules(
        donor_xy=donor,
        acceptor_xy=acceptor,
        acceptor_detected=np.zeros(n, dtype=bool),
        donor_index=np.arange(n, dtype=np.intp),
        acceptor_index=np.full(n, -1, dtype=np.intp),
    )


def _reg_map(rms_residual: float = 0.1) -> RegistrationMap:
    poly = PolyTransform2D(
        a=np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0]),
        b=np.array([0.0, 0.0, 1.0, 0.0, 0.0, 0.0]),
        norm_xy=np.eye(3),
        norm_uv=np.eye(3),
    )
    return RegistrationMap(
        reference_channel=1,
        moving_channel=2,
        ref_to_moving=poly,
        moving_to_ref=poly,
        rms_residual=rms_residual,
        n_control_points=100,
    )


def _movie(movie_id: str, *, sha: str, n_frames: int = 15) -> MovieMetadata:
    return MovieMetadata(
        movie_id=movie_id,
        sha256=sha,
        n_frames=n_frames,
        height=_SHAPE[0],
        width=_SHAPE[1],
        uri=f"{movie_id}.tif",
        pixel_dtype=">u2",
        byteorder=">",
        frame_time=0.1,
        donor_geometry=ChannelGeometry(crop=(1, 1, 64, 64)),
        acceptor_geometry=ChannelGeometry(crop=(1, 65, 64, 128)),
    )


def _extract_into(
    project: Path,
    *,
    movie_id: str,
    sha: str,
    donor: np.ndarray,
    n_frames: int = 15,
    reg: RegistrationMap | None = None,
) -> tuple[ColocalizedMolecules, MoleculeTraces, list[str]]:
    mols = _molecules(donor)
    donor_movie = _channel(mols.donor_xy, n_frames=n_frames)
    acceptor_movie = _channel(mols.acceptor_xy, n_frames=n_frames)
    traces = extract_molecules(donor_movie, acceptor_movie, mols)
    ids = write_extraction(
        project,
        movie=_movie(movie_id, sha=sha, n_frames=n_frames),
        molecules=mols,
        traces=traces,
        parsed=_PARSED,
        registration_map=reg,
    )
    return mols, traces, ids


# --- molecule_key ------------------------------------------------------------


def test_molecule_key_deterministic_and_hex() -> None:
    digest = molecule_key("abc123", np.array([20.0, 30.0]))
    assert digest == molecule_key("abc123", np.array([20.0, 30.0]))  # pure content hash
    assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
    # Two calls in one process cannot see a per-process salt (for example the
    # randomized built-in ``hash``), so the key is also pinned to its literal value:
    # every interpreter start on every platform must give it, or split-file
    # merge-back stops finding molecules of existing projects (#734 IMG-F10).
    # (The variable is not called ``key``: gitleaks reads ``key == "<hex>"`` as an
    # API key, see .gitleaksignore.)
    assert digest == "67ce7faa5665bf31c7bbfc2a7fc55dd9720529172cfaf92c1007c0126461edb1"


def test_molecule_key_absorbs_subpixel_jitter_below_quantum() -> None:
    # Jitter under half the quantum rounds to the same grid cell -> identical key
    # (a split/subset file re-locating the same molecule still joins).
    base = np.array([20.0, 30.0])
    eps = MOLECULE_KEY_QUANTUM_PX / 4
    assert molecule_key("m", base) == molecule_key("m", base + eps)


def test_molecule_key_distinguishes_distinct_molecules_and_movies() -> None:
    assert molecule_key("m", [20.0, 30.0]) != molecule_key("m", [25.0, 30.0])
    assert molecule_key("m1", [20.0, 30.0]) != molecule_key("m2", [20.0, 30.0])


def test_molecule_key_rejects_non_finite() -> None:
    with pytest.raises(ValueError, match="finite"):
        molecule_key("m", [np.nan, 1.0])
    with pytest.raises(ValueError, match=r"\[x, y\] pair"):
        molecule_key("m", [1.0, 2.0, 3.0])


@pytest.mark.parametrize("original_x", [15.0, 30.0])
def test_later_generation_keys_distinguish_camera_sites_and_returns(
    tmp_path: Path, original_x: float
) -> None:
    movie = replace(_movie("movie", sha="1" * 64), width=128)

    def write_site(path: Path, x: float, crop_x: int, *, initial: bool = False) -> bytes:
        geometry = ChannelGeometry(crop=(1, 1 + crop_x, 64, 64 + crop_x))
        molecules = _molecules(np.array([[x, 30.0]]))
        channel = _channel(molecules.donor_xy)
        if initial:
            create_project(path)
        writer = write_extraction if initial else write_generation
        writer(
            path,
            movie=replace(movie, donor_geometry=geometry),
            molecules=molecules,
            traces=extract_molecules(channel, channel, molecules),
            parsed=_PARSED,
        )
        return bytes(read_molecules(path)["molecule_key"][0])

    left, right = tmp_path / "left.tether", tmp_path / "right.tether"
    write_site(left, original_x, 0, initial=True)
    copyfile(left, right)
    camera_50 = write_site(left, 30.0, 20)
    assert write_site(right, 30.0, 40) != camera_50
    assert write_site(right, 10.0, 40) == camera_50  # same site, other crop and ordinal

    initial = tmp_path / "independent.tether"
    initial_key = write_site(initial, 30.0, 20, initial=True)
    assert initial_key != camera_50
    assert write_site(initial, 10.0, 40) == initial_key  # recorded carry from generation 1

    labels.accept(left, camera_50.decode(), labeler="synthetic curator")
    write_site(left, 35.0, 20)
    returned = write_site(left, 30.0, 20)
    assert returned != camera_50
    assert labels.curation_label_of(left, returned.decode()) == labels.CurationLabel.UNCURATED


# --- extract_molecules -------------------------------------------------------


def test_extract_molecules_integrates_both_channels() -> None:
    n_psf = int(aperture_masks()[0].sum())
    # Distinct donor vs acceptor coords: each channel must be integrated at its OWN
    # positions (the acceptor channel has its spots only at acceptor_xy, so reading
    # it at donor_xy would give background-only and fail the acceptor assertion).
    mols = _molecules(
        np.array([[20.0, 20.0], [40.0, 30.0]]), np.array([[30.0, 20.0], [50.0, 30.0]])
    )
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols)
    assert traces.n_molecules == 2
    assert traces.n_frames == 15
    # constant top-hat -> corrected == amp * n_psf, uncorrected == (bg+amp)*n_psf
    np.testing.assert_allclose(traces.donor.intensity, _AMP * n_psf)
    np.testing.assert_allclose(traces.acceptor.intensity, _AMP * n_psf)
    np.testing.assert_allclose(traces.donor.total, (_BG + _AMP) * n_psf)
    assert traces.donor.valid.all() and traces.acceptor.valid.all()


def test_extract_molecules_patches_are_temporal_mean_crops() -> None:
    mols = _molecules(np.array([[20.0, 20.0]]))
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols)
    assert traces.donor_patches.shape == (1, 21, 21)
    assert traces.donor_patches.dtype == np.float32
    # centre pixel sits on the disk (bg + amp); a corner is pure background.
    assert traces.donor_patches[0, 10, 10] == pytest.approx(_BG + _AMP)
    assert traces.donor_patches[0, 0, 0] == pytest.approx(_BG)


def test_extract_molecules_acceptor_patches_are_acceptor_crops() -> None:
    # IMG-F14 (#734): the acceptor patch is the temporal mean of the ACCEPTOR channel
    # around the ACCEPTOR coordinate. Distinct coordinates, a brighter acceptor
    # background and a per-frame ramp make each wrong source give other numbers:
    # the donor channel, the donor coordinate, or one frame instead of the mean.
    mols = _molecules(
        np.array([[20.0, 20.0], [40.0, 30.0]]), np.array([[30.0, 24.0], [47.0, 40.0]])
    )
    n_frames = 15
    ramp = np.arange(n_frames, dtype=np.float64)[:, None, None]  # mean over frames: 7
    acceptor = _channel(mols.acceptor_xy, n_frames=n_frames) + 50.0 + ramp
    traces = extract_molecules(_channel(mols.donor_xy, n_frames=n_frames), acceptor, mols)

    half = traces.acceptor_patches.shape[-1] // 2
    for i, (x, y) in enumerate(np.round(mols.acceptor_xy).astype(int)):
        expected = acceptor[:, y - half : y + half + 1, x - half : x + half + 1].mean(axis=0)
        np.testing.assert_allclose(traces.acceptor_patches[i], expected, rtol=0, atol=1e-3)
    # The centre sits on the acceptor disk; a corner is the acceptor background.
    assert traces.acceptor_patches[0, half, half] == pytest.approx(_BG + 50.0 + 7.0 + _AMP)
    assert traces.acceptor_patches[0, 0, 0] == pytest.approx(_BG + 50.0 + 7.0)


def test_extract_molecules_empty() -> None:
    mols = _molecules(np.empty((0, 2)))
    traces = extract_molecules(_channel(np.empty((0, 2))), _channel(np.empty((0, 2))), mols)
    assert traces.n_molecules == 0
    assert traces.donor_patches.shape == (0, 21, 21)


def test_extract_molecules_rejects_mismatched_frame_counts() -> None:
    mols = _molecules(np.array([[20.0, 20.0]]))
    with pytest.raises(ValueError, match="frame counts differ"):
        extract_molecules(
            _channel(mols.donor_xy, n_frames=10), _channel(mols.donor_xy, n_frames=12), mols
        )


# --- write_extraction: round-trip --------------------------------------------


def test_write_extraction_round_trip(tmp_path: Path) -> None:
    project = tmp_path / "p.tether"
    create_project(project)
    donor = np.array([[20.0, 20.0], [40.0, 30.0], [15.0, 45.0]])
    mols, traces, ids = _extract_into(project, movie_id="mov1", sha="sha-1", donor=donor)

    table = read_molecules(project)
    assert table.shape == (3,)
    np.testing.assert_allclose(np.asarray(table["donor_xy"].tolist()), donor)
    # provisional condition id from the filename parser (validated at M4)
    assert all(_as_str(c) == _PARSED.condition_id for c in table["condition_id"])
    assert all(_as_str(c) == _PARSED.condition_id for c in table["condition_id_provisional"])
    assert all(_as_str(s) == _PARSED.source_filename for s in table["source_filename"])
    # frame_range delimits the native extent; analysis window defaults to full
    for fr in table["frame_range"]:
        assert tuple(int(v) for v in fr) == (0, 15)
    for aw in table["analysis_window"]:
        assert tuple(int(v) for v in aw) == (0, 15)
    # molecule_key matches the standalone helper
    for i in range(3):
        assert _as_str(table["molecule_key"][i]) == molecule_key("sha-1", donor[i])
    # ids round-trip and are unique
    assert [_as_str(m) for m in table["molecule_id"]] == ids
    assert len(set(ids)) == 3 and all(m.startswith("mol-") for m in ids)

    # traces: six arrays, all (3, 15); corrected matches integrate_traces
    arrays = read_traces(project)
    assert set(arrays) == {
        f"{ch}_{q}" for ch in ("donor", "acceptor") for q in ("raw", "corrected", "background")
    }
    for arr in arrays.values():
        assert arr.shape == (3, 15)
    np.testing.assert_allclose(
        arrays["donor_corrected"], traces.donor.intensity, rtol=1e-5, atol=1e-2
    )
    np.testing.assert_allclose(arrays["acceptor_raw"], traces.acceptor.total, rtol=1e-5, atol=1e-2)

    patches = read_patches(project)
    assert patches["donor"].shape == (3, 21, 21)
    np.testing.assert_array_equal(patches["donor"], traces.donor_patches)


def test_write_extraction_apparent_e_substrate(tmp_path: Path) -> None:
    # No corrections / bleach at extraction: NaN alpha/gamma, -1 bleach, uncurated.
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="m", sha="s", donor=np.array([[20.0, 20.0]]))
    row = read_molecules(project)[0]
    assert np.isnan(row["alpha"]) and np.isnan(row["gamma"]) and row["delta"] == 0.0
    assert np.isnan(row["quality_class"]) and np.isnan(row["correction_confidence"])
    assert tuple(int(v) for v in row["bleach_frames"]) == (-1, -1)
    assert int(row["curation_label"]) == 0
    assert _as_str(row["correction_method"]) == "" and _as_str(row["category"]) == ""


def test_write_extraction_imprints_low_confidence_tag(tmp_path: Path) -> None:
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="m", sha="s", donor=np.array([[20.0, 20.0]]), reg=_reg_map(2.0))
    assert _as_str(read_molecules(project)[0]["tags"]) == LOW_CONFIDENCE_TAG
    # a within-gate map imprints no tag
    project2 = tmp_path / "p2.tether"
    create_project(project2)
    _extract_into(
        project2, movie_id="m", sha="s", donor=np.array([[20.0, 20.0]]), reg=_reg_map(0.1)
    )
    assert _as_str(read_molecules(project2)[0]["tags"]) == ""


def test_write_extraction_writes_movie_and_settings(tmp_path: Path) -> None:
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="mov1", sha="sha-1", donor=np.array([[20.0, 20.0]]))
    with h5py.File(project, "r") as f:
        movies = f["movies"]["table"][:]
        assert movies.shape == (1,)
        assert _as_str(movies["movie_id"][0]) == "mov1"
        assert _as_str(movies["sha256"][0]) == "sha-1"
        assert int(movies["n_frames"][0]) == 15
        np.testing.assert_array_equal(movies["donor_crop"][0], [1, 1, 64, 64])
        s = f["settings"]["extraction"].attrs
        assert int(s["window"]) == 21 and int(s["n_psf"]) == 29 and int(s["bg_window"]) == 10
        assert float(s["molecule_key_quantum_px"]) == pytest.approx(MOLECULE_KEY_QUANTUM_PX)
        assert _as_str(s["app_version"])


# --- write_extraction: zero-pad-to-max-T across movies -----------------------


def test_write_extraction_zero_pads_to_experiment_max_frames(tmp_path: Path) -> None:
    project = tmp_path / "p.tether"
    create_project(project)
    # movie A: 2 molecules, 10 frames; then movie B: 1 molecule, 20 frames.
    _extract_into(
        project, movie_id="A", sha="sA", donor=np.array([[20.0, 20.0], [40.0, 30.0]]), n_frames=10
    )
    _, traces_b, _ = _extract_into(
        project, movie_id="B", sha="sB", donor=np.array([[25.0, 25.0]]), n_frames=20
    )

    arrays = read_traces(project)
    corrected = arrays["donor_corrected"]
    assert corrected.shape == (3, 20)  # padded to the max (B's 20)
    # movie A's two rows: their [10:20] tail is the zero pad
    np.testing.assert_array_equal(corrected[:2, 10:20], 0.0)
    assert np.all(corrected[:2, :10] != 0.0)
    # movie B's row: all 20 frames valid (matches its own integration)
    np.testing.assert_allclose(corrected[2], traces_b.donor.intensity[0], rtol=1e-5, atol=1e-2)

    # frame_range records each molecule's native extent inside the pad
    fr = read_molecules(project)["frame_range"]
    assert [tuple(int(v) for v in r) for r in fr] == [(0, 10), (0, 10), (0, 20)]


def test_write_extraction_pads_new_short_movie_rows(tmp_path: Path) -> None:
    # Reverse order: long movie first, then a shorter one -> new rows get the pad.
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="A", sha="sA", donor=np.array([[20.0, 20.0]]), n_frames=20)
    _extract_into(project, movie_id="B", sha="sB", donor=np.array([[25.0, 25.0]]), n_frames=12)
    corrected = read_traces(project)["donor_corrected"]
    assert corrected.shape == (2, 20)
    np.testing.assert_array_equal(corrected[1, 12:20], 0.0)  # short movie's tail pad
    assert np.all(corrected[1, :12] != 0.0)


def test_write_extraction_positional_join_preserved_across_movies(tmp_path: Path) -> None:
    # The core invariant: /molecules row i <-> /traces row i, preserved across the
    # append boundary. Each molecule's stored trace (over its own frame_range) equals
    # its own integration, and its molecule_key carries its own movie's sha256.
    project = tmp_path / "p.tether"
    create_project(project)
    _, tr_a, _ = _extract_into(
        project, movie_id="A", sha="sA", donor=np.array([[20.0, 20.0], [40.0, 30.0]]), n_frames=10
    )
    _, tr_b, _ = _extract_into(
        project, movie_id="B", sha="sB", donor=np.array([[25.0, 25.0]]), n_frames=14
    )
    table = read_molecules(project)
    corrected = read_traces(project)["donor_corrected"]
    assert table.shape == (3,) and corrected.shape == (3, 14)
    expected = [tr_a.donor.intensity[0], tr_a.donor.intensity[1], tr_b.donor.intensity[0]]
    for i, exp in enumerate(expected):
        t0, t1 = (int(v) for v in table["frame_range"][i])
        np.testing.assert_allclose(corrected[i, t0:t1], exp, rtol=1e-5, atol=1e-2)
    # row 2 (movie B) keys off movie B's sha + its own coord, not movie A's
    assert _as_str(table["molecule_key"][2]) == molecule_key("sB", np.array([25.0, 25.0]))
    assert _as_str(table["molecule_key"][0]) == molecule_key("sA", np.array([20.0, 20.0]))


# --- write_extraction: schema freeze + guards --------------------------------


def test_write_extraction_is_additive_only(tmp_path: Path) -> None:
    # The strongest schema-guard-equivalent: the written file's structure differs
    # from a fresh skeleton only by ADDED groups/datasets -> zero freeze violations.
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="m", sha="s", donor=np.array([[20.0, 20.0], [40.0, 30.0]]))
    with h5py.File(project, "r") as f:
        current = introspect(f)
    assert diff_manifest(build_manifest(), current) == []


def test_write_extraction_movies_are_write_once(tmp_path: Path) -> None:
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="dup", sha="s", donor=np.array([[20.0, 20.0]]))
    before_molecules = read_molecules(project).shape
    with h5py.File(project, "r") as f:
        before_movies = f["movies"]["table"].shape
    with pytest.raises(ValueError, match="write-once"):
        _extract_into(project, movie_id="dup", sha="s2", donor=np.array([[30.0, 30.0]]))
    # reject-before-mutate: the rejected re-extraction left the store unchanged
    assert read_molecules(project).shape == before_molecules
    with h5py.File(project, "r") as f:
        assert f["movies"]["table"].shape == before_movies


def test_write_extraction_rejects_foreign_target(tmp_path: Path) -> None:
    foreign = tmp_path / "foreign.h5"
    with h5py.File(foreign, "w") as f:
        f.create_group("not_tether")
    mols = _molecules(np.array([[20.0, 20.0]]))
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols)
    with pytest.raises(ValueError, match="not a .tether"):
        write_extraction(
            foreign, movie=_movie("m", sha="s"), molecules=mols, traces=traces, parsed=_PARSED
        )


def test_write_extraction_empty_molecules_writes_movie_only(tmp_path: Path) -> None:
    project = tmp_path / "p.tether"
    create_project(project)
    mols = _molecules(np.empty((0, 2)))
    traces = extract_molecules(_channel(np.empty((0, 2))), _channel(np.empty((0, 2))), mols)
    ids = write_extraction(
        project, movie=_movie("m", sha="s"), molecules=mols, traces=traces, parsed=_PARSED
    )
    assert ids == []
    assert read_molecules(project).shape == (0,)
    with h5py.File(project, "r") as f:
        assert f["movies"]["table"].shape == (1,)  # the movie row is still written
        assert "donor_corrected" not in f["traces"]  # no trace datasets created yet


@pytest.mark.parametrize("match_px", [-1.0, float("nan"), float("inf")])
def test_write_generation_rejects_invalid_distance_with_no_previous_molecules(
    tmp_path: Path, match_px: float
) -> None:
    project = tmp_path / "empty.tether"
    create_project(project)
    _extract_into(project, movie_id="m", sha="s", donor=np.empty((0, 2)))
    before = project.read_bytes()
    molecules = _molecules(np.array([[20.0, 20.0]]))
    traces = extract_molecules(
        _channel(molecules.donor_xy), _channel(molecules.acceptor_xy), molecules
    )
    with pytest.raises(ValueError, match="match_px must be a finite distance >= 0"):
        write_generation(
            project,
            movie=_movie("m", sha="s"),
            molecules=molecules,
            traces=traces,
            parsed=_PARSED,
            match_px=match_px,
        )
    assert project.read_bytes() == before
    record, ids = write_generation(
        project,
        movie=_movie("m", sha="s"),
        molecules=molecules,
        traces=traces,
        parsed=_PARSED,
        match_px=0.0,
    )
    assert record.match_px == 0.0
    assert len(ids) == 1


def test_write_extraction_rejects_row_mismatch(tmp_path: Path) -> None:
    project = tmp_path / "p.tether"
    create_project(project)
    mols = _molecules(np.array([[20.0, 20.0], [40.0, 30.0]]))
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols)
    fewer = _molecules(np.array([[20.0, 20.0]]))  # 1 molecule vs 2 trace rows
    with pytest.raises(ValueError, match="trace shape mismatch"):
        write_extraction(
            project, movie=_movie("m", sha="s"), molecules=fewer, traces=traces, parsed=_PARSED
        )


def test_write_extraction_rejects_frame_count_mismatch(tmp_path: Path) -> None:
    # movie.n_frames must equal the actual integrated trace width, or frame_range
    # would mislabel the zero-pad as valid native frames (or truncate real ones).
    project = tmp_path / "p.tether"
    create_project(project)
    mols = _molecules(np.array([[20.0, 20.0]]))
    traces = extract_molecules(
        _channel(mols.donor_xy, n_frames=12), _channel(mols.acceptor_xy, n_frames=12), mols
    )
    movie = _movie("m", sha="s", n_frames=20)  # claims 20 frames; the traces are 12
    with pytest.raises(ValueError, match="must describe the same movie"):
        write_extraction(project, movie=movie, molecules=mols, traces=traces, parsed=_PARSED)
    # reject-before-mutate: no molecule rows, no orphan /movies row, no trace datasets
    assert read_molecules(project).shape == (0,)
    with h5py.File(project, "r") as f:
        assert f["movies"]["table"].shape == (0,)
        assert "donor_corrected" not in f["traces"]


def test_write_extraction_rejects_inconsistent_window_before_mutating(tmp_path: Path) -> None:
    # A second movie with a different aperture window is rejected UP FRONT, so the
    # file is left untouched (no orphan /movies row, no desynced /patches) — the
    # reject-before-mutate / atomicity contract.
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="A", sha="sA", donor=np.array([[20.0, 20.0]]))  # window 21
    mols = _molecules(np.array([[25.0, 25.0]]))
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols, window=25)
    with pytest.raises(ValueError, match="extraction parameters differ"):
        write_extraction(
            project, movie=_movie("B", sha="sB"), molecules=mols, traces=traces, parsed=_PARSED
        )
    assert read_molecules(project).shape == (1,)  # only movie A survives
    with h5py.File(project, "r") as f:
        assert f["movies"]["table"].shape == (1,)  # no orphan movie row
        assert f["patches"]["donor"].shape == (1, 21, 21)  # /patches untouched


def test_write_extraction_rejects_inconsistent_aperture_params(tmp_path: Path) -> None:
    # Not just window: a later movie with a different disk_radius (or ring/bg_window)
    # is rejected, since its traces would be incomparable under one provenance record.
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="A", sha="sA", donor=np.array([[20.0, 20.0]]))  # disk_radius 3
    mols = _molecules(np.array([[25.0, 25.0]]))
    traces = extract_molecules(
        _channel(mols.donor_xy), _channel(mols.acceptor_xy), mols, disk_radius=2.0
    )
    with pytest.raises(ValueError, match="extraction parameters differ"):
        write_extraction(
            project, movie=_movie("B", sha="sB"), molecules=mols, traces=traces, parsed=_PARSED
        )
    assert read_molecules(project).shape == (1,)  # only movie A survives


def test_write_extraction_rejects_malformed_trace_shape(tmp_path: Path) -> None:
    # The full-shape contract: a tampered trace array (here a truncated acceptor
    # total) is caught before any write, not silently stored at the wrong width.
    import dataclasses

    project = tmp_path / "p.tether"
    create_project(project)
    mols = _molecules(np.array([[20.0, 20.0]]))
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols)
    bad_acc = dataclasses.replace(traces.acceptor, total=traces.acceptor.total[:, :5])
    bad = dataclasses.replace(traces, acceptor=bad_acc)
    with pytest.raises(ValueError, match="trace shape mismatch"):
        write_extraction(
            project, movie=_movie("m", sha="s"), molecules=mols, traces=bad, parsed=_PARSED
        )
    assert read_molecules(project).shape == (0,)  # nothing written


def test_write_extraction_bad_settings_profile_rejected_before_mutating(tmp_path: Path) -> None:
    # A non-JSON-serializable settings profile is serialized up front, so it fails
    # before any append (no orphan /movies row) — the reject-before-mutate contract.
    project = tmp_path / "p.tether"
    create_project(project)
    mols = _molecules(np.array([[20.0, 20.0]]))
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols)
    with pytest.raises(TypeError):  # a numpy array is not JSON-serializable
        write_extraction(
            project,
            movie=_movie("m", sha="s"),
            molecules=mols,
            traces=traces,
            parsed=_PARSED,
            settings={"threshold": np.arange(3)},
        )
    assert read_molecules(project).shape == (0,)
    with h5py.File(project, "r") as f:
        assert f["movies"]["table"].shape == (0,)


def test_write_extraction_returns_compatible_project(tmp_path: Path) -> None:
    from tether.io.schema import SCHEMA_VERSION, assert_is_compatible_project

    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="m", sha="s", donor=np.array([[20.0, 20.0]]))
    assert assert_is_compatible_project(project) == SCHEMA_VERSION  # still a valid, current project


@pytest.mark.parametrize(
    ("profile", "stamped"),
    (
        (None, False),
        ({"pair_tol": 2.0}, False),
        ({"frame_steps": {"steps": "none", "source": "movie"}}, True),
        ({"channel_recipes": {"donor": "none", "acceptor": "flip h"}}, True),
    ),
)
def test_a_profile_with_a_reextraction_record_stamps_the_store_first(
    tmp_path: Path, profile: dict | None, stamped: bool
) -> None:
    """ADR-0167: the profile writers stamp the store whatever else the write does."""
    from tether.imaging.extract import _stamp_reextraction_records  # noqa: PLC0415, PLC2701
    from tether.io.schema import SCHEMA_VERSION  # noqa: PLC0415

    project = create_project(tmp_path / "p.tether")
    with h5py.File(project, "r+") as f:
        f.attrs["schema_version"] = 4
        _stamp_reextraction_records(f, profile)
        assert int(f.attrs["schema_version"]) == (SCHEMA_VERSION if stamped else 4)


# --- a write that raises the stamp keeps the old file (#1868) ----------------------


def _write(writer: str, path: Path) -> None:
    """Write movie ``m`` into ``path``: its first extraction, or its generation 2."""
    mols = _molecules(np.array([[22.0, 20.0]]))
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols)
    write = write_extraction if writer == "extraction" else write_generation
    write(path, movie=_movie("m", sha="s"), molecules=mols, traces=traces, parsed=_PARSED)


def _project_stamped_4(tmp_path: Path, writer: str) -> Path:
    """A project as a Tether of schema version 4 wrote it; it holds ``m`` for a generation."""
    project = create_project(tmp_path / "p.tether")
    if writer == "generation":
        _extract_into(project, movie_id="m", sha="s", donor=np.array([[20.0, 20.0]]))
    with h5py.File(project, "r+") as f:
        f.attrs["schema_version"] = 4
    return project


@pytest.mark.parametrize("writer", ["extraction", "generation"])
def test_a_direct_write_that_would_raise_the_stamp_is_refused_before_it_writes(
    tmp_path: Path, writer: str
) -> None:
    """#1868: on the project file itself no publish would keep the old file, so nothing runs."""
    from tether.io.schema import read_schema_version  # noqa: PLC0415

    project = _project_stamped_4(tmp_path, writer)
    original = project.read_bytes()
    with pytest.raises(ValueError, match=r"schema_version 4.*guarded_project_write") as caught:
        _write(writer, project)
    assert "p.v4-backup.tether" in str(caught.value)
    assert project.read_bytes() == original
    assert read_schema_version(project) == 4
    assert sorted(p.name for p in tmp_path.iterdir()) == ["p.tether"]


@pytest.mark.parametrize("writer", ["extraction", "generation"])
def test_a_write_on_a_stage_raises_the_stamp_and_its_publish_keeps_the_old_file(
    tmp_path: Path, writer: str
) -> None:
    """#1868, ADR-0136: on a stage, as each command writes, the write works as before."""
    from tether.io.generations import read_generations  # noqa: PLC0415
    from tether.io.schema import SCHEMA_VERSION, read_schema_version  # noqa: PLC0415
    from tether.project._guarded_publish import guarded_project_write  # noqa: PLC0415

    project = _project_stamped_4(tmp_path, writer)
    original = project.read_bytes()
    with guarded_project_write(project, write_guard=lambda: None, label="test") as stage:
        _write(writer, stage)
    assert read_schema_version(project) == SCHEMA_VERSION
    assert (tmp_path / "p.v4-backup.tether").read_bytes() == original
    expected = [1] if writer == "extraction" else [1, 2]
    assert [g.generation for g in read_generations(project)] == expected


@pytest.mark.parametrize("writer", ["extraction", "generation"])
def test_a_direct_write_on_a_current_project_is_not_refused(tmp_path: Path, writer: str) -> None:
    """#1868: only a write that would raise the stamp needs a stage; this one keeps it."""
    from tether.io.generations import read_generations  # noqa: PLC0415
    from tether.io.schema import SCHEMA_VERSION, read_schema_version  # noqa: PLC0415

    project = create_project(tmp_path / "p.tether")
    if writer == "generation":
        _extract_into(project, movie_id="m", sha="s", donor=np.array([[20.0, 20.0]]))
    _write(writer, project)
    assert read_schema_version(project) == SCHEMA_VERSION
    assert len(read_generations(project)) == (1 if writer == "extraction" else 2)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["p.tether"]


def _as_str(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


# --- generation archives of layout-free movie IDs (#1308) ----------------------


def _generation_2(project: Path, movie_id: str, sha: str, donor: list[float]) -> None:
    """Write generation 2 of ``movie_id`` on a guarded stage, as ``reextract_movie`` does."""
    from tether.project._guarded_publish import guarded_project_write

    mols = _molecules(np.array([donor]))
    traces = extract_molecules(_channel(mols.donor_xy), _channel(mols.acceptor_xy), mols)
    with guarded_project_write(project, write_guard=lambda: None, label="test") as stage:
        write_generation(
            stage, movie=_movie(movie_id, sha=sha), molecules=mols, traces=traces, parsed=_PARSED
        )


def _keys(rows: np.ndarray) -> list[str]:
    return [_as_str(k) for k in rows["molecule_key"]]


def test_movie_ids_that_differ_by_a_slash_keep_separate_generation_archives(
    tmp_path: Path,
) -> None:
    from tether.io.generations import read_generation, read_generations

    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="run-a", sha="a" * 64, donor=np.array([[20.0, 20.0]]))
    _extract_into(project, movie_id="run-a/1", sha="b" * 64, donor=np.array([[40.0, 30.0]]))
    first = {m: _keys(read_generation(project, m).molecules) for m in ("run-a", "run-a/1")}

    _generation_2(project, "run-a/1", "b" * 64, [44.0, 30.0])
    _generation_2(project, "run-a", "a" * 64, [24.0, 20.0])  # raised KeyError before #1308

    for movie_id in ("run-a", "run-a/1"):
        assert [g.generation for g in read_generations(project, movie_id)] == [1, 2]
        archived = read_generation(project, movie_id, 1)
        assert _keys(archived.molecules) == first[movie_id]
        assert _as_str(archived.movie["movie_id"][0]) == movie_id
        active = read_generation(project, movie_id)
        assert active.generation.generation == 2 and active.molecules.shape == (1,)
        assert _keys(active.molecules) != first[movie_id]
    with h5py.File(project, "r") as f:
        assert sorted(f["generations/archive"]) == ["run-a", "run-a%2F1"]
        assert list(f["generations/archive/run-a"]) == ["1"]


@pytest.mark.parametrize(
    ("movie_id", "name"),
    [
        ("run-a", "run-a"),
        ("run-a/1", "run-a%2F1"),
        ("50%/b", "50%25%2Fb"),
        ("a%2Fb", "a%252Fb"),
        (".", "%2E"),
        ("..", "%2E%2E"),
        ("./x", ".%2Fx"),
        ("/", "%2F"),
    ],
)
def test_the_archive_name_of_a_movie_id_is_reversible(movie_id: str, name: str) -> None:
    from tether.io.generations import archive_movie_id, archive_name

    assert archive_name(movie_id) == name
    assert archive_movie_id(name) == movie_id


def _to_legacy_archive(project: Path, movie_id: str) -> None:
    """Move the archive of ``movie_id`` to where the writer before #1308 put it."""
    from tether.io.generations import archive_name

    with h5py.File(project, "r+") as f:
        archive = f["generations/archive"]
        archive.move(archive_name(movie_id), "moving")
        target = archive.require_group(movie_id)  # what the old writer called
        for generation in list(archive["moving"]):
            f.move(f"{archive.name}/moving/{generation}", f"{target.name}/{generation}")
        del archive["moving"]


@pytest.mark.parametrize("movie_id", ["run-a/1", ".", "./x", "a/", "a%2Fb"])
def test_an_archive_written_before_the_encoding_still_reads(tmp_path: Path, movie_id: str) -> None:
    from tether.io.generations import read_generation

    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id=movie_id, sha="b" * 64, donor=np.array([[40.0, 30.0]]))
    first = _keys(read_generation(project, movie_id).molecules)
    _generation_2(project, movie_id, "b" * 64, [44.0, 30.0])
    _to_legacy_archive(project, movie_id)
    assert _keys(read_generation(project, movie_id, 1).molecules) == first


def test_an_older_archive_of_another_movie_is_not_read_as_this_one(tmp_path: Path) -> None:
    from tether.io.generations import read_generation

    project = tmp_path / "p.tether"
    create_project(project)
    first = {}
    for movie_id, sha, x in (("a/b", "a", 20.0), ("a%2Fb", "b", 40.0)):
        _extract_into(project, movie_id=movie_id, sha=sha * 64, donor=np.array([[x, 30.0]]))
        first[movie_id] = _keys(read_generation(project, movie_id).molecules)
        _generation_2(project, movie_id, sha * 64, [x + 4, 30.0])
    _to_legacy_archive(project, "a/b")  # frees a%2Fb, the old place of the other movie
    _to_legacy_archive(project, "a%2Fb")  # a%2Fb/1 is now the other movie's
    for movie_id in ("a/b", "a%2Fb"):
        assert _keys(read_generation(project, movie_id, 1).molecules) == first[movie_id]


def test_a_new_archive_is_refused_where_an_older_one_of_another_movie_sits(
    tmp_path: Path,
) -> None:
    from tether.io.generations import read_generation

    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="run-a", sha="a" * 64, donor=np.array([[20.0, 20.0]]))
    _extract_into(project, movie_id="run-a/1", sha="b" * 64, donor=np.array([[40.0, 30.0]]))
    first = _keys(read_generation(project, "run-a/1").molecules)
    _generation_2(project, "run-a/1", "b" * 64, [44.0, 30.0])
    _to_legacy_archive(project, "run-a/1")
    before = project.read_bytes()
    with pytest.raises(ValueError, match=r"holds the archive of another movie ID"):
        _generation_2(project, "run-a", "a" * 64, [24.0, 20.0])  # would land on run-a/1's
    assert project.read_bytes() == before
    assert _keys(read_generation(project, "run-a/1", 1).molecules) == first


def test_a_refused_generation_of_a_slash_id_leaves_the_project_unchanged(tmp_path: Path) -> None:
    project = tmp_path / "p.tether"
    create_project(project)
    _extract_into(project, movie_id="run-a", sha="a" * 64, donor=np.array([[20.0, 20.0]]))
    _extract_into(project, movie_id="run-a/1", sha="b" * 64, donor=np.array([[40.0, 30.0]]))
    _generation_2(project, "run-a/1", "b" * 64, [44.0, 30.0])
    before = project.read_bytes()
    with pytest.raises(ValueError, match="other bytes"):
        _generation_2(project, "run-a/1", "c" * 64, [48.0, 30.0])
    assert project.read_bytes() == before
