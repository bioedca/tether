# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The extraction page of the Prepare section (#350), headless.

The first tests use the Qt-free helpers the page calls, ``tether.services.preview``: the
options form covers every extraction field and refuses bad input with the ``ExtractionError``
message; the stage rows give every stage an outcome; the overlays put the spots and the
control-point residuals in the raw camera frame; and the donor-side note is what
``tether extract`` prints, without its command-line remedy (#2503). The ``pytest-qt``
tests then drive the page: a preview on a small synthetic movie, a failed stage, a refused
input, a map file the reuse check refuses or passes (#1434), an extraction and its
donor-side result, and the page inside the shell's Prepare
section. A fake movie viewer stands in for napari, so those run on every operating system;
the one test with the real napari viewer carries ``needs_gl``. No test reads a pixel.
"""

from __future__ import annotations

import dataclasses
import gc
import os
import re
import weakref

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

import numpy as np  # noqa: E402
import tifffile  # noqa: E402

from _gui_harness import needs_gl, needs_qt, tab_stops  # noqa: E402
from tether.gui import extraction as ex  # noqa: E402
from tether.imaging.layout import ChannelLayout  # noqa: E402
from tether.imaging.side_check import DonorSideCheck  # noqa: E402
from tether.project.extract import ExtractionSummary, ExtractOptions  # noqa: E402
from tether.project.preview import STAGES, preview_extraction  # noqa: E402
from tether.services import RequestError  # noqa: E402
from tether.services import preview as sp  # noqa: E402

_BG, _AMP, _SIGMA = 80.0, 400.0, 1.5
_SHAPE = (64, 96)  # 48-px halves, donor on the left
_SPOTS = ex.VIEW_NAMES[sp.SPOTS]
_RESIDUALS = ex.VIEW_NAMES[sp.RESIDUALS]
_N_FRAMES = 12
_DONOR = np.array([[12.0, 12.0], [24.0, 40.0], [16.0, 52.0]])
_ACCEPTOR = np.array([[61.0, 12.0], [73.0, 40.0], [65.0, 52.0]])  # +1 px in its half


def _movie_array(spots: bool = True) -> np.ndarray:
    rows, cols = np.mgrid[0 : _SHAPE[0], 0 : _SHAPE[1]]
    frame = np.full(_SHAPE, _BG)
    if spots:
        for x, y in np.vstack([_DONOR, _ACCEPTOR]):
            frame += _AMP * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * _SIGMA**2))
    return np.ascontiguousarray(np.broadcast_to(frame, (_N_FRAMES, *_SHAPE)), dtype=">u2")


def _write_movie(path, spots: bool = True):
    tifffile.imwrite(path, _movie_array(spots), photometric="minisblack", byteorder=">")
    return path


def _nearest(points: np.ndarray, targets: np.ndarray) -> np.ndarray:
    """The distance from each target to its nearest point."""
    return np.min(np.linalg.norm(points[None, :, :] - targets[:, None, :], axis=2), axis=1)


# --- the options form -------------------------------------------------------------------


def test_the_form_has_one_row_per_extraction_field_in_order() -> None:
    from tether.services.profile import ExtractionFields

    names = [f.name for f in dataclasses.fields(ExtractionFields)]
    assert [spec.name for spec in sp.FORM_FIELDS] == names
    # Every ExtractOptions field is a row, the channel layout as its four profile fields.
    options = {f.name for f in dataclasses.fields(ExtractOptions)}
    assert options <= set(names)


def test_the_written_out_choices_are_the_cores() -> None:
    from tether import extract_choices as choices
    from tether.imaging import layout

    rows = {spec.name: spec for spec in sp.FORM_FIELDS}
    assert rows["donor_side"].choices == choices.DONOR_SIDES
    assert rows["detection_mode"].choices == choices.DETECTION_MODES
    assert rows["prealign"].choices == choices.PREALIGN_MODES
    assert rows["colocalization"].choices == choices.COLOCALIZATION_POLICIES
    assert rows["channel_layout"].choices == layout.LAYOUT_KINDS
    halves = {side for positions in layout._HALF_POSITIONS.values() for side in positions}
    assert set(rows["channel_layout_donor"].choices) == halves


def test_the_default_form_is_the_default_options() -> None:
    profile = sp.profile_from_texts(sp.default_texts())
    assert profile.extract_options() == ExtractOptions()
    assert profile.detection_mode is None  # no explicit choice, as on the command line


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("window", "20", "window must be a positive odd integer"),
        ("window", "abc", "window: 'abc' is not a whole number"),
        ("pair_tol", "nan", "pair_tol: 'nan' is not a finite number"),
        ("rms_gate", "", "rms_gate: a value is required"),
        ("ring_outer", "5", "radii must satisfy"),
        ("channel_layout_donor_rect", "1, 2, 3", "is not four whole numbers"),
        ("donor_side", "middle", "donor_side must be 'left' or 'right'"),
    ],
)
def test_the_form_refuses_bad_input_with_the_extraction_error(name, text, message) -> None:
    with pytest.raises(RequestError, match=message):
        sp.profile_from_texts({name: text})


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("pair_tol", "two", "pair_tol: 'two' is not a number"),
        ("channel_layout_donor_rect", "a, b, c, d", "is not four whole numbers"),
    ],
)
def test_text_that_is_not_a_value_of_its_row_is_refused(name, text, message) -> None:
    with pytest.raises(RequestError, match=message):
        sp.profile_from_texts({name: text})


def test_a_rectangles_layout_reads_its_two_rectangles() -> None:
    profile = sp.profile_from_texts(
        {
            "channel_layout": "rectangles",
            "channel_layout_donor_rect": "1, 1, 64, 48",
            "channel_layout_acceptor_rect": "1 49 64 96",
        }
    )
    assert profile.channel_layout_donor_rect == (1, 1, 64, 48)
    assert profile.channel_layout_acceptor_rect == (1, 49, 64, 96)
    layout = profile.extract_options().channel_layout
    assert layout.kind == "rectangles" and layout.acceptor_rect == (1, 49, 64, 96)
    # The text a row shows for a rectangle reads back as the same rectangle.
    assert sp._to_text((1, 49, 64, 96)) == "1, 49, 64, 96"


def test_the_page_names_the_deep_lasi_entry_with_no_stray_dot(qapp) -> None:
    """The sentence ended "Deep-LASI bundle….", with four dots (#2142)."""
    from pyqtgraph.Qt import QtWidgets

    page = ex.ExtractionSection(status=lambda _m: None)
    texts = [label.text() for label in page.widget.findChildren(QtWidgets.QLabel)]
    (intro,) = (text for text in texts if "Deep-LASI bundle" in text)
    assert intro.endswith("choose Deep-LASI bundle… in the Import menu.")


def test_a_preview_that_raises_closes_the_movie(tmp_path, monkeypatch) -> None:
    import tether.project.preview as preview_module
    from tether.io.movie import MovieReader

    closed = []
    real_close = MovieReader.close
    monkeypatch.setattr(MovieReader, "close", lambda self: closed.append(1) or real_close(self))

    def broken(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(preview_module, "preview_extraction", broken)
    with pytest.raises(RuntimeError, match="boom"):
        sp.run_preview(_write_movie(tmp_path / "movie.tif"), ExtractOptions())
    assert closed


def test_a_preview_that_failed_to_split_has_no_spot_views() -> None:
    from tether.project.preview import ExtractionPreview, StageResult

    preview = ExtractionPreview((StageResult("split", "failed", message="cannot split"),))
    assert sp.spot_views(preview, _SHAPE) == {}
    assert sp.residual_summary(preview) == ""


def test_an_empty_optional_row_is_none() -> None:
    texts = {"detection_threshold": "", "min_separation": "4.5", "detection_mode": "intensity"}
    profile = sp.profile_from_texts(texts)
    options = profile.extract_options()
    assert profile.detection_threshold is None
    assert options.min_separation == 4.5 and options.detection_mode == "intensity"


# --- the stage rows and the overlays -------------------------------------------------------


def test_without_a_preview_every_stage_is_not_run() -> None:
    rows = sp.stage_rows(None)
    assert [row[0] for row in rows] == list(STAGES)
    assert {row[1] for row in rows} == {"not run"}


def test_a_completed_preview_gives_every_stage_an_ok_outcome_and_a_detail() -> None:
    preview = preview_extraction(_movie_array())
    rows = sp.stage_rows(preview)
    assert [row[:2] for row in rows] == [(name, "ok") for name in STAGES]
    details = {row[0]: row[2] for row in rows}
    assert details["detect"] == "3 donor, 3 acceptor spots"
    assert details["pair"] == "3 control-point pairs"
    rms = preview.registration.rms_residual
    assert details["register"] == f"RMS {rms:.3f} px, gate 0.5 px (native)"
    assert details["colocalize"].startswith("3 molecules (partner-in-both 3")
    assert details["extract"] == f"3 traces of {_N_FRAMES} frames"


def _tmap_channels():
    """The two decoded channels of a ``.tmap`` for the synthetic movie, +1 px in its half."""
    from tether.imaging.register import PolyTransform2D, TmapChannel

    def shift(dx: float) -> PolyTransform2D:
        a, b = np.array([dx, 1.0, 0, 0, 0, 0]), np.array([0, 0, 1.0, 0, 0, 0])
        return PolyTransform2D(a=a, b=b, norm_xy=np.eye(3), norm_uv=np.eye(3))

    none = np.zeros((0, 2))
    return {
        0: TmapChannel(0, np.array([[1, 1], [64, 48]]), none, shift(0.0), shift(0.0)),
        1: TmapChannel(1, np.array([[1, 49], [64, 96]]), none, shift(1.0), shift(-1.0)),
    }


@pytest.mark.parametrize("source", ["tmap", "map_path"])
def test_a_residual_that_was_not_measured_is_said_in_words(tmp_path, monkeypatch, source) -> None:
    """A ``.tmap``, or a map file made from one, has no residual to show (#2226)."""
    from tether.imaging.calibrate import registration_map_from_tmap, save_map
    from tether.project import extract

    if source == "tmap":  # the one real .tmap is in the large tier, so its decode is replaced
        path = tmp_path / "beads.tmap"
        path.write_bytes(b"decoded by the line below")
        monkeypatch.setattr(extract, "read_tmap", lambda _path: _tmap_channels())
    else:
        path = save_map(registration_map_from_tmap(_tmap_channels()), tmp_path / "beads.npz")
    movie, preview = sp.run_preview(
        _write_movie(tmp_path / "movie.tif"), ExtractOptions(), **{source: path}
    )
    movie.close()
    assert np.isnan(preview.registration.rms_residual)
    row = next(row for row in sp.stage_rows(preview) if row[0] == "register")
    assert row == ("register", "ok", "no control points to measure a residual (imported)")


def test_a_failed_stage_says_why_and_later_stages_are_not_run() -> None:
    preview = preview_extraction(_movie_array(spots=False))
    rows = sp.stage_rows(preview)
    failed = [row for row in rows if row[1] == "failed"]
    assert len(failed) == 1 and failed[0][2]  # the message of the stage
    after = rows[[row[0] for row in rows].index(failed[0][0]) + 1 :]
    assert after and {row[1] for row in after} == {"not run"}


def test_the_overlays_put_spots_and_residuals_in_the_camera_frame() -> None:
    preview = preview_extraction(_movie_array())
    views = ex.preview_overlays(preview, _SHAPE, aperture_radius=3.0)
    assert list(views) == [_SPOTS, _RESIDUALS]
    spots = views[_SPOTS]
    assert np.all(_nearest(spots.donor_xy, _DONOR) < 0.5)
    assert np.all(_nearest(spots.acceptor_xy, _ACCEPTOR) < 0.5)  # in the right half
    residuals = views[_RESIDUALS]
    # Both sets of the residual view lie in the acceptor half, at the acceptor spots.
    assert np.all(_nearest(residuals.acceptor_xy, _ACCEPTOR) < 0.5)
    assert np.all(_nearest(residuals.donor_xy, _ACCEPTOR) < 0.5)
    distances = np.linalg.norm(residuals.donor_xy - residuals.acceptor_xy, axis=1)
    rms = float(np.sqrt(np.mean(distances**2)))
    assert rms == pytest.approx(preview.registration.rms_residual, abs=1e-9)
    assert sp.residual_summary(preview).startswith("Control-point residuals: 3 pairs")


def test_an_imported_map_has_spots_but_no_residuals() -> None:
    registration = preview_extraction(_movie_array()).registration
    preview = preview_extraction(_movie_array(), registration=registration)
    views = ex.preview_overlays(preview, _SHAPE, aperture_radius=3.0)
    assert list(views) == [_SPOTS]
    assert sp.residual_summary(preview) == ""
    assert [row[1] for row in sp.stage_rows(preview)][2:4] == ["skipped", "skipped"]


# --- the donor-side note -----------------------------------------------------------------


def _summary(verdict: str | None, **kwargs) -> ExtractionSummary:
    from pathlib import Path

    check = None
    if verdict is not None:
        check = DonorSideCheck(verdict=verdict, n_molecules=9, n_consistent=1, n_swapped=8)
    fields = {
        "output_path": Path("out.tether"),
        "movie_id": "m",
        "calibration_id": "c",
        "n_molecules": 9,
        "n_control_points": 9,
        "rms_residual": 0.1,
        "low_confidence_registration": False,
        "molecule_tags": (),
        "registration_source": "native",
        "detection_mode": "wavelet",
        "donor_side_check": check,
    }
    fields.update(kwargs)
    return ExtractionSummary(**fields)


def test_swapped_halves_are_a_warning_with_the_evidence() -> None:
    summary = _summary("swapped")
    level, text = sp.donor_side_note(summary)
    assert level == "warning"
    assert text.startswith("8 of 9 bleach events")
    # It is the text of the command line up to its remedy, which names options (#2503).
    assert summary.donor_side_check.describe().startswith(f"{text}; ")
    assert "--" not in text


@pytest.mark.parametrize("verdict", ["mixed", "insufficient", "consistent", "not-run"])
def test_every_other_verdict_is_a_note(verdict) -> None:
    summary = _summary(verdict)
    level, text = sp.donor_side_note(summary)
    assert level == "note" and text
    assert text == summary.donor_side_check.describe()  # what the command line prints


def test_no_check_is_no_note() -> None:
    assert sp.donor_side_note(_summary(None)) is None


#: The two rectangles of a layout of the synthetic movie, donor first.
_RECT_PAIR = ((1, 1, 64, 48), (1, 49, 64, 96))


def _swapped_summary(source: str, **kwargs) -> ExtractionSummary:
    """A summary of swapped halves whose split came from ``source`` (#2503)."""
    layouts = {
        "side-by-side": ChannelLayout("side-by-side", donor="left"),
        "top-bottom": ChannelLayout("top-bottom", donor="bottom"),
        "rectangles": ChannelLayout(
            "rectangles", donor_rect=_RECT_PAIR[0], acceptor_rect=_RECT_PAIR[1]
        ),
    }
    registration = {"map-file": "map-file", "tmap": "imported"}.get(source, "native")
    return _summary(
        "swapped", registration_source=registration, channel_layout=layouts.get(source), **kwargs
    )


def _names_no_command(text: str) -> None:
    """Fail when ``text`` holds an option, a command or a code name (#2503)."""
    assert "--" not in text
    assert not re.search(r"\btether [a-z]", text)
    assert not re.search(r"[a-z]_[a-z]", text)


#: The options that the remedy names for each source of the split, by their code names.
_REMEDY_OPTIONS = {
    "no layout": ["donor_side"],
    "side-by-side": ["channel_layout_donor"],
    "top-bottom": ["channel_layout_donor"],
    "rectangles": ["channel_layout_donor_rect", "channel_layout_acceptor_rect"],
    "map-file": ["donor_side"],
    "tmap": ["donor_side"],
}


# --- the condition name and the frame time of an extraction (#1951) -----------------------


def _write_timed_movie(path, seconds: float):
    """The synthetic movie as an ImageJ TIFF whose file records ``seconds`` per frame."""
    tifffile.imwrite(
        path,
        _movie_array().astype("<u2"),
        imagej=True,
        metadata={"axes": "TYX", "finterval": seconds},
    )
    return path


def _stored(project):
    """The conditions, the molecules' condition ids and the frame time record of ``project``."""
    import h5py

    from tether.project.conditions import read_condition_keys, validate_conditions
    from tether.project.extract import _decode
    from tether.project.movie_metadata import read_movie_metadata

    with h5py.File(project, "r") as f:
        ids = {_decode(c) for c in f["molecules/table"]["condition_id"][:]}
    (record,) = read_movie_metadata(project).values()
    return read_condition_keys(project), ids, validate_conditions(project), record


def test_a_named_condition_has_its_row_and_is_not_dangling(tmp_path) -> None:
    from tether.services import ExtractRequest
    from tether.services import run as run_service

    output = tmp_path / "named.tether"
    request = ExtractRequest(
        movie=str(_write_movie(tmp_path / "movie.tif")), output=str(output), condition=" WT "
    )
    summary = run_service(request).summary
    keys, ids, report, _record = _stored(output)
    (condition_id,) = ids
    # The name, spaces at either end removed, is the condition's construct/variant, and its
    # row is in the store: the molecules' condition is not dangling (#1951).
    assert keys[condition_id].construct_variant == "WT"
    assert report.dangling == {} and report.inconsistent == ()
    assert (summary.condition_id, summary.condition_name) == (condition_id, "WT")


def test_a_named_condition_keeps_the_file_names_as_the_provisional_one(tmp_path) -> None:
    # PRD §5.1: condition_id_provisional keeps what the file name gave, for provenance;
    # only the active condition_id takes the name (#1951).
    import h5py

    from tether.io.filename import parse_filename
    from tether.project.extract import _decode
    from tether.services import ExtractRequest
    from tether.services import run as run_service

    movie = _write_movie(tmp_path / "movie.tif")
    output = tmp_path / "named.tether"
    run_service(ExtractRequest(movie=str(movie), output=str(output), condition="WT"))
    with h5py.File(output, "r") as f:
        rows = f["molecules/table"][:]
    active = {_decode(c) for c in rows["condition_id"]}
    provisional = {_decode(c) for c in rows["condition_id_provisional"]}
    from_file = parse_filename(movie.name).condition_id
    assert provisional == {from_file}
    assert active != provisional


def test_without_a_name_the_condition_is_the_file_names(tmp_path) -> None:
    from tether.io.filename import parse_filename
    from tether.services import ExtractRequest
    from tether.services import run as run_service

    output = tmp_path / "plain.tether"
    movie = _write_movie(tmp_path / "movie.tif")
    summary = run_service(ExtractRequest(movie=str(movie), output=str(output))).summary
    keys, ids, report, _record = _stored(output)
    assert ids == {parse_filename(movie.name).condition_id} == {summary.condition_id}
    # As before #1951: the annotation step writes the row, so the condition dangles here.
    assert keys == {} and set(report.dangling) == ids
    assert summary.condition_name is None


def test_a_given_frame_time_is_from_you_and_not_verified(tmp_path) -> None:
    from tether.services import ExtractRequest
    from tether.services import run as run_service

    output = tmp_path / "timed.tether"
    request = ExtractRequest(
        movie=str(_write_movie(tmp_path / "movie.tif")), output=str(output), frame_time=0.05
    )
    summary = run_service(request).summary
    *_, record = _stored(output)
    assert (record.frame_time, record.frame_time_origin, record.frame_time_verified) == (
        0.05,
        "user",
        False,
    )
    assert (summary.frame_time, summary.frame_time_origin) == (0.05, "user")


def test_a_frame_time_the_file_records_keeps_its_origin(tmp_path) -> None:
    from tether.services import ExtractRequest
    from tether.services import run as run_service

    output = tmp_path / "file.tether"
    movie = _write_timed_movie(tmp_path / "movie.tif", 0.1)
    summary = run_service(ExtractRequest(movie=str(movie), output=str(output))).summary
    *_, record = _stored(output)
    assert (record.frame_time, record.frame_time_origin, record.frame_time_verified) == (
        pytest.approx(0.1),
        "file",
        True,
    )
    # A frame time given beside one the file records does not replace it.
    again = tmp_path / "again.tether"
    request = ExtractRequest(movie=str(movie), output=str(again), frame_time=0.05)
    summary = run_service(request).summary
    *_, record = _stored(again)
    assert (record.frame_time_origin, summary.frame_time_origin) == ("file", "file")
    assert record.frame_time == pytest.approx(0.1)


def test_no_frame_time_is_allowed_and_unknown(tmp_path) -> None:
    from tether.services import ExtractRequest
    from tether.services import run as run_service

    output = tmp_path / "untimed.tether"
    request = ExtractRequest(movie=str(_write_movie(tmp_path / "movie.tif")), output=str(output))
    summary = run_service(request).summary
    *_, record = _stored(output)
    assert (record.frame_time, record.frame_time_origin) == (0.0, "unknown")
    assert (summary.frame_time, summary.frame_time_origin) == (0.0, "unknown")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("condition", "   ", "condition must be a name"),
        ("condition", "W\x00T", "condition must be a name"),
        ("frame_time", 0.0, "frame_time must be a finite number of seconds above zero"),
        ("frame_time", -0.1, "frame_time must be a finite number of seconds above zero"),
        ("frame_time", float("nan"), "frame_time must be a finite number of seconds above zero"),
    ],
)
def test_a_name_or_frame_time_that_cannot_be_recorded_is_refused(
    tmp_path, field, value, message
) -> None:
    from tether.services import CommandFailed, ExtractRequest
    from tether.services import run as run_service

    output = tmp_path / "refused.tether"
    request = ExtractRequest(
        movie=str(_write_movie(tmp_path / "movie.tif")), output=str(output), **{field: value}
    )
    with pytest.raises(CommandFailed, match=message):
        run_service(request)
    assert not output.exists()


def test_the_command_line_gives_the_same_two_values(tmp_path, capsys) -> None:
    from tether import cli

    movie = _write_movie(tmp_path / "movie.tif")
    output = tmp_path / "cli.tether"
    argv = ["extract", str(movie), "-o", str(output), "--condition", "WT", "--frame-time", "0.05"]
    request = cli._extract_request(cli.build_parser().parse_args(argv))
    assert (request.condition, request.frame_time) == ("WT", 0.05)
    assert cli.main(argv) == 0
    keys, (condition_id,), _report, record = _stored(output)
    assert keys[condition_id].construct_variant == "WT"
    assert (record.frame_time, record.frame_time_origin) == (0.05, "user")
    line = capsys.readouterr().out.splitlines()[1]
    assert line == (f"  condition WT ({condition_id}); frame time 0.05 s, from you, not verified")
    # A condition alone: the line says the frame time is not given and what stays unavailable.
    named = tmp_path / "named.tether"
    assert cli.main(["extract", str(movie), "-o", str(named), "--condition", "WT"]) == 0
    line = capsys.readouterr().out.splitlines()[1]
    assert "; frame time not given: the time axis is in frames" in line
    # Neither flag: the output is as it was before #1951.
    plain = tmp_path / "plain.tether"
    assert cli.main(["extract", str(movie), "-o", str(plain)]) == 0
    assert not any("frame time" in x for x in capsys.readouterr().out.splitlines())


def test_a_recipe_gives_the_same_two_values(tmp_path) -> None:
    from tether.services import ExtractRequest
    from tether.services import recipe as rc

    movie = _write_movie(tmp_path / "movie.tif")
    output = tmp_path / "recipe.tether"
    step = ExtractRequest(movie=str(movie), output=str(output), condition="WT", frame_time=0.05)
    recipe = rc.read_recipe(rc.write_recipe(tmp_path / "recipe.json", [step]))
    (read,) = (s.request for s in recipe.steps)
    assert (read.condition, read.frame_time) == ("WT", 0.05)
    assert not rc.run_recipe(recipe).failed
    keys, (condition_id,), report, record = _stored(output)
    assert keys[condition_id].construct_variant == "WT" and report.dangling == {}
    assert (record.frame_time, record.frame_time_origin) == (0.05, "user")
    # Save as recipe gives them back from the project's job (#1951).
    (saved,) = rc.recipe_from_project(output)
    assert (saved.condition, saved.frame_time) == ("WT", 0.05)


# --- the page ----------------------------------------------------------------------------


class _FakePanel:
    """The part of ``NapariMoviePanel`` the page drives, without napari."""

    def __init__(self) -> None:
        from pyqtgraph.Qt import QtWidgets

        self.qt_window = QtWidgets.QWidget()
        self.movies: list[tuple[object, object, str]] = []
        self.active = -1
        self.closed = False

    def add_movie(self, reader, *, overlay=None, name=None) -> int:
        self.movies.append((reader, overlay, name))
        if self.active < 0:
            self.active = 0
        return len(self.movies) - 1

    def set_active_movie(self, index: int) -> None:
        self.active = index

    def clear_movies(self) -> None:
        self.movies.clear()
        self.active = -1

    def close(self) -> None:
        self.closed = True


def _collect_on_this_thread() -> None:
    """Free the garbage of the tests so far on this thread, the main thread (#1650).

    A page that a test lets go is not freed when its last name goes: pyqtgraph's plot menus
    (parentless ``QMenu`` trees) and the page's own callbacks hold it in reference cycles,
    with live Qt objects in them. The cyclic collector frees them, on whichever thread
    allocates when it runs; on a preview's worker thread that destroys Qt objects of the
    main thread from another thread, which crashed or deadlocked the test job (#1650).
    """
    gc.collect()


@pytest.fixture(autouse=True)
def _no_page_is_freed_off_the_main_thread():
    """Collect before and after each test, so no worker of a test frees an earlier page."""
    _collect_on_this_thread()
    yield
    _collect_on_this_thread()


#: Drops plots with the collector in the order that crashed (#2483): a pass over the young
#: objects falls just before a plot makes its layout object of the class argv[1], so the next
#: full pass clears that object before the widget or the layout that still points at it.
_DROP_PLOTS = """
import gc, sys, weakref
import pyqtgraph as pg
from pyqtgraph.Qt import QtWidgets
from tether.gui.app import install_layout_guard, make_application

app = make_application()
if sys.argv[2] == "guarded":
    install_layout_guard()
    install_layout_guard()
made = getattr(QtWidgets, sys.argv[1])

def make(*args):
    gc.collect(0)
    return made(*args)

setattr(QtWidgets, sys.argv[1], make)
gc.collect()
gc.disable()
dropped = []
for _ in range(5):
    plot = pg.PlotItem()
    plot.itself = plot
    dropped += [weakref.ref(plot), weakref.ref(plot.layout), weakref.ref(plot.ctrl.gridLayout_4)]
    del plot
    gc.collect()
print("alive", sum(one() is not None for one in dropped))
"""


@needs_qt
@pytest.mark.parametrize("kind", ["QSpacerItem", "QGraphicsGridLayout"])
def test_a_dropped_plot_frees_no_layout_that_qt_still_uses(kind: str) -> None:
    """The crash of #2483, in a process of its own, because it ends the process."""
    import subprocess
    import sys

    done = subprocess.run(
        [sys.executable, "-c", _DROP_PLOTS, kind, "guarded"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert (done.returncode, done.stdout.split()) == (0, ["alive", "0"]), done.stderr


@pytest.fixture
def page(qtbot):
    messages: list[str] = []
    opened: list[object] = []
    panels: list[_FakePanel] = []

    def factory() -> _FakePanel:
        panels.append(_FakePanel())
        return panels[-1]

    section = ex.ExtractionSection(
        status=messages.append, open_project=lambda p: opened.append(p) or p, panel_factory=factory
    )
    qtbot.addWidget(section.widget)
    section.messages, section.opened, section.panels = messages, opened, panels
    # Extract… needs a condition name (#1951); the tests of its refusal clear it.
    section.set_condition("WT")
    yield section
    section.close()


def _wait(qtbot, section) -> None:
    qtbot.waitUntil(lambda: not section.busy, timeout=60_000)


def _table(section) -> list[tuple[str, str, str]]:
    table = section.stage_table
    return [
        tuple(table.item(row, col).text() for col in range(3)) for row in range(table.rowCount())
    ]


@pytest.mark.gui
@needs_qt
def test_the_page_has_every_form_row_and_shows_every_stage(page) -> None:
    assert set(page.fields) == {spec.name for spec in sp.FORM_FIELDS}
    assert _table(page) == [(name, ex.NOT_RUN_YET, "") for name in STAGES]


@pytest.mark.gui
@needs_qt
def test_tab_and_shift_tab_leave_the_table_of_the_stages(page, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    with qtbot.waitActive(page.widget):
        page.widget.show()
        page.widget.activateWindow()
    table = page.stage_table
    stops = tab_stops(qtbot, table, QtCore.Qt.Key.Key_Tab)
    assert page._view_combo in stops  # Overlay, which comes after the table
    assert tab_stops(qtbot, table, QtCore.Qt.Key.Key_Backtab) == stops[::-1]
    qtbot.keyClick(table, QtCore.Qt.Key.Key_Down)
    assert table.currentRow() == 1


@pytest.mark.gui
@needs_qt
def test_bad_options_are_refused_under_the_form_without_starting(page, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.set_field("window", "20")
    assert page.preview() is False
    assert not page.busy
    assert "window must be a positive odd integer" in page.error_label.text()
    page.set_field("window", "21")
    page.set_registration("map-file")
    assert page.preview() is False
    assert "choose the Channel map file" in page.error_label.text()


@pytest.mark.gui
@needs_qt
def test_a_preview_fills_the_stages_and_the_two_overlays(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.preview() is True
    _wait(qtbot, page)
    assert page.error_label.text() == ""
    assert [row[:2] for row in _table(page)] == [(name, "ok") for name in STAGES]
    assert page.overlay_views == (_SPOTS, _RESIDUALS)
    (panel,) = page.panels
    from tether.gui.movie_panel import MovieOverlay

    assert [name for _r, _o, name in panel.movies] == list(page.overlay_views)
    assert all(isinstance(overlay, MovieOverlay) for _r, overlay, _n in panel.movies)
    assert all(overlay.aperture_radius == 3.0 for _r, overlay, _n in panel.movies)
    page._view_combo.setCurrentIndex(1)
    assert panel.active == 1
    # A second preview replaces the overlays rather than adding to them.
    assert page.preview() is True
    _wait(qtbot, page)
    assert len(panel.movies) == 2 and len(page.panels) == 1


@pytest.mark.gui
@needs_qt
def test_a_failed_stage_shows_why_and_the_page_stays(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "blank.tif", spots=False))
    assert page.preview() is True
    _wait(qtbot, page)
    rows = _table(page)
    assert any(outcome == "failed" and detail for _n, outcome, detail in rows)
    assert rows[-1][1] == "not run"
    assert page.preview() is True  # the page still works
    _wait(qtbot, page)


@pytest.mark.gui
@needs_qt
def test_an_unreadable_movie_is_a_message_not_a_traceback(page, qtbot, tmp_path) -> None:
    page.set_movie(tmp_path / "missing.tif")
    assert page.preview() is True
    _wait(qtbot, page)
    assert "Preview failed: movie not found" in page.error_label.text()
    assert {row[1:] for row in _table(page)} == {(ex.NOT_RUN_YET, "")}


@pytest.mark.gui
@needs_qt
def test_a_failed_preview_clears_the_last_movie_and_residuals(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.preview() is True
    _wait(qtbot, page)
    assert page.overlay_views and page._residual_label.text()
    page.set_movie(tmp_path / "missing.tif")
    assert page.preview() is True
    _wait(qtbot, page)
    assert "Preview failed" in page.error_label.text()
    # The last movie's spots and residuals belong to other inputs, so none stay on show.
    assert page.overlay_views == ()
    assert page.panels[0].movies == []
    assert page._view_combo.count() == 0
    assert page._residual_label.text() == ""


@pytest.mark.gui
@needs_qt
def test_a_refused_preview_clears_the_last_movie_and_residuals(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.preview() is True
    _wait(qtbot, page)
    assert page.overlay_views and page._residual_label.text()
    # Refused before any task starts (no movie): the last results describe other inputs.
    page.set_movie("")
    assert page.preview() is False
    assert "Not started" in page.error_label.text()
    assert page.overlay_views == ()
    assert page.panels[0].movies == []
    assert page._view_combo.count() == 0
    assert page._residual_label.text() == ""
    assert all(row[1] == ex.NOT_RUN_YET for row in _table(page))


# --- the busy state, the result panel and a clicked spot (#1948) -------------------------


def _blocking_preview(monkeypatch):
    """Make ``run_preview`` wait for a release; return the release, the calls and the readers."""
    import threading

    release, calls, readers = threading.Event(), [], []
    real = sp.run_preview

    def run_preview(movie, options, **kwargs):
        calls.append(movie)
        release.wait(30)
        reader, preview = real(movie, options, **kwargs)
        readers.append(reader)
        return reader, preview

    monkeypatch.setattr(sp, "run_preview", run_preview)
    return release, calls, readers


@pytest.mark.gui
@needs_qt
def test_a_running_preview_is_busy_and_a_second_click_starts_no_second_run(
    page, qtbot, monkeypatch, tmp_path
) -> None:
    from pyqtgraph.Qt import QtCore

    release, calls, _readers = _blocking_preview(monkeypatch)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    qtbot.mouseClick(page.preview_button, QtCore.Qt.MouseButton.LeftButton)
    assert page.busy
    assert page.preview_busy.is_running()
    assert page.preview_busy.task_name == "Previewing the extraction of movie.tif…"
    assert page.preview_busy.cancel_button.isVisibleTo(page.widget)
    assert not page.preview_button.isEnabled() and not page.extract_button.isEnabled()
    qtbot.mouseClick(page.preview_button, QtCore.Qt.MouseButton.LeftButton)
    assert page.preview() is False  # refused by the page too, not only by the button
    release.set()
    _wait(qtbot, page)
    assert len(calls) == 1
    assert not page.preview_busy.is_running()
    assert page.preview_button.isEnabled() and page.extract_button.isEnabled()


def _waiting_stage(monkeypatch, name: str):
    """Make the first run of stage ``name`` wait; return its start, its release and the events.

    The events are the name of each stage that starts and ``"close"`` for each movie closed.
    """
    import threading

    import tether.project.preview as preview_module

    entered, release, events = threading.Event(), threading.Event(), []
    real_run, real_close = preview_module._run, sp.PreviewMovie.close

    def run(stage, params, body):
        events.append(stage)
        if stage == name and not entered.is_set():
            entered.set()
            release.wait(30)
        return real_run(stage, params, body)

    def close(self):
        if not self.closed:
            events.append("close")
        real_close(self)

    monkeypatch.setattr(preview_module, "_run", run)
    monkeypatch.setattr(sp.PreviewMovie, "close", close)
    return entered, release, events


@pytest.mark.gui
@needs_qt
def test_cancel_frees_the_page_at_once_and_the_preview_closes_its_movie(
    page, qtbot, monkeypatch, tmp_path
) -> None:
    from pyqtgraph.Qt import QtCore

    entered, release, events = _waiting_stage(monkeypatch, "detect")
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.preview() is True
    future = page._tasks.future
    try:
        qtbot.waitUntil(entered.is_set, timeout=60_000)
        qtbot.mouseClick(page.preview_busy.cancel_button, QtCore.Qt.MouseButton.LeftButton)
        assert not page.busy and not page.preview_busy.is_running()
        assert page.preview_button.isEnabled()
        assert page.messages[-1] == "Preview cancelled"
        assert all(row[1] == ex.NOT_RUN_YET for row in _table(page))
    finally:
        release.set()
    qtbot.waitUntil(future.done, timeout=60_000)
    qtbot.wait(4 * ex._POLL_MS)
    # No later stage ran, and the cancelled preview kept no movie open (#2054).
    assert events == ["split", "detect", "close"]
    assert page.panels == [] and page.last_preview is None
    assert page.result_box.isHidden()
    assert page.cancel_preview() is False  # nothing runs now


@pytest.mark.gui
@needs_qt
def test_a_preview_after_a_cancel_waits_only_for_the_stage_that_runs(
    page, qtbot, monkeypatch, tmp_path
) -> None:
    entered, release, events = _waiting_stage(monkeypatch, "detect")
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.preview() is True
    try:
        qtbot.waitUntil(entered.is_set, timeout=60_000)
        assert page.cancel_preview() is True
        assert page.preview() is True
    finally:
        release.set()
    _wait(qtbot, page)
    assert page.last_preview.completed
    assert events == ["split", "detect", "close", *STAGES]


def test_a_cancel_after_the_last_check_still_closes_the_movie(tmp_path) -> None:
    from tether.gui.tasks import CancelToken, TaskCancelled

    token, readers = CancelToken(), []

    def fn(movie, options, *, cancel):
        reader, preview = sp.run_preview(movie, options, cancel=cancel)
        readers.append(reader)
        cancel.cancel()
        return reader, preview

    work = ex._preview_task(fn, _write_movie(tmp_path / "movie.tif"), ExtractOptions(), {})
    with pytest.raises(TaskCancelled):
        work(cancel=token)
    assert readers[0].closed


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("rule", ["partner-in-both", "donor-anchored"])
def test_the_result_panel_counts_the_spots_and_both_rules_naming_the_one_in_use(
    page, qtbot, tmp_path, rule
) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.set_field("colocalization", rule)
    assert page.preview() is True
    _wait(qtbot, page)
    assert not page.result_box.isHidden()
    lines = page.result_lines
    detect, coloc = page.last_preview.stage("detect"), page.last_preview.stage("colocalize")
    other = next(r for r in coloc.outputs["rule_counts"] if r != rule)
    assert lines[:3] == [
        ("Donor spots", str(len(detect.outputs["donor_spots"])), ex.RESULT_TEXTS["donor"]),
        ("Acceptor spots", str(len(detect.outputs["acceptor_spots"])), ex.RESULT_TEXTS["acceptor"]),
        ("Control-point pairs", "3", ex.RESULT_TEXTS["pairs"]),
    ]
    in_use, not_in_use = lines[3:]
    assert in_use[:2] == (f"Molecules, {rule} (in use)", str(coloc.outputs["rule_counts"][rule]))
    assert in_use[2] == f"{ex.RULE_TEXTS[rule]} {ex.RESULT_TEXTS['in-use']}"
    assert not_in_use[0] == f"Molecules, {other} (not in use)"
    assert not_in_use[2] == f"{ex.RULE_TEXTS[other]} {ex.RESULT_TEXTS['not-in-use']}"
    assert page.over_gate_box.isHidden()  # the fit is under its gate


def test_the_panel_reads_the_outcomes_the_core_writes() -> None:
    from tether.project import preview as core

    assert (ex._FAILED, ex._SKIPPED, ex._OVER_GATE) == (
        core.OUTCOME_FAILED,
        core.OUTCOME_SKIPPED,
        core.OUTCOME_OVER_GATE,
    )


def test_an_imported_map_says_it_needs_no_pairs() -> None:
    from tether.project.preview import ExtractionPreview, StageResult

    preview = ExtractionPreview(
        (StageResult("pair", "skipped", message="the registration is imported"),)
    )
    assert ex.preview_result_lines(preview) == [
        ("Control-point pairs", "not used", ex.RESULT_TEXTS["no-pairs"])
    ]
    assert ex.over_gate_text(preview) is None


def _over_gate(monkeypatch) -> None:
    """Make every preview's fit over its gate, as an over-gate native fit reads (ADR-0014)."""
    real = sp.run_preview

    def run_preview(movie, options, **kwargs):
        reader, preview = real(movie, options, **kwargs)
        stages = tuple(
            dataclasses.replace(
                s, outcome="over-gate", message="residual 0.750 px exceeds the 0.5 px gate"
            )
            if s.name == "register"
            else s
            for s in preview.stages
        )
        return reader, dataclasses.replace(preview, stages=stages)

    monkeypatch.setattr(sp, "run_preview", run_preview)


@pytest.mark.gui
@needs_qt
def test_an_over_gate_preview_explains_it_and_offers_both_choices_deciding_neither(
    page, qtbot, monkeypatch, tmp_path
) -> None:
    _over_gate(monkeypatch)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    texts = page.form_texts()
    assert page.preview() is True
    _wait(qtbot, page)
    assert not page.over_gate_box.isHidden()
    reg = page.last_preview.registration
    text = page.over_gate_label.text()
    assert text.startswith(
        f"Registration over the gate: the channel map's residual is RMS {reg.rms_residual:.3f} "
        f"px, larger than the {reg.gate_px:g} px gate (rms_gate)."
    )
    assert all(sentence in text for sentence in ex.OVER_GATE_TEXTS)
    # Nothing is decided: the registration, the options and the project are as they were.
    assert page._source_combo.currentData() == "native"
    assert page.form_texts() == texts
    assert page.last_result is None and not page.busy
    # The first choice only sets the registration source; the user picks the file.
    page.use_map_file()
    assert page._source_combo.currentData() == "map-file"
    assert page._source_field.text() == "" and page.form_texts() == texts
    assert page.messages[-1] == "Choose the channel map file in Map file, then preview again"
    page.set_movie("")
    assert page.preview() is False
    assert page.over_gate_box.isHidden() and page.result_box.isHidden()


class _ClickPanel(_FakePanel):
    """A fake viewer that keeps the click callback the page connects."""

    def connect_spot_click(self, callback) -> None:
        self.click = callback


@pytest.mark.gui
@needs_qt
def test_a_click_on_the_movie_names_the_nearest_spot_its_position_and_intensity(
    qtbot, tmp_path
) -> None:
    section = ex.ExtractionSection(status=lambda _m: None, panel_factory=_ClickPanel)
    qtbot.addWidget(section.widget)
    try:
        section.set_movie(_write_movie(tmp_path / "movie.tif"))
        assert section.preview() is True
        _wait(qtbot, section)
        x, y = _ACCEPTOR[1]
        section.panel.click((y + 0.4, x - 0.4))
        text = section.spot_label.text()
        found = re.fullmatch(
            r"Acceptor spot at x ([\d.]+) px, y ([\d.]+) px of the frame; "
            r"intensity ([\d.e+]+) in frame 1\.",
            text,
        )
        assert found, text
        assert abs(float(found[1]) - x) < 0.5 and abs(float(found[2]) - y) < 0.5
        assert float(found[3]) > _BG  # the peak of a spot, over the background
        assert section.show_spot(0.0, 48.0) == "No detected spot within 3 px of the click."
    finally:
        section.close()


def test_no_over_gate_text_ends_a_sentence_on_the_name_of_the_extract_button() -> None:
    """The dots of **Extract…** and a full stop would show as four dots (#2373)."""
    assert [text for text in ex.OVER_GATE_TEXTS if "…." in text] == []


def test_the_extraction_guide_quotes_every_text_of_the_result_panel() -> None:
    """The docs guard of the extraction guide for the panel (#1948): each text is quoted."""
    from pathlib import Path

    guide = Path(__file__).resolve().parents[1] / "docs" / "how-to" / "extract-traces.md"
    page = " ".join(guide.read_text(encoding="utf-8").split())
    texts = [
        *ex.RESULT_TEXTS.values(),
        *ex.RULE_TEXTS.values(),
        *ex.OVER_GATE_TEXTS,
        "Preview result",
        "Use a channel map file",
        "No detected spot within",
        "Preview cancelled",
        "no later stage runs",
    ]
    missing = [text for text in texts if text not in page]
    assert not missing, missing
    from tether.extract_choices import COLOCALIZATION_POLICIES

    assert set(ex.RULE_TEXTS) == set(COLOCALIZATION_POLICIES)


@pytest.mark.gui
@needs_qt
def test_a_map_file_preview_skips_the_fit(page, qtbot, tmp_path) -> None:
    from tether.imaging.calibrate import save_map

    registration = preview_extraction(_movie_array()).registration
    map_path = save_map(registration, tmp_path / "beads.npz")
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.set_registration("map-file", map_path)
    assert page.preview() is True
    _wait(qtbot, page)
    assert [row[1] for row in _table(page)] == ["ok", "ok", "skipped", "skipped", "ok", "ok", "ok"]
    assert page.overlay_views == (_SPOTS,)


def _write_movie_at(path, pixel_um: float):
    """The synthetic movie, with a pixel size in its file."""
    tifffile.imwrite(
        path,
        _movie_array(),
        imagej=True,
        resolution=(1 / pixel_um, 1 / pixel_um),
        metadata={"axes": "TYX", "unit": "um"},
    )
    return path


def _map_at(path, pixel_um: float):
    """A map file fitted on the synthetic movie, made at ``pixel_um``."""
    from tether.imaging.map_asset import MapAsset, save_map_asset

    registration = preview_extraction(_movie_array()).registration
    return save_map_asset(
        MapAsset.from_registration_map(registration, pixel_size_um=pixel_um), path
    )


def test_a_preview_refuses_a_map_of_another_pixel_size_as_extraction_does(tmp_path) -> None:
    from tether.project.extract import ExtractionError, extract_movie

    map_path = _map_at(tmp_path / "beads.npz", 0.267)
    movie = _write_movie_at(tmp_path / "movie.tif", 0.16)
    with pytest.raises(ExtractionError) as by_extract:
        extract_movie(movie, tmp_path / "out.tether", map_path=map_path)
    with pytest.raises(ExtractionError) as by_preview:
        sp.run_preview(movie, ExtractOptions(), map_path=map_path)
    # One shared check, so one reason (#1434).
    assert str(by_preview.value) == str(by_extract.value)
    assert "pixel size: the map has 0.267 um; the movie has 0.16" in str(by_preview.value)


def test_a_refused_map_closes_the_preview_movie(tmp_path, monkeypatch) -> None:
    from tether.project.extract import ExtractionError

    opened = []
    real_init = sp.PreviewMovie.__init__

    def keep(self, *args):
        real_init(self, *args)
        opened.append(self)

    monkeypatch.setattr(sp.PreviewMovie, "__init__", keep)
    map_path = _map_at(tmp_path / "beads.npz", 0.267)
    with pytest.raises(ExtractionError):
        sp.run_preview(
            _write_movie_at(tmp_path / "movie.tif", 0.16), ExtractOptions(), map_path=map_path
        )
    assert opened and all(movie.closed for movie in opened)


def test_a_preview_passes_the_optics_to_the_shared_check(tmp_path) -> None:
    from tether.imaging.map_asset import MapAsset, save_map_asset
    from tether.project.extract import ExtractionError

    registration = preview_extraction(_movie_array()).registration
    map_path = save_map_asset(
        MapAsset.from_registration_map(registration, optics="60x TIRF"), tmp_path / "beads.npz"
    )
    movie = _write_movie(tmp_path / "movie.tif")
    with pytest.raises(ExtractionError, match="--confirm-optics"):
        sp.run_preview(movie, ExtractOptions(), map_path=map_path, map_optics="100x TIRF")
    source, preview = sp.run_preview(
        movie, ExtractOptions(), map_path=map_path, map_optics="100x TIRF", confirm_optics=True
    )
    with source:
        assert preview.completed


@pytest.mark.gui
@needs_qt
def test_a_map_of_another_pixel_size_is_refused_under_the_form(page, qtbot, tmp_path) -> None:
    from tether.project.extract import ExtractionError, extract_movie

    page.set_movie(_write_movie(tmp_path / "first.tif"))
    assert page.preview() is True
    _wait(qtbot, page)
    assert page.overlay_views
    map_path = _map_at(tmp_path / "beads.npz", 0.267)
    movie = _write_movie_at(tmp_path / "movie.tif", 0.16)
    page.set_movie(movie)
    page.set_registration("map-file", map_path)
    assert page.preview() is True
    _wait(qtbot, page)
    with pytest.raises(ExtractionError) as by_extract:
        extract_movie(movie, tmp_path / "out.tether", map_path=map_path)
    # The reason of extraction, with the window's words in place of --map (#2198).
    assert page.error_label.text() == f"Preview failed: {by_extract.value.window_text}"
    assert by_extract.value.window_text.startswith(
        "movie.tif: could not use the channel map file beads.npz: the map cannot be reused"
    )
    # No stage table or overlay from the refused map, and nothing of the last preview.
    assert {row[1] for row in _table(page)} == {ex.NOT_RUN_YET}
    assert page.overlay_views == ()
    assert page.panels[0].movies == []


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize(
    ("source", "name", "words"),
    [
        (
            "tmap",
            "broken.tmap",
            "the Deep-LASI .tmap broken.tmap: the file is damaged or not a Deep-LASI .tmap",
        ),
        (
            "map-file",
            "broken.npz",
            "the channel map file broken.npz: the file is damaged or not a channel map of Tether",
        ),
    ],
    ids=["tmap", "map-file"],
)
def test_a_map_that_cannot_be_used_is_named_without_an_option(
    page, qtbot, tmp_path, source, name, words
) -> None:
    """Preview, Extract and the aperture review name the file and a plain reason (#2198)."""
    broken = tmp_path / name
    broken.write_text("not a map")
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.set_registration(source, broken)

    assert page.preview() is True
    _wait(qtbot, page)
    texts = [page.error_label.text(), page.messages[-1]]
    assert page.extract(tmp_path / "out.tether") is True
    _wait(qtbot, page)
    texts += [page.result_label.text(), page.messages[-1]]
    assert page.apertures.review() is True
    qtbot.waitUntil(lambda: not page.apertures.busy, timeout=60_000)
    texts += [page.apertures.counts_label.text(), page.messages[-1]]

    kinds = ["Preview", "Preview", "Extraction", "Extraction", "Review", "Aperture review"]
    assert texts == [f"{kind} failed: could not use {words}" for kind in kinds]
    assert not (tmp_path / "out.tether").exists()


@pytest.mark.gui
@needs_qt
def test_a_map_of_the_movies_pixel_size_previews_as_before(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_movie_at(tmp_path / "movie.tif", 0.16))
    page.set_registration("map-file", _map_at(tmp_path / "beads.npz", 0.16))
    assert page.preview() is True
    _wait(qtbot, page)
    assert page.error_label.text() == ""
    assert [row[1] for row in _table(page)] == ["ok", "ok", "skipped", "skipped", "ok", "ok", "ok"]
    assert page.overlay_views == (_SPOTS,)


@pytest.mark.gui
@needs_qt
def test_an_extraction_shows_its_summary_and_donor_side_note(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    output = tmp_path / "new.tether"
    # No disabled control without a reason (#898): the button is hidden until there is a project.
    assert page._open_button.isHidden()
    assert page.extract(output) is True
    _wait(qtbot, page)
    assert output.is_file()
    assert not page._open_button.isHidden()
    assert page.last_result.summary.n_molecules == 3
    assert page.result_label.text().startswith("Extracted 3 molecule(s) into new.tether")
    # Twelve flat frames have no bleach event: the check says so, as inconclusive (#1950).
    assert page.donor_side_label.text().startswith(
        "Donor side, inconclusive: not enough bleach events"
    )
    assert page.open_result() == output
    assert page.opened == [output]
    # An existing project is refused, never replaced.
    assert page.extract(output) is True
    _wait(qtbot, page)
    assert page.last_result is None
    assert page._open_button.isHidden()
    assert page.result_label.text().startswith("Extraction failed:")


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("source", list(_REMEDY_OPTIONS))
def test_swapped_halves_are_a_warning_that_names_the_pages_controls(
    page, qtbot, tmp_path, monkeypatch, source
) -> None:
    """The remedy names a control for each source of the split, never the command line (#2503)."""
    from pyqtgraph.Qt import QtWidgets

    import tether.services as services
    from tether.services import ExtractResult

    summary = _swapped_summary(source, output_path=tmp_path / "x.tether")
    monkeypatch.setattr(
        services, "run", lambda _request, **_observers: ExtractResult(summary=summary)
    )
    page.set_movie(tmp_path / "movie.tif")
    if source in ("map-file", "tmap"):
        page.set_registration(
            source, tmp_path / f"beads.{'npz' if source == 'map-file' else source}"
        )
    assert page.extract(tmp_path / "x.tether") is True
    _wait(qtbot, page)
    text = page.donor_side_label.text()
    evidence, remedy = text.split("; ", 1)
    assert evidence == (
        "Warning: 8 of 9 bleach events are consistent with swapped donor and acceptor halves"
    )
    _names_no_command(text)
    for name in _REMEDY_OPTIONS[source]:
        assert ex.OPTION_TEXTS[name].label in remedy
        assert page.option_labels[name].text().startswith(ex.OPTION_TEXTS[name].label)
    if source in ("map-file", "tmap"):
        rows = [label.text() for label in page.widget.findChildren(QtWidgets.QLabel)]
        assert "Registration" in rows and " in Registration " in remedy
        assert page._source_combo.itemText(0) in remedy  # the native fit
        assert ("beads.npz" if source == "map-file" else ".tmap") in remedy
        assert (ex.MAKE_MAP_MENU in remedy) is (source == "map-file")
        # A fit alone does not change **Map file**, so the button that does is named.
        assert ("click Use in extraction" in remedy) is (source == "map-file")
        # This stand-in wrote no project to read the side from, so the line says where to see it.
        assert "set Donor half to the half where the Movie panel of Curate shows" in remedy
        return
    # The values that the remedy gives are values of the form, and they exchange the halves.
    for name in _REMEDY_OPTIONS[source]:
        given = re.search(rf"\b{ex.OPTION_TEXTS[name].label} to ([a-z]+|[\d, ]+\d)", remedy)
        if source != "no layout":
            page.set_field("channel_layout", source)
        page.set_field(name, given[1])
    options = page.review_inputs()[1]
    if source == "no layout":
        assert options.donor_side == "right"
    else:
        assert options.channel_layout == summary.channel_layout.exchanged()


def _spots_movie(donor_xy, acceptor_xy, frame_shape=_SHAPE):
    from types import SimpleNamespace

    xy = (np.asarray(points, dtype=float).reshape(-1, 2) for points in (donor_xy, acceptor_xy))
    donor, acceptor = xy
    return SimpleNamespace(
        movie_id="m", frame_shape=frame_shape, donor_xy=donor, acceptor_xy=acceptor
    )


@pytest.mark.parametrize("source", ["map-file", "tmap"])
@pytest.mark.parametrize(
    ("donor", "acceptor", "half", "given"),
    [
        (_DONOR, _ACCEPTOR, "right", "set Donor half to right. Then"),
        (_ACCEPTOR, _DONOR, "left", "set Donor half to left. Then"),
        # One molecule, whose acceptor is a little to the side in the other half.
        ([[10, 60]], [[10.4, 12]], "top", "to top-bottom and Donor half of the layout to top. "),
        ([[10, 12]], [[9.6, 60]], "bottom", "Channel layout to top-bottom and Donor half of the "),
        # The frame is 96 x 64 px. Two parts on one side of its middle are not its halves, nor
        # are channels that are not apart. Nothing is named then, as for a movie with no spots.
        ([[8, 12]], [[30, 12]], None, "set Channel layout to top-bottom or rectangles instead"),
        ([[60, 12]], [[85, 12]], None, "set Channel layout to top-bottom or rectangles instead"),
        ([[10, 8]], [[10, 24]], None, "If that half has donor spots too, set Channel layout"),
        ([[10, 12], [50, 12]], [[40, 12], [80, 12]], None, "Movie panel of Curate shows the acc"),
        ([], [], None, "set Donor half to the half where the Movie panel of Curate shows the acc"),
    ],
)
def test_the_remedy_beside_a_map_names_the_half_of_its_acceptor(
    monkeypatch, source, donor, acceptor, half, given
) -> None:
    """Donor half is for a native fit, and a map names no option: its spots tell (#2650)."""
    from types import SimpleNamespace

    from tether.services import movies

    found = SimpleNamespace(movies=(_spots_movie(donor, acceptor),))
    monkeypatch.setattr(movies, "read_project_movies", lambda _path: found)
    summary = _swapped_summary(source)
    assert ex.mapped_acceptor_half(summary) == half
    assert ex.mapped_acceptor_half(dataclasses.replace(summary, movie_id="another")) is None
    remedy = ex.swapped_remedy(summary, donor_side="left", map_file="beads.npz", acceptor_half=half)
    assert given in remedy
    _names_no_command(remedy)


def test_a_project_without_the_frame_size_names_no_half(monkeypatch) -> None:
    """The middle of the frame is not known then, so the line says where to look (#2650)."""
    from types import SimpleNamespace

    from tether.services import movies

    movie = _spots_movie(_DONOR, _ACCEPTOR, frame_shape=(0, 0))
    monkeypatch.setattr(
        movies, "read_project_movies", lambda _path: SimpleNamespace(movies=(movie,))
    )
    assert ex.mapped_acceptor_half(_swapped_summary("map-file")) is None


def test_a_native_fit_reads_no_project_for_its_remedy() -> None:
    assert ex.mapped_acceptor_half(_swapped_summary("no layout")) is None


def _start_swapped_run(page, tmp_path, monkeypatch, donor_side="left") -> None:
    """Start a real extraction with a map file, whose donor-side check says "swapped"."""
    from tether.imaging.calibrate import save_map
    from tether.project import extract as core

    options = ExtractOptions(donor_side=donor_side)
    map_path = save_map(
        preview_extraction(_movie_array(), options=options).registration, tmp_path / "beads.npz"
    )
    swapped = DonorSideCheck(verdict="swapped", n_molecules=9, n_consistent=1, n_swapped=8)
    monkeypatch.setattr(core, "_run_donor_side_check", lambda _traces: swapped)
    page.features_box.setChecked(False)
    page.set_registration("map-file", map_path)
    assert page.extract(tmp_path / "x.tether") is True


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("donor_side", ["left", "right"])
def test_following_the_remedy_of_a_map_exchanges_the_halves(
    page, qtbot, tmp_path, monkeypatch, donor_side
) -> None:
    """The side the line gives is the other half (#2650), and no movie opens on this thread.

    A ``.vsi`` movie starts a Java process when it opens, so the window would stand still
    (#2786).
    """
    import threading

    from tether.io import adapters, movie

    opened_on = []
    real_open = adapters.open_movie_source

    def stand_in(path):
        opened_on.append(threading.current_thread())
        return real_open(path)

    for module in (adapters, movie):
        monkeypatch.setattr(module, "open_movie_source", stand_in)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    _wait_summary(qtbot, page)
    _start_swapped_run(page, tmp_path, monkeypatch, donor_side)
    # The chooser can hold another movie when the run ends; the line is about the first one.
    page.set_movie(tmp_path / "missing.tif")
    _wait(qtbot, page)
    other = "right" if donor_side == "left" else "left"
    assert f" and set Donor half to {other}. Then" in page.donor_side_label.text()
    assert opened_on and threading.main_thread() not in opened_on


@pytest.mark.gui
@needs_qt
def test_a_run_does_not_wait_for_a_movie_that_is_still_being_read(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    """The line names the half all the same: the project holds the frame size (#2811)."""
    import threading

    let_go = threading.Event()
    monkeypatch.setattr(ex, "_describe_movie", lambda _movie: let_go.wait(60) and _description())
    try:
        page.set_movie(_write_movie(tmp_path / "movie.tif"))
        _start_swapped_run(page, tmp_path, monkeypatch)
        _wait(qtbot, page)
        assert page.summary_busy
        assert " and set Donor half to right. Then" in page.donor_side_label.text()
    finally:
        let_go.set()


@pytest.mark.gui
@needs_qt
def test_a_movie_replaced_by_one_of_another_size_has_its_half_named(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    """The middle is that of the movie that was extracted, not of the one read first (#2811)."""
    path = tmp_path / "movie.tif"
    wide = np.zeros((_N_FRAMES, _SHAPE[0], 2 * _SHAPE[1]), dtype=">u2")
    tifffile.imwrite(path, wide, photometric="minisblack", byteorder=">")
    page.set_movie(path)
    _wait_summary(qtbot, page)
    assert f"{2 * _SHAPE[1]} × {_SHAPE[0]} px" in page.summary_label.text()
    _write_movie(path)
    _start_swapped_run(page, tmp_path, monkeypatch)
    _wait(qtbot, page)
    # The spots of both channels lie in the left half of the movie that was read first.
    assert " and set Donor half to right. Then" in page.donor_side_label.text()


@pytest.mark.parametrize("source", list(_REMEDY_OPTIONS))
def test_a_movie_of_the_open_project_is_corrected_from_its_menu(source) -> None:
    """There **The halves are swapped…** keeps the labels; the controls are for the next movie."""
    text = ex.swapped_remedy(
        _swapped_summary(source),
        donor_side="left",
        map_file="beads.npz" if source == "map-file" else None,
        added=True,
    )
    first, rest = text.split(" Before the next movie, ")
    assert ex.SWAPPED_HALVES_MENU in first
    assert all(ex.OPTION_TEXTS[name].label in rest for name in _REMEDY_OPTIONS[source])
    assert "extract this movie again" not in text  # that would not carry its labels
    _names_no_command(text)


@pytest.mark.gui
@needs_qt
def test_the_menus_have_the_entries_that_the_remedy_names(section_shell) -> None:
    from pyqtgraph.Qt import QtWidgets

    shell = section_shell("prepare")
    for action, named in (
        (shell._act_make_map, ex.MAKE_MAP_MENU),
        (shell._act_swapped_halves, ex.SWAPPED_HALVES_MENU),
    ):
        menus = [m for m in action.associatedObjects() if isinstance(m, QtWidgets.QMenu)]
        paths = [f"{menu.title()} → {action.text()}".replace("&", "") for menu in menus]
        assert paths == [named]
    # The remedy of a map file also names two controls of the window that the first entry opens.
    remedy = ex.swapped_remedy(
        _swapped_summary("map-file"), donor_side="left", map_file="beads.npz"
    )
    shell._act_make_map.trigger()
    mapping = shell._channel_map.mapping_page
    rows = [label.text() for label in mapping.dialog.findChildren(QtWidgets.QLabel)]
    # The Import dock has controls of the same names, so the window comes first.
    assert "C&hannels" in rows
    assert f"choose {ex.MAKE_MAP_MENU}; in that window, first choose the bead file" in remedy
    assert "then set Channels to the other order, fit again" in remedy
    # It opens with no bead file, and the remedy says so in the words of the window (#2650).
    (bead_file,) = (
        label
        for label in mapping.dialog.findChildren(QtWidgets.QLabel)
        if label.accessibleName() == "Bead file"
    )
    buttons = [
        b.text().replace("&", "") for b in mapping.dialog.findChildren(QtWidgets.QPushButton)
    ]
    assert "Bead file" in rows and "Choose…" in buttons
    assert f"with Choose… if Bead file shows {bead_file.text()}, then" in remedy
    assert f"click {mapping.use_button.text().replace('&', '')}. " in remedy


@pytest.mark.gui
@needs_qt
def test_swapped_halves_are_a_warning_on_the_page(page, qtbot, tmp_path, monkeypatch) -> None:
    import tether.services as services
    from tether.services import ExtractResult

    seen = []

    def fake_run(request, **_observers):
        seen.append(request)
        return ExtractResult(summary=_summary("swapped", output_path=tmp_path / "x.tether"))

    monkeypatch.setattr(services, "run", fake_run)
    page.set_movie(tmp_path / "movie.tif")
    page.set_field("window", "23")
    assert page.extract(tmp_path / "x.tether") is True
    _wait(qtbot, page)
    assert seen[0].window == 23 and seen[0].map_path is None and seen[0].tmap is None
    text = page.donor_side_label.text()
    assert text.startswith("Warning: 8 of 9 bleach events")


@pytest.mark.gui
@needs_qt
def test_one_task_at_a_time(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.preview() is True
    assert page.preview() is False
    assert page.messages[-1].startswith("Preview unavailable")
    _wait(qtbot, page)


@pytest.mark.gui
@needs_qt
@needs_gl
def test_the_real_viewer_shows_the_overlays_as_napari_layers(qtbot, tmp_path) -> None:
    section = ex.ExtractionSection(status=lambda _m: None)
    qtbot.addWidget(section.widget)
    try:
        section.set_movie(_write_movie(tmp_path / "movie.tif"))
        assert section.preview() is True
        _wait(qtbot, section)
        panel = section.panel
        assert panel is not None and panel.n_movies == 2
        overlay = ex.preview_overlays(section.last_preview, _SHAPE, aperture_radius=3.0)
        spots = overlay[_SPOTS]
        np.testing.assert_allclose(panel.donor_layer.data, spots.donor_xy[:, ::-1])
        section._view_combo.setCurrentIndex(1)
        assert panel.active_index == 1
        residuals = overlay[_RESIDUALS]
        np.testing.assert_allclose(panel.acceptor_layer.data, residuals.acceptor_xy[:, ::-1])

        # A preview that is refused, cancelled or failed leaves an empty canvas, not napari's
        # welcome screen with its shortcuts (#2648), and the next preview shows its movie.
        qt_viewer = panel.viewer.window._qt_viewer

        def refused() -> None:
            section.set_field("window", "20")
            assert section.preview() is False
            section.set_field("window", "21")

        def cancelled() -> None:
            assert section.preview() is True
            assert section.cancel_preview() is True

        def failed() -> None:
            section.set_movie(tmp_path / "missing.tif")
            assert section.preview() is True
            _wait(qtbot, section)
            section.set_movie(tmp_path / "movie.tif")

        for ends_without_a_movie in (refused, cancelled, failed):
            ends_without_a_movie()
            assert panel.n_movies == 0, ends_without_a_movie.__name__
            assert qt_viewer._welcome_widget.currentWidget() is qt_viewer.canvas.native
            assert section.preview() is True
            _wait(qtbot, section)
            assert panel.n_movies == 2, ends_without_a_movie.__name__
    finally:
        section.close()


# --- the movie summary, the stage table and the action bar (#1947) -----------------------


def _description(**kwargs):
    from pathlib import Path

    from tether.services.movie_import import MovieDescription

    values = {
        "path": Path("/data/movie.tif"),
        "reader": "TIFF",
        "shape": (1000, 512, 1024),
        "pixel_type": "uint16",
        "frame_time": None,
        "metadata": (),
    }
    return MovieDescription(**{**values, **kwargs})


def test_the_summary_line_names_frames_size_depth_and_frame_time() -> None:
    assert ex.movie_summary(_description()) == (
        "movie.tif: 1000 frames, 1024 × 512 px, 16-bit, frame time not given"
    )
    one_float = _description(shape=(1, 64, 96), pixel_type="float32", frame_time=0.1)
    assert ex.movie_summary(one_float) == (
        "movie.tif: 1 frame, 96 × 64 px, 32-bit float, frame time 0.1 s"
    )
    assert ex.movie_summary(_description(pixel_type="int8")).endswith(
        ", 8-bit signed, frame time not given"
    )


def _wait_summary(qtbot, section) -> str:
    qtbot.waitUntil(lambda: not section.summary_busy, timeout=60_000)
    return section.summary_label.text()


# --- the New project group: the condition name and the frame time (#1951) ------------------


@pytest.mark.gui
@needs_qt
def test_extract_needs_a_condition_name_and_starts_nothing_without_one(page, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.set_condition("   ")
    output = tmp_path / "unnamed.tether"
    assert page.extract(output) is False
    assert not page.busy and not output.exists()
    assert page.error_label.text() == "Not extracted: name the condition under Project first"


@pytest.mark.gui
@needs_qt
def test_the_named_condition_reaches_the_store_and_is_offered_again(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.set_condition("Tbox WT")
    output = tmp_path / "named.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    keys, (condition_id,), report, _record = _stored(output)
    assert keys[condition_id].construct_variant == "Tbox WT"
    assert report.dangling == {}  # not "dangling", "(no condition row)"
    assert "Condition Tbox WT; frame time not given" in page.result_label.text()
    # The name is offered for the next extraction.
    names = [page.condition_combo.itemText(i) for i in range(page.condition_combo.count())]
    assert names == ["Tbox WT"]


@pytest.mark.gui
@needs_qt
def test_a_typed_frame_time_is_stored_from_you_and_said_in_the_result(
    page, qtbot, tmp_path
) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    _wait_summary(qtbot, page)
    assert page.frame_time_field.text() == "" and not page.frame_time_field.isReadOnly()
    assert page.frame_time_origin.text().startswith("Not given: you may leave it empty")
    page.set_frame_time("0.05")
    assert page.frame_time_origin.text() == "From you: recorded as not verified."
    output = tmp_path / "typed.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    *_, record = _stored(output)
    assert (record.frame_time, record.frame_time_origin, record.frame_time_verified) == (
        0.05,
        "user",
        False,
    )
    assert "Condition WT; frame time 0.05 s, from you, not verified" in page.result_label.text()


@pytest.mark.gui
@needs_qt
def test_an_empty_frame_time_is_allowed_and_the_result_says_what_is_missing(
    page, qtbot, tmp_path
) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    _wait_summary(qtbot, page)
    output = tmp_path / "untimed.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    *_, record = _stored(output)
    assert record.frame_time_origin == "unknown"
    assert (
        "frame time not given, so the time axis is in frames and rates in s⁻¹ are not available "
        "until one is given in the Import dock's Open project group"
    ) in page.result_label.text()


@pytest.mark.gui
@needs_qt
def test_a_frame_time_from_the_file_is_shown_with_its_origin_and_kept(
    page, qtbot, tmp_path
) -> None:
    page.set_movie(_write_timed_movie(tmp_path / "movie.tif", 0.1))
    _wait_summary(qtbot, page)
    assert page.frame_time_field.text() == "0.1" and page.frame_time_field.isReadOnly()
    assert page.frame_time_origin.text() == "From the movie's file."
    page.set_frame_time("0.05")  # a value from the file cannot be typed over
    assert page.frame_time_field.text() == "0.1"
    output = tmp_path / "file.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    *_, record = _stored(output)
    assert (record.frame_time_origin, record.frame_time_verified) == ("file", True)
    assert "frame time 0.1 s, from the file" in page.result_label.text()


@pytest.mark.gui
@needs_qt
def test_a_frame_time_typed_in_the_import_dock_fills_the_field(page, qtbot, tmp_path) -> None:
    movie = _write_movie(tmp_path / "movie.tif")
    page.set_movie(movie, frame_time=0.02)
    _wait_summary(qtbot, page)
    assert page.frame_time_field.text() == "0.02"
    assert page.frame_time_origin.text().startswith("From you, typed in the Import dock")
    # A frame time the user typed stays when the same movie's summary is read again.
    page.set_frame_time("0.03")
    page.refresh_summary()
    _wait_summary(qtbot, page)
    assert page.frame_time_field.text() == "0.03"


@pytest.mark.gui
@needs_qt
def test_a_frame_time_from_the_import_dock_is_stored_with_every_digit(
    page, qtbot, tmp_path
) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"), frame_time=0.0123456789)
    _wait_summary(qtbot, page)
    output = tmp_path / "digits.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    *_, record = _stored(output)
    assert (record.frame_time, record.frame_time_origin) == (0.0123456789, "user")


@pytest.mark.gui
@needs_qt
def test_a_frame_time_typed_for_one_movie_is_not_stored_for_the_next(page, qtbot, tmp_path) -> None:
    # Movie B is chosen and extracted before its summary is read: the 0.05 s still in the
    # field was typed for movie A and must not be recorded as B's frame time.
    page.set_movie(_write_movie(tmp_path / "a.tif"))
    _wait_summary(qtbot, page)
    page.set_frame_time("0.05")
    page.set_movie(_write_movie(tmp_path / "b.tif"))
    output = tmp_path / "b.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    *_, record = _stored(output)
    assert record.frame_time_origin == "unknown"
    assert "frame time not given" in page.result_label.text()


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("text", ["abc", "0", "-1", "nan", "inf"])
def test_a_frame_time_that_is_not_seconds_above_zero_is_refused(page, tmp_path, text) -> None:
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.set_frame_time(text)
    output = tmp_path / "refused.tether"
    assert page.extract(output) is False
    assert not output.exists()
    assert page.error_label.text().startswith(
        "Not extracted: the frame time must be a number of seconds above zero, or empty"
    )


@pytest.mark.gui
@needs_qt
def test_a_chosen_movie_shows_its_summary_under_the_chooser(page, qtbot, tmp_path) -> None:
    assert page.summary_label.text() == "No movie chosen yet."
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert _wait_summary(qtbot, page) == (
        f"movie.tif: {_N_FRAMES} frames, {_SHAPE[1]} × {_SHAPE[0]} px, 16-bit, frame time not given"
    )
    page.set_movie("")
    assert page.summary_label.text() == "No movie chosen yet."


@pytest.mark.gui
@needs_qt
def test_an_unreadable_movie_shows_the_refusal_in_the_same_place(page, qtbot, tmp_path) -> None:
    page.set_movie(tmp_path / "missing.tif")
    text = _wait_summary(qtbot, page)
    assert text.startswith("Cannot read this movie: missing.tif:")
    not_a_movie = tmp_path / "notes.tif"
    not_a_movie.write_text("not a movie")
    page.set_movie(not_a_movie)
    assert _wait_summary(qtbot, page).startswith("Cannot read this movie: notes.tif:")


@pytest.mark.gui
@needs_qt
def test_the_summary_is_of_the_movie_the_chooser_holds(page, qtbot, tmp_path) -> None:
    page.set_movie(tmp_path / "missing.tif")
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert _wait_summary(qtbot, page).startswith("movie.tif: ")
    # Typing reads the movie once the text settles.
    page._movie_field.setText(str(tmp_path / "other.tif"))
    qtbot.waitUntil(
        lambda: page.summary_label.text().startswith("Cannot read this movie: other.tif:"),
        timeout=60_000,
    )


@pytest.mark.gui
@needs_qt
def test_a_change_of_movie_drops_the_summary_reads_that_have_not_started(
    page, qtbot, monkeypatch
) -> None:
    # A slow reader (#2022): each read holds the one worker until the test lets it go.
    import threading
    from pathlib import Path

    started: list[str] = []
    let_go = threading.Semaphore(0)

    def slow_read(movie: str):
        started.append(movie)
        let_go.acquire(timeout=30)
        return _description(path=Path(movie))

    monkeypatch.setattr(ex, "_describe_movie", slow_read)
    try:
        page.set_movie("first.tif")
        qtbot.waitUntil(lambda: started == ["first.tif"], timeout=60_000)
        for name in ("second.tif", "third.tif", "fourth.tif"):
            page.set_movie(name)
        # The end of the running read lets the worker take the next one.
        let_go.release()
        qtbot.waitUntil(lambda: len(started) > 1, timeout=60_000)
        assert started == ["first.tif", "fourth.tif"]
        assert page.summary_label.text() == "Reading fourth.tif…"
        let_go.release()
        assert _wait_summary(qtbot, page).startswith("fourth.tif: ")
        assert started == ["first.tif", "fourth.tif"]
    finally:
        let_go.release(4)  # a failed check leaves no read waiting on the worker


@pytest.mark.gui
@needs_qt
def test_no_stage_says_an_earlier_stage_did_not_finish_before_a_run(page, qtbot, tmp_path) -> None:
    def details() -> set[str]:
        return {detail for _n, _o, detail in _table(page)}

    assert "an earlier stage did not finish" not in details()
    # A preview refused before it starts is no run either.
    page.set_movie("")
    assert page.preview() is False
    assert _table(page) == [(name, ex.NOT_RUN_YET, "") for name in STAGES]
    # After a run that stopped, the stages after the failed one do wait on it.
    page.set_movie(_write_movie(tmp_path / "blank.tif", spots=False))
    assert page.preview() is True
    _wait(qtbot, page)
    assert "an earlier stage did not finish" in details()


@pytest.mark.gui
@needs_qt
def test_the_stage_table_shows_every_stage_without_a_scroll_bar(page, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    page.widget.resize(1366, 768)
    page.widget.show()
    qtbot.waitExposed(page.widget)
    table = page.stage_table
    off = QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert table.verticalScrollBarPolicy() == off
    assert table.rowCount() == len(STAGES)
    rows = sum(table.rowHeight(row) for row in range(table.rowCount()))
    assert table.viewport().height() >= rows
    assert table.verticalScrollBar().maximum() == 0


#: The width of a page whose left column is at its narrowest, in px.
_NARROW = 700


def _show_narrow(section) -> None:
    """Show the page alone, at its narrowest and in the theme of the application."""
    from tether.gui import theme

    theme.install()
    section.widget.show()
    _resize_page(section, _NARROW)


def _resize_page(section, width: int) -> None:
    from pyqtgraph.Qt import QtWidgets

    section.widget.resize(width, 900)
    # The page, its splitter, the groups and their forms lay out in turn, each on an event that
    # the one before it posts. A round with nothing to do takes no time.
    for _ in range(30):
        QtWidgets.QApplication.processEvents()


def _column(section):
    """The left column of the page: Movie, New project and Options."""
    from pyqtgraph.Qt import QtWidgets

    column = section.summary_label
    while not isinstance(column.parentWidget(), QtWidgets.QSplitter):
        column = column.parentWidget()
    return column


def _cut_texts(section, within=None) -> list[str]:
    """Each text of ``within``, or of the left column, that is lower than its lines need."""
    from pyqtgraph.Qt import QtWidgets

    return [
        f"{label.text()!r}: {label.height()} of {label.heightForWidth(label.width())} px"
        for label in (within or _column(section)).findChildren(QtWidgets.QLabel)
        if label.isVisibleTo(section.widget)
        and label.wordWrap()
        and label.height() < label.heightForWidth(label.width())
    ]


@pytest.mark.gui
@needs_qt
def test_no_text_of_the_left_column_is_cut_after_a_change_of_width_or_movie(
    page, qtbot, tmp_path
) -> None:
    """The line under **Movie** kept the height of one line in a column made narrow (#2479)."""
    first, second = (f"{name} movie of the left column in a narrow window.tif" for name in "ab")
    _show_narrow(page)
    page.set_movie(_write_movie(tmp_path / first))
    text, line = _wait_summary(qtbot, page), page.summary_label
    # Wide enough for the line on the movie in any font.
    wide = _NARROW + 4 * line.fontMetrics().horizontalAdvance(text)
    for width in (_NARROW, wide, _NARROW, wide, _NARROW + 60, _NARROW):
        _resize_page(page, width)
        assert _cut_texts(page) == [], f"in a page {width} px wide"
        lines = line.heightForWidth(line.width()) / line.fontMetrics().lineSpacing()
        assert (lines < 1.5) == (width == wide)  # one line in the wide page, more in the others
    page.set_movie(_write_movie(tmp_path / second))
    assert _wait_summary(qtbot, page).startswith(second)
    _resize_page(page, _NARROW)
    assert _cut_texts(page) == []


class _TallPanel(_FakePanel):
    """A fake viewer that asks for the height it has, as napari's window can."""

    def __init__(self) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        class Window(QtWidgets.QWidget):
            def sizeHint(self) -> QtCore.QSize:  # noqa: N802 - the Qt name
                return QtCore.QSize(345, max(533, self.height()))

            def resizeEvent(self, _event) -> None:  # noqa: N802 - the Qt name
                self.updateGeometry()

        super().__init__()
        self.qt_window = Window()


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("below", [False, True])
def test_every_text_of_the_preview_result_is_whole_at_every_width(
    page, qtbot, tmp_path, monkeypatch, below
) -> None:
    """The splitter told the page no height for wrapped texts, so the group was cut (#2318)."""
    from pyqtgraph.Qt import QtWidgets

    page._panel_factory = _TallPanel
    if below:  # the over-gate text and the extraction result show below the group
        _over_gate(monkeypatch)
    _show_narrow(page)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    if below:
        assert page.extract(tmp_path / "new.tether") is True
        _wait(qtbot, page)
    assert page.preview() is True
    _wait(qtbot, page)
    assert page.over_gate_box.isVisible() == page.extract_box.isVisible() == below
    group = page.result_box
    texts = [label for label in group.findChildren(QtWidgets.QLabel) if label.wordWrap()]
    assert len(texts) == 8  # five counts, two halves and the note on the halves
    form = group.layout()
    beside = {text: form.labelForField(text) for text in texts[:-1]}
    # Wide enough for the longest text to take one line in any font.
    line = max(text.fontMetrics().horizontalAdvance(text.text()) for text in texts)
    wide = _NARROW + 3 * line
    column = page.stage_table.parentWidget()
    heights = {}
    for width in (_NARROW, wide, _NARROW, _NARROW + 300, wide, _NARROW + 300, _NARROW):
        _resize_page(page, width)
        assert _cut_texts(page, column) == [], f"in a page {width} px wide"
        lines = [text.height() / text.fontMetrics().lineSpacing() for text in texts]
        under = [text for text, label in beside.items() if text.y() > label.geometry().bottom()]
        if width == wide:
            assert max(lines) < 2  # no text is given a second line that it does not need
            assert under == []
        if width == _NARROW:
            assert max(lines) > 2 and under  # a long label has its text under it
        # No text is a strip of a word or two beside its label, which made the group very high.
        for text in texts:
            assert text.width() >= 30 * text.fontMetrics().averageCharWidth()
        assert group.height() <= group.heightForWidth(group.width())
        # The page is as high as before at the same width: the viewer does not make it grow.
        assert heights.setdefault(width, column.height()) == column.height()
    # A second preview, with the group on show already, gives a group of the same size.
    first = (group.size(), group.minimumWidth())
    assert page.preview() is True
    _wait(qtbot, page)
    _resize_page(page, _NARROW)
    assert (group.size(), group.minimumWidth()) == first and _cut_texts(page, column) == []


@pytest.mark.gui
@needs_qt
def test_the_height_of_the_stages_view_is_its_own(page, qtbot, tmp_path) -> None:
    """The apertures view is no higher for the texts of Stages, which are whole again after it."""
    _show_narrow(page)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.show_view(1)
    _resize_page(page, _NARROW)
    before = page.apertures.widget.height()
    assert page.preview() is True  # its texts come while the other view is on show
    _wait(qtbot, page)
    _resize_page(page, _NARROW)
    column = page.stage_table.parentWidget()
    assert column.minimumHeight() == 0 and page.apertures.widget.height() == before
    page.show_view(0)
    _resize_page(page, _NARROW)
    whole = column.height()
    assert _cut_texts(page, column) == [] and whole > before
    page.show_view(1)
    _resize_page(page, _NARROW)
    assert page.apertures.widget.height() == before
    page.show_view(0)
    _resize_page(page, _NARROW)
    assert _cut_texts(page, column) == [] and column.height() == whole
    # Out of view as a whole, the page keeps its height, and so the place it is scrolled to.
    page.widget.hide()
    _resize_page(page, _NARROW)
    assert column.minimumHeight() == whole


@pytest.mark.gui
@needs_qt
def test_the_left_column_comes_to_rest_after_a_change_of_width(page) -> None:
    """The forms lay out again at a new size, once: a layout that asks for the next never ends."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    class Requests(QtCore.QObject):
        seen = 0

        def eventFilter(self, _watched, event) -> bool:  # noqa: N802 - the Qt name
            self.seen += event.type() == QtCore.QEvent.Type.LayoutRequest
            return False

    requests, app = Requests(), QtWidgets.QApplication.instance()
    _show_narrow(page)
    _resize_page(page, _NARROW + 500)
    app.installEventFilter(requests)
    try:
        for _ in range(50):
            requests.seen = 0
            app.processEvents()
            if not requests.seen:
                break
    finally:
        app.removeEventFilter(requests)
    assert not requests.seen


def _cut_fields(section) -> list[str]:
    """Each text field of Options on show with no room for its first text or a short number."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    cut = []
    for name, field in section.fields.items():
        if not isinstance(field, QtWidgets.QLineEdit) or not field.isVisibleTo(section.widget):
            continue
        option = QtWidgets.QStyleOptionFrame()
        field.initStyleOption(option)
        contents = QtWidgets.QStyle.SubElement.SE_LineEditContents
        margins = field.textMargins()
        # Qt keeps 2 px free at each end of the text.
        room = field.style().subElementRect(contents, option, field).width()
        room -= margins.left() + margins.right() + 4
        texts = (sp.default_texts()[name], field.placeholderText(), "0.98")
        needed = max(map(field.fontMetrics().horizontalAdvance, texts))
        if room < needed:
            cut.append(f"{name}: room for {room} of {needed} px")
        view = field.parentWidget()
        while not isinstance(view.parentWidget(), QtWidgets.QScrollArea):
            view = view.parentWidget()
        end = field.mapTo(view, QtCore.QPoint(field.width(), 0)).x()
        if end > view.width():
            cut.append(f"{name}: ends {end - view.width()} px past the side of the column")
    return cut


def _indented_fields(section) -> list[str]:
    """Each field that starts right of the label over it, in a group with no field beside one."""
    groups: dict[object, list[tuple[str, int, bool]]] = {}
    for name in section.shown_options():
        field, label = section.fields[name], section.option_labels[name]
        under = field.y() > label.geometry().bottom()
        groups.setdefault(field.parentWidget(), []).append((name, field.x() - label.x(), under))
    return [
        f"{name}: {indent} px"
        for rows in groups.values()
        if all(under for _name, _indent, under in rows)
        for name, indent, _under in rows
        if indent
    ]


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("level", ["simple", "expert"])
def test_every_option_field_shows_its_text_at_every_width(page, level) -> None:
    """The threshold field had room for "…" alone just before it moved under its label (#2479)."""
    _show_narrow(page)
    page.set_detail_level(level)
    field, label = page.fields["detection_threshold"], page.option_labels["detection_threshold"]
    width, beside_since = _NARROW, None
    while beside_since is None or width < beside_since + 200:
        _resize_page(page, width)
        assert _cut_fields(page) == [], f"in a page {width} px wide"
        assert _indented_fields(page) == [], f"in a page {width} px wide"
        assert _cut_texts(page) == [], f"in a page {width} px wide"
        beside = field.y() < label.geometry().bottom()
        if width == _NARROW:
            assert not beside  # so the steps go through the width where the field moves
        if beside and beside_since is None:
            beside_since = width
        width += 10
        assert width < 6000, "the threshold field never moved beside its label"


def _input_writers(section) -> dict[str, list[str]]:
    """Which input widgets of the page change each setting, found by changing each one.

    A setting is a profile field of the form, the movie, the registration source or its
    file. Each line edit, combo box, spin box and check box of the page is changed in turn,
    and every setting whose value moved names it; the widget is then set back.
    """
    from pyqtgraph.Qt import QtWidgets

    def settings() -> dict[str, str]:
        return {
            **section.form_texts(),
            "movie": section._movie_field.text(),
            "registration": str(section._source_combo.currentData()),
            "registration file": section._source_field.text(),
            "frame time": section.frame_time_field.text(),
        }

    writers: dict[str, list[str]] = {}
    widget_types = (
        QtWidgets.QLineEdit,
        QtWidgets.QComboBox,
        QtWidgets.QAbstractSpinBox,
        QtWidgets.QCheckBox,
    )
    found = [w for kind in widget_types for w in section.widget.findChildren(kind)]
    for index, widget in enumerate(found):
        if isinstance(widget, QtWidgets.QLineEdit) and isinstance(
            widget.parent(), (QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox)
        ):
            continue  # the editor inside a combo or spin box is that widget
        name = f"{type(widget).__name__} {widget.accessibleName() or index}"
        before = settings()
        if isinstance(widget, QtWidgets.QLineEdit):
            old = widget.text()
            widget.setText(old + "7")
            widget.editingFinished.emit()
            restore = lambda w=widget, v=old: w.setText(v)  # noqa: E731
        elif isinstance(widget, QtWidgets.QComboBox):
            if widget.count() < 2:
                continue
            old = widget.currentIndex()
            widget.setCurrentIndex((old + 1) % widget.count())
            restore = lambda w=widget, v=old: w.setCurrentIndex(v)  # noqa: E731
        elif isinstance(widget, QtWidgets.QAbstractSpinBox):
            widget.stepUp()
            restore = widget.stepDown
        else:
            widget.toggle()
            restore = widget.toggle
        after = settings()
        restore()
        for key in before:
            if before[key] != after[key]:
                writers.setdefault(key, []).append(name)
    return writers


@pytest.mark.gui
@needs_qt
def test_the_page_has_one_control_per_setting(page) -> None:
    writers = _input_writers(page)
    expected = {spec.name for spec in sp.FORM_FIELDS} | {
        "movie",
        "registration",
        "registration file",
        "frame time",
    }
    assert set(writers) == expected
    shared = {key: names for key, names in writers.items() if len(names) != 1}
    assert shared == {}


@pytest.mark.gui
@needs_qt
def test_a_second_control_of_a_setting_fails_the_check(page) -> None:
    from pyqtgraph.Qt import QtWidgets

    # A second widget that writes the window field, as a duplicate row would.
    twin = QtWidgets.QLineEdit(page.widget)
    twin.setAccessibleName("window twin")
    twin.textChanged.connect(lambda text: page.set_field("window", text))
    writers = _input_writers(page)
    assert len(writers["window"]) == 2


# --- labels, units, groups and the Simple and Expert levels (#1946) ---------------------

#: The numeric options with no unit: plain factors.
_UNITLESS_NUMBERS = {"prealign_upsample"}


def test_every_profile_field_has_a_label_a_unit_and_a_tooltip() -> None:
    """A field of the extraction profile with no words fails here, so it cannot miss the form."""
    from tether.services.profile import ExtractionFields

    names = [f.name for f in dataclasses.fields(ExtractionFields)]
    assert set(ex.OPTION_TEXTS) == set(names)
    kinds = {spec.name: spec.kind for spec in sp.FORM_FIELDS}
    for name in names:
        words = ex.OPTION_TEXTS[name]
        assert words.label and words.label[0].isupper(), name
        assert words.tip.endswith("."), name
        assert words.group in ex.OPTION_GROUPS, name
        # A number has its unit, unless it is a plain factor; a choice has none.
        numeric = kinds[name] != "choice" and name not in _UNITLESS_NUMBERS
        assert bool(words.unit) is numeric, name
        tooltip = ex.option_tooltip(name)
        assert tooltip.startswith(words.tip) and f"Code name: {name}." in tooltip
    labels = [words.label for words in ex.OPTION_TEXTS.values()]
    assert len(set(labels)) == len(labels)  # no two options share a label


def test_the_options_are_in_the_five_groups_of_the_issue() -> None:
    assert ex.OPTION_GROUPS == (
        "Channels",
        "Detection",
        "Registration",
        "Colocalization",
        "Apertures and background",
    )
    used = {words.group for words in ex.OPTION_TEXTS.values()}
    assert used == set(ex.OPTION_GROUPS)
    assert set(ex.OPTION_TEXTS) >= ex.BASIC_OPTIONS


def test_the_label_gives_the_unit_and_at_expert_the_code_name() -> None:
    assert ex.option_label("rms_gate") == "Registration gate (px)"
    assert ex.option_label("rms_gate", expert=True) == "Registration gate (px) · rms_gate"
    assert ex.option_label("colocalization") == "Colocalization rule"
    assert ex.option_label("window", changed=True) == f"{ex.CHANGED_MARK}Aperture window (px)"
    assert ex.option_tooltip("window", "21").endswith("Changed from its default, 21.")
    assert ex.option_tooltip("detection_mode", "").endswith("Changed from its default, none.")


_HALVES_ONLY = {"donor_side", "channel_layout_donor_rect", "channel_layout_acceptor_rect"}


@pytest.mark.parametrize(
    ("layout", "unused"),
    [
        ("", {"channel_layout_donor", "channel_layout_donor_rect", "channel_layout_acceptor_rect"}),
        ("side-by-side", _HALVES_ONLY),
        ("top-bottom", _HALVES_ONLY),
        ("rectangles", {"donor_side", "channel_layout_donor"}),
    ],
)
def test_each_layout_leaves_out_the_options_it_does_not_use(layout, unused) -> None:
    found = ex.unused_options(layout)
    assert set(found) == unused
    text = ex.unused_text(found)
    assert all(f"{ex.OPTION_TEXTS[name].label}: " in text for name in unused)


def test_an_option_the_layout_does_not_use_reads_as_its_default_and_runs() -> None:
    """The core refuses a donor_side beside a layout; the form reads it at its default."""
    texts = sp.default_texts() | {
        "donor_side": "right",
        "channel_layout": "top-bottom",
        "channel_layout_donor": "bottom",
    }
    with pytest.raises(RequestError, match="donor_side applies only"):
        sp.profile_from_texts(texts).extract_options()
    for name in ex.unused_options(texts["channel_layout"]):
        texts[name] = sp.default_texts()[name]
    options = sp.profile_from_texts(texts).extract_options()
    assert options.channel_layout.kind == "top-bottom"
    assert options.channel_layout.donor == "bottom"


def _shown_rows(section) -> list[str]:
    """The options whose label and input the page shows, in form order."""
    page = section.widget
    return [
        name
        for name, widget in section.fields.items()
        if widget.isVisibleTo(page) and section.option_labels[name].isVisibleTo(page)
    ]


@pytest.mark.gui
@needs_qt
def test_simple_shows_the_basic_options_and_one_line_on_the_others(page) -> None:
    assert page.detail_level == "simple"
    shown = ["donor_side", "channel_layout", "detection_mode", "detection_threshold"]
    shown.append("colocalization")
    assert page.shown_options() == shown
    assert _shown_rows(page) == shown
    assert page.others_label.text() == ex.OTHERS_AT_DEFAULTS
    assert page.others_label.isVisibleTo(page.widget)
    # A group with none of the basic options is not shown at all.
    boxes = {box.title(): box for box in page.widget.findChildren(type(page.result_box))}
    assert not boxes["Registration"].isVisibleTo(page.widget)
    assert not boxes["Apertures and background"].isVisibleTo(page.widget)
    assert boxes["Channels"].isVisibleTo(page.widget)
    # Each row's label is its plain words and unit, with no code name at Simple.
    assert page.option_labels["detection_threshold"].text() == (
        "Detection threshold (fraction of the maximum)"
    )
    assert page.fields["donor_side"].toolTip() == ex.option_tooltip("donor_side")


@pytest.mark.gui
@needs_qt
def test_expert_shows_every_option_with_its_code_name(page) -> None:
    page.set_detail_level("expert")
    unused = ex.unused_options("")
    every = [spec.name for spec in sp.FORM_FIELDS if spec.name not in unused]
    assert page.shown_options() == every
    assert _shown_rows(page) == every
    for name in every:
        assert page.option_labels[name].text().endswith(f" · {name}")
    assert page.others_label.text() == ""
    assert not page.others_label.isVisibleTo(page.widget)
    with pytest.raises(ValueError, match="detail level"):
        page.set_detail_level("full")


@pytest.mark.gui
@needs_qt
def test_both_levels_run_the_same_full_profile(page, tmp_path) -> None:
    page.set_movie(tmp_path / "movie.tif")
    page.set_field("window", "23")
    page.set_field("rms_gate", "0.8")
    page.set_field("colocalization", "donor-anchored")
    simple = page.review_inputs()
    # The two hidden options that differ are counted on the line, not dropped.
    assert page.others_label.text().startswith("2 other options not at their default.")
    page.set_detail_level("expert")
    expert = page.review_inputs()
    assert simple is not None and expert is not None
    assert simple[1] == expert[1]
    assert (simple[1].window, simple[1].rms_gate) == (23, 0.8)
    page.set_detail_level("simple")
    page.set_field("rms_gate", sp.default_texts()["rms_gate"])
    assert page.others_label.text().startswith("1 other option not at its default.")


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("level", ["simple", "expert"])
def test_the_layout_decides_which_donor_options_are_offered(page, tmp_path, level) -> None:
    page.set_detail_level(level)
    page.set_movie(tmp_path / "movie.tif")
    # As the Import dock sends a top/bottom layout: donor_side is not offered.
    page.set_field("donor_side", "right")
    page.set_field("channel_layout", "top-bottom")
    page.set_field("channel_layout_donor", "bottom")
    shown = _shown_rows(page)
    assert "donor_side" not in shown and "channel_layout_donor" in shown
    assert "Donor half: the channel layout names the donor." in page.unused_label.text()
    assert page.unused_label.isVisibleTo(page.widget)
    inputs = page.review_inputs()
    assert inputs is not None, page.error_label.text()
    assert inputs[1].donor_side == "left" and inputs[1].channel_layout.donor == "bottom"
    # Side by side: the two rectangles are not offered.
    page.set_field("channel_layout", "side-by-side")
    page.set_field("channel_layout_donor", "right")
    shown = _shown_rows(page)
    assert not {"donor_side", *ex._RECTS} & set(shown)
    assert "channel_layout_donor" in shown
    # Rectangles: neither donor half is.
    page.set_field("channel_layout", "rectangles")
    shown = _shown_rows(page)
    assert {"donor_side", "channel_layout_donor"}.isdisjoint(shown)
    assert set(ex._RECTS) <= set(shown)
    # No layout: donor_side names the donor half, and nothing else of the layout is used.
    page.set_field("channel_layout", "")
    shown = _shown_rows(page)
    assert "donor_side" in shown
    assert {"channel_layout_donor", *ex._RECTS}.isdisjoint(shown)


@pytest.mark.gui
@needs_qt
def test_reset_restores_the_defaults_and_a_changed_option_is_marked(page) -> None:
    defaults = sp.default_texts()
    page.set_detail_level("expert")
    assert page.changed_options() == []
    page.set_field("window", "23")
    page.set_field("detection_mode", "intensity")
    assert page.changed_options() == ["detection_mode", "window"]
    label = page.option_labels["window"]
    assert label.text().startswith(ex.CHANGED_MARK)
    assert "Changed from its default, 21." in page.fields["window"].toolTip()
    assert not page.option_labels["rms_gate"].text().startswith(ex.CHANGED_MARK)
    page.reset_button.click()
    assert page.form_texts() == defaults
    assert page.changed_options() == []
    assert not label.text().startswith(ex.CHANGED_MARK)
    assert page.messages[-1] == "Extraction options reset to their defaults"


@pytest.mark.gui
@needs_qt
def test_a_reset_of_numbers_only_tells_the_aperture_view_once(page, monkeypatch) -> None:
    """A line edit set by the reset emits no editingFinished; the view is told anyway."""
    told: list[None] = []
    monkeypatch.setattr(page.apertures, "inputs_changed", lambda: told.append(None))
    page.set_field("disk_radius", "5")
    page.set_field("bg_window", "11")
    page.reset_button.click()
    assert page.form_texts() == sp.default_texts()
    assert len(told) == 1


@pytest.mark.gui
@needs_qt
def test_the_page_follows_the_shells_detail_level(section_shell) -> None:
    shell = section_shell("prepare", project=False)
    page = shell.extraction
    assert page.detail_level == shell.detail_level == "simple"
    shell.set_detail_level("expert")
    assert page.detail_level == "expert"
    assert "rms_gate" in page.shown_options()
    shell.set_detail_level("simple")
    assert "rms_gate" not in page.shown_options()


def test_the_parameter_reference_lists_each_label_and_the_guide_links_it() -> None:
    """One page lists the options (#603); ``test_docs_parameter_defaults`` pins each row of it."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    reference = (root / "docs" / "reference" / "parameters.md").read_text(encoding="utf-8")
    for name, words in ex.OPTION_TEXTS.items():
        assert f"**{words.label}**" in reference, name
    text = (root / ex.DONOR_SIDE_GUIDE).read_text(encoding="utf-8")
    assert "(../reference/parameters.md#detection-and-extraction)" in text
    assert ex.OTHERS_AT_DEFAULTS.split(".")[0] in " ".join(text.split())


def _in_view(widget, window) -> bool:
    """Whether ``widget`` shows whole inside ``window``, with no scrolling of an ancestor."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    if not widget.isVisible() or widget.visibleRegion().isEmpty():
        return False
    top_left = widget.mapTo(window, QtCore.QPoint(0, 0))
    if not window.rect().contains(QtCore.QRect(top_left, widget.size())):
        return False
    parent = widget.parentWidget()
    while parent is not None and parent is not window:
        if isinstance(parent, QtWidgets.QAbstractScrollArea):
            return False
        parent = parent.parentWidget()
    return True


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080)])
def test_preview_and_extract_stay_in_view_before_and_after_a_run(
    section_shell, qtbot, tmp_path, monkeypatch, size
) -> None:
    import tether.services as services
    from tether.services import ExtractResult

    shell = section_shell("prepare", project=False)
    window = shell.window
    window.resize(*size)
    window.show()
    qtbot.waitExposed(window)
    assert (window.width(), window.height()) == size
    page = shell.extraction
    # The fake viewer stands in for napari, so the test needs no OpenGL (see the module note).
    monkeypatch.setattr(page, "_panel_factory", _FakePanel)
    buttons = (page._preview_button, page._extract_button)
    assert all(_in_view(button, window) for button in buttons)

    # After a preview and an extraction, with the result lines and Open the new project.
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.preview() is True
    _wait(qtbot, page)
    assert isinstance(page.panel, _FakePanel)
    monkeypatch.setattr(
        services,
        "run",
        lambda _request, **_observers: ExtractResult(
            summary=_summary("swapped", output_path=tmp_path / "x.tether")
        ),
    )
    page.set_condition("WT")
    assert page.extract(tmp_path / "x.tether") is True
    _wait(qtbot, page)
    assert not page._open_button.isHidden() and page.donor_side_label.text()
    qtbot.wait(50)
    assert all(_in_view(button, window) for button in buttons)
    assert page._preview_button.parentWidget() is page.action_bar


# --- the page in the shell ---------------------------------------------------------------


@pytest.mark.gui
@needs_qt
def test_the_page_is_the_prepare_section_of_the_shell(section_shell) -> None:
    shell = section_shell("prepare")
    assert shell.section_page("prepare") is shell.extraction.widget
    assert shell.sections.may_write("prepare")
    assert shell.extraction.busy is False
    # The page scrolls inside itself, so it does not raise the window's minimum size.
    assert shell.section_page("prepare").minimumSizeHint().width() < 200


# --- every container extraction reads (#1415) -------------------------------------------


def _write_nd2(path):
    from _nd2_synth import write_nd2

    return write_nd2(path, _movie_array().astype(np.uint16))


def test_the_preview_reads_an_nd2_movie_through_the_extraction_reader(tmp_path) -> None:
    movie, preview = sp.run_preview(_write_nd2(tmp_path / "movie.nd2"), ExtractOptions())
    try:
        assert movie.container == "ND2"
        assert preview.completed
        assert movie.shape == (_N_FRAMES, *_SHAPE)
        # The frames are the ones the TIFF of the same movie gives.
        np.testing.assert_array_equal(movie.read_frames(0, _N_FRAMES), _movie_array())
        assert movie.metadata.frame_time.origin == "file"
    finally:
        movie.close()
    assert movie.closed
    with pytest.raises(ValueError, match="closed"):
        movie.read_frames(0, 1)
    movie.close()  # idempotent
    # A closed handle that is kept holds no reference to the frames, so the temporary
    # copy can go as soon as the viewer lets go of it.
    assert not any(isinstance(v, np.ndarray) for v in vars(movie).values())
    assert movie.shape == (_N_FRAMES, *_SHAPE)  # what it says about itself stays


def test_a_tiff_preview_movie_is_a_movie_source_of_the_readers_memory_map(tmp_path) -> None:
    from tether.io.adapters import MovieSource

    movie, _preview = sp.run_preview(_write_movie(tmp_path / "movie.tif"), ExtractOptions())
    with movie as source:
        assert isinstance(source, MovieSource)
        assert source.container == "TIFF"
        assert source.path == tmp_path / "movie.tif"
        assert source.n_frames == _N_FRAMES
        assert source.pixel_type == ">u2"
        assert isinstance(source.data, np.memmap)
        # A TIFF written without a frame time or a resolution gives neither.
        assert source.metadata.frame_time.origin == "unknown"
        assert source.metadata.pixel_size.origin == "unknown"
        with pytest.raises(IndexError, match="out of range"):
            source.read_frames(0, _N_FRAMES + 1)
    assert movie.closed


def test_the_movie_filter_lists_every_extracted_container() -> None:
    from tether.io.adapters import registered_adapters
    from tether.io.movie import EXTRACTED_CONTAINERS

    patterns = ex.movie_filter().split(";;")[0]
    for adapter in registered_adapters():
        if adapter.name in EXTRACTED_CONTAINERS:
            for suffix in adapter.extensions:
                assert f"*{suffix}" in patterns, adapter.name
    assert ex.movie_filter().endswith(";;All files (*)")


@pytest.mark.gui
@needs_qt
def test_an_nd2_preview_fills_the_stages_and_the_two_overlays(page, qtbot, tmp_path) -> None:
    page.set_movie(_write_nd2(tmp_path / "movie.nd2"))
    assert page.preview() is True
    _wait(qtbot, page)
    assert page.error_label.text() == ""
    assert [row[:2] for row in _table(page)] == [(name, "ok") for name in STAGES]
    assert page.overlay_views == (_SPOTS, _RESIDUALS)
    (panel,) = page.panels
    assert all(reader.container == "ND2" for reader, _o, _n in panel.movies)


@pytest.mark.gui
@needs_qt
def test_a_refused_container_says_the_same_on_preview_and_extract(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.io import adapters
    from tether.io.adapters import MovieAdapter

    def _open(path):
        raise AssertionError("an unlisted reader must not be opened")

    fake = MovieAdapter("Fake", (".fake",), lambda head: head[:4] == b"FAKE", _open)
    real = adapters.registered_adapters()
    monkeypatch.setattr(adapters, "registered_adapters", lambda: (*real, fake))
    path = tmp_path / "movie.fake"
    path.write_bytes(b"FAKE" + b"\x00" * 32)
    page.set_movie(path)
    assert page.preview() is True
    _wait(qtbot, page)
    preview_text = page.error_label.text()
    assert preview_text.startswith("Preview failed: ")
    assert "extraction does not read Fake" in preview_text
    assert "Traceback" not in preview_text
    assert page.extract(tmp_path / "new.tether") is True
    _wait(qtbot, page)
    extract_text = page.result_label.text()
    assert extract_text.startswith("Extraction failed: ")
    assert preview_text.removeprefix("Preview failed: ") == extract_text.removeprefix(
        "Extraction failed: "
    )


@pytest.mark.gui
@needs_qt
def test_the_movie_on_show_is_closed_when_the_page_lets_it_go(qtbot, tmp_path) -> None:
    panels: list[_FakePanel] = []
    section = ex.ExtractionSection(
        status=lambda _m: None, panel_factory=lambda: panels.append(_FakePanel()) or panels[-1]
    )
    qtbot.addWidget(section.widget)

    def shown():
        section.set_movie(_write_nd2(tmp_path / "movie.nd2"))
        assert section.preview() is True
        _wait(qtbot, section)
        (movie,) = {id(r): r for r, _o, _n in panels[0].movies}.values()
        assert not movie.closed
        return movie

    try:
        # Another preview closes the movie of the last one.
        first = shown()
        second = shown()
        assert first.closed and not second.closed
        # A cleared preview (refused before it starts) closes it.
        section.set_movie("")
        assert section.preview() is False
        assert second.closed
        # Closing the page closes it.
        third = shown()
        frames = weakref.ref(third.data)
    finally:
        section.close()
    assert third.closed
    # Nothing the page keeps (the preview's stages included) still holds the frames, so
    # the temporary copy goes with them.
    assert section.last_preview is None
    gc.collect()
    assert frames() is None


# --- the pages the tests let go (#1650) --------------------------------------------------

# Three pages, let go as a test lets its page go (closed, its widget closed and deleted
# later), then the collection this file runs between tests, then the cyclic collector run on
# a worker thread while the main thread runs its event loop, as a preview's worker does.
_PAGES_LET_GO = """
import gc, sys, threading, time
sys.path.insert(0, sys.argv[1])
from PySide6 import QtCore, QtWidgets
app = QtWidgets.QApplication([])
gc.disable()
import test_gui_extraction as t
for _ in range(3):
    section = t.ex.ExtractionSection(status=lambda _m: None, panel_factory=t._FakePanel)
    widget = section.widget
    section.close()
    widget.close()
    widget.deleteLater()
    del section, widget
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete.value)
t._collect_on_this_thread()
done, freed = threading.Event(), []
def worker():
    freed.append(gc.collect())
    done.set()
threading.Thread(target=worker, daemon=True).start()
start = time.monotonic()
while not done.is_set() and time.monotonic() - start < 30:
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(1, loop.quit)
    loop.exec()
print("worker freed", freed)
"""


@pytest.mark.gui
@needs_qt
def test_no_page_a_test_let_go_is_freed_on_a_worker_thread() -> None:
    import subprocess
    import sys
    from pathlib import Path

    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    result = subprocess.run(
        [sys.executable, "-c", _PAGES_LET_GO, str(Path(__file__).parent)],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    # A page freed on the worker thread destroys Qt objects from another thread: the
    # process crashes (or, on CI, deadlocked the test job). Collected first on the main
    # thread, the worker finds nothing left to free.
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip() == "worker freed [0]", result.stderr[-2000:]


# --- the two halves and the next check (#1952) ------------------------------------------

_LEFT_OFFSET, _RIGHT_OFFSET = 220, 20  # added to the donor (left) and acceptor (right) half


def _halves_array() -> np.ndarray:
    """The spot movie with a known offset added to each 48-px half."""
    movie = _movie_array().astype(np.float64)
    movie[:, :, :48] += _LEFT_OFFSET
    movie[:, :, 48:] += _RIGHT_OFFSET
    return np.ascontiguousarray(movie, dtype=">u2")


def test_the_half_means_are_the_means_of_the_two_split_stacks() -> None:
    movie = _halves_array()
    means = ex.half_means(preview_extraction(movie))
    assert means == pytest.approx((movie[:, :, :48].mean(), movie[:, :, 48:].mean()))
    swapped = ex.half_means(preview_extraction(movie, options=ExtractOptions(donor_side="right")))
    assert swapped == pytest.approx(means[::-1])  # the halves as set, not by position


def test_no_split_is_no_half_lines() -> None:
    from tether.project.preview import ExtractionPreview, StageResult

    failed = ExtractionPreview((StageResult("split", "failed", message="no"),))
    assert ex.half_means(failed) is None
    assert ex.half_lines(None) == []
    assert ex.half_lines((812.44, 0.004567)) == [
        ("Donor half, mean intensity", "812.4", ex.HALF_TEXTS["donor"]),
        ("Acceptor half, mean intensity", "0.004567", ex.HALF_TEXTS["acceptor"]),
    ]


def _known_halves_movie(path):
    tifffile.imwrite(path, _halves_array(), photometric="minisblack", byteorder=">")
    return path


def _result_panel_texts(page) -> list[str]:
    from pyqtgraph.Qt import QtWidgets

    return [label.text() for label in page.result_box.findChildren(QtWidgets.QLabel)]


@pytest.mark.gui
@needs_qt
def test_a_preview_gives_the_mean_and_the_spots_of_each_half_as_a_description(
    page, qtbot, tmp_path
) -> None:
    movie = _halves_array()
    page.set_movie(_known_halves_movie(tmp_path / "movie.tif"))
    assert page.half_lines == []  # nothing before a preview
    assert page.preview() is True
    _wait(qtbot, page)
    donor, acceptor = movie[:, :, :48].mean(), movie[:, :, 48:].mean()
    assert page.half_lines == [
        ("Donor half, mean intensity", f"{donor:.4g}", ex.HALF_TEXTS["donor"]),
        ("Acceptor half, mean intensity", f"{acceptor:.4g}", ex.HALF_TEXTS["acceptor"]),
    ]
    # The spots of each half stay in the same panel, as #1948 counts them.
    assert [line[:2] for line in page.result_lines[:2]] == [
        ("Donor spots", "3"),
        ("Acceptor spots", "3"),
    ]
    texts = _result_panel_texts(page)
    assert f"{donor:.4g}. {ex.HALF_TEXTS['donor']}" in texts
    assert ex.HALVES_NOTE in texts
    page._clear_preview()
    assert page.half_lines == [] and ex.HALVES_NOTE not in _result_panel_texts(page)


def test_the_inconclusive_verdicts_are_the_cores() -> None:
    from tether.imaging import side_check

    assert set(ex.INCONCLUSIVE_VERDICTS) == {
        side_check.VERDICT_INSUFFICIENT,
        side_check.VERDICT_MIXED,
        side_check.VERDICT_NOT_RUN,
    }
    conclusive = {side_check.VERDICT_CONSISTENT, side_check.VERDICT_SWAPPED}
    assert conclusive.isdisjoint(ex.INCONCLUSIVE_VERDICTS)


def test_the_next_check_escapes_the_note_and_links_to_the_guide() -> None:
    from tether.gui import about

    text = ex.with_next_check("Donor side: map a<b&c.npz.")
    assert text.startswith("Donor side: map a&lt;b&amp;c.npz.<br>")
    assert ex.NEXT_CHECK_TEXT in text
    url = about.docs_page_url(ex.DONOR_SIDE_GUIDE)
    assert f'href="{url}#when-the-donor-side-check-cannot-decide"' in text


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("verdict", ["insufficient", "mixed", "not-run", "consistent", "swapped"])
def test_only_an_inconclusive_check_adds_the_next_check(
    page, qtbot, tmp_path, monkeypatch, verdict
) -> None:
    from pyqtgraph.Qt import QtCore

    import tether.services as services
    from tether.services import ExtractResult

    summary = _summary(verdict, output_path=tmp_path / "x.tether")
    monkeypatch.setattr(
        services, "run", lambda _request, **_observers: ExtractResult(summary=summary)
    )
    page.set_movie(tmp_path / "movie.tif")
    assert page.extract(tmp_path / "x.tether") is True
    _wait(qtbot, page)
    level, sentence = sp.donor_side_note(summary)
    if level == "warning":
        sentence = f"{sentence}; {ex.swapped_remedy(summary, donor_side='left')}"
    lead = "Donor side, inconclusive: " if verdict in ex.INCONCLUSIVE_VERDICTS else "Donor side: "
    note = f"{'Warning: ' if level == 'warning' else lead}{sentence}."
    label = page.donor_side_label
    if verdict in ex.INCONCLUSIVE_VERDICTS:
        assert label.text() == ex.with_next_check(note)
        assert label.textFormat() == QtCore.Qt.TextFormat.RichText
        assert label.openExternalLinks()
    else:  # a conclusive check is unchanged
        assert label.text() == note
        assert ex.NEXT_CHECK_TEXT not in label.text()
        assert label.textFormat() == QtCore.Qt.TextFormat.PlainText


def test_no_text_of_the_halves_or_the_next_check_names_a_half_as_the_donor() -> None:
    from tether.gui import import_page

    texts = [
        *ex.HALF_TEXTS.values(),
        ex.HALVES_NOTE,
        ex.NEXT_CHECK_TEXT,
        import_page.HALVES_NOTE,
        import_page.halves_text((812.4, 405.1)),
    ]
    for text in texts:
        words = set(re.findall(r"[a-z]+", text.lower()))
        assert words.isdisjoint({"left", "right", "top", "bottom", "brighter", "dimmer"}), text


def test_the_extraction_guide_quotes_the_halves_and_the_next_check() -> None:
    from pathlib import Path

    from tether.gui import import_page

    guide = Path(__file__).resolve().parents[1] / "docs" / "how-to" / "extract-traces.md"
    text = guide.read_text(encoding="utf-8")
    page = " ".join(text.split())
    texts = [
        *ex.HALF_TEXTS.values(),
        ex.HALVES_NOTE,
        ex.NEXT_CHECK_TEXT,
        import_page.HALVES_NOTE,
        *ex.TAG_TEXTS.values(),
        "Open in Curate",
    ]
    missing = [quoted for quoted in texts if quoted not in page]
    assert not missing, missing
    assert "### When the donor-side check cannot decide" in text  # the link's section


# --- the stages and the cancel of an extraction (#354) ---------------------------------------


def _held_core(monkeypatch, name: str):
    """Hold the core's ``name`` after it returns; return when it is reached and the release."""
    import threading

    import tether.project.extract as core

    real = getattr(core, name)
    reached, release = threading.Event(), threading.Event()

    def held(*args, **kwargs):
        value = real(*args, **kwargs)
        reached.set()
        assert release.wait(30)
        return value

    monkeypatch.setattr(core, name, held)
    return reached, release


def _files(folder) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


@pytest.mark.gui
@needs_qt
def test_a_running_extraction_shows_its_stage_and_leaves_the_page_live(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore

    reached, release = _held_core(monkeypatch, "colocalize")
    movie = _write_movie(tmp_path / "movie.tif")
    page.set_movie(movie)
    assert page.stage_label.isHidden()
    assert page.extract(tmp_path / "new.tether") is True
    task = page._tasks.active
    ticks = []
    QtCore.QTimer.singleShot(0, lambda: ticks.append(True))
    try:
        qtbot.waitUntil(reached.is_set, timeout=60_000)
        qtbot.waitUntil(lambda: "Choosing" in page.stage_label.text(), timeout=10_000)
        assert page.stage_label.text() == "Choosing the molecules… 6 of 9 stages done"
        assert not page.stage_label.isHidden() and page.stage_label.wordWrap()
        assert task.progress_count == (6, 9)
        assert ticks  # the window's events run while the extraction does
        assert page.preview_busy.task_name == "Extracting movie.tif…"
        assert page.preview_busy.cancel_button.isVisibleTo(page.widget)
        assert not page.preview_button.isEnabled() and not page.extract_button.isEnabled()
        assert page.preview() is False and page.cancel_preview() is False
    finally:
        release.set()
    _wait(qtbot, page)
    assert page.last_result.summary.n_molecules == 3
    assert page.stage_label.isHidden() and not page.preview_busy.is_running()
    assert page.preview_button.isEnabled() and page.extract_button.isEnabled()
    assert page.cancel_extraction() is False  # nothing runs now


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("after", ["_hash_movie", "extract_molecules", "_persist"])
def test_a_cancelled_extraction_writes_no_project_and_leaves_no_file(
    page, qtbot, tmp_path, monkeypatch, after
) -> None:
    from pyqtgraph.Qt import QtCore

    reached, release = _held_core(monkeypatch, after)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    before = _files(tmp_path)
    output = tmp_path / "new.tether"
    assert page.extract(output) is True
    try:
        qtbot.waitUntil(reached.is_set, timeout=60_000)
        if after == "_persist":
            assert list(tmp_path.glob("new.tether.*.tmp"))  # what the cancel has to remove
        qtbot.mouseClick(page.preview_busy.cancel_button, QtCore.Qt.MouseButton.LeftButton)
        assert page.stage_label.text() == ex._CANCELLING
        assert page.busy  # until the work has ended, so the page says what happened
    finally:
        release.set()
    _wait(qtbot, page)
    assert _files(tmp_path) == before
    assert page.result_label.text() == "Extraction cancelled: nothing was written"
    assert page.messages[-1] == "Extraction cancelled: nothing was written"
    assert page.last_result is None and page._open_button.isHidden()
    assert page.extract(output) is True  # the page runs the next one
    _wait(qtbot, page)
    assert output.is_file()


@pytest.mark.gui
@needs_qt
def test_a_cancel_after_the_new_project_is_written_stops_its_feature_values(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    published, release = _held_core(monkeypatch, "publish_staged_project")
    page.features_box.setChecked(True)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    output = tmp_path / "new.tether"
    assert page.extract(output) is True
    try:
        qtbot.waitUntil(published.is_set, timeout=60_000)
        assert page.cancel_extraction() is True
    finally:
        release.set()
    _wait(qtbot, page)
    assert output.is_file() and not _has_feature_table(output)
    assert page.last_result.summary.n_molecules == 3
    line = page.result_label.text()
    assert line.startswith("Extracted 3 molecule(s) into new.tether. ")
    assert line.endswith(
        ". Feature values not computed: cancelled. Compute now in Curate and correct computes them"
    )
    assert page.messages[-1] == line
    assert not page._open_button.isHidden()


@pytest.mark.gui
@needs_qt
def test_a_failed_extraction_leaves_no_file(page, qtbot, tmp_path, monkeypatch) -> None:
    import tether.project.extract as core

    def fails(*_args, **_kwargs):
        raise OSError("the disk is full")

    monkeypatch.setattr(core, "_record_generation_inputs", fails)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    before = _files(tmp_path)
    assert page.extract(tmp_path / "new.tether") is True
    _wait(qtbot, page)
    assert page.result_label.text() == (
        "Extraction failed: failed to write new.tether: the disk is full"
    )
    assert _files(tmp_path) == before


@pytest.mark.gui
@needs_qt
def test_closing_the_page_cancels_the_extraction_and_leaves_no_file(
    qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui.tasks import TaskCancelled

    persisted, release = _held_core(monkeypatch, "_persist")
    section = ex.ExtractionSection(status=lambda _m: None)
    qtbot.addWidget(section.widget)
    section.set_condition("WT")
    section.set_movie(_write_movie(tmp_path / "movie.tif"))
    before = _files(tmp_path)
    try:
        assert section.extract(tmp_path / "new.tether") is True
        future = section._tasks.future
        qtbot.waitUntil(persisted.is_set, timeout=60_000)
        section.close()
    finally:
        release.set()
    with pytest.raises(TaskCancelled):
        future.result(timeout=30)
    assert _files(tmp_path) == before


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("run", ["preview", "extraction"])
def test_a_run_after_a_cancelled_preview_says_that_it_waits(
    page, qtbot, tmp_path, monkeypatch, run
) -> None:
    import threading

    import tether.services as services

    entered, release, _events = _waiting_stage(monkeypatch, "detect")
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.preview() is True
    # The second run waits too, until the page has shown its text: it can end within one poll.
    shown = threading.Event()

    def held(real):
        return lambda *args, **kwargs: shown.wait(30) and real(*args, **kwargs)

    monkeypatch.setattr(sp, "run_preview", held(sp.run_preview))
    monkeypatch.setattr(services, "run", held(services.run))
    text = {
        "preview": "Previewing the extraction of movie.tif…",
        "extraction": "Extracting movie.tif…",
    }[run]
    try:
        qtbot.waitUntil(entered.is_set, timeout=60_000)
        assert page.cancel_preview() is True
        page.messages.clear()
        started = page.preview() if run == "preview" else page.extract(tmp_path / "new.tether")
        assert started is True
        qtbot.wait(3 * ex._POLL_MS)
        assert page.preview_busy.label.text() == "Waiting for the cancelled preview to stop…"
        assert page.messages == ["Waiting for the cancelled preview to stop…"]
        assert page.stage_label.isHidden()
        release.set()
        # Only once the worker is free for it.
        qtbot.waitUntil(lambda: page.preview_busy.label.text() == text, timeout=30_000)
        assert page.messages[1:] == [text]
        assert page.stage_label.isHidden() is (run == "preview")
    finally:
        release.set()
        shown.set()
    _wait(qtbot, page)
    assert page.last_preview.completed if run == "preview" else page.last_result is not None


def test_every_stage_of_a_run_has_a_text() -> None:
    from tether.project.extract import EXTRACTION_STAGES
    from tether.services.extract import FEATURES_STAGE

    assert tuple(ex.STAGE_TEXTS) == (*EXTRACTION_STAGES, FEATURES_STAGE, "correct", "idealize")
    assert ex.stage_text("extract", 7, 9) == "Reading the traces… 7 of 9 stages done"


# --- the feature values after an extraction (#1967) ------------------------------------------


def _has_feature_table(path) -> bool:
    import h5py

    with h5py.File(path, "r") as f:
        return "features" in f and "table" in f["features"]


@pytest.mark.gui
@needs_qt
def test_an_extraction_computes_the_feature_values_when_the_option_is_on(
    page, qtbot, tmp_path
) -> None:
    from tether.project.features import compute_features, read_features

    box = page.features_box
    assert box.text() == "Compute the feature values after the extraction"
    assert box.isChecked()  # on by default
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    output = tmp_path / "new.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    assert _has_feature_table(output)
    assert page.result_label.text().startswith("Extracted 3 molecule(s) into new.tether")
    assert page.result_label.text().endswith("Computed the feature values of 3 molecule(s)")
    assert not page._open_button.isHidden()
    # They are the values of a direct call.
    ours = read_features(output)
    compute_features(output)
    direct = read_features(output)
    for name in ours.dtype.names[2:]:
        np.testing.assert_array_equal(ours[name], direct[name], err_msg=name)


@pytest.mark.gui
@needs_qt
def test_with_the_option_off_an_extraction_writes_no_feature_values(page, qtbot, tmp_path) -> None:
    page.features_box.setChecked(False)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    output = tmp_path / "new.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    assert output.is_file() and not _has_feature_table(output)
    assert "feature values" not in page.result_label.text()


@pytest.mark.gui
@needs_qt
def test_a_failed_feature_computation_keeps_the_project_and_says_so(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.services import feature_values
    from tether.services.base import CommandFailed

    def fail(_request):
        raise CommandFailed("the disk is full")

    monkeypatch.setattr(feature_values, "run", fail)
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    output = tmp_path / "new.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    assert output.is_file() and page.last_result.summary.n_molecules == 3
    assert page.result_label.text().endswith(
        "Feature values not computed: the disk is full. Compute now in Curate and correct "
        "computes them"
    )
    assert not page._open_button.isHidden()


# --- what the window holds as a warning after an extraction (#2503) ---------------------------


@pytest.fixture
def prepare_shell(section_shell, tmp_path):
    """A window with no project, its extraction page ready to extract the synthetic movie."""
    shell = section_shell("prepare", project=False)
    page = shell.extraction
    page.set_condition("WT")
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert shell.messages.sticky is None
    return shell


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("features", [True, False], ids=["feature values", "no feature values"])
def test_a_missing_frame_time_is_not_held_as_a_warning(
    prepare_shell, qtbot, tmp_path, features
) -> None:
    """It is a normal result, so the status bar offers no **Dismiss** for it."""
    shell, page = prepare_shell, prepare_shell.extraction
    page.features_box.setChecked(features)
    assert page.extract(tmp_path / "new.tether") is True
    _wait(qtbot, page)
    line = page.result_label.text()
    assert "frame time not given" in line and "Import dock's Open project group" in line
    assert line.endswith("Computed the feature values of 3 molecule(s)") is features
    assert line in [message.text for message in shell.messages.history]
    assert shell.messages.held == []
    assert shell.messages.dismiss_button.isHidden()


@pytest.mark.gui
@needs_qt
@pytest.mark.parametrize("frame_time", ["", "0.1"], ids=["no frame time", "frame time"])
def test_feature_values_that_fail_are_still_held_as_a_warning(
    prepare_shell, qtbot, tmp_path, monkeypatch, frame_time
) -> None:
    from tether.gui.messages import Level
    from tether.services import feature_values
    from tether.services.base import CommandFailed

    def fail(_request):
        raise CommandFailed("the disk is full")

    monkeypatch.setattr(feature_values, "run", fail)
    shell, page = prepare_shell, prepare_shell.extraction
    _wait_summary(qtbot, page)
    page.set_frame_time(frame_time)
    assert page.extract(tmp_path / "new.tether") is True
    _wait(qtbot, page)
    held = shell.messages.sticky
    assert held.text == page.result_label.text() and held.level is Level.WARNING
    assert "Feature values not computed: the disk is full" in held.text
    assert ("frame time not given" in held.text) is (frame_time == "")


@pytest.mark.gui
@needs_qt
def test_an_abort_at_the_registration_gate_is_still_held_as_a_warning(
    prepare_shell, qtbot, tmp_path, monkeypatch
) -> None:
    import tether.services as services
    from tether.gui.messages import Level
    from tether.gui.registration_dialog import OverGateChoice
    from tether.services.extract import OverGateRefused

    def over_gate(_request, **_observers):
        raise OverGateRefused(0.75, 0.5, 9)

    monkeypatch.setattr(services, "run", over_gate)
    shell, page = prepare_shell, prepare_shell.extraction
    assert page.extract(tmp_path / "new.tether") is True
    qtbot.waitUntil(lambda: page.over_gate_dialog is not None, timeout=60_000)
    page.over_gate_dialog.buttons[OverGateChoice.ABORT].click()
    (held,) = shell.messages.held
    assert held.text.startswith("Not extracted: you aborted movie.tif.")
    assert held.level is Level.WARNING


@pytest.mark.gui
@needs_qt
def test_a_movie_added_to_the_open_project_holds_nothing(section_shell, qtbot, tmp_path) -> None:
    """Its line gives no frame time either."""
    from tether.project import extract as core

    project = tmp_path / "experiment.tether"
    core.extract_movie(_write_movie(tmp_path / "first.tif"), project)
    shell = section_shell("prepare", project=project)
    page = shell.extraction
    page.set_condition("WT")
    second = tmp_path / "second.tif"  # another content: a movie is known by its bytes
    tifffile.imwrite(second, _movie_array()[:-1], photometric="minisblack", byteorder=">")
    page.set_movie(second)
    assert page.add_to_project() is True
    qtbot.waitUntil(lambda: not page.busy and not shell.is_idealizing, timeout=60_000)
    line = page.result_label.text()
    assert line.startswith("Added second.tif to experiment.tether: 3 molecule(s). Condition WT; ")
    assert "frame time not given" in line
    assert line in [message.text for message in shell.messages.history]
    # Where there is no OpenGL, the window warns that it opened the project with no movie panel.
    held = [message.text for message in shell.messages.held]
    assert not [text for text in held if not text.startswith("Opened experiment.tether")]


@pytest.mark.gui
@needs_qt
def test_swapped_halves_of_an_added_movie_name_the_menu_of_curate(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    """The page tells the remedy that the movie is in the open project (#1953)."""
    from tether.services import extract as service

    shell = section_shell("prepare")
    page = shell.extraction
    summary = _summary("swapped", output_path=shell.project_path)
    result = service.PublishResult(summary=summary, appended=True)
    monkeypatch.setattr(service, "publish_into_project", lambda *_args, **_kwargs: result)
    page.set_condition("WT")
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    assert page.add_to_project() is True
    qtbot.waitUntil(lambda: not page.busy and not shell.is_idealizing, timeout=60_000)
    remedy = ex.swapped_remedy(summary, donor_side="left", added=True)
    assert page.donor_side_label.text().endswith(f"halves; {remedy}.")
    assert ex.SWAPPED_HALVES_MENU in remedy


@pytest.mark.gui
@needs_qt
def test_extract_asks_in_the_remembered_folder_not_the_movies(qtbot, tmp_path, monkeypatch) -> None:
    """**Extract…** names the project after the movie, in the folder of ``folders`` (#1945)."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.preferences import DialogFolders

    raw = tmp_path / "raw"
    raw.mkdir()
    work, results = tmp_path / "work", tmp_path / "results"
    work.mkdir()
    results.mkdir()
    prefs = tmp_path / "cfg" / "preferences.json"
    folders = DialogFolders(prefs, documents=lambda: work)
    section = ex.ExtractionSection(status=lambda _m: None, folders=folders)
    qtbot.addWidget(section.widget)
    asked: list[str] = []
    answer = {"path": str(results / "chosen")}

    def save(_parent, _title, start, _filter):
        asked.append(start)
        return answer["path"], ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", staticmethod(save))
    extracted: list[str] = []
    monkeypatch.setattr(section, "extract", extracted.append)
    button = next(
        b for b in section.widget.findChildren(QtWidgets.QPushButton) if b.text() == "&Extract…"
    )
    section.set_movie(raw / "movie.tif")
    try:
        button.click()
        # Nothing remembered yet: the work folder, with the movie's name, never its folder.
        assert asked == [str(work / "movie.tether")]
        assert extracted == [str(results / "chosen.tether")]
        button.click()  # the next one starts where the last project was chosen
        assert asked[-1] == str(results / "movie.tether")
        answer["path"] = ""  # a cancelled dialog remembers nothing
        button.click()
        assert len(extracted) == 2
    finally:
        section.close()


# --- the result panel of an extraction (#1950) ----------------------------------------------


def test_every_tag_an_extraction_applies_has_a_line() -> None:
    from tether.imaging.calibrate import LOW_CONFIDENCE_TAG

    # The registration's molecule_tags are the only tags an extraction applies.
    assert set(ex.TAG_TEXTS) == {LOW_CONFIDENCE_TAG}
    (line,) = ex.tag_lines((LOW_CONFIDENCE_TAG,))
    assert line == f"{LOW_CONFIDENCE_TAG}: {ex.TAG_TEXTS[LOW_CONFIDENCE_TAG]}"
    # A tag with no text still gets a line, never nothing.
    (other,) = ex.tag_lines(("someday",))
    assert other.startswith("someday: ") and len(other) > len("someday: ")
    assert ex.tag_lines(()) == []


@pytest.mark.parametrize(
    ("source", "rms", "gate", "over", "expected"),
    [
        (
            "native",
            0.12,
            1.0,
            False,
            "Registration: a native fit from the movie's own spots, with a residual of 0.120 px, "
            "within the 1 px gate. The two halves line up.",
        ),
        (
            "native",
            0.75,
            0.5,
            True,
            "Registration: a native fit from the movie's own spots, with a residual of 0.750 px, "
            "over the 0.5 px gate. The two halves may not line up. Every molecule is kept and "
            "tagged low-confidence-registration.",
        ),
        (
            "imported",
            float("nan"),
            1.0,
            False,
            "Registration: the Deep-LASI .tmap, with no control points to measure a residual.",
        ),
        (
            "map-file",
            0.2,
            None,
            False,
            "Registration: the channel map file, with a residual of 0.200 px. The two halves "
            "line up.",
        ),
    ],
)
def test_the_registration_reads_in_plain_words(source, rms, gate, over, expected) -> None:
    summary = _summary(
        None,
        registration_source=source,
        rms_residual=rms,
        rms_gate=gate,
        low_confidence_registration=over,
    )
    assert ex.registration_text(summary) == expected


def test_the_plan_line_names_the_layout_the_run_applies() -> None:
    options = ExtractOptions()
    assert ex.plan_text("/data/m1.tif", "native", None, options) == (
        "A new project from m1.tif: side-by-side layout, donor left; a native fit"
    )
    assert ex.plan_text("m1.tif", "native", None, ExtractOptions(donor_side="right")) == (
        "A new project from m1.tif: side-by-side layout, donor right; a native fit"
    )


def test_the_plan_line_takes_a_half_layouts_default_donor() -> None:
    from tether.imaging.layout import ChannelLayout

    # Codex review of PR 2093: top-bottom with no donor half is donor top, not left.
    options = ExtractOptions(channel_layout=ChannelLayout(kind="top-bottom"))
    assert ex.plan_text("m1.tif", "native", None, options) == (
        "A new project from m1.tif: top-bottom layout, donor top; a native fit"
    )
    rects = ChannelLayout(
        kind="rectangles", donor_rect=(1, 1, 64, 32), acceptor_rect=(1, 33, 64, 64)
    )
    assert ex.plan_text("m1.tif", "native", None, ExtractOptions(channel_layout=rects)) == (
        "A new project from m1.tif: rectangles layout, donor 1,1,64,32, acceptor 1,33,64,64; "
        "a native fit"
    )


def test_a_map_or_tmap_plan_names_the_maps_own_layout() -> None:
    from tether.imaging.layout import ChannelLayout

    # A map file and a .tmap split by their own geometry: no form layout is named.
    options = ExtractOptions(channel_layout=ChannelLayout(kind="top-bottom", donor="bottom"))
    assert ex.plan_text("m1.tif", "map-file", "/maps/beads.npz", options) == (
        "A new project from m1.tif: the layout of the channel map beads.npz"
    )
    assert ex.plan_text("m1.tif", "tmap", "a.tmap", options) == (
        "A new project from m1.tif: the layout of the .tmap a.tmap"
    )


@pytest.mark.gui
@needs_qt
def test_the_save_dialog_says_what_it_will_make(qtbot, tmp_path, monkeypatch) -> None:
    from pyqtgraph.Qt import QtWidgets

    messages: list[str] = []
    section = ex.ExtractionSection(status=messages.append)
    qtbot.addWidget(section.widget)
    titles: list[str] = []

    shown: list[str] = []

    def save(_parent, title, _start, _filter):
        titles.append(title)
        shown.append(section.plan_label.text())
        return "", ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", staticmethod(save))
    try:
        # No movie: the page says why beside the buttons and asks for no name.
        section._extract_dialog()
        assert titles == []
        assert section.error_label.text() == "Not started: choose a movie first"
        section.set_movie(tmp_path / "movie.tif")
        # The line under the chooser is read on a worker: let it end before the page closes.
        qtbot.waitUntil(lambda: not section.summary_busy, timeout=10_000)
        section._extract_dialog()
        (title,) = titles
        assert (
            title == "A new project from movie.tif: side-by-side layout, donor left; a native fit"
        )
        assert title in messages
        # A native dialog may not show its title (macOS): the line is under the buttons
        # too while the dialog asks (CodeRabbit review of PR 2093), and a cancel clears it.
        assert shown == [title]
        assert section.plan_label.text() == ""
        # Codex review of PR 2093: a donor half left in the form after its layout is
        # cleared is not what the run applies, and the line does not name it.
        section.set_field("channel_layout", "top-bottom")
        section._extract_dialog()
        assert titles[-1].endswith(": top-bottom layout, donor top; a native fit")
        section.set_field("channel_layout", "side-by-side")
        section.set_field("channel_layout_donor", "right")
        section._extract_dialog()
        assert titles[-1].endswith(": side-by-side layout, donor right; a native fit")
        section.set_field("channel_layout", "")
        section._extract_dialog()
        assert titles[-1].endswith(": side-by-side layout, donor left; a native fit")
    finally:
        section.close()


@pytest.mark.gui
@needs_qt
def test_the_result_panel_lists_each_item_and_an_inconclusive_check(
    page, qtbot, tmp_path, monkeypatch
) -> None:
    import tether.services as services
    from tether.imaging.calibrate import LOW_CONFIDENCE_TAG

    real_run = services.run

    def over_gate(request, **observers):
        # The synthetic movie registers exactly, so its summary says what an over-gate
        # registration of the same run would: the tag on every molecule.
        result = real_run(request, **observers)
        summary = dataclasses.replace(
            result.summary,
            rms_residual=0.75,
            rms_gate=0.5,
            low_confidence_registration=True,
            molecule_tags=(LOW_CONFIDENCE_TAG,),
        )
        return dataclasses.replace(result, summary=summary)

    monkeypatch.setattr(services, "run", over_gate)
    assert page.extract_box.isHidden()
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    output = tmp_path / "new.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    summary = page.last_result.summary
    assert summary.low_confidence_registration and summary.molecule_tags == (LOW_CONFIDENCE_TAG,)
    assert not page.extract_box.isHidden()
    for label in (page.result_label, page.registration_label, page.donor_side_label):
        assert page.extract_box.isAncestorOf(label)
    # The molecules, then the registration in plain words.
    assert page.result_label.text().startswith("Extracted 3 molecule(s) into new.tether.")
    assert page.registration_label.text() == ex.registration_text(summary)
    assert "over the 0.5 px gate" in page.registration_label.text()
    # No bleach in twelve flat frames: inconclusive, with the next check.
    donor = page.donor_side_label.text()
    assert donor.startswith("Donor side, inconclusive: not enough bleach events")
    assert ex.NEXT_CHECK_TEXT in donor
    # Each tag applied, with what it is for.
    assert page.tags_label.text().splitlines() == [
        "Tags applied to every molecule:",
        *ex.tag_lines((LOW_CONFIDENCE_TAG,)),
    ]
    assert page.open_button.text() == "Open in &Curate"
    assert not page.open_button.isHidden() and page.extract_box.isAncestorOf(page.open_button)


@pytest.mark.gui
@needs_qt
def test_no_tag_reads_none(page, qtbot, tmp_path, monkeypatch) -> None:
    import tether.services as services
    from tether.services import ExtractResult

    summary = _summary("consistent", output_path=tmp_path / "x.tether")
    monkeypatch.setattr(
        services, "run", lambda _request, **_observers: ExtractResult(summary=summary)
    )
    page.set_movie(tmp_path / "movie.tif")
    assert page.extract(tmp_path / "x.tether") is True
    _wait(qtbot, page)
    assert page.tags_label.text() == "Tags: none. The extraction applied no tag to the molecules."
    assert "inconclusive" not in page.donor_side_label.text()


@pytest.mark.gui
@needs_qt
def test_open_in_curate_leaves_the_user_in_curate_on_the_first_molecule(
    section_shell, qtbot, tmp_path, monkeypatch
) -> None:
    from tether.gui import shell as shell_mod

    # No napari viewer in Curate: the test is of the section and the selection, and a
    # viewer built here would outlive the test in the Linux leg's one process (see #2037).
    monkeypatch.setattr(shell_mod, "_movie_panel_unavailable", lambda: "no viewer in this test")
    shell = section_shell("prepare", project=False)
    page = shell.extraction
    page.set_movie(_write_movie(tmp_path / "movie.tif"))
    page.set_condition("WT")
    page._features_box.setChecked(False)
    output = tmp_path / "new.tether"
    assert page.extract(output) is True
    _wait(qtbot, page)
    assert not page.open_button.isHidden()
    page.open_button.click()
    assert shell.section == "curate"
    assert shell.project_path == output
    assert shell.molecule_list.count() == 3
    assert shell.molecule_list.currentRow() == 0
    shown = shell.trace_dock.trace
    assert shown is not None
    # The row shows the molecule's name, then its state.
    name = shell.molecule_name(shown.molecule_key, 0)
    assert shell.molecule_list.item(0).text().split(" · ")[0] == name


@pytest.mark.gui
@needs_qt
def test_a_failed_open_stays_on_prepare(section_shell, tmp_path) -> None:
    shell = section_shell("prepare", project=False)
    assert shell.open_in_curate(tmp_path / "missing.tether") is None
    assert shell.section == "prepare"


@pytest.mark.gui
@needs_qt
def test_open_in_curate_needs_no_open_project(qtbot, tmp_path, monkeypatch) -> None:
    """CodeRabbit review of PR 2093: ``open_in_curate`` alone shows and runs the button."""
    import tether.services as services
    from tether.services import ExtractResult

    summary = _summary("consistent", output_path=tmp_path / "x.tether")
    monkeypatch.setattr(
        services, "run", lambda _request, **_observers: ExtractResult(summary=summary)
    )
    curated: list[object] = []
    section = ex.ExtractionSection(
        status=lambda _m: None, open_in_curate=lambda p: curated.append(p) or p
    )
    qtbot.addWidget(section.widget)
    try:
        section.set_condition("WT")
        section._features_box.setChecked(False)
        section.set_movie(tmp_path / "movie.tif")
        qtbot.waitUntil(lambda: not section.summary_busy, timeout=10_000)
        assert section.extract(tmp_path / "x.tether") is True
        _wait(qtbot, section)
        assert not section.open_button.isHidden()
        section.open_button.click()
        assert curated == [tmp_path / "x.tether"]
    finally:
        section.close()


@pytest.mark.gui
@needs_qt
def test_the_plan_line_stays_while_the_run_goes(qtbot, tmp_path, monkeypatch) -> None:
    from pyqtgraph.Qt import QtWidgets

    import tether.services as services
    from tether.services import ExtractResult

    summary = _summary("consistent", output_path=tmp_path / "x.tether")
    monkeypatch.setattr(
        services, "run", lambda _request, **_observers: ExtractResult(summary=summary)
    )
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *_a: (str(tmp_path / "x.tether"), "")),
    )
    section = ex.ExtractionSection(status=lambda _m: None)
    qtbot.addWidget(section.widget)
    seen: list[str] = []
    real_extract = section.extract
    monkeypatch.setattr(
        section, "extract", lambda out: seen.append(section.plan_label.text()) or real_extract(out)
    )
    try:
        section.set_condition("WT")
        section._features_box.setChecked(False)
        section.set_movie(tmp_path / "movie.tif")
        qtbot.waitUntil(lambda: not section.summary_busy, timeout=10_000)
        section._extract_dialog()
        assert seen and seen[0].startswith("A new project from movie.tif: ")
        _wait(qtbot, section)
        # The result panel now says what was made.
        assert section.plan_label.text() == ""
    finally:
        section.close()
