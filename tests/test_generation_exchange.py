# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A movie whose donor half and acceptor half were exchanged is extracted again (#1953).

The new generation has the former acceptor half as its donor, and every other setting is the
one that the project records. A molecule's new donor position is in the other half of the
camera frame, so it is found by the acceptor position of the generation before. Small
synthetic movies cover the native fit on each kind of layout, a map file, the channel recipes,
the labels and the marks, each refusal, and a cancel.
"""

from __future__ import annotations

import json
import os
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

from tether.gui.tasks import CancelToken, TaskCancelled  # noqa: E402
from tether.imaging.calibrate import (  # noqa: E402
    fit_registration_map,
    read_calibration,
    save_map,
)
from tether.imaging.extract import (  # noqa: E402
    EXCHANGED_MATCH_PX,
    read_molecules,
    read_movie_settings,
)
from tether.imaging.layout import ChannelLayout, read_layout_record  # noqa: E402
from tether.imaging.map_asset import load_map_asset, save_project_map  # noqa: E402
from tether.imaging.recipe import ChannelRecipe  # noqa: E402
from tether.imaging.split import ChannelGeometry  # noqa: E402
from tether.io.generations import (  # noqa: E402
    GENERATION_MATCH_PX,
    active_generation,
    read_generation,
)
from tether.project import labels, lock  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.project.extract import (  # noqa: E402
    EXTRACTION_STAGES,
    ExtractionError,
    ExtractOptions,
    add_movie_to_project,
    extract_movie,
    recorded_extraction,
    reextract_movie,
)
from tether.project.generation_reconcile import reconcile_generation  # noqa: E402
from tether.project.jobs import read_stale_marks, record_inputs  # noqa: E402
from tether.services.base import CommandFailed  # noqa: E402
from tether.services.extract import OverGateRefused  # noqa: E402
from tether.services.movies import read_project_movies  # noqa: E402
from tether.services.reextract import exchange_halves, exchange_refusal  # noqa: E402

_HALF = 64
_SHAPE = (124, 2 * _HALF)
#: Donor positions, and how far each acceptor lies from the same place in its own half. The
#: offsets are not one smooth map, so the map puts an acceptor up to about 1 px from its spot.
_DONOR = np.array([[14 + 12 * i, 15 + 13 * j] for i in range(4) for j in range(8)], dtype=float)
_OFFSET = np.random.default_rng(1953).uniform(-0.8, 0.8, _DONOR.shape)


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _stack(offset: np.ndarray = _OFFSET) -> np.ndarray:
    """The movie with the donor in the left half and the acceptor in the right one."""
    rows, cols = np.mgrid[0 : _SHAPE[0], 0 : _SHAPE[1]]
    image = np.zeros(_SHAPE)
    centers = [(p, 400.0) for p in _DONOR] + [(p + [_HALF, 0], 300.0) for p in _DONOR + offset]
    for (x, y), amp in centers:
        image += amp * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    ramp = 1.0 + 0.02 * np.arange(12)
    return 80.0 + ramp[:, None, None] * image[None]


def _write(path: Path, stack: np.ndarray) -> Path:
    tifffile.imwrite(
        path,
        np.ascontiguousarray(stack, dtype=">u2"),
        byteorder=">",
        photometric="minisblack",
    )
    return path


def _movie(tmp_path: Path, stack: np.ndarray | None = None) -> Path:
    return _write(tmp_path / "swapped.tif", _stack() if stack is None else stack)


def _options(**overrides) -> ExtractOptions:
    values = {"window": 21, "detection_mode": "intensity", "rms_gate": 1.0, **overrides}
    return ExtractOptions(**values)


def _movie_id(project: Path) -> str:
    with h5py.File(project, "r") as f:
        return _text(f["movies"]["table"]["movie_id"][0])


def _refusal(project: Path) -> str:
    return exchange_refusal(project, read_project_movies(project).movies[0])


def _exchange(project: Path, movie: Path, **kwargs):
    with lock.publish_lock(project) as guard:
        return reextract_movie(
            project, movie, exchange_halves_of=_movie_id(project), publish_guard=guard, **kwargs
        )


def _keys(project: Path) -> list[str]:
    return [_text(k) for k in read_molecules(project)["molecule_key"]]


def _regions(project: Path) -> tuple[list[int], list[int]]:
    with h5py.File(project, "r") as f:
        row = f["movies"]["table"][0]
        return list(map(int, row["donor_crop"])), list(map(int, row["acceptor_crop"]))


def test_the_labels_follow_the_molecules_to_the_other_half(tmp_path: Path) -> None:
    """The acceptance criteria: new donor half, old generation readable, carried labels."""
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options())
    movie_id = _movie_id(project)
    keys, (donor, acceptor) = _keys(project), _regions(project)
    assert len(keys) == len(_DONOR)
    labels.accept(project, keys[0], labeler="curator")
    labels.reject(project, keys[1], labeler="curator")
    with h5py.File(project, "r+") as f:
        table = f["molecules"]["table"]
        row = table[0]
        row["category"], row["analysis_window"] = "folded", [2, 9]
        table[0] = row
    before = read_generation(project, movie_id)
    handle = Project.open(project)
    handle.acquire_lock()
    try:
        used = {("trace_generation", movie_id): active_generation(project, movie_id).generation_id}
        record_inputs(handle, "fit", "fit-a", used)
        record_inputs(handle, "correction_version", "cv-1", used)
    finally:
        handle.release_lock()

    summary = _exchange(project, movie)

    assert _regions(project) == (acceptor, donor)
    old, new = read_generation(project, movie_id, 1), read_generation(project, movie_id)
    assert (old.generation.active, new.generation.active) == (False, True)
    for name in before.molecules.dtype.names:
        np.testing.assert_array_equal(old.molecules[name], before.molecules[name], err_msg=name)
    for name, data in before.traces.items():
        np.testing.assert_array_equal(old.traces[name], data)
    # The former acceptor trace is now the donor trace of the same molecule.
    rows = {_text(row["molecule_key"]): i for i, row in enumerate(new.molecules)}
    assert sorted(rows) == sorted(keys) == sorted(summary.generation.carried_keys)
    order = [rows[key] for key in keys]
    np.testing.assert_allclose(
        new.traces["donor_raw"][order], old.traces["acceptor_raw"], rtol=0.35
    )
    first, second = new.molecules[order[0]], new.molecules[order[1]]
    assert int(first["curation_label"]) == labels.CurationLabel.ACCEPT
    assert (_text(first["category"]), list(first["analysis_window"])) == ("folded", [2, 9])
    assert int(second["curation_label"]) == labels.CurationLabel.REJECT
    result = reconcile_generation(project, movie_id)
    assert result is not None
    assert len(result.carried) == len(result.waiting) == len(keys)
    marked = {(m.node, m.instance) for m in read_stale_marks(project)}
    assert {("fit", "fit-a"), ("correction_version", "cv-1")} <= marked
    assert summary.generation.match_px == EXCHANGED_MATCH_PX == 2.0


def test_the_distance_of_an_unmoved_spot_is_too_small_after_an_exchange(tmp_path: Path) -> None:
    """Why an exchange has its own distance: the map's position is not the spot's."""
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options())
    n = len(_keys(project))
    assert _exchange(project, movie, match_px=GENERATION_MATCH_PX).n_carried < n
    back = _exchange(project, movie)
    assert back.generation.match_px == EXCHANGED_MATCH_PX
    assert back.extraction.n_molecules == n


def test_two_exchanges_give_the_first_extraction_again(tmp_path: Path) -> None:
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options())
    first, regions = read_molecules(project), _regions(project)
    _exchange(project, movie)
    _exchange(project, movie)
    again = read_molecules(project)
    assert _regions(project) == regions
    np.testing.assert_array_equal(again["donor_xy"], first["donor_xy"])
    np.testing.assert_array_equal(again["molecule_key"], first["molecule_key"])
    assert recorded_extraction(project, _movie_id(project)).options == _options()


_RECTANGLES = {"donor_rect": (1, 1, 124, 64), "acceptor_rect": (1, 65, 124, 128)}


@pytest.mark.parametrize(
    "kind", ["donor-right", "side-by-side", "top-bottom", "rectangles", "layout-recipe"]
)
def test_each_split_is_exchanged(tmp_path: Path, kind: str) -> None:
    stack = _stack()
    options = {
        "donor-right": {"donor_side": "right"},
        "side-by-side": {"channel_layout": ChannelLayout(kind="side-by-side", donor="left")},
        "top-bottom": {"channel_layout": ChannelLayout(kind="top-bottom", donor="top")},
        "rectangles": {"channel_layout": ChannelLayout(kind="rectangles", **_RECTANGLES)},
        "layout-recipe": {
            "channel_layout": ChannelLayout(
                kind="side-by-side", donor="left", acceptor_recipe=ChannelRecipe.parse("flip h")
            )
        },
    }[kind]
    if kind == "donor-right":
        stack = np.concatenate([stack[:, :, _HALF:], stack[:, :, :_HALF]], axis=2)
    elif kind == "top-bottom":
        stack = np.concatenate([stack[:, :, :_HALF], stack[:, :, _HALF:]], axis=1)
    elif kind == "layout-recipe":
        stack = np.concatenate([stack[:, :, :_HALF], stack[:, :, _HALF:][:, :, ::-1]], axis=2)
    movie, project = _movie(tmp_path, stack), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options(**options))
    movie_id, keys, regions = _movie_id(project), _keys(project), _regions(project)
    layout = read_layout_record(project, movie_id)
    assert layout is not None

    assert _exchange(project, movie).n_carried == len(keys) == len(_DONOR)

    assert _regions(project) == regions[::-1]
    assert read_layout_record(project, movie_id) == layout.exchanged()
    assert layout.exchanged().exchanged() == layout


def test_a_map_file_is_used_again_from_the_project(tmp_path: Path) -> None:
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    made = extract_movie(movie, tmp_path / "native.tether", options=_options())
    map_file = tmp_path / "map.npz"
    save_project_map(tmp_path / "native.tether", made.calibration_id, map_file)
    extract_movie(movie, project, options=_options(), map_path=map_file)
    movie_id, keys = _movie_id(project), _keys(project)
    used = load_map_asset(map_file).registration_map
    map_file.unlink()  # the project holds the map, so its file is not needed

    summary = _exchange(project, movie)

    assert summary.n_carried == len(keys)
    stored = read_calibration(project, summary.extraction.calibration_id)
    assert stored.provenance["halves_exchanged"] is True
    assert stored.reference_geometry == used.moving_geometry
    points = np.array([[10.0, 20.0], [30.0, 60.0]])
    np.testing.assert_allclose(
        stored.apply_reference_to_moving(points), used.apply_moving_to_reference(points)
    )
    assert read_movie_settings(project)[movie_id]["map_source"] == "map.npz"
    # A saved copy of the exchanged map is another map than the file it came from.
    copy = save_project_map(project, summary.extraction.calibration_id, tmp_path / "copy.npz")
    first = save_project_map(project, _first_calibration(project), tmp_path / "first.npz")
    assert copy.map_id != first.map_id
    # Exchanged back, it is the map of the file again.
    back = read_calibration(project, _exchange(project, movie).extraction.calibration_id)
    assert "halves_exchanged" not in back.provenance
    assert back.reference_geometry == used.reference_geometry


@pytest.mark.parametrize("wide", ["acceptor", "donor"])
def test_a_channel_that_holds_the_other_one_is_exchanged(tmp_path: Path, wide: str) -> None:
    """A map can cut a channel that holds all of the other one, so where they lie says nothing."""
    whole = ChannelGeometry(crop=(1, 1, *_SHAPE))
    sides = {"donor": (1, 1, 124, 64), "acceptor": (1, 65, 124, 128)}
    parts = {name: ChannelGeometry(crop=crop) for name, crop in sides.items()} | {wide: whole}
    corner = {name: np.array(part.crop[1::-1]) - 1.0 for name, part in parts.items()}
    save_map(
        fit_registration_map(
            _DONOR - corner["donor"],
            _DONOR + _OFFSET + [_HALF, 0] - corner["acceptor"],
            reference_channel=1,
            moving_channel=2,
            reference_geometry=parts["donor"],
            moving_geometry=parts["acceptor"],
        ),
        tmp_path / "map.npz",
    )
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options(), map_path=tmp_path / "map.npz")
    keys, regions = _keys(project), _regions(project)
    before = read_molecules(project)
    assert len(keys) == len(_DONOR)

    summary = _exchange(project, movie)

    assert _regions(project) == regions[::-1]
    assert (summary.n_carried, summary.generation.match_px) == (len(keys), EXCHANGED_MATCH_PX)
    after = {_text(row["molecule_key"]): row for row in read_molecules(project)}
    for row in before:  # each key is on the spot that was its acceptor
        new = after[_text(row["molecule_key"])]
        np.testing.assert_allclose(new["donor_xy"], row["acceptor_xy"], atol=2.0)


def test_the_saved_file_of_an_exchanged_map_names_that_map_only(tmp_path: Path) -> None:
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    made = extract_movie(movie, tmp_path / "native.tether", options=_options())
    first = tmp_path / "first.npz"
    save_project_map(tmp_path / "native.tether", made.calibration_id, first)
    extract_movie(movie, project, options=_options(), map_path=first)
    exchanged = _exchange(project, movie).extraction.calibration_id
    saved = save_project_map(project, exchanged, tmp_path / "saved.npz")

    # Extracted with the saved file, the map is the one of that file ...
    other = tmp_path / "other.tether"
    used = extract_movie(movie, other, options=_options(), map_path=tmp_path / "saved.npz")
    again = save_project_map(other, used.calibration_id, tmp_path / "again.npz")
    assert again.map_id == saved.map_id
    # ... and the exchanged one is not, although it is the first map again.
    back = _exchange(other, movie).extraction.calibration_id
    assert save_project_map(other, back, tmp_path / "back.npz").map_id != saved.map_id


def _first_calibration(project: Path) -> str:
    inputs = read_generation(project, _movie_id(project), 1).generation.inputs
    return inputs["map"]["calibration_id"]


@pytest.mark.parametrize("with_map", [False, True])
def test_the_channel_recipes_go_with_their_halves(tmp_path: Path, with_map: bool) -> None:
    plain = _stack()
    turned = np.concatenate([plain[:, :, :_HALF], plain[:, :, _HALF:][:, :, ::-1]], axis=2)
    movie, project = _movie(tmp_path, turned), tmp_path / "experiment.tether"
    map_file = None
    if with_map:
        other = _write(tmp_path / "plain.tif", plain)
        made = extract_movie(other, tmp_path / "native.tether", options=_options())
        map_file = tmp_path / "map.npz"
        save_project_map(tmp_path / "native.tether", made.calibration_id, map_file)
    flip = ChannelRecipe.parse("flip h")
    extract_movie(movie, project, options=_options(), map_path=map_file, acceptor_recipe=flip)
    n = len(_keys(project))

    assert _exchange(project, movie).n_carried == n == len(_DONOR)

    recorded = recorded_extraction(project, _movie_id(project))
    assert (str(recorded.donor_recipe), str(recorded.acceptor_recipe)) == ("flip h", "none")


def test_what_cannot_be_exchanged_is_refused(tmp_path: Path) -> None:
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options())
    movie_id = _movie_id(project)
    assert _refusal(project) == ""
    with pytest.raises(ExtractionError, match="no other extraction setting"):
        _exchange(project, movie, options=_options())

    def refused(change, reason: str) -> None:
        with h5py.File(project, "r+") as f:
            profiles = f["settings"]["extraction"]["movies"].attrs
            kept = profiles[movie_id]
            profiles[movie_id] = json.dumps(change(json.loads(kept)))
        content = project.read_bytes()
        assert reason in _refusal(project)
        with pytest.raises(ExtractionError, match=reason):
            _exchange(project, movie)
        assert project.read_bytes() == content
        with h5py.File(project, "r+") as f:
            f["settings"]["extraction"]["movies"].attrs[movie_id] = kept

    os.utime(movie, (1.0, 1.0))  # a copy: its content is compared, not its time
    assert _refusal(project) == ""
    kept = movie.rename(tmp_path / "moved.tif")
    assert _refusal(project) == "file missing"
    kept.rename(movie)
    refused(lambda profile: {}, "holds no extraction settings")
    refused(lambda profile: {k: v for k, v in profile.items() if k != "window"}, "record window")
    refused(lambda profile: {**profile, "window": "wide"}, "do not read")


def test_a_movie_pair_has_no_halves(tmp_path: Path) -> None:
    stack, project = _stack(), tmp_path / "pair.tether"
    donor = _write(tmp_path / "donor.tif", stack[:, :, :_HALF])
    acceptor = _write(tmp_path / "acceptor.tif", stack[:, :, _HALF:])
    extract_movie(donor, project, options=_options(), acceptor_movie=acceptor)
    reason = "extract the pair again with the two files exchanged"
    assert _refusal(project) == f"a movie pair has two files, not two halves; {reason}"
    with lock.publish_lock(project) as guard, pytest.raises(CommandFailed, match="movie pair"):
        exchange_halves(project, _movie_id(project), donor, publish_guard=guard)


def test_two_crops_of_a_pair_that_change_sides_are_no_exchange(tmp_path: Path) -> None:
    """The crops cut two files, so the same place in the other file is another spot."""
    stack, project = _stack(), tmp_path / "pair.tether"
    donor = _write(tmp_path / "donor.tif", stack)
    acceptor = _write(tmp_path / "acceptor.tif", stack + 1.0)
    left, right = (ChannelRecipe.parse(f"crop 1 {x} 124 {x + 63}") for x in (1, 65))
    pair = {"options": _options(), "acceptor_movie": acceptor}
    extract_movie(donor, project, donor_recipe=left, acceptor_recipe=right, **pair)
    with lock.publish_lock(project) as guard:
        summary = reextract_movie(
            project,
            donor,
            donor_recipe=right,
            acceptor_recipe=left,
            publish_guard=guard,
            **pair,
        )
    assert summary.extraction.n_molecules == len(_DONOR)
    assert (summary.n_carried, summary.generation.match_px) == (0, GENERATION_MATCH_PX)


def test_a_registration_that_was_over_its_gate_may_be_so_again(tmp_path: Path) -> None:
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    assert extract_movie(
        movie, project, options=_options(rms_gate=0.01)
    ).low_confidence_registration
    with lock.publish_lock(project) as guard:
        result = exchange_halves(project, _movie_id(project), movie, publish_guard=guard)
    assert result.reconciliation is not None and not result.appended
    assert len(result.reconciliation.carried) == len(_DONOR)


def test_a_registration_over_its_gate_only_now_is_refused(tmp_path: Path) -> None:
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options())
    movie_id = _movie_id(project)
    with h5py.File(project, "r+") as f:  # the first fit passed; the new one cannot
        profiles = f["settings"]["extraction"]["movies"].attrs
        profiles[movie_id] = json.dumps({**json.loads(profiles[movie_id]), "rms_gate": 0.01})
    content = project.read_bytes()
    with lock.publish_lock(project) as guard, pytest.raises(OverGateRefused):
        exchange_halves(project, movie_id, movie, publish_guard=guard)
    assert project.read_bytes() == content


def test_a_file_of_another_movie_is_refused(tmp_path: Path) -> None:
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options())
    other = _write(tmp_path / "other.tif", _stack(_OFFSET[::-1]))
    with lock.publish_lock(project) as guard:
        add_movie_to_project(project, other, options=_options(), publish_guard=guard)
    content = project.read_bytes()
    with lock.publish_lock(project) as guard:
        with pytest.raises(CommandFailed, match="other.tif is not the file"):
            exchange_halves(project, _movie_id(project), other, publish_guard=guard)
        with pytest.raises(CommandFailed, match="movie not found"):
            exchange_halves(project, _movie_id(project), tmp_path / "gone.tif", publish_guard=guard)
    assert project.read_bytes() == content


@pytest.mark.parametrize("stage", ["read", "extract", "write"])
def test_a_cancelled_exchange_leaves_the_project_as_it_was(tmp_path: Path, stage: str) -> None:
    """The exchange tells its stages and stops at a cancel, as each extraction does (#354)."""
    movie, project = _movie(tmp_path), tmp_path / "experiment.tether"
    extract_movie(movie, project, options=_options())
    movie_id, content = _movie_id(project), project.read_bytes()
    token, seen = CancelToken(), []

    def on_stage(name: str, _done: int, total: int) -> None:
        seen.append((name, total))
        if name == stage:
            token.cancel()

    watch = {"cancel": token, "on_stage": on_stage}
    with lock.publish_lock(project) as guard:
        with pytest.raises(TaskCancelled):
            exchange_halves(project, movie_id, movie, publish_guard=guard, **watch)
        assert project.read_bytes() == content
        assert not list(tmp_path.glob(".*.tmp"))
        stages = EXTRACTION_STAGES[: EXTRACTION_STAGES.index(stage) + 1]
        # The first stage is told twice: for the checksum, and as the run itself starts.
        assert list(dict.fromkeys(seen)) == [(name, len(EXTRACTION_STAGES)) for name in stages]
        # Nothing of the cancelled run is in the way of the next one.
        result = exchange_halves(project, movie_id, movie, publish_guard=guard)
    assert len(result.reconciliation.carried) == len(_DONOR)
