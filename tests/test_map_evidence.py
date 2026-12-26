# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The evidence of a bead map, its removed pairs, the stacked layout and ``accept_map`` (#917).

These are the parts of the ``map`` service that the mapping page uses, without a window. The
page itself is in ``test_gui_mapping_page.py``, the command line in ``test_cli_maps.py``.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("matplotlib")
tifffile = pytest.importorskip("tifffile")

import numpy as np  # noqa: E402

from tether.imaging.beadmap import BeadMapError, bead_map, named_pairs, pair_key  # noqa: E402
from tether.imaging.map_asset import load_map_asset  # noqa: E402
from tether.project.approvals import read_approvals  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.services import maps  # noqa: E402
from tether.services.base import CommandFailed, RequestRefused  # noqa: E402

_ROWS, _COLS = 80, 64  # one channel
_DONOR = np.array(
    [[8, 9], [23, 13], [41, 7], [55, 16], [13, 26], [31, 29], [48, 33], [9, 41]]
    + [[25, 45], [42, 48], [56, 44], [15, 60], [33, 63], [50, 66], [7, 72], [24, 73]],
    dtype=float,
)
_OFF = 9  # this bead's acceptor spot is 2 px off the map of the others
_GATE = 0.3  # px; one such bead among sixteen is over it


def _image(
    donor_side: str = "left", *, off: float = 0.0, frames: int = 0, donor: np.ndarray = _DONOR
) -> np.ndarray:
    """One bead frame, the acceptor spots +1 px in x; ``frames`` copies of it as a movie."""
    acceptor = donor + [1.0, 0.0]
    acceptor[_OFF, 1] += off
    stacked = donor_side in ("top", "bottom")
    shape = (2 * _ROWS, _COLS) if stacked else (_ROWS, 2 * _COLS)
    step = np.array([0.0, _ROWS] if stacked else [_COLS, 0.0])
    first = donor_side in ("left", "top")
    spots = np.vstack([donor + (0 if first else step), acceptor + (step if first else 0)])
    frame = np.full(shape, 80.0)
    yy, xx = np.mgrid[: shape[0], : shape[1]]
    for x, y in spots:
        frame += 400.0 * np.exp(-((yy - y) ** 2 + (xx - x) ** 2) / (2.0 * 1.5**2))
    return np.broadcast_to(frame, (frames, *shape)) if frames else frame


def _write(path: Path, data: np.ndarray) -> Path:
    tifffile.imwrite(
        path, np.ascontiguousarray(data, dtype=">u2"), byteorder=">", photometric="minisblack"
    )
    return path


def _request(tmp_path: Path, **kwargs) -> maps.MapCreateRequest:
    beads = tmp_path / "beads.tif"
    if not beads.exists():
        _write(beads, _image(off=2.0))
    return maps.MapCreateRequest(source=str(beads), output=str(tmp_path / "m.npz"), **kwargs)


# --- the evidence -----------------------------------------------------------------------


def test_the_evidence_holds_the_spots_the_pairs_and_the_residual_of_each() -> None:
    result = bead_map(_image(), source_id="e")
    evidence = result.evidence
    n = len(_DONOR)
    assert len(evidence.donor_spots) == len(evidence.acceptor_spots) == n
    assert len(evidence.donor_pairs) == len(evidence.acceptor_pairs) == n
    assert evidence.used.all() and result.quality.removed_pairs == ()
    np.testing.assert_allclose(evidence.residuals, result.quality.pair_residuals, atol=1e-9)
    # Each position goes back to its own spot of the camera frame.
    in_frame = evidence.in_frame("acceptor", evidence.acceptor_pairs)
    np.testing.assert_allclose(in_frame - evidence.donor_pairs, [[_COLS + 1.0, 0.0]] * n, atol=0.2)
    start, end = evidence.residual_lines(20.0)
    np.testing.assert_allclose(np.hypot(*(end - start).T), 20 * evidence.residuals, atol=1e-9)


def test_a_removed_pair_is_left_out_of_the_fit_and_stays_in_the_evidence() -> None:
    image = _image(off=2.0)
    with pytest.warns(UserWarning, match="gate"):
        before = bead_map(image, source_id="r", gate_px=_GATE)
    worst = int(np.argmax(before.evidence.residuals))
    np.testing.assert_allclose(before.evidence.donor_pairs[worst], _DONOR[_OFF], atol=0.5)
    name = pair_key(before.evidence.donor_pairs[worst])

    after = bead_map(image, source_id="r", gate_px=_GATE, removed_pairs=[name, "1.00,2.00"])
    assert after.registration_map.n_control_points == len(_DONOR) - 1 == after.quality.n_pairs
    assert after.registration_map.rms_residual < 0.1 < before.registration_map.rms_residual
    assert np.flatnonzero(~after.evidence.used).tolist() == [worst]
    # Its residual under the new map shows how far off it is: the 2 px it was moved.
    assert after.evidence.residuals[worst] == pytest.approx(2.0, abs=0.3)
    # The records name it; the name that is no pair is kept as it was asked.
    (removed,) = after.quality.removed_pairs
    assert pair_key(removed) == name
    settings = after.registration_map.provenance["bead_settings"]
    assert settings["removed_pairs"] == sorted([name, "1,2"])


def test_a_removed_pair_stays_removed_when_another_method_moves_its_spot() -> None:
    """A spot near the edge keeps its centroid, and each detection method has its own."""
    edge = [4.0, 55.0]
    image = np.round(_image(donor=np.vstack([_DONOR, edge])))

    def fit(mode: str, *removed: str):
        return bead_map(image, source_id="d", detection_mode=mode, removed_pairs=removed)

    def nearest(result) -> int:
        return int(np.argmin(np.hypot(*(result.evidence.donor_pairs - edge).T)))

    wavelet, zmw = fit("wavelet").evidence, fit("zmw").evidence
    names = [
        pair_key(e.donor_pairs[np.argmin(np.hypot(*(e.donor_pairs - edge).T))])
        for e in (wavelet, zmw)
    ]
    assert names[0] != names[1]  # the case itself: one bead, two names
    for mode, name in (("wavelet", names[1]), ("zmw", names[0])):
        result = fit(mode, name)
        assert np.flatnonzero(~result.evidence.used).tolist() == [nearest(result)]


def test_a_name_takes_the_nearest_pair_and_no_pair_out_of_its_reach() -> None:
    pairs = np.array([[10.0, 10.0], [12.0, 10.0], [30.0, 30.0]])
    names = ["11.2,10", "30,32", "30,32.01"]
    assert named_pairs(names, pairs, tol=2.0) == {"11.2,10": 1, "30,32": 2}
    assert named_pairs(["1,2"], np.empty((0, 2)), tol=2.0) == {}


def test_two_names_never_mean_one_pair() -> None:
    """The name that is left over is reported and kept: its bead can come back (#917)."""
    names = ["10,10", "13.5,10"]
    merged = SimpleNamespace(donor_pairs=np.array([[11.5, 10.0]]), pair_tol=2.0)
    now, lost = maps.current_names(merged, names)
    assert (now, lost) == (("11.5,10", "13.5,10"), ("13.5,10",))
    apart = SimpleNamespace(donor_pairs=np.array([[10.0, 10.0], [13.5, 10.0]]), pair_tol=2.0)
    assert maps.current_names(apart, now) == (("10,10", "13.5,10"), ())
    # The closest name and pair go first, whatever the order of the names.
    pairs = np.array([[10.0, 10.0], [11.0, 10.0]])
    for order in (["10.6,10", "11,10"], ["11,10", "10.6,10"]):
        assert named_pairs(order, pairs, tol=2.0) == {"11,10": 1, "10.6,10": 0}


def test_a_name_is_the_whole_position_and_not_a_rounded_one() -> None:
    """Rounded to 0.01 px, a name 2 px away was out of the 2 px reach."""
    assert pair_key([10.0049, -0.0]) == "10.0049,0"
    assert pair_key(pair_key([1 / 3, 7.5])) == f"{1 / 3!r},7.5"
    name = pair_key([10.0049, 0.0])
    assert named_pairs([name], np.array([[12.0049, 0.0]]), tol=2.0) == {name: 0}


def test_the_pairing_tolerance_is_how_far_a_removed_pair_is_found() -> None:
    """No distance of its own: the map's records name the one that decided it (PRD §11.2)."""
    image, (x, y) = _image(), _DONOR[_OFF]
    for tol, removed in ((2.0, 1), (1.0, 0)):
        result = bead_map(image, source_id="p", pair_tol=tol, removed_pairs=[f"{x + 1.5},{y}"])
        assert int((~result.evidence.used).sum()) == removed
        assert result.registration_map.provenance["bead_settings"]["pair_tol"] == tol


def test_a_map_needs_two_pairs_that_are_not_removed() -> None:
    result = bead_map(_image(), source_id="t")
    names = [pair_key(xy) for xy in result.evidence.donor_pairs]
    with pytest.raises(BeadMapError) as refused:
        bead_map(_image(), source_id="t", removed_pairs=names[1:])
    evidence = refused.value.evidence
    assert evidence is not None and evidence.used.sum() == 1 and len(evidence.used) == len(names)
    assert np.isnan(evidence.mapped).all()


@pytest.mark.parametrize("name", ["12", "a,b", "1,2,3", "nan,1", ""])
def test_a_name_that_is_no_position_is_refused(tmp_path, name) -> None:
    with pytest.raises(BeadMapError, match="donor position"):
        pair_key(name)
    with pytest.raises((CommandFailed, RequestRefused), match="donor position"):
        maps.run(_request(tmp_path, removed_pairs=(name,)))
    assert not (tmp_path / "m.npz").exists()


def test_too_few_spots_still_give_the_spots_that_were_found() -> None:
    with pytest.raises(BeadMapError, match="too few bead spots") as refused:
        bead_map(_image(), source_id="f", min_bead_spots=99)
    evidence = refused.value.evidence
    assert evidence is not None and len(evidence.donor_spots) == len(_DONOR)
    assert len(evidence.donor_pairs) == 0


# --- the stacked layout --------------------------------------------------------------------


@pytest.mark.parametrize("donor_side", ["top", "bottom"])
def test_a_stacked_map_goes_with_its_layout_to_the_extraction(tmp_path, donor_side) -> None:
    from tether.project.extract import ExtractOptions, extract_movie

    beads = _write(tmp_path / "beads.tif", _image(donor_side))
    output = tmp_path / "stacked.npz"
    made = maps.run(
        maps.MapCreateRequest(source=str(beads), output=str(output), donor_side=donor_side)
    )
    assert made.n_pairs == len(_DONOR) and not made.low_confidence
    asset = load_map_asset(output)
    assert (asset.channel_layout.kind, asset.channel_layout.donor) == ("top-bottom", donor_side)
    movie = _write(tmp_path / "movie.tif", _image(donor_side, frames=6))
    summary = extract_movie(
        movie, tmp_path / "s.tether", options=ExtractOptions(window=21), map_path=output
    )
    assert summary.registration_source == "map-file" and summary.n_molecules > 0


def test_the_channel_rectangles_are_the_crops_of_the_map() -> None:
    for side in ("left", "right", "top", "bottom"):
        image = _image(side)
        evidence = bead_map(image, source_id="c", donor_side=side).evidence
        rects = maps.channel_rectangles(side, *image.shape)
        assert rects == {
            "donor": tuple(evidence.donor_geometry.crop),
            "acceptor": tuple(evidence.acceptor_geometry.crop),
        }
    assert maps.channel_rectangles("left", 1, 1) is None


# --- the service ---------------------------------------------------------------------------


def test_the_bead_image_is_the_one_the_map_is_made_on(tmp_path) -> None:
    beads = _write(tmp_path / "video.tif", _image(frames=3))
    made = maps.run(maps.MapCreateRequest(source=str(beads), output=str(tmp_path / "v.npz")))
    np.testing.assert_array_equal(maps.bead_image(beads), made.evidence.image)
    (tmp_path / "bad.tif").write_text("no image")
    with pytest.raises(CommandFailed):
        maps.bead_image(tmp_path / "bad.tif")


def test_the_report_names_the_removed_pairs(tmp_path) -> None:
    first = maps.run(_request(tmp_path, rms_gate=_GATE))
    worst = maps.pair_names(first.evidence)[int(np.argmax(first.evidence.residuals))]
    second = maps.run(_request(tmp_path, rms_gate=_GATE, removed_pairs=(worst,), overwrite=True))
    assert first.low_confidence and not second.low_confidence
    report = json.loads(second.report.read_text(encoding="utf-8"))
    assert [pair_key(xy) for xy in report["quality"]["removed_pairs"]] == [worst]
    assert report["quality"]["n_pairs"] == second.n_pairs == first.n_pairs - 1


def test_the_marks_of_the_report_are_told_apart(tmp_path) -> None:
    """A removed pair is no shade of the acceptor's orange, and a line hides no dot (#2244)."""
    import colorsys

    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    def rgb(name: str) -> np.ndarray:
        color = maps.EVIDENCE_COLORS[name]
        return np.array([int(color[i : i + 2], 16) for i in (1, 3, 5)])

    hues = [colorsys.rgb_to_hsv(*rgb(name) / 255)[0] for name in ("removed", "acceptor")]
    apart = abs(hues[0] - hues[1])
    assert min(apart, 1 - apart) > 1 / 6  # of the circle of hues: another color, not a shade

    evidence = maps.run(_request(tmp_path)).evidence
    figure = Figure(figsize=(6, 4), dpi=600)  # large enough for a dot of some pixels
    axes = figure.subplots()
    canvas = FigureCanvasAgg(figure)
    maps._draw_evidence(axes, evidence)
    canvas.draw()
    picture = np.asarray(canvas.buffer_rgba())
    worst = int(np.argmax(evidence.residuals))
    spot = evidence.in_frame("acceptor", evidence.acceptor_pairs[[worst]])
    x, y = axes.transData.transform(spot)[0]
    seen = picture[int(picture.shape[0] - y), int(x), :3].astype(int)
    assert np.abs(seen - rgb("acceptor")).max() < 10


def test_a_resumed_run_does_not_take_a_map_of_other_settings(tmp_path) -> None:
    request = _request(tmp_path)
    made = maps.run(request)
    asset = load_map_asset(made.path)

    def differs(**changes) -> str:
        changed = dataclasses.replace(request, **changes)
        return maps._differs(asset, changed, made.path, made.report)

    assert differs() == ""
    assert differs(detection_mode="intensity") == "the detection method or threshold differs"
    assert differs(detection_threshold=0.5) == "the detection method or threshold differs"
    assert differs(removed_pairs=("1,2",)) == "the removed pairs differ"
    assert "donor position" in differs(removed_pairs=("x",))
    assert differs(donor_side="top") == "the donor side differs"


# --- the acceptance in an open project --------------------------------------------------


@pytest.fixture
def project(tmp_path):
    Project.create(tmp_path / "exp.tether")
    handle = Project(tmp_path / "exp.tether")
    handle.acquire_lock()
    yield handle
    handle.release_lock()


def test_accept_map_writes_the_row_of_the_command_line(tmp_path, project) -> None:
    made = maps.run(_request(tmp_path))
    guarded: list[str] = []
    approval = maps.accept_map(
        project,
        made.path,
        map_id=made.map_id,
        by="Ana",
        write_guard=lambda: guarded.append("asked"),
    )
    assert guarded == ["asked"]
    Project.create(tmp_path / "cli.tether")
    cli = tmp_path / "cli.tether"
    other = tmp_path / "cli"
    other.mkdir()
    maps.run(
        dataclasses.replace(
            _request(tmp_path),
            output=str(other / "m.npz"),
            project=str(cli),
            accept=True,
            by="Ana",
        )
    )
    (page_row,), (cli_row,) = read_approvals(project.path), read_approvals(cli)
    assert page_row == approval and page_row.subject == made.map_id
    for field in ("step", "by", "actor", "recipe_sha256", "recipe_version"):
        assert getattr(page_row, field) == getattr(cli_row, field), field
    assert set(page_row.report) == set(cli_row.report) == {"m.json", "m.png"}


def test_a_map_that_misses_a_removed_pair_is_written_and_not_accepted(tmp_path) -> None:
    """A mistyped position never gives an accepted map that still holds the pair (#2349)."""
    project = tmp_path / "exp.tether"
    Project.create(project)
    x, y = (float(v) for v in _DONOR[0])
    asked = _request(tmp_path, project=str(project), accept=True, by="Ana")
    lost = dataclasses.replace(asked, removed_pairs=(f"{x},{y}", "1.00,2.0", "3,1"))
    with pytest.raises(CommandFailed, match="acceptance is not recorded.* at 1,2 or 3,1$"):
        maps.run(lost)
    assert read_approvals(project) == []
    written = load_map_asset(tmp_path / "m.npz")  # the map and its report are there to look at
    assert written.quality["n_pairs"] == len(_DONOR) - 1
    report = json.loads((tmp_path / "m.json").read_text(encoding="utf-8"))
    assert report["map_id"] == written.map_id and (tmp_path / "m.png").is_file()

    # Every name finds its pair, one of them written in two ways: accepted as before.
    found = dataclasses.replace(asked, removed_pairs=(f"{x},{y}", f"{x}, {y:.3f}"), overwrite=True)
    made = maps.run(found)
    assert made.accepted_by == "person" and made.n_pairs == len(_DONOR) - 1
    assert [row.subject for row in read_approvals(project)] == [made.map_id]


def test_accept_map_refuses_what_the_person_did_not_look_at(tmp_path, project) -> None:
    made = maps.run(_request(tmp_path))
    with pytest.raises(CommandFailed, match="it was replaced"):
        maps.accept_map(project, made.path, map_id="map:other")
    with pytest.raises(CommandFailed, match="cannot read the map"):
        maps.accept_map(project, tmp_path / "none.npz", map_id=made.map_id)

    def lost() -> None:
        raise OSError("the lock was taken over")

    with pytest.raises(CommandFailed, match="the lock was taken over"):
        maps.accept_map(project, made.path, map_id=made.map_id, write_guard=lost)
    made.report.write_text("{}", encoding="utf-8")
    with pytest.raises(CommandFailed):
        maps.accept_map(project, made.path, map_id=made.map_id)
    assert read_approvals(project.path) == []
