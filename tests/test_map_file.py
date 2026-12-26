# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The native ``.npz`` map file applied at extraction (#353).

``save_map`` -> ``load_map`` -> ``extract_movie(map_path=...)`` must give the same
molecules as the in-memory [`RegistrationMap`][] it was saved from; the precedence of
the three registration sources (native fit, ``.tmap``, map file) is one source per run;
``/calibration`` and ``/settings/extraction`` record which file produced the map; and
the map file carries a ``format_version`` and still reads with ``allow_pickle=False``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
tifffile = pytest.importorskip("tifffile")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from tether.cli import build_parser, main  # noqa: E402
from tether.imaging import calibrate  # noqa: E402
from tether.imaging.calibrate import (  # noqa: E402
    MAP_FORMAT_VERSION,
    MapFileError,
    RegistrationMap,
    load_map,
    read_calibration,
    save_map,
)
from tether.imaging.extract import read_molecules, read_traces  # noqa: E402
from tether.project import extract as project_extract  # noqa: E402
from tether.project.extract import (  # noqa: E402
    ExtractionError,
    ExtractOptions,
    MapUseError,
    _map_file_registration_map,
    _run_pipeline,
    add_movie_to_project,
    count_molecules_by_rule,
    extract_movie,
)
from tether.project.lock import publish_lock  # noqa: E402

_BG = 80.0
_AMP = 400.0
_SIGMA = 1.5
_SHAPE = (64, 96)  # two 48-px halves
_N_FRAMES = 12
_WINDOW = 21
_DONOR = np.array([[12.0, 12.0], [24.0, 40.0], [16.0, 52.0]])
_ACCEPTOR = _DONOR + np.array([49.0, 0.0])  # +1 px in x inside the right half


def _write_movie(path: Path, *, acceptor_amp: float = _AMP) -> Path:
    centers = np.vstack([_DONOR, _ACCEPTOR])
    amps = np.concatenate([np.full(len(_DONOR), _AMP), np.full(len(_ACCEPTOR), acceptor_amp)])
    frame = np.full(_SHAPE, _BG)
    rows, cols = np.mgrid[0 : _SHAPE[0], 0 : _SHAPE[1]]
    for (x, y), amp in zip(centers, amps, strict=True):
        frame += amp * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * _SIGMA**2))
    stack = np.ascontiguousarray(np.broadcast_to(frame, (_N_FRAMES, *_SHAPE)), dtype=">u2")
    tifffile.imwrite(path, stack, photometric="minisblack", byteorder=">")
    return path


def _profile(project: Path) -> dict:
    with h5py.File(project, "r") as f:
        raw = f["/settings/extraction"].attrs["profile_json"]
    return json.loads(raw.decode() if isinstance(raw, bytes) else raw)


def _calibration_provenance(project: Path, calibration_id: str) -> dict:
    with h5py.File(project, "r") as f:
        raw = f[f"/calibration/{calibration_id}"].attrs["provenance_json"]
    return json.loads(raw.decode() if isinstance(raw, bytes) else raw)


@pytest.fixture
def fitted(tmp_path) -> tuple[RegistrationMap, Path]:
    """A map fitted natively on a calibration movie, and that map saved to ``.npz``."""
    calibration_movie = _write_movie(tmp_path / "calibration.tif")
    out = tmp_path / "calibration.tether"
    summary = extract_movie(calibration_movie, out, options=ExtractOptions(window=_WINDOW))
    reg_map = read_calibration(out, summary.calibration_id)
    return reg_map, save_map(reg_map, tmp_path / "channel-map.npz")


def _same_molecules(project: Path, extracted) -> None:
    mols = read_molecules(project)
    traces = read_traces(project)
    assert np.array_equal(mols["donor_xy"], extracted.molecules.donor_xy)
    assert np.array_equal(mols["acceptor_xy"], extracted.molecules.acceptor_xy)
    donor, acceptor = extracted.traces.donor.intensity, extracted.traces.acceptor.intensity
    n = donor.shape[1]
    assert np.array_equal(traces["donor_corrected"][:, :n], donor)
    assert np.array_equal(traces["acceptor_corrected"][:, :n], acceptor)


# --- AC 1: save_map -> load_map -> extract_movie == in-memory map ---------------


def test_a_saved_map_extracts_the_same_molecules_as_the_in_memory_map(tmp_path, fitted) -> None:
    reg_map, map_file = fitted
    later = _write_movie(tmp_path / "later_movie_002.tif", acceptor_amp=250.0)
    options = ExtractOptions(window=_WINDOW)

    in_memory = _run_pipeline(later, options, reg_map)
    out = tmp_path / "later.tether"
    summary = extract_movie(later, out, options=options, map_path=map_file)

    assert summary.n_molecules == len(in_memory.molecules.donor_xy) == 3
    _same_molecules(out, in_memory)
    # The loaded map is the saved one: same coefficients, residual and geometry.
    stored = read_calibration(out, summary.calibration_id)
    for name in ("ref_to_moving", "moving_to_ref"):
        for part in ("a", "b", "norm_xy", "norm_uv"):
            assert np.array_equal(
                getattr(getattr(stored, name), part), getattr(getattr(reg_map, name), part)
            )
    assert stored.rms_residual == reg_map.rms_residual
    assert stored.reference_geometry == reg_map.reference_geometry
    assert stored.moving_geometry == reg_map.moving_geometry


def test_a_map_file_appends_a_later_movie_to_a_project(tmp_path, fitted) -> None:
    _reg_map, map_file = fitted
    first = _write_movie(tmp_path / "first_001.tif")
    project = tmp_path / "experiment.tether"
    extract_movie(first, project, options=ExtractOptions(window=_WINDOW), map_path=map_file)
    later = _write_movie(tmp_path / "later_002.tif", acceptor_amp=250.0)
    with publish_lock(project) as guard:
        summary = add_movie_to_project(
            project,
            later,
            options=ExtractOptions(window=_WINDOW),
            map_path=map_file,
            publish_guard=guard,
        )
    assert summary.registration_source == "map-file"
    assert summary.n_molecules == 3
    assert len(read_molecules(project)) == 6


# --- AC 2: precedence among native fit, .tmap and map file ---------------------


def test_a_map_file_replaces_the_native_fit_and_ignores_donor_side(tmp_path, fitted) -> None:
    reg_map, map_file = fitted
    movie = _write_movie(tmp_path / "movie_003.tif")
    in_memory = _run_pipeline(movie, ExtractOptions(window=_WINDOW), reg_map)
    out = tmp_path / "right.tether"
    # donor_side="right" would swap the halves of a native fit; the map's geometry wins.
    extract_movie(
        movie, out, options=ExtractOptions(window=_WINDOW, donor_side="right"), map_path=map_file
    )
    _same_molecules(out, in_memory)


def test_a_count_with_a_map_file_counts_the_molecules_that_map_extracts(tmp_path, fitted) -> None:
    """``--count-only`` with ``--map`` uses the map, not a native fit (#353 with #920)."""
    _reg_map, map_file = fitted
    movie = _write_movie(tmp_path / "movie_012.tif")
    # donor_side="right" would swap the halves of a native fit, so a count that ignored
    # the map would not match the extraction with it.
    options = ExtractOptions(window=_WINDOW, donor_side="right")
    counts = count_molecules_by_rule(movie, options=options, map_path=map_file)
    summary = extract_movie(movie, tmp_path / "count.tether", options=options, map_path=map_file)
    assert counts[summary.colocalization] == summary.n_molecules > 0
    assert counts == dict(summary.rule_counts)


def test_the_cli_counts_with_a_map_file(tmp_path, fitted, capsys) -> None:
    _reg_map, map_file = fitted
    movie = _write_movie(tmp_path / "movie_013.tif")
    out = tmp_path / "never.tether"
    rc = main(["extract", str(movie), "-o", str(out), "--map", str(map_file), "--count-only"])
    assert rc == 0, capsys.readouterr().err
    assert "(selected)" in capsys.readouterr().out
    assert not out.exists()


def test_a_tmap_and_a_map_file_together_are_refused_before_any_work(tmp_path) -> None:
    out = tmp_path / "never.tether"
    with pytest.raises(ExtractionError, match="--tmap and --map cannot be combined"):
        # Neither the movie nor either map exists: the conflict is reported first.
        extract_movie(tmp_path / "m.tif", out, tmap="a.tmap", map_path="b.npz")
    assert not out.exists()


def test_the_cli_refuses_tmap_with_map(tmp_path, capsys) -> None:
    rc = main(["extract", "m.tif", "-o", str(tmp_path / "o.tether"), "--tmap", "a", "--map", "b"])
    assert rc == 1
    assert "--tmap and --map cannot be combined" in capsys.readouterr().err


def test_the_cli_help_states_the_precedence() -> None:
    parser = build_parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    text = " ".join(sub.choices["extract"].format_help().split())
    assert "--map PATH" in text
    assert "the native fit runs only when neither --tmap nor --map is given" in text
    assert "--tdat sets detection only" in text


def test_the_docs_state_the_precedence() -> None:
    page = (Path(__file__).resolve().parents[1] / "docs" / "cli.md").read_text(encoding="utf-8")
    assert "| `--map PATH` |" in page
    assert "### Registration: one map source" in page


def test_the_cli_extracts_with_a_map_file(tmp_path, fitted, capsys) -> None:
    _reg_map, map_file = fitted
    movie = _write_movie(tmp_path / "cli_004.tif")
    out = tmp_path / "cli.tether"
    rc = main(["extract", str(movie), "-o", str(out), "--map", str(map_file)])
    assert rc == 0, capsys.readouterr().err
    assert f"registration: map file {map_file}" in capsys.readouterr().out
    assert _profile(out)["map_source"] == map_file.name


def test_a_missing_or_bad_map_file_is_a_clean_error(tmp_path) -> None:
    movie = _write_movie(tmp_path / "movie_005.tif")
    with pytest.raises(ExtractionError, match="map file not found"):
        extract_movie(movie, tmp_path / "a.tether", map_path=tmp_path / "none.npz")
    junk = tmp_path / "junk.npz"
    junk.write_bytes(b"not a zip archive")
    with pytest.raises(ExtractionError, match="could not use --map junk.npz"):
        extract_movie(movie, tmp_path / "b.tether", map_path=junk)


def test_a_map_without_channel_geometry_is_refused(tmp_path, fitted) -> None:
    from dataclasses import replace

    reg_map, _ = fitted
    bare = save_map(replace(reg_map, reference_geometry=None), tmp_path / "bare.npz")
    movie = _write_movie(tmp_path / "movie_006.tif")
    with pytest.raises(ExtractionError, match="no channel geometry"):
        extract_movie(movie, tmp_path / "c.tether", map_path=bare)


# --- AC 3: provenance records which source produced the map -------------------


def test_calibration_and_settings_record_the_map_file(tmp_path, fitted) -> None:
    reg_map, map_file = fitted
    movie = _write_movie(tmp_path / "movie_007.tif")
    out = tmp_path / "prov.tether"
    summary = extract_movie(movie, out, options=ExtractOptions(window=_WINDOW), map_path=map_file)

    assert summary.registration_source == "map-file"
    provenance = _calibration_provenance(out, summary.calibration_id)
    record = provenance["map_file"]
    assert record["name"] == map_file.name
    assert record["sha256"] == hashlib.sha256(map_file.read_bytes()).hexdigest()
    # The map asset's own id and origin are kept with it (#916).
    assert record["map_id"].startswith("map:")
    assert record["origin"] == "native-fit"
    # The transform's own origin is kept: this map was fitted natively.
    assert read_calibration(out, summary.calibration_id).source == reg_map.source == "native"
    profile = _profile(out)
    assert profile["registration_source"] == "map-file"
    assert profile["map_source"] == map_file.name
    assert profile["tmap_source"] is None


def test_the_recorded_digest_names_the_map_actually_applied(monkeypatch, tmp_path, fitted) -> None:
    """A map file replaced while extraction starts cannot pair two files (Codex P2)."""
    reg_map, map_file = fitted
    first_bytes = map_file.read_bytes()
    real_load_map = project_extract.load_map_asset

    def replace_then_load(path, **kwargs):
        # Another session's ``tether map create --overwrite`` lands here, after the read.
        save_map(replace(reg_map, rms_residual=0.123), tmp_path / "other.npz")
        (tmp_path / "other.npz").replace(map_file)
        return real_load_map(path, **kwargs)

    monkeypatch.setattr(project_extract, "load_map_asset", replace_then_load)
    out = tmp_path / "snapshot.tether"
    summary = extract_movie(
        _write_movie(tmp_path / "movie_009.tif"),
        out,
        options=ExtractOptions(window=_WINDOW),
        map_path=map_file,
    )

    assert map_file.read_bytes() != first_bytes  # the file on disk did change
    digest = _calibration_provenance(out, summary.calibration_id)["map_file"]["sha256"]
    assert digest == hashlib.sha256(first_bytes).hexdigest()
    assert read_calibration(out, summary.calibration_id).rms_residual == reg_map.rms_residual


def test_the_profile_records_the_saved_maps_own_rms_gate(tmp_path, fitted) -> None:
    """The map is judged against its own gate, so the profile records that gate (Codex P2)."""
    reg_map, _map_file = fitted
    strict_gate = reg_map.rms_residual / 2  # this map is over a gate half its residual
    strict = save_map(replace(reg_map, gate_px=strict_gate), tmp_path / "strict.npz")
    out = tmp_path / "strict.tether"
    summary = extract_movie(
        _write_movie(tmp_path / "movie_010.tif"),
        out,
        options=ExtractOptions(window=_WINDOW),  # default rms_gate 0.5
        map_path=strict,
    )

    assert summary.low_confidence_registration
    profile = _profile(out)
    assert profile["rms_gate"] == strict_gate
    assert profile["registration_rms_px"] > profile["rms_gate"]


def test_the_cli_warning_names_the_saved_maps_own_gate(tmp_path, fitted, capsys) -> None:
    """The over-gate warning prints the gate the map was judged against (Greptile P2)."""
    reg_map, _map_file = fitted
    strict_gate = reg_map.rms_residual / 2
    strict = save_map(replace(reg_map, gate_px=strict_gate), tmp_path / "strict.npz")
    movie = _write_movie(tmp_path / "cli_011.tif")
    out = tmp_path / "strict_cli.tether"
    assert main(["extract", str(movie), "-o", str(out), "--map", str(strict)]) == 0
    err = capsys.readouterr().err
    assert f"exceeds the {strict_gate:g} px gate" in err
    assert "exceeds the 0.5 px gate" not in err


def test_a_native_fit_records_no_map_file(tmp_path) -> None:
    out = tmp_path / "native.tether"
    summary = extract_movie(
        _write_movie(tmp_path / "movie_008.tif"), out, options=ExtractOptions(window=_WINDOW)
    )
    assert summary.registration_source == "native"
    assert "map_file" not in _calibration_provenance(out, summary.calibration_id)
    assert _profile(out)["map_source"] is None


# --- the map file: format version, allow_pickle=False -------------------------


def test_save_map_writes_the_format_version(fitted) -> None:
    _reg_map, map_file = fitted
    # A map of one camera frame carries no pair flag: it stays version 3, so each reader
    # of version 3 still reads it, while this Tether reads up to version 4 (ADR-0168).
    assert MAP_FORMAT_VERSION == 4
    with np.load(map_file, allow_pickle=False) as data:
        assert int(data["format_version"]) == 3
        assert "movie_pair" not in data.files


# --- the pair flag: format version 4 for a pair map only (#1725, ADR-0168) -----


def _flagged(reg_map: RegistrationMap, flag: object = True) -> RegistrationMap:
    """``reg_map`` with the record a native fit on a movie pair with a recipe writes."""
    record = {"donor": "none", "acceptor": "flip h", "movie_pair": flag}
    return replace(reg_map, provenance={**reg_map.provenance, "channel_recipes": record})


def _pair_flag(reg_map: RegistrationMap) -> object:
    return reg_map.provenance.get("channel_recipes", {}).get("movie_pair")


def test_a_map_that_carries_the_pair_flag_is_written_at_version_4(tmp_path, fitted) -> None:
    reg_map, _ = fitted
    pair = save_map(_flagged(reg_map), tmp_path / "pair.npz")
    with np.load(pair, allow_pickle=False) as data:
        assert int(data["format_version"]) == 4
        assert int(data["movie_pair"]) == 1
        assert data["movie_pair"].dtype == np.int64
    assert _pair_flag(load_map(pair)) is True
    # A record that says the fit was not on a pair, or holds any other value, is no flag.
    for flag in (False, "yes", 1):
        plain = save_map(_flagged(reg_map, flag), tmp_path / f"plain_{flag}.npz")
        with np.load(plain, allow_pickle=False) as data:
            assert int(data["format_version"]) == 3
            assert "movie_pair" not in data.files


def test_a_reader_of_version_3_refuses_a_map_with_the_pair_flag(
    monkeypatch, tmp_path, fitted
) -> None:
    """The regression of #1725: a Tether that reads version 3 refuses a flagged map.

    Before the fix such a map was written at version 3, and a reader of version 3 that
    tells a pair map by its geometries alone took it for the map of one camera frame.
    """
    reg_map, map_file = fitted
    pair = save_map(_flagged(reg_map), tmp_path / "pair.npz")
    monkeypatch.setattr(calibrate, "MAP_FORMAT_VERSION", 3)  # a reader of version 3
    with pytest.raises(MapFileError, match=r"pair.npz: .*version 4 is newer than this Tether"):
        load_map(pair)
    # The map of one camera frame still reads there.
    assert load_map(map_file).moving_geometry == reg_map.moving_geometry


def test_a_version_3_file_with_the_flag_in_its_provenance_still_reads(tmp_path, fitted) -> None:
    """A pair map that a build of main wrote before #1725: version 3, the flag in provenance."""
    reg_map, _ = fitted
    pair = save_map(_flagged(reg_map), tmp_path / "pair.npz")
    old = _rewrite(pair, tmp_path / "old.npz", format_version=np.array(3), movie_pair=None)
    assert _pair_flag(load_map(old)) is True


def test_in_a_version_4_file_the_array_says_whether_the_map_is_a_pair_map(tmp_path, fitted) -> None:
    reg_map, _ = fitted
    pair = save_map(_flagged(reg_map), tmp_path / "pair.npz")
    # A provenance with no record: the array still makes it a pair map.
    bare = json.dumps({k: v for k, v in reg_map.provenance.items() if k != "channel_recipes"})
    no_record = _rewrite(pair, tmp_path / "no_record.npz", provenance_json=np.array(bare))
    loaded = load_map(no_record)
    assert loaded.provenance["channel_recipes"] == {"movie_pair": True}
    # An array of 0 clears the flag of the record and keeps its other keys.
    cleared = _rewrite(pair, tmp_path / "cleared.npz", movie_pair=np.array(0, dtype=np.int64))
    assert load_map(cleared).provenance["channel_recipes"] == {
        "donor": "none",
        "acceptor": "flip h",
        "movie_pair": False,
    }
    # An array of 0 and no record leave the provenance as the file holds it.
    neither = _rewrite(no_record, tmp_path / "neither.npz", movie_pair=np.array(0))
    assert "channel_recipes" not in load_map(neither).provenance


@pytest.mark.parametrize(
    "value",
    [
        np.array(2, dtype=np.int64),
        np.array(-1, dtype=np.int64),
        np.array([1], dtype=np.int64),
        np.array(1.0),
        np.array("1"),
        np.array([1], dtype=object),
    ],
    ids=["two", "negative", "vector", "float", "text", "pickled"],
)
def test_a_version_4_file_whose_pair_flag_is_not_0_or_1_is_refused(tmp_path, fitted, value) -> None:
    reg_map, _ = fitted
    pair = save_map(_flagged(reg_map), tmp_path / "pair.npz")
    bad = _rewrite(pair, tmp_path / "bad.npz", movie_pair=value)
    with pytest.raises(
        MapFileError, match=r"bad.npz is not a usable map file \(format_version 4\)"
    ):
        load_map(bad)


def test_a_version_4_file_without_the_pair_flag_array_is_refused(tmp_path, fitted) -> None:
    reg_map, map_file = fitted
    pair = save_map(_flagged(reg_map), tmp_path / "pair.npz")
    lacking = _rewrite(pair, tmp_path / "lacking.npz", movie_pair=None)
    with pytest.raises(MapFileError, match=r"version-4 map file that lacks \['movie_pair'\]"):
        load_map(lacking)
    # The map of one frame raised to version 4 without the array is refused the same way.
    raised = _rewrite(map_file, tmp_path / "raised.npz", format_version=np.array(4))
    with pytest.raises(MapFileError, match=r"lacks \['movie_pair'\]"):
        load_map(raised)


def _rewrite(src: Path, dst: Path, **changes) -> Path:
    with np.load(src, allow_pickle=False) as data:
        arrays = {k: data[k] for k in data.files}
    for key, value in changes.items():
        if value is None:
            arrays.pop(key)
        else:
            arrays[key] = value
    np.savez(dst, **arrays)
    return dst


def test_a_map_file_without_a_version_reads_as_version_zero(tmp_path, fitted) -> None:
    reg_map, map_file = fitted
    legacy = _rewrite(map_file, tmp_path / "legacy.npz", format_version=None)
    loaded = load_map(legacy)
    assert loaded.rms_residual == reg_map.rms_residual
    assert loaded.moving_geometry == reg_map.moving_geometry


def test_a_newer_map_file_version_is_refused(tmp_path, fitted) -> None:
    _reg_map, map_file = fitted
    newer = _rewrite(
        map_file, tmp_path / "newer.npz", format_version=np.array(MAP_FORMAT_VERSION + 1)
    )
    with pytest.raises(MapFileError, match="newer than this Tether reads"):
        load_map(newer)


_DAMAGED = "the file is damaged or not a channel map of Tether"


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        (lambda whole: b"", "the file is empty"),
        (lambda whole: b"not a map", _DAMAGED),
        (lambda whole: whole[: len(whole) // 2], _DAMAGED),
        (lambda whole: whole.replace(b"'descr'", b"'Descr'"), _DAMAGED),
    ],
    ids=["empty", "text", "cut", "bad-member"],
)
def test_the_window_gives_a_plain_reason_for_a_file_that_is_no_map(
    tmp_path, fitted, damage, reason
) -> None:
    """The window names the file once and shows no library's words (#2198)."""
    broken = tmp_path / "broken.npz"
    broken.write_bytes(damage(fitted[1].read_bytes()))
    with pytest.raises(MapUseError) as refused:
        _map_file_registration_map(broken)
    assert refused.value.window_text == (f"could not use the channel map file broken.npz: {reason}")
    # The command line keeps the reader's words, and the log keeps the reader's error.
    assert str(refused.value) == f"could not use --map broken.npz: {refused.value.__cause__}"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"gate_px": None}, _DAMAGED),
        ({"map_id": None}, _DAMAGED),
        ({"quality_json": np.array("7")}, _DAMAGED),
        ({"gate_px": np.array([1], dtype=object)}, _DAMAGED),
        (
            {"format_version": np.array(MAP_FORMAT_VERSION + 1)},
            "a newer version of Tether saved it, so update Tether to use it",
        ),
    ],
    ids=["no-array", "no-record", "bad-record", "pickled", "newer"],
)
def test_the_window_gives_a_plain_reason_for_a_map_it_cannot_read(
    tmp_path, fitted, changes, reason
) -> None:
    broken = _rewrite(fitted[1], tmp_path / "broken.npz", **changes)
    with pytest.raises(MapUseError) as refused:
        _map_file_registration_map(broken)
    assert refused.value.window_text == (f"could not use the channel map file broken.npz: {reason}")
    assert str(refused.value) == f"could not use --map broken.npz: {refused.value.__cause__}"


def test_an_object_valued_format_version_is_refused(tmp_path, fitted) -> None:
    """A pickled format_version is a MapFileError naming the file (Greptile P2)."""
    _reg_map, map_file = fitted
    pickled = _rewrite(
        map_file, tmp_path / "pickled_version.npz", format_version=np.array([1], dtype=object)
    )
    with pytest.raises(MapFileError, match="pickled_version.npz: format_version"):
        load_map(pickled)


def test_a_truncated_archive_is_refused(tmp_path, fitted) -> None:
    """A cut-off .npz is a MapFileError, not a raw zipfile error (CodeRabbit)."""
    _reg_map, map_file = fitted
    whole = map_file.read_bytes()
    cut = tmp_path / "cut.npz"
    cut.write_bytes(whole[: len(whole) // 2])
    with pytest.raises(MapFileError, match="cut.npz is not a readable .npz map file"):
        load_map(cut)


def test_a_damaged_format_version_member_is_refused(tmp_path, fitted) -> None:
    """A member whose bytes fail the archive's CRC is a MapFileError (CodeRabbit)."""
    _reg_map, map_file = fitted
    data = bytearray(map_file.read_bytes())
    member = data.index(b"format_version.npy")  # the member's local header
    descr = data.index(b"'descr'", member)  # inside the member's stored bytes
    data[descr + 1] ^= 0x20  # 'd' -> 'D': same length, wrong CRC
    damaged = tmp_path / "damaged.npz"
    damaged.write_bytes(bytes(data))
    with pytest.raises(MapFileError, match="damaged.npz: format_version could not be read"):
        load_map(damaged)


def test_a_provenance_that_is_not_an_object_is_refused(tmp_path, fitted) -> None:
    """``provenance_json`` holding a bare JSON value is a MapFileError (CodeRabbit)."""
    _reg_map, map_file = fitted
    bare = _rewrite(map_file, tmp_path / "bare.npz", provenance_json=np.array("5"))
    with pytest.raises(MapFileError, match="provenance_json must hold one JSON object, not int"):
        load_map(bare)


def test_the_cli_names_the_map_file_when_the_halves_look_swapped(
    tmp_path, fitted, capsys, monkeypatch
) -> None:
    """A --map run's swapped-halves remedy names the map, never --tmap (CodeRabbit)."""
    from tether import cli
    from tether.imaging.side_check import VERDICT_SWAPPED, DonorSideCheck

    _reg_map, map_file = fitted
    real_run = cli.run_service

    def swapped_run(request):
        result = real_run(request)
        check = DonorSideCheck(verdict=VERDICT_SWAPPED, n_swapped=9, n_consistent=1)
        return replace(result, summary=replace(result.summary, donor_side_check=check))

    monkeypatch.setattr(cli, "run_service", swapped_run)
    movie = _write_movie(tmp_path / "cli_012.tif")
    out = tmp_path / "swapped.tether"
    assert main(["extract", str(movie), "-o", str(out), "--map", str(map_file)]) == 0
    err = capsys.readouterr().err
    assert f"check the channel order of the map file {map_file.name}" in err
    assert "without --map" in err
    assert "--tmap" not in err


def test_a_map_file_that_lacks_an_array_is_refused(tmp_path, fitted) -> None:
    _reg_map, map_file = fitted
    broken = _rewrite(map_file, tmp_path / "broken.npz", gate_px=None)
    with pytest.raises(MapFileError, match="lacks \\['gate_px'\\]"):
        load_map(broken)


def test_a_pickled_object_never_enters_the_map(tmp_path, fitted) -> None:
    _reg_map, map_file = fitted
    with np.load(map_file, allow_pickle=False) as data:
        arrays = {k: data[k] for k in data.files}
    arrays["source"] = np.array([{"payload": "pickled"}], dtype=object)
    pickled = tmp_path / "pickled.npz"
    np.savez(pickled, **arrays)  # np.savez pickles an object array
    with pytest.raises(MapFileError, match="not a usable map file"):
        load_map(pickled)


def test_load_map_reads_with_allow_pickle_false(monkeypatch, fitted) -> None:
    _reg_map, map_file = fitted
    seen: list[object] = []
    real_load = np.load

    def spy(*args, **kwargs):
        seen.append(kwargs.get("allow_pickle"))
        return real_load(*args, **kwargs)

    monkeypatch.setattr(calibrate.np, "load", spy)
    load_map(map_file)
    load_map(map_file, content=map_file.read_bytes())  # the bytes a caller already read
    assert seen == [False, False]


# --- tether map create: the service command the GUI action runs ----------------

_BEADS = np.array([[x, y] for x in (8.0, 22.0, 36.0) for y in (10.0, 30.0, 50.0)])


def _write_beads(path: Path) -> Path:
    """One bead image: nine beads in the donor half, each +1 px in x in the acceptor half."""
    centers = np.vstack([_BEADS, _BEADS + np.array([49.0, 0.0])])
    frame = np.full(_SHAPE, _BG)
    rows, cols = np.mgrid[0 : _SHAPE[0], 0 : _SHAPE[1]]
    for x, y in centers:
        frame += _AMP * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * _SIGMA**2))
    tifffile.imwrite(path, np.ascontiguousarray(frame, dtype=">u2"), byteorder=">")
    return path


def test_map_create_writes_a_map_file_a_later_movie_extracts_with(tmp_path, capsys) -> None:
    beads = _write_beads(tmp_path / "beads.tif")
    map_file = tmp_path / "beads.npz"
    assert main(["map", "create", str(beads), "-o", str(map_file)]) == 0
    printed = capsys.readouterr().out
    assert f"Map -> {map_file}" in printed and "9 bead pair(s)" in printed

    reg_map = load_map(map_file)
    assert reg_map.n_control_points == 9
    assert reg_map.provenance["bead_file"] == "beads.tif"
    movie = _write_movie(tmp_path / "later_009.tif")
    out = tmp_path / "later.tether"
    summary = extract_movie(movie, out, options=ExtractOptions(window=_WINDOW), map_path=map_file)
    assert summary.n_molecules == 3
    assert summary.registration_source == "map-file"


def test_map_create_refuses_an_existing_output_and_a_bad_name(tmp_path, capsys) -> None:
    beads = _write_beads(tmp_path / "beads.tif")
    existing = tmp_path / "taken.npz"
    existing.write_bytes(b"keep")
    assert main(["map", "create", str(beads), "-o", str(existing)]) == 1
    assert "output exists" in capsys.readouterr().err
    assert existing.read_bytes() == b"keep"
    assert main(["map", "create", str(beads), "-o", str(tmp_path / "m.dat")]) == 1
    assert "must end in .npz" in capsys.readouterr().err
    assert main(["map", "create", str(beads), "-o", str(existing), "--overwrite"]) == 0
    assert load_map(existing).n_control_points == 9


@pytest.mark.parametrize("hard_links", [True, False])
def test_map_create_keeps_a_map_saved_meanwhile_without_overwrite(
    monkeypatch, tmp_path, capsys, hard_links
) -> None:
    """A map saved at the output while this one is fitted is kept (Codex P2)."""
    from tether.imaging import beadmap
    from tether.services import maps

    beads = _write_beads(tmp_path / "beads.tif")
    output = tmp_path / "shared.npz"
    real_fit = beadmap.bead_map_from_file

    def another_session_saves_first(*args, **kwargs):
        result = real_fit(*args, **kwargs)
        output.write_bytes(b"the other session's map")
        return result

    monkeypatch.setattr(beadmap, "bead_map_from_file", another_session_saves_first)
    if not hard_links:  # a file system without hard links takes the "xb" copy
        monkeypatch.setattr(maps.os, "link", _no_hard_links)
    assert main(["map", "create", str(beads), "-o", str(output)]) == 1
    assert "output exists" in capsys.readouterr().err
    assert output.read_bytes() == b"the other session's map"
    # Without hard links the copy holds the output's writer lock, whose guard stays.
    left = ["beads.tif", "shared.npz"] + ([] if hard_links else [_GUARD("shared.npz")])
    assert sorted(p.name for p in tmp_path.iterdir()) == left


def test_map_create_writes_a_map_where_there_are_no_hard_links(monkeypatch, tmp_path) -> None:
    from tether.services import maps

    monkeypatch.setattr(maps.os, "link", _no_hard_links)
    output = tmp_path / "copied.npz"
    assert (
        main(["map", "create", str(_write_beads(tmp_path / "beads.tif")), "-o", str(output)]) == 0
    )
    assert load_map(output).n_control_points == 9
    # The report (#918) is published as the map is, under a writer lock of its own.
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "beads.tif",
        "copied.json",
        _GUARD("copied.json"),
        "copied.npz",
        _GUARD("copied.npz"),
        "copied.png",
        _GUARD("copied.png"),
    ]


def test_a_failed_copy_without_hard_links_leaves_no_file(monkeypatch, tmp_path, capsys) -> None:
    from tether.services import maps

    beads = _write_beads(tmp_path / "beads.tif")
    monkeypatch.setattr(maps.os, "link", _no_hard_links)

    def disk_full(self):
        raise OSError(28, "No space left on device", str(self))

    monkeypatch.setattr(Path, "read_bytes", disk_full)
    assert main(["map", "create", str(beads), "-o", str(tmp_path / "full.npz")]) == 1
    assert "No space left" in capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["beads.tif", _GUARD("full.npz")]


def _disk_full_after(monkeypatch, then) -> None:
    """Make the copy of the temporary map fail with ENOSPC, after running *then*."""

    def disk_full(self):
        then()
        raise OSError(28, "No space left on device", str(self))

    monkeypatch.setattr(Path, "read_bytes", disk_full)


def _stat_of_output(monkeypatch, output: Path, stat) -> None:
    """Make ``os.stat(output)`` call *stat*, as another session's change would.

    Simulated rather than done: Windows refuses to replace or remove a file that is
    still open, so the race exists only where the name can move under an open file.
    """
    import os

    real_stat = os.stat

    def patched(path, *args, **kwargs):
        if Path(path) == output:
            return stat()
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", patched)


def test_a_failed_copy_keeps_a_map_another_writer_published(monkeypatch, tmp_path, capsys) -> None:
    """Cleanup removes only the file this call made, never a map replaced over it (Greptile P1)."""
    import os

    from tether.services import maps

    beads = _write_beads(tmp_path / "beads.tif")
    output = tmp_path / "shared.npz"
    other = tmp_path / "other.npz"
    other.write_bytes(b"the other session's map")
    monkeypatch.setattr(maps.os, "link", _no_hard_links)
    # Another session publishes with --overwrite while this copy runs: the name now
    # points to that session's file.
    real_stat = os.stat
    _disk_full_after(
        monkeypatch, lambda: _stat_of_output(monkeypatch, output, lambda: real_stat(other))
    )
    assert main(["map", "create", str(beads), "-o", str(output)]) == 1
    assert "No space left" in capsys.readouterr().err
    assert "shared.npz" in os.listdir(tmp_path)  # the name was left to its new owner


def test_a_failed_copy_removes_its_own_file_only(monkeypatch, tmp_path, capsys) -> None:
    """With the name still this call's file, the failed copy removes it."""
    from tether.services import maps

    beads = _write_beads(tmp_path / "beads.tif")
    monkeypatch.setattr(maps.os, "link", _no_hard_links)
    _disk_full_after(monkeypatch, lambda: None)
    assert main(["map", "create", str(beads), "-o", str(tmp_path / "own.npz")]) == 1
    assert "No space left" in capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["beads.tif", _GUARD("own.npz")]


def test_a_failed_copy_whose_file_is_gone_still_reports(monkeypatch, tmp_path, capsys) -> None:
    """Cleanup of a file another session already removed is not a second error."""
    from tether.services import maps

    beads = _write_beads(tmp_path / "beads.tif")
    output = tmp_path / "gone.npz"
    monkeypatch.setattr(maps.os, "link", _no_hard_links)

    def gone():
        raise FileNotFoundError(2, "No such file or directory", str(output))

    _disk_full_after(monkeypatch, lambda: _stat_of_output(monkeypatch, output, gone))
    assert main(["map", "create", str(beads), "-o", str(output)]) == 1
    assert "No space left" in capsys.readouterr().err


def test_a_failed_flush_without_hard_links_leaves_no_file(monkeypatch, tmp_path, capsys) -> None:
    """A disk-full error at close, after the write returned, is a failed write (Codex P2)."""
    import builtins

    from tether.services import maps

    class _FullOnClose:
        def __init__(self, f):
            self._f = f

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

        def write(self, data):
            return self._f.write(data)

        def fileno(self):
            return self._f.fileno()

        def close(self):
            self._f.close()
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(maps.os, "link", _no_hard_links)

    def open_full_on_close(*args, **kwargs):
        return _FullOnClose(builtins.open(*args, **kwargs))  # noqa: SIM115 - closed by the wrapper

    monkeypatch.setattr(maps, "open", open_full_on_close, raising=False)
    beads = _write_beads(tmp_path / "beads.tif")
    assert main(["map", "create", str(beads), "-o", str(tmp_path / "full.npz")]) == 1
    assert "No space left" in capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["beads.tif", _GUARD("full.npz")]


def _no_hard_links(src, dst):
    raise PermissionError(1, "hard links are not supported here", str(dst))


def _GUARD(name: str) -> str:  # noqa: N802 - reads as the file name it builds
    """The writer lock's persistent guard file for map file *name* (never a map).

    A copy without hard links and an ``--overwrite`` replacement run under the
    output's writer lock (#1240), and the lock's guard file is never removed
    (ADR-0055).
    """
    return f"{name}.lock.guard"


def test_a_replacement_waiting_on_the_guard_is_not_removed_by_the_cleanup(
    monkeypatch, tmp_path, capsys
) -> None:
    """An --overwrite publish cannot land between the cleanup's check and removal (#1240).

    While the failed copy checks and removes its own file, a second writer's
    replacement is refused by the output's writer lock. Once the cleanup has let go,
    the replacement goes through, and its map is the one that stays.
    """
    import os

    from tether.project.lock import LockedError, read_lock
    from tether.services import maps

    beads = _write_beads(tmp_path / "beads.tif")
    output = tmp_path / "shared.npz"
    theirs = tmp_path / "theirs.npz"
    theirs.write_bytes(b"the other session's map")
    monkeypatch.setattr(maps.os, "link", _no_hard_links)
    real_stat = os.stat
    refused: list[LockedError] = []
    tried: list[bool] = []

    def check_while_another_writer_replaces():
        # The cleanup's own check is the first stat made once it holds the lock; the
        # lock's own reads stat the output too, so the hook runs at most once.
        if not tried:
            tried.append(False)
            if read_lock(output) is not None:
                tried[0] = True
                try:  # the other session runs --overwrite at this instant
                    maps._publish(theirs, output, overwrite=True)
                except LockedError as exc:
                    refused.append(exc)
            else:
                tried.clear()
        return real_stat(output)

    _disk_full_after(
        monkeypatch,
        lambda: _stat_of_output(monkeypatch, output, check_while_another_writer_replaces),
    )
    assert main(["map", "create", str(beads), "-o", str(output)]) == 1
    assert "No space left" in capsys.readouterr().err
    assert len(refused) == 1 and "is locked" in str(refused[0])
    assert theirs.exists()  # nothing was moved
    assert not output.exists()  # the cleanup removed only its own file
    monkeypatch.undo()
    maps._publish(theirs, output, overwrite=True)  # the replacement, once the guard is free
    assert output.read_bytes() == b"the other session's map"


def test_a_copy_cannot_start_while_a_replacement_holds_the_guard(monkeypatch, tmp_path) -> None:
    """A copy without hard links is refused while an --overwrite publish holds the lock (#1240).

    The replacement holds the output's writer lock across its ``os.replace``, and the
    copy takes the same lock before it makes a file, so the copy (and any cleanup of
    it) cannot run in that span; the replacement's map is the one that stays.
    """
    import os

    from tether.project.lock import LockedError, read_lock
    from tether.services import maps

    output = tmp_path / "shared.npz"
    ours = tmp_path / "ours.npz"
    ours.write_bytes(b"this session's complete map")
    theirs = tmp_path / "theirs.npz"
    theirs.write_bytes(b"the other session's map")
    monkeypatch.setattr(maps.os, "link", _no_hard_links)
    real_replace = os.replace
    seen: list[object] = []

    def replace_while_a_copy_starts(src, dst):
        if Path(dst) == output:  # the lock's own files are replaced too; leave those be
            seen.append(read_lock(output) is not None)  # the lock is held across the replace
            with pytest.raises(LockedError):
                maps._publish(theirs, output, overwrite=False)
            seen.append(output.exists())
        real_replace(src, dst)

    monkeypatch.setattr(maps.os, "replace", replace_while_a_copy_starts)
    maps._publish(ours, output, overwrite=True)
    assert seen == [True, False]  # held, and the refused copy made no file
    assert output.read_bytes() == b"this session's complete map"


def test_a_failed_copy_holds_the_lock_before_its_file_is_made(
    monkeypatch, tmp_path, capsys
) -> None:
    """The lock's files exist before the copy, so the cleanup needs no write (Codex P2).

    A copy that fails on a full disk then removes its own file even though nothing
    more could be written at that point.
    """
    from tether.project.lock import read_lock
    from tether.services import maps

    beads = _write_beads(tmp_path / "beads.tif")
    output = tmp_path / "full.npz"
    monkeypatch.setattr(maps.os, "link", _no_hard_links)
    held: list[bool] = []
    _disk_full_after(monkeypatch, lambda: held.append(read_lock(output) is not None))
    assert main(["map", "create", str(beads), "-o", str(output)]) == 1
    assert "No space left" in capsys.readouterr().err
    assert held == [True]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["beads.tif", _GUARD("full.npz")]


def test_map_create_overwrite_is_refused_while_another_writer_holds_the_lock(
    tmp_path, capsys
) -> None:
    """--overwrite takes the output's writer lock, as tether extract --overwrite does (#1240)."""
    from tether.project.lock import publish_lock

    beads = _write_beads(tmp_path / "beads.tif")
    existing = tmp_path / "held.npz"
    existing.write_bytes(b"keep")
    with publish_lock(existing):
        assert main(["map", "create", str(beads), "-o", str(existing), "--overwrite"]) == 1
    assert "is locked" in capsys.readouterr().err
    assert existing.read_bytes() == b"keep"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "beads.tif",
        "held.npz",
        _GUARD("held.npz"),
    ]


def test_a_failed_map_leaves_no_file(tmp_path, capsys) -> None:
    blank = tmp_path / "blank.tif"
    tifffile.imwrite(blank, np.full(_SHAPE, 80, dtype=">u2"), byteorder=">")
    out = tmp_path / "blank.npz"
    assert main(["map", "create", str(blank), "-o", str(out)]) == 1
    assert "bead" in capsys.readouterr().err
    assert list(tmp_path.glob("*.npz")) == []


def test_map_create_takes_a_frame_range_of_a_video(tmp_path) -> None:
    from tether.services import MapCreateRequest, run

    still = tifffile.imread(_write_beads(tmp_path / "still.tif"))
    video = tmp_path / "beads-video.tif"
    tifffile.imwrite(
        video, np.ascontiguousarray(np.stack([still] * 4), dtype=">u2"), photometric="minisblack"
    )
    result = run(
        MapCreateRequest(
            source=str(video), output=str(tmp_path / "v.npz"), frame_start=1, frame_stop=3
        )
    )
    source = load_map(result.path).provenance["bead_source"]
    assert (source["frame_start"], source["frame_stop"], source["projection"]) == (1, 3, "max")
    with pytest.raises(Exception, match="pass both or neither"):
        run(MapCreateRequest(source=str(video), output=str(tmp_path / "w.npz"), frame_start=1))


def test_a_channel_layout_beside_a_map_file_is_refused(tmp_path, fitted) -> None:
    from tether.imaging.layout import ChannelLayout

    _reg_map, map_file = fitted
    movie = _write_movie(tmp_path / "movie_010.tif")
    layout = ChannelLayout(kind="top-bottom")
    with pytest.raises(ExtractionError, match="channel_layout and map_path"):
        extract_movie(
            movie,
            tmp_path / "d.tether",
            options=ExtractOptions(window=_WINDOW, channel_layout=layout),
            map_path=map_file,
        )


# --- #1309: the channel-role origin follows the active extraction --------------


def _reextract(project: Path, movie: Path, **kwargs) -> None:
    with publish_lock(project) as guard:
        project_extract.reextract_movie(
            project, movie, options=ExtractOptions(window=_WINDOW), publish_guard=guard, **kwargs
        )


def test_a_map_file_reextraction_records_the_roles_a_fresh_map_extraction_does(
    tmp_path, fitted
) -> None:
    from tether.project import movie_metadata as mm

    _reg_map, map_file = fitted
    movie = _write_movie(tmp_path / "movie_011.tif")
    fresh = tmp_path / "fresh.tether"
    extract_movie(movie, fresh, options=ExtractOptions(window=_WINDOW), map_path=map_file)
    (fresh_record,) = mm.read_movie_metadata(fresh).values()

    project = tmp_path / "two-movies.tether"
    other = _write_movie(tmp_path / "other_012.tif", acceptor_amp=250.0)
    extract_movie(other, project, options=ExtractOptions(window=_WINDOW))
    with publish_lock(project) as guard:
        add_movie_to_project(
            project, movie, options=ExtractOptions(window=_WINDOW), publish_guard=guard
        )
    ids = _movie_ids_by_name(project)
    for movie_id, seconds in ((ids["other_012.tif"], 0.2), (ids["movie_011.tif"], 0.05)):
        mm.update_movie_metadata(project, movie_id, frame_time=seconds, pixel_size_um=0.16)
        mm.confirm_frame_time(project, movie_id)
    before = mm.read_movie_metadata(project)
    assert before[ids["movie_011.tif"]].channel_roles_origin == mm.ORIGIN_USER

    _reextract(project, movie, map_path=map_file)
    after = mm.read_movie_metadata(project)
    record = after[ids["movie_011.tif"]]
    assert record.channel_roles_origin == fresh_record.channel_roles_origin == mm.ORIGIN_FILE
    # Only the roles' origin changed: the user's values stay, and so does the other movie.
    assert record == replace(before[ids["movie_011.tif"]], channel_roles_origin=mm.ORIGIN_FILE)
    assert after[ids["other_012.tif"]] == before[ids["other_012.tif"]]

    # A native re-extraction gives the roles back to the donor_side option.
    _reextract(project, movie)
    again = mm.read_movie_metadata(project)
    assert again[ids["movie_011.tif"]] == before[ids["movie_011.tif"]]
    assert again[ids["other_012.tif"]] == before[ids["other_012.tif"]]


def _movie_ids_by_name(project: Path) -> dict[str, str]:
    with h5py.File(project, "r") as f:
        rows = f["movies/table"][:]
    text = [(r["uri"], r["movie_id"]) for r in rows]
    return {Path(u.decode()).name: m.decode() for u, m in text}
