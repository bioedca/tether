# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A movie's channel recipes after the split, also beside a map (#1436, ADR-0164).

A channel recipe turns, flips, moves or crops one channel's image after the cut. A movie can
carry one per channel outside any layout, and with an imported ``.tmap`` or a saved Tether
map the map keeps the cut while the recipe runs on the channel after it; the map's transform
is then read between the two channel images *after* the recipes. These tests pin:

* that with no recipe nothing changes and nothing is recorded;
* that a movie whose acceptor (or donor) channel is flipped or turned against the map's
  channel, extracted with the inverse recipe, gives the same molecules and traces as the
  movie that is not -- with a saved map file, an imported ``.tmap``, the native fit and a
  movie pair;
* that a point moved from a channel's original coordinates to the view and back is the same
  point, and the pixel there is the frame's own, for random map geometries;
* the refusals of a recipe that does not fit, naming the recipe and the map's channel;
* the record of the recipes in the movie's profile and the provenance, and their reuse by a
  re-extraction;
* the ``--donor-recipe`` and ``--acceptor-recipe`` options of ``tether extract``,
  ``reextract`` and ``batch``.
"""

from __future__ import annotations

import dataclasses
import json
import re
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

import tether.project.extract as ext  # noqa: E402
from tether.imaging.calibrate import read_calibration  # noqa: E402
from tether.imaging.extract import read_molecules, read_movie_settings, read_traces  # noqa: E402
from tether.imaging.layout import ChannelLayout  # noqa: E402
from tether.imaging.map_asset import MapAsset, load_map_asset, save_map_asset  # noqa: E402
from tether.imaging.recipe import (  # noqa: E402
    ChannelRecipe,
    ChannelRecipeError,
    after_the_cut,
    fit_channel_recipes,
)
from tether.imaging.split import ChannelGeometry  # noqa: E402
from tether.io import schema  # noqa: E402
from tether.project.extract import (  # noqa: E402
    ExtractionError,
    ExtractOptions,
    extract_movie,
    reextract_movie,
)
from tether.project.lock import publish_lock  # noqa: E402

_REPO = Path(__file__).resolve().parents[1]
_TUTORIAL_MOVIE = _REPO / "docs" / "tutorial" / "data" / "tutorial_movie.tif"

#: How each channel is stored against the map, by the recipe that turns it back: the
#: tutorial movie's channels are 40 x 40 px, so a quarter turn keeps the map's size.
_STORED = {
    "flip h": lambda half: half[:, :, ::-1],
    "flip v": lambda half: half[:, ::-1, :],
    "rotate 90": lambda half: np.rot90(half, 1, axes=(1, 2)),  # stored turned left
    "rotate 180": lambda half: np.rot90(half, 2, axes=(1, 2)),
    "rotate 270": lambda half: np.rot90(half, 3, axes=(1, 2)),
    "rotate 90, flip h": lambda half: np.rot90(half[:, :, ::-1], 1, axes=(1, 2)),
}
_HALF = {"donor": slice(0, 40), "acceptor": slice(40, 80)}


def _recipe(text: str) -> ChannelRecipe:
    return ChannelRecipe.parse(text)


def _write_be(path: Path, stack: np.ndarray) -> Path:
    tifffile.imwrite(
        path, np.ascontiguousarray(stack, dtype=">u2"), photometric="minisblack", byteorder=">"
    )
    return path


def _original() -> np.ndarray:
    return tifffile.imread(_TUTORIAL_MOVIE)


def _stored(original: np.ndarray, channel: str, text: str) -> np.ndarray:
    """The movie with ``channel`` stored so that the recipe ``text`` turns it back."""
    half = _HALF[channel]
    stored = original.copy()
    stored[:, :, half] = _STORED[text](original[:, :, half])
    # The test's own premise: the recipe turns the stored channel back into the original.
    np.testing.assert_array_equal(_recipe(text).apply(stored[:, :, half]), original[:, :, half])
    assert not np.array_equal(stored, original)
    return stored


def _assert_same_extraction(expected: Path, actual: Path) -> None:
    exp_traces, act_traces = read_traces(expected), read_traces(actual)
    assert set(act_traces) == set(exp_traces)
    for name in exp_traces:
        np.testing.assert_array_equal(act_traces[name], exp_traces[name], err_msg=name)
    exp_mol, act_mol = read_molecules(expected), read_molecules(actual)
    assert len(exp_mol["donor_xy"]) > 0  # a vacuous equality would prove nothing
    for name in ("donor_xy", "acceptor_xy"):
        np.testing.assert_array_equal(act_mol[name], exp_mol[name], err_msg=name)


def _profile(project: Path) -> dict:
    (profile,) = read_movie_settings(project).values()
    return profile


def _provenance(project: Path) -> dict:
    with h5py.File(project, "r") as f:
        raw = f["settings"]["extraction"].attrs["profile_json"]
    return json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else str(raw))


def _movie_row(project: Path) -> np.ndarray:
    with h5py.File(project, "r") as f:
        return f["/movies/table"][0]


def _row_geometry(row: np.ndarray, channel: str) -> ChannelGeometry:
    return ChannelGeometry(
        crop=tuple(int(v) for v in row[f"{channel}_crop"]),
        rotation_deg=int(row[f"{channel}_rotation_deg"]),
        flip=tuple(int(v) for v in row[f"{channel}_flip"]),
    )


def _calibration_id(project: Path) -> str:
    return _movie_row(project)["calibration_id"].decode("utf-8")


#: The cuts of the tutorial movie's two halves, as a ``channel_recipes`` record names them.
_HALF_CUTS = {"donor_cut": "crop 1 1 40 40", "acceptor_cut": "crop 1 41 40 80"}


def _record(donor: str, acceptor: str, map_key: str = "native", **cuts: str) -> dict[str, str]:
    return {"donor": donor, "acceptor": acceptor, **(cuts or _HALF_CUTS), "map": map_key}


@pytest.fixture(scope="module")
def baseline(tmp_path_factory) -> dict:
    """The original movie extracted natively, and with its map saved as a map file."""
    root = tmp_path_factory.mktemp("baseline")
    native = root / "native.tether"
    summary = extract_movie(_TUTORIAL_MOVIE, native)
    reg_map = read_calibration(native, summary.calibration_id)
    map_file = save_map_asset(MapAsset.from_registration_map(reg_map), root / "map.npz")
    with_map = root / "with_map.tether"
    extract_movie(_TUTORIAL_MOVIE, with_map, map_path=map_file)
    map_key = ext._map_key(load_map_asset(map_file).registration_map)
    return {
        "native": native,
        "map_file": map_file,
        "with_map": with_map,
        "root": root,
        "map_key": map_key,
    }


def _stub_tmap(tmp_path: Path, baseline: dict[str, Path], monkeypatch) -> Path:
    """A ``.tmap`` whose decode gives the baseline's map (the MCOS format is not authored)."""
    saved = read_calibration(baseline["with_map"], _calibration_id(baseline["with_map"]))
    imported = dataclasses.replace(saved, source="imported", provenance={})
    monkeypatch.setattr(ext, "read_tmap", lambda _path: None)
    monkeypatch.setattr(ext, "registration_map_from_tmap", lambda *_a, **_k: imported)
    path = tmp_path / "map.tmap"
    path.write_bytes(b"stub .tmap; decode is monkeypatched at the extract seam")
    return path


# --- no recipe: nothing changes ----------------------------------------------------------


def test_no_recipe_records_nothing_and_keeps_the_map_geometry(baseline) -> None:
    for project in (baseline["native"], baseline["with_map"]):
        assert "channel_recipes" not in _profile(project)
        assert "channel_recipes" not in _provenance(project)
    row = _movie_row(baseline["with_map"])
    reg_map = read_calibration(baseline["with_map"], _calibration_id(baseline["with_map"]))
    assert _row_geometry(row, "donor") == reg_map.reference_geometry
    assert _row_geometry(row, "acceptor") == reg_map.moving_geometry


def test_an_empty_recipe_is_the_cut_itself() -> None:
    cut = ChannelGeometry(crop=(1, 41, 40, 80))
    assert after_the_cut(cut, None, (40, 80)) is cut
    assert after_the_cut(cut, ChannelRecipe(), (40, 80)) is cut
    assert fit_channel_recipes(cut, cut, None, None, (40, 80), keep_size=True) == (cut, cut)


# --- the inverse recipe gives the original's molecules and traces ----------------------------


@pytest.mark.parametrize("text", tuple(_STORED))
def test_a_flipped_or_turned_acceptor_with_a_map_file_gives_the_same_extraction(
    tmp_path, baseline, text
) -> None:
    stored = _stored(_original(), "acceptor", text)
    movie = _write_be(tmp_path / "stored.tif", stored)
    out = tmp_path / "recipe.tether"
    summary = extract_movie(
        movie, out, map_path=baseline["map_file"], acceptor_recipe=_recipe(text)
    )
    _assert_same_extraction(baseline["with_map"], out)
    assert summary.acceptor_recipe == _recipe(text) and summary.donor_recipe is None
    # The stored geometry reads each channel of the stored frames in the map's orientation.
    row = _movie_row(out)
    np.testing.assert_array_equal(
        _row_geometry(row, "acceptor").apply(stored), _original()[:, :, 40:]
    )
    np.testing.assert_array_equal(_row_geometry(row, "donor").apply(stored), _original()[:, :, :40])
    # /calibration keeps the map as it was given.
    expected = read_calibration(baseline["with_map"], _calibration_id(baseline["with_map"]))
    kept = read_calibration(out, summary.calibration_id)
    assert kept.reference_geometry == expected.reference_geometry
    assert kept.moving_geometry == expected.moving_geometry
    for name in ("a", "b", "norm_xy", "norm_uv"):
        np.testing.assert_array_equal(
            getattr(kept.ref_to_moving, name), getattr(expected.ref_to_moving, name)
        )


def test_a_turned_donor_with_a_map_file_gives_the_same_extraction(tmp_path, baseline) -> None:
    movie = _write_be(tmp_path / "stored.tif", _stored(_original(), "donor", "rotate 270"))
    out = tmp_path / "recipe.tether"
    extract_movie(movie, out, map_path=baseline["map_file"], donor_recipe=_recipe("rotate 270"))
    _assert_same_extraction(baseline["with_map"], out)


def test_both_channels_turned_with_a_tmap_give_the_same_extraction(
    tmp_path, baseline, monkeypatch
) -> None:
    tmap = _stub_tmap(tmp_path, baseline, monkeypatch)
    stored = _stored(_stored(_original(), "acceptor", "flip h"), "donor", "rotate 180")
    movie = _write_be(tmp_path / "stored.tif", stored)
    out = tmp_path / "tmap.tether"
    extract_movie(
        movie,
        out,
        tmap=tmap,
        donor_recipe=_recipe("rotate 180"),
        acceptor_recipe=_recipe("flip h"),
    )
    _assert_same_extraction(baseline["with_map"], out)


def test_a_flipped_acceptor_with_the_native_fit_gives_the_same_extraction(
    tmp_path, baseline
) -> None:
    movie = _write_be(tmp_path / "stored.tif", _stored(_original(), "acceptor", "flip v"))
    out = tmp_path / "native.tether"
    extract_movie(movie, out, acceptor_recipe=_recipe("flip v"))
    _assert_same_extraction(baseline["native"], out)


def test_a_movie_recipe_runs_after_the_layout_recipe(tmp_path, baseline) -> None:
    # The layout turns the acceptor right and the movie's recipe then mirrors it, which
    # turns the stored acceptor back. The two do not commute: the other order would not.
    stored = _stored(_original(), "acceptor", "rotate 90, flip h")
    half = stored[:, :, 40:]
    assert not np.array_equal(_recipe("flip h, rotate 90").apply(half), _original()[:, :, 40:])
    movie = _write_be(tmp_path / "stored.tif", stored)
    layout = ChannelLayout(acceptor_recipe=_recipe("rotate 90"))
    out = tmp_path / "composed.tether"
    extract_movie(
        movie,
        out,
        options=ExtractOptions(channel_layout=layout),
        acceptor_recipe=_recipe("flip h"),
    )
    _assert_same_extraction(baseline["native"], out)
    # The recipe ran on the layout's cut, its own recipe included.
    assert _profile(out)["channel_recipes"]["acceptor_cut"] == "rotate 90, crop 41 1 80 40"


def test_a_movie_pair_takes_a_recipe_on_its_acceptor_file(tmp_path) -> None:
    from tether.imaging.map_asset import save_project_map
    from tether.services.extract import ExtractRequest
    from tether.services.extract import run as run_extract
    from tether.services.maps import MapCheckRequest, run_check

    original = _original()
    donor = _write_be(tmp_path / "donor.tif", original[:, :, :40])
    acceptor = _write_be(tmp_path / "acceptor.tif", original[:, :, 40:])
    flipped = _write_be(tmp_path / "flipped.tif", original[:, :, 40:][:, :, ::-1])
    expected, actual = tmp_path / "pair.tether", tmp_path / "flipped.tether"
    plain_summary = extract_movie(donor, expected, acceptor_movie=acceptor)
    summary = extract_movie(
        donor, actual, acceptor_movie=flipped, acceptor_recipe=_recipe("flip h")
    )
    _assert_same_extraction(expected, actual)
    # Beside the pair map of the pair that is not flipped, the recipe turns the acceptor
    # file back into the orientation of that map's channel image.
    plain_map = tmp_path / "plain_map.npz"
    save_project_map(expected, plain_summary.calibration_id, plain_map)
    beside = tmp_path / "beside.tether"
    extract_movie(
        donor, beside, acceptor_movie=flipped, map_path=plain_map, acceptor_recipe=_recipe("flip h")
    )
    _assert_same_extraction(expected, beside)

    # The native fit's map holds the recipe in its acceptor geometry, so its two channel
    # geometries differ; its provenance says that it was fitted on a pair, and a map file
    # keeps that (ADR-0164).
    pair_map = tmp_path / "pair_map.npz"
    asset = save_project_map(actual, summary.calibration_id, pair_map)
    reference, moving = asset.geometry
    assert reference != moving
    assert load_map_asset(pair_map).registration_map.provenance["channel_recipes"] == {
        "donor": "none",
        "acceptor": "flip h",
        "movie_pair": True,
    }
    # So it is a pair map: accepted for the pair it was made on, with no recipe ...
    again = tmp_path / "again.tether"
    extract_movie(donor, again, acceptor_movie=flipped, map_path=pair_map)
    _assert_same_extraction(expected, again)
    # ... and refused for one movie of any frame size, by extraction, the map check and a
    # count (#909), where its two regions would read the wrong pixels with no error.
    for movie in (donor, _TUTORIAL_MOVIE):
        with pytest.raises(ExtractionError, match="made for a movie pair"):
            extract_movie(movie, tmp_path / "one.tether", map_path=pair_map)
        check = run_check(MapCheckRequest(map_path=str(pair_map), movie=str(movie)))
        assert not check.usable
        assert any("made for a movie pair" in refusal for refusal in check.refusals)
    count = ExtractRequest(
        movie=str(_TUTORIAL_MOVIE),
        output=str(tmp_path / "unused.tether"),
        map_path=str(pair_map),
        count_only=True,
    )
    with pytest.raises(Exception, match="made for a movie pair"):
        run_extract(count)


# --- a pair map with recipes is format 4, which a reader of format 3 refuses (#1725) ------


@pytest.fixture(scope="module")
def recipe_pair(tmp_path_factory) -> dict[str, Path]:
    """A pair whose acceptor file is flipped, fitted natively with a recipe, and its map file."""
    from tether.imaging.map_asset import save_project_map

    root = tmp_path_factory.mktemp("recipe_pair")
    original = _original()
    donor = _write_be(root / "donor.tif", original[:, :, :40])
    acceptor = _write_be(root / "acceptor.tif", original[:, :, 40:])
    flipped = _write_be(root / "flipped.tif", original[:, :, 40:][:, :, ::-1])
    expected, fitted = root / "pair.tether", root / "fitted.tether"
    extract_movie(donor, expected, acceptor_movie=acceptor)
    summary = extract_movie(
        donor, fitted, acceptor_movie=flipped, acceptor_recipe=_recipe("flip h")
    )
    pair_map = root / "pair_map.npz"
    save_project_map(fitted, summary.calibration_id, pair_map)
    return {"donor": donor, "flipped": flipped, "expected": expected, "pair_map": pair_map}


def _as_format_3(map_file: Path, output: Path) -> Path:
    """``map_file`` as a build of ``main`` wrote it before #1725: version 3, no new array."""
    with np.load(map_file, allow_pickle=False) as data:
        arrays = {key: data[key] for key in data.files if key != "movie_pair"}
    arrays["format_version"] = np.array(3, dtype=np.int64)
    np.savez(output, **arrays)
    return output


def _refusals(movie: Path, map_file: Path, tmp_path: Path) -> list[str]:
    """The refusal of an extraction, ``tether map check`` and a count of one movie."""
    from tether.services.extract import ExtractRequest
    from tether.services.extract import run as run_extract
    from tether.services.maps import MapCheckRequest, run_check

    messages = []
    with pytest.raises(ExtractionError) as extraction:
        extract_movie(movie, tmp_path / "one.tether", map_path=map_file)
    messages.append(str(extraction.value))
    try:
        check = run_check(MapCheckRequest(map_path=str(map_file), movie=str(movie)))
    except Exception as exc:  # noqa: BLE001 - a map that cannot be read is refused too
        messages.append(str(exc))
    else:
        assert not check.usable
        messages.append("; ".join(check.refusals))
    count = ExtractRequest(
        movie=str(movie),
        output=str(tmp_path / "unused.tether"),
        map_path=str(map_file),
        count_only=True,
    )
    with pytest.raises(Exception) as counted:  # noqa: PT011 - the message is the test
        run_extract(count)
    messages.append(str(counted.value))
    assert not (tmp_path / "one.tether").exists()
    assert not (tmp_path / "unused.tether").exists()
    return messages


def test_a_reader_of_format_3_refuses_a_pair_map_with_recipes(
    monkeypatch, tmp_path, recipe_pair
) -> None:
    """The regression of #1725: the map is format 4, so the older reader refuses it.

    The reader of the issue reads format 3 and tells a pair map by its geometries alone,
    as Tether did before #1436. Before the fix the map was format 3: that reader refused
    it for its pair and used it for one movie, with no error.
    """
    from tether.imaging import calibrate

    pair_map = recipe_pair["pair_map"]
    with np.load(pair_map, allow_pickle=False) as data:
        assert (int(data["format_version"]), int(data["movie_pair"])) == (4, 1)
    monkeypatch.setattr(calibrate, "MAP_FORMAT_VERSION", 3)
    monkeypatch.setattr(ext, "_is_pair_map", lambda m: m.reference_geometry == m.moving_geometry)
    newer = "format_version 4 is newer than this Tether reads (3)"
    with pytest.raises(ExtractionError, match=re.escape(newer)):
        extract_movie(
            recipe_pair["donor"],
            tmp_path / "pair.tether",
            acceptor_movie=recipe_pair["flipped"],
            map_path=pair_map,
        )
    for movie in (recipe_pair["donor"], _TUTORIAL_MOVIE):
        for message in _refusals(movie, pair_map, tmp_path):
            assert newer in message


@pytest.mark.parametrize("version", [4, 3], ids=["format-4", "format-3-before-1725"])
def test_a_pair_map_with_recipes_is_a_pair_map_at_either_format(
    tmp_path, recipe_pair, version
) -> None:
    """This Tether reads the flag from the array of format 4, or from an older provenance."""
    pair_map = recipe_pair["pair_map"]
    if version == 3:
        pair_map = _as_format_3(pair_map, tmp_path / "old.npz")
    assert load_map_asset(pair_map).format_version == version
    again = tmp_path / "again.tether"
    extract_movie(
        recipe_pair["donor"], again, acceptor_movie=recipe_pair["flipped"], map_path=pair_map
    )
    _assert_same_extraction(recipe_pair["expected"], again)
    for movie in (recipe_pair["donor"], _TUTORIAL_MOVIE):
        for message in _refusals(movie, pair_map, tmp_path):
            assert "made for a movie pair" in message


@pytest.mark.parametrize("version", [4, 3], ids=["format-4", "format-3-before-1725"])
def test_the_pair_flag_reaches_calibration_and_an_exported_map(
    tmp_path, recipe_pair, version
) -> None:
    from tether.imaging.map_asset import save_project_map

    pair_map = recipe_pair["pair_map"]
    if version == 3:
        pair_map = _as_format_3(pair_map, tmp_path / "old.npz")
    project = tmp_path / "used.tether"
    summary = extract_movie(
        recipe_pair["donor"], project, acceptor_movie=recipe_pair["flipped"], map_path=pair_map
    )
    provenance = read_calibration(project, summary.calibration_id).provenance
    assert provenance["channel_recipes"]["movie_pair"] is True
    assert provenance["map_file"]["format_version"] == version  # the version it read
    # Saved again from the project, the map carries the flag, so it is format 4 again.
    exported = tmp_path / "exported.npz"
    asset = save_project_map(project, summary.calibration_id, exported)
    assert asset.format_version == 4
    with np.load(exported, allow_pickle=False) as data:
        assert (int(data["format_version"]), int(data["movie_pair"])) == (4, 1)
    assert load_map_asset(exported).registration_map.provenance["channel_recipes"] == {
        "donor": "none",
        "acceptor": "flip h",
        "movie_pair": True,
    }


def test_a_map_of_one_movie_whose_channel_is_mirrored_is_refused_for_a_pair(
    tmp_path, baseline
) -> None:
    from tether.services.maps import MapCheckRequest, run_check

    # A map of one camera frame whose acceptor path is mirrored: its acceptor geometry
    # flips the frame, then takes the left half, which is the right half mirrored.
    reg_map = read_calibration(baseline["native"], _calibration_id(baseline["native"]))
    mirrored = dataclasses.replace(
        reg_map, moving_geometry=ChannelGeometry(crop=(1, 1, 40, 40), flip=(0, 1))
    )
    map_file = save_map_asset(MapAsset.from_registration_map(mirrored), tmp_path / "m.npz")
    original = _original()
    donor = _write_be(tmp_path / "donor.tif", original[:, :, :40])
    acceptor = _write_be(tmp_path / "acceptor.tif", original[:, :, 40:])
    # On a pair's 40 x 40 frames both its channels read the whole frame, and it is still
    # the map of one frame: refused for the pair as before (#909).
    with pytest.raises(ExtractionError, match="splits one camera frame into two channels"):
        extract_movie(donor, tmp_path / "pair.tether", acceptor_movie=acceptor, map_path=map_file)
    # On the frame it was made for, it splits the frame.
    check = run_check(MapCheckRequest(map_path=str(map_file), movie=str(_TUTORIAL_MOVIE)))
    assert not any("movie pair" in refusal for refusal in check.refusals)


def test_a_pair_map_is_told_by_its_geometry_or_by_its_provenance(baseline) -> None:
    from tether.project.extract import _is_pair_map

    reg_map = load_map_asset(baseline["map_file"]).registration_map
    half = ChannelGeometry(crop=(1, 1, 40, 40))
    turned = ChannelGeometry(crop=(1, 1, 40, 40), rotation_deg=180)
    same = dataclasses.replace(reg_map, reference_geometry=half, moving_geometry=half)
    assert _is_pair_map(same)
    differ = dataclasses.replace(same, moving_geometry=turned)
    assert not _is_pair_map(differ)
    for flag, expected in ((True, True), (False, False), ("yes", False)):
        record = {"donor": "none", "acceptor": "rotate 180", "movie_pair": flag}
        marked = dataclasses.replace(differ, provenance={"channel_recipes": record})
        assert _is_pair_map(marked) is expected


def test_the_map_key_names_the_transform_and_geometry_only(tmp_path, baseline) -> None:
    saved = load_map_asset(baseline["map_file"]).registration_map
    # The same map from /calibration, or saved again under a new id, has the same key.
    project_map = read_calibration(baseline["with_map"], _calibration_id(baseline["with_map"]))
    assert ext._map_key(project_map) == baseline["map_key"]
    fresh = MapAsset.from_registration_map(project_map)
    again = load_map_asset(save_map_asset(fresh, tmp_path / "again.npz"))
    assert again.map_id != load_map_asset(baseline["map_file"]).map_id
    assert ext._map_key(again.registration_map) == baseline["map_key"]
    # Another transform or another channel geometry is another map.
    swapped = dataclasses.replace(
        saved, ref_to_moving=saved.moving_to_ref, moving_to_ref=saved.ref_to_moving
    )
    assert ext._map_key(swapped) != baseline["map_key"]
    flipped = dataclasses.replace(
        saved, moving_geometry=ChannelGeometry(crop=(1, 41, 40, 80), flip=(1, 0))
    )
    assert ext._map_key(flipped) != baseline["map_key"]


def test_a_count_takes_the_recipes_with_a_map(tmp_path, baseline) -> None:
    from tether.services.extract import ExtractRequest, run

    movie = _write_be(tmp_path / "stored.tif", _stored(_original(), "acceptor", "rotate 90"))

    def count(path: Path, recipe: str | None, map_path: Path | None) -> dict[str, int]:
        request = ExtractRequest(
            movie=str(path),
            output=str(tmp_path / "unused.tether"),
            map_path=None if map_path is None else str(map_path),
            count_only=True,
            acceptor_recipe=recipe,
        )
        return dict(run(request).rule_counts)

    for map_path in (baseline["map_file"], None):
        expected = count(_TUTORIAL_MOVIE, None, map_path)
        assert sum(expected.values()) > 0
        assert count(movie, "rotate 90", map_path) == expected
    assert not (tmp_path / "unused.tether").exists()


# --- a point to the view and back, with a map present ----------------------------------------


def _random_cut(rng: np.random.Generator) -> tuple[ChannelGeometry, tuple[int, int]]:
    """A random channel geometry of a map: a quarter turn, a flip and a crop of a frame."""
    frame = (int(rng.integers(20, 50)), int(rng.integers(20, 70)))
    rotation = int(rng.choice([0, 90, 180, 270]))
    # The crop is read in the frame after the turn (rotate -> flip -> crop).
    turned = frame[::-1] if rotation in (90, 270) else frame
    if rng.integers(2):  # a square channel, so that a quarter turn keeps its size
        h = w = int(rng.integers(4, min(frame) + 1))
    else:
        h, w = int(rng.integers(4, turned[0] + 1)), int(rng.integers(4, turned[1] + 1))
    y1, x1 = int(rng.integers(1, turned[0] - h + 2)), int(rng.integers(1, turned[1] - w + 2))
    cut = ChannelGeometry(
        crop=(y1, x1, y1 + h - 1, x1 + w - 1),
        rotation_deg=rotation,
        flip=(int(rng.integers(2)), int(rng.integers(2))),
    )
    return cut, frame


def _random_turns(rng: np.random.Generator) -> ChannelRecipe:
    steps: list[tuple[str, object]] = []
    for _ in range(int(rng.integers(1, 5))):
        if rng.integers(2):
            steps.append(("rotate", int(rng.choice([90, 180, 270]))))
        else:
            steps.append(("flip", (int(rng.integers(2)), int(rng.integers(2)))))
    return ChannelRecipe(tuple(steps))


def test_a_point_to_the_view_and_back_is_the_same_point_with_a_map() -> None:
    rng = np.random.default_rng(1436)
    kept = refused = 0
    for _ in range(300):
        cut, frame = _random_cut(rng)
        recipe = _random_turns(rng)
        image = rng.integers(0, 2**16, size=frame).astype(np.uint16)
        cut_view = cut.apply(image)
        if recipe.view_shape(cut_view.shape) != cut_view.shape:
            # A quarter turn of a channel that is not square changes the map's size.
            refused += 1
            with pytest.raises(ChannelRecipeError, match="may only turn and flip"):
                fit_channel_recipes(cut, cut, None, recipe, frame, keep_size=True)
            continue
        kept += 1
        _, folded = fit_channel_recipes(cut, cut, None, recipe, frame, keep_size=True)
        view = folded.apply(image)
        # One geometry of the frame gives the cut followed by the recipe, pixel for pixel,
        # and resamples nothing.
        np.testing.assert_array_equal(view, recipe.apply(cut_view))
        np.testing.assert_array_equal(np.sort(view, axis=None), np.sort(cut_view, axis=None))
        # A point of the frame to the view and back is the same point.
        chain = ChannelRecipe.from_geometry(cut).then(recipe)
        points = rng.uniform(-5.0, 75.0, size=(16, 2))
        back = chain.to_original(chain.to_view(points, frame), frame)
        np.testing.assert_allclose(back, points, atol=1e-9)
        # A point of the map's channel to the view after the recipe and back, too.
        local = rng.uniform(0.0, float(min(cut_view.shape)) - 1.0, size=(16, 2))
        again = recipe.to_original(recipe.to_view(local, cut_view.shape), cut_view.shape)
        np.testing.assert_allclose(again, local, atol=1e-9)
        # The pixel at a view position is the frame's pixel at its original position.
        r, c = int(rng.integers(view.shape[0])), int(rng.integers(view.shape[1]))
        x, y = chain.to_original(np.array([[c, r]], dtype=float), frame)[0]
        assert view[r, c] == image[int(round(y)), int(round(x))]
        # And the folded geometry is the one the chain reduces to.
        assert folded == chain.canonical(frame)
    assert kept > 100 and refused > 10  # both branches are exercised


# --- refusals ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "shape"),
    (
        ("crop 1 1 40 30", "40 x 30 px"),
        ("translate 2 0, crop 3 1 40 40", "38 x 40 px"),
    ),
)
def test_a_recipe_that_changes_the_map_channel_size_is_refused(
    tmp_path, baseline, text, shape
) -> None:
    out = tmp_path / "refused.tether"
    with pytest.raises(ExtractionError) as info:
        extract_movie(
            _TUTORIAL_MOVIE, out, map_path=baseline["map_file"], acceptor_recipe=_recipe(text)
        )
    message = str(info.value)
    assert message.startswith("tutorial_movie.tif: the acceptor recipe")
    assert str(_recipe(text)) in message  # the recipe
    assert "the acceptor channel of the map (crop 1 41 40 80; 40 x 40 px)" in message  # the map
    assert shape in message and "may only turn and flip" in message
    assert not out.exists()


def test_a_recipe_that_does_not_fit_the_map_channel_is_refused(tmp_path, baseline) -> None:
    out = tmp_path / "refused.tether"
    with pytest.raises(ExtractionError) as info:
        extract_movie(
            _TUTORIAL_MOVIE,
            out,
            map_path=baseline["map_file"],
            donor_recipe=_recipe("crop 1 1 50 40"),
        )
    message = str(info.value)
    assert "the donor recipe crop 1 1 50 40 does not fit" in message
    assert "the donor channel of the map (crop 1 1 40 40; 40 x 40 px)" in message
    assert not out.exists()


def test_a_quarter_turn_of_a_channel_that_is_not_square_is_refused_beside_a_map() -> None:
    donor = ChannelGeometry(crop=(1, 1, 40, 30))
    acceptor = ChannelGeometry(crop=(1, 31, 40, 60))
    with pytest.raises(ChannelRecipeError) as info:
        fit_channel_recipes(
            donor, acceptor, None, _recipe("rotate 90"), (40, 60), keep_size=True, source="the map"
        )
    message = str(info.value)
    assert "the acceptor recipe rotate 90 leaves the acceptor channel of the map" in message
    assert "(crop 1 31 40 60; 40 x 30 px) at 30 x 40 px" in message
    # Without a map the same turn of both channels is a size the native fit can take.
    turned = _recipe("rotate 90")
    d, a = fit_channel_recipes(donor, acceptor, turned, turned, (40, 60))
    assert d == after_the_cut(donor, turned, (40, 60))
    assert a == after_the_cut(acceptor, turned, (40, 60))


def test_recipes_that_leave_the_channels_at_two_sizes_are_refused_natively(tmp_path) -> None:
    out = tmp_path / "refused.tether"
    with pytest.raises(ExtractionError) as info:
        extract_movie(_TUTORIAL_MOVIE, out, acceptor_recipe=_recipe("crop 1 1 40 30"))
    message = str(info.value)
    assert "must be the same size" in message
    assert "donor 40 x 40 px (none) from the donor channel of the layout" in message
    assert "acceptor 40 x 30 px (crop 1 1 40 30) from the acceptor channel of the layout" in (
        message
    )
    assert not out.exists()


def test_a_layout_with_its_own_cut_is_still_refused_beside_a_map(tmp_path, baseline) -> None:
    layout = ChannelLayout(acceptor_recipe=_recipe("flip h"))
    with pytest.raises(ExtractionError, match="channel_layout and map_path both set"):
        extract_movie(
            _TUTORIAL_MOVIE,
            tmp_path / "x.tether",
            options=ExtractOptions(channel_layout=layout),
            map_path=baseline["map_file"],
        )


def test_a_recipe_of_the_wrong_type_is_refused(tmp_path) -> None:
    with pytest.raises(ExtractionError, match="acceptor_recipe must be"):
        extract_movie(_TUTORIAL_MOVIE, tmp_path / "x.tether", acceptor_recipe="flip h")


# --- the record and a re-extraction ------------------------------------------------------------


def test_the_recipes_are_recorded_and_a_reextraction_uses_them(tmp_path, baseline) -> None:
    stored = _stored(_original(), "acceptor", "flip h")
    movie = _write_be(tmp_path / "stored.tif", stored)
    out = tmp_path / "recipe.tether"
    extract_movie(movie, out, map_path=baseline["map_file"], acceptor_recipe=_recipe("flip h"))
    record = _record("none", "flip h", baseline["map_key"])
    assert _profile(out)["channel_recipes"] == record
    assert _provenance(out)["channel_recipes"] == record

    # A re-extraction with no recipe given uses the recorded one again.
    with publish_lock(out) as guard:
        result = reextract_movie(out, movie, map_path=baseline["map_file"], publish_guard=guard)
    assert result.extraction.acceptor_recipe == _recipe("flip h")
    _assert_same_extraction(baseline["with_map"], out)
    assert _profile(out)["channel_recipes"] == record

    # A recipe given for one channel replaces that channel's only.
    with publish_lock(out) as guard:
        result = reextract_movie(
            out,
            movie,
            map_path=baseline["map_file"],
            donor_recipe=_recipe("flip v"),
            publish_guard=guard,
        )
    assert _profile(out)["channel_recipes"] == _record("flip v", "flip h", baseline["map_key"])

    # 'none' clears a channel's recipe.
    with publish_lock(out) as guard:
        reextract_movie(
            out,
            movie,
            map_path=baseline["map_file"],
            donor_recipe=ChannelRecipe(),
            acceptor_recipe=ChannelRecipe(),
            publish_guard=guard,
        )
    assert _profile(out)["channel_recipes"] == _record("none", "none", baseline["map_key"])
    np.testing.assert_array_equal(
        _row_geometry(_movie_row(out), "acceptor").apply(stored), stored[:, :, 40:]
    )


def test_an_app_of_version_4_refuses_to_reextract_a_project_with_recipes(
    tmp_path, baseline, monkeypatch
) -> None:
    """The case of #1726 (ADR-0167): a Tether that knows only version 4 cut the acceptor at
    the map's bare cut, found no molecules and wrote a profile without the recipe."""
    movie = _write_be(tmp_path / "stored.tif", _stored(_original(), "acceptor", "flip h"))
    out = tmp_path / "recipe.tether"
    extract_movie(movie, out, map_path=baseline["map_file"], acceptor_recipe=_recipe("flip h"))
    record = _record("none", "flip h", baseline["map_key"])
    assert _profile(out)["channel_recipes"] == record
    assert schema.read_schema_version(out) == schema.SCHEMA_VERSION
    assert schema.SCHEMA_VERSION >= schema.REEXTRACTION_RECORDS_SINCE
    n_molecules = len(read_molecules(out))
    assert n_molecules > 0

    stamped = out.read_bytes()
    monkeypatch.setattr(schema, "SCHEMA_VERSION", 4)
    with (
        publish_lock(out) as guard,
        pytest.raises(ExtractionError, match="newer than this app's 4"),
    ):
        reextract_movie(out, movie, map_path=baseline["map_file"], publish_guard=guard)
    assert out.read_bytes() == stamped  # no generation without the recipe, and no lost record
    monkeypatch.undo()
    assert _profile(out)["channel_recipes"] == record
    assert len(read_molecules(out)) == n_molecules


def test_a_recipe_recorded_in_a_project_of_version_4_stamps_it_first(tmp_path, baseline) -> None:
    out = tmp_path / "older.tether"
    out.write_bytes(baseline["with_map"].read_bytes())
    with h5py.File(out, "r+") as f:  # the project as a Tether of schema version 4 wrote it
        f.attrs["schema_version"] = 4
    original = out.read_bytes()
    with publish_lock(out) as guard:
        reextract_movie(
            out,
            _TUTORIAL_MOVIE,
            map_path=baseline["map_file"],
            donor_recipe=ChannelRecipe(),
            acceptor_recipe=ChannelRecipe(),
            publish_guard=guard,
        )
    assert _profile(out)["channel_recipes"] == _record("none", "none", baseline["map_key"])
    assert schema.read_schema_version(out) == schema.SCHEMA_VERSION
    assert (tmp_path / "older.v4-backup.tether").read_bytes() == original
    _assert_same_extraction(baseline["with_map"], out)


def test_a_map_fitted_with_a_recipe_holds_it_and_a_reextraction_does_not_apply_it_twice(
    tmp_path, baseline
) -> None:
    from tether.imaging.map_asset import save_project_map

    stored = _stored(_original(), "acceptor", "flip h")
    movie = _write_be(tmp_path / "stored.tif", stored)
    out = tmp_path / "native.tether"
    summary = extract_movie(movie, out, acceptor_recipe=_recipe("flip h"))
    _assert_same_extraction(baseline["native"], out)
    # The native fit was made on the channel images after the recipe, so the map's own
    # acceptor geometry holds the recipe: the map reads the images it was fitted on.
    own_map = tmp_path / "own_map.npz"
    asset = save_project_map(out, summary.calibration_id, own_map)
    np.testing.assert_array_equal(asset.geometry[1].apply(stored), _original()[:, :, 40:])

    # Re-extracting with that map would cut the acceptor at the map's geometry, which
    # already flips it: the recorded recipe was given beside the native fit, so it is
    # refused with both named, not applied a second time.
    own_key = ext._map_key(asset.registration_map)
    with publish_lock(out) as guard, pytest.raises(ExtractionError) as info:
        reextract_movie(out, movie, map_path=own_map, publish_guard=guard)
    message = str(info.value)
    assert "the acceptor recipe flip h was recorded beside the native fit" in message
    assert f"this re-extraction uses the map {own_key[:19]}" in message
    assert _profile(out)["channel_recipes"] == _record("none", "flip h")

    # Given again for this cut, as 'none', the movie gives the map's own result.
    with publish_lock(out) as guard:
        reextract_movie(
            out, movie, map_path=own_map, acceptor_recipe=ChannelRecipe(), publish_guard=guard
        )
    _assert_same_extraction(baseline["with_map"], out)
    assert _profile(out)["channel_recipes"] == _record(
        "none",
        "none",
        own_key,
        donor_cut="crop 1 1 40 40",
        acceptor_cut="flip h, crop 1 1 40 40",
    )

    # A recipe beside a map turns the map's own channel image: the movie stored as the
    # map's images were made takes none, and one stored otherwise takes the turn between.
    plain = tmp_path / "plain.tether"
    extract_movie(_TUTORIAL_MOVIE, plain, map_path=own_map, acceptor_recipe=_recipe("flip h"))
    _assert_same_extraction(baseline["with_map"], plain)


def test_a_recorded_recipe_is_refused_when_new_frame_steps_move_its_cut(tmp_path, baseline) -> None:
    stored = _stored(_original(), "acceptor", "flip h")
    movie = _write_be(tmp_path / "stored.tif", stored)
    out = tmp_path / "recipe.tether"
    extract_movie(movie, out, map_path=baseline["map_file"], acceptor_recipe=_recipe("flip h"))
    # Frame steps that mirror the whole frame keep the map's crop, but the acceptor's
    # crop then reads the mirrored left half of the stored frame: another image, so the
    # recorded recipe is refused rather than turned onto it.
    with publish_lock(out) as guard, pytest.raises(ExtractionError) as info:
        reextract_movie(
            out,
            movie,
            map_path=baseline["map_file"],
            frame_steps=_recipe("flip h"),
            publish_guard=guard,
        )
    message = str(info.value)
    assert "the acceptor recipe flip h was recorded on the cut crop 1 41 40 80" in message
    assert "flip h, crop 1 41 40 80 (the map)" in message
    assert _profile(out)["channel_recipes"] == _record("none", "flip h", baseline["map_key"])


def test_a_recorded_recipe_is_reused_with_the_same_map_only(tmp_path, baseline) -> None:
    stored = _stored(_original(), "acceptor", "rotate 180")
    movie = _write_be(tmp_path / "stored.tif", stored)
    out = tmp_path / "recipe.tether"
    extract_movie(movie, out, map_path=baseline["map_file"], acceptor_recipe=_recipe("rotate 180"))
    # The same map saved again from the project, under a new id, is the same map: the
    # recorded recipe is reused.
    project_map = read_calibration(out, _calibration_id(out))
    same = save_map_asset(MapAsset.from_registration_map(project_map), tmp_path / "same.npz")
    with publish_lock(out) as guard:
        result = reextract_movie(out, movie, map_path=same, publish_guard=guard)
    assert result.extraction.acceptor_recipe == _recipe("rotate 180")
    _assert_same_extraction(baseline["with_map"], out)

    # Another map of the same cut can hold another orientation in its transform, so the
    # recorded recipe is refused beside it, with both maps named, not turned again.
    saved = load_map_asset(baseline["map_file"]).registration_map
    other = dataclasses.replace(
        saved, ref_to_moving=saved.moving_to_ref, moving_to_ref=saved.ref_to_moving
    )
    other_file = save_map_asset(MapAsset.from_registration_map(other), tmp_path / "other.npz")
    with publish_lock(out) as guard, pytest.raises(ExtractionError) as info:
        reextract_movie(out, movie, map_path=other_file, publish_guard=guard)
    message = str(info.value)
    assert (
        f"the acceptor recipe rotate 180 was recorded beside the map {baseline['map_key'][:19]}"
        in message
    )
    assert f"this re-extraction uses the map {ext._map_key(other)[:19]}" in message
    # And beside the native fit too.
    with publish_lock(out) as guard, pytest.raises(ExtractionError, match="uses the native fit"):
        reextract_movie(out, movie, publish_guard=guard)
    assert _profile(out)["channel_recipes"] == _record("none", "rotate 180", baseline["map_key"])


def test_a_native_reextraction_reuses_its_recipe_on_the_same_layout_only(
    tmp_path, baseline
) -> None:
    stored = _stored(_original(), "acceptor", "flip h")
    movie = _write_be(tmp_path / "stored.tif", stored)
    out = tmp_path / "native.tether"
    extract_movie(movie, out, acceptor_recipe=_recipe("flip h"))
    # The native fit again, on the same layout: the recorded recipe is reused.
    with publish_lock(out) as guard:
        result = reextract_movie(out, movie, publish_guard=guard)
    assert result.extraction.acceptor_recipe == _recipe("flip h")
    _assert_same_extraction(baseline["native"], out)
    assert _profile(out)["channel_recipes"] == _record("none", "flip h")

    # A layout that flips the acceptor itself cuts it elsewhere: the recorded flip would
    # turn it back again, so it is refused with both cuts named.
    flipping = ExtractOptions(channel_layout=ChannelLayout(acceptor_recipe=_recipe("flip h")))
    with publish_lock(out) as guard, pytest.raises(ExtractionError) as info:
        reextract_movie(out, movie, options=flipping, publish_guard=guard)
    message = str(info.value)
    assert "the acceptor recipe flip h was recorded on the cut crop 1 41 40 80" in message
    assert "flip h, crop 1 1 40 40 (the layout)" in message

    # A recipe given now is not checked against the record, and the donor's recorded
    # 'none' has no turn to bind.
    with publish_lock(out) as guard:
        reextract_movie(
            out, movie, options=flipping, acceptor_recipe=ChannelRecipe(), publish_guard=guard
        )
    _assert_same_extraction(baseline["native"], out)
    assert _profile(out)["channel_recipes"] == _record(
        "none", "none", donor_cut="crop 1 1 40 40", acceptor_cut="flip h, crop 1 1 40 40"
    )


def test_a_recorded_recipe_that_does_not_read_is_refused(tmp_path, baseline) -> None:
    out = tmp_path / "recipe.tether"
    extract_movie(_TUTORIAL_MOVIE, out, acceptor_recipe=_recipe("flip h, flip h"))
    with h5py.File(out, "r+") as f:
        movies = f["settings"]["extraction"]["movies"]
        (movie_id,) = movies.attrs
        profile = json.loads(movies.attrs[movie_id])
        profile["channel_recipes"]["acceptor"] = "spin 3"
        movies.attrs[movie_id] = json.dumps(profile)
    with publish_lock(out) as guard, pytest.raises(ExtractionError, match="does not read"):
        reextract_movie(out, _TUTORIAL_MOVIE, publish_guard=guard)


def test_a_reextraction_reads_the_profile_of_its_own_movie_only(tmp_path) -> None:
    # With frame steps given and no recipe, a re-extraction runs as before #1436 when another
    # movie's profile does not decode; this movie's own profile that does not is a clean refusal.
    out = tmp_path / "two.tether"
    extract_movie(_TUTORIAL_MOVIE, out)
    with publish_lock(out) as guard:
        ext.add_movie_to_project(
            out, _write_be(tmp_path / "other.tif", _original()[::-1]), publish_guard=guard
        )
    with h5py.File(out, "r") as f:
        first, second = (
            v.decode("utf-8") if isinstance(v, bytes) else str(v)
            for v in f["/movies/table"]["movie_id"]
        )

    def _unreadable(movie_id: str) -> None:
        with h5py.File(out, "r+") as f:
            f["settings"]["extraction"]["movies"].attrs[movie_id] = "{not json"

    _unreadable(second)
    with publish_lock(out) as guard:
        result = reextract_movie(
            out, _TUTORIAL_MOVIE, frame_steps=ChannelRecipe(), publish_guard=guard
        )
    assert result.generation.generation == 2
    assert result.extraction.donor_recipe is None
    assert result.extraction.acceptor_recipe is None

    _unreadable(first)
    message = f"the settings profile stored for movie {first!r} does not read"
    with publish_lock(out) as guard, pytest.raises(ExtractionError, match=re.escape(message)):
        reextract_movie(out, _TUTORIAL_MOVIE, frame_steps=ChannelRecipe(), publish_guard=guard)


# --- the command line ----------------------------------------------------------------------


def test_the_extract_command_takes_the_recipes_with_a_map(tmp_path, baseline, capsys) -> None:
    from tether.cli import main

    movie = _write_be(tmp_path / "stored.tif", _stored(_original(), "acceptor", "rotate 90"))
    out = tmp_path / "cli.tether"
    argv = ["extract", str(movie), "-o", str(out), "--map", str(baseline["map_file"])]
    assert main([*argv, "--acceptor-recipe", "rotate 90"]) == 0
    assert "channel recipes: donor none, acceptor rotate 90" in capsys.readouterr().out
    _assert_same_extraction(baseline["with_map"], out)

    bad = ["extract", str(movie), "-o", str(tmp_path / "b.tether")]
    assert main([*bad, "--donor-recipe", "spin 3"]) == 1
    assert "donor_recipe 'spin 3'" in capsys.readouterr().err
    refused = [*bad, "--map", str(baseline["map_file"]), "--acceptor-recipe", "crop 1 1 40 30"]
    assert main(refused) == 1
    assert "may only turn and flip" in capsys.readouterr().err

    # The re-extraction command replaces the recorded recipe.
    reextract = ["reextract", str(out), str(movie), "--map", str(baseline["map_file"])]
    assert main([*reextract, "--acceptor-recipe", "none"]) == 0
    assert _profile(out)["channel_recipes"] == _record("none", "none", baseline["map_key"])


@pytest.mark.parametrize("source", ("map", "tmap"))
def test_a_swapped_remedy_beside_a_map_exchanges_the_recipe_flags(
    tmp_path, baseline, monkeypatch, capsys, source
) -> None:
    """#1730: beside a map the remedy names the recipe flags exchanged as well.

    A recipe turns its channel into the orientation of the map's own channel image, so a
    map made again with the other channel order, or a native fit with the other donor side,
    takes each recipe on the other flag. The verdict is forced: the movie is not swapped.
    """
    from tether import cli
    from tether.imaging.side_check import VERDICT_SWAPPED, DonorSideCheck

    swapped = DonorSideCheck(verdict=VERDICT_SWAPPED, n_molecules=9, n_consistent=1, n_swapped=8)
    real = cli.run_service

    def with_swapped_check(request, **kwargs):
        result = real(request, **kwargs)
        summary = dataclasses.replace(result.summary, donor_side_check=swapped)
        return dataclasses.replace(result, summary=summary)

    monkeypatch.setattr(cli, "run_service", with_swapped_check)
    if source == "map":
        given = ["--map", str(baseline["map_file"])]
        remedy = (
            "check the channel order of the map file map.npz (make it again with tether map "
            "create and the right --donor-side), or extract again without --map and with the "
            "right --donor-side"
        )
    else:
        given = ["--tmap", str(_stub_tmap(tmp_path, baseline, monkeypatch))]
        remedy = (
            "check the channel order of the .tmap, or extract again without --tmap and with "
            "the right --donor-side"
        )
    movie = _write_be(tmp_path / "stored.tif", _stored(_original(), "acceptor", "rotate 90"))
    argv = ["extract", str(movie), "-o", str(tmp_path / "cli.tether"), *given]
    assert cli.main([*argv, "--acceptor-recipe", "rotate 90"]) == 0
    err = capsys.readouterr().err
    assert (
        f"8 of 9 bleach events are consistent with swapped donor and acceptor halves; {remedy}; "
        "either way, extract again with --donor-recipe and --acceptor-recipe exchanged "
        "(--donor-recipe 'rotate 90' --acceptor-recipe none)."
    ) in err

    # With no recipe (on the movie that needs none) the remedy reads as before.
    plain = ["extract", str(_TUTORIAL_MOVIE), "-o", str(tmp_path / "plain.tether"), *given]
    assert cli.main(plain) == 0
    err = capsys.readouterr().err
    assert f"{remedy}." in err and "recipe" not in err


@pytest.mark.parametrize("command", ("extract", "reextract", "batch"))
def test_every_extraction_command_documents_the_options(command, capsys) -> None:
    from tether.cli import main

    with pytest.raises(SystemExit):
        main([command, "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--donor-recipe RECIPE" in text and "--acceptor-recipe RECIPE" in text
    assert "may only turn and flip the channel" in text


def test_a_batch_gives_one_recipe_to_every_movie(tmp_path, baseline) -> None:
    from tether.project.batch import MovieJob
    from tether.services.base import RequestRefused
    from tether.services.batch import BatchRequest, plan, run

    job = MovieJob(movie_path="a.tif", output_path="a.tether", acceptor_recipe="flip h")
    assert job.steps_kwargs() == {"acceptor_recipe": _recipe("flip h")}

    (tmp_path / "in").mkdir()
    _write_be(tmp_path / "in" / "stored.tif", _stored(_original(), "acceptor", "flip h"))
    request = BatchRequest(
        movies=(str(tmp_path / "in" / "stored.tif"),),
        out_dir=str(tmp_path / "out"),
        acceptor_recipe="flip h",
        idealize=False,
    )
    assert "acceptor-recipe=flip h (every movie)" in plan(request).settings
    bad = dataclasses.replace(request, donor_recipe="x")
    with pytest.raises(RequestRefused, match="donor_recipe 'x'"):
        plan(bad)
    run(request)
    out = tmp_path / "out" / "stored.tether"
    _assert_same_extraction(baseline["native"], out)
    assert _profile(out)["channel_recipes"] == _record("none", "flip h")
