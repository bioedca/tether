# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Extraction reads AVI movies through ``read_frames`` (#1499, ADR-0149, ADR-0154, ADR-0160).

Synthetic AVI movies of ``tests/_avi_synth.py`` and a TIFF of the same frames go through
``tether extract`` and through the service command that the application runs; each gives
the same traces, bit for bit. Every form the reader reads is covered: an 8-bit gray DIB
stored bottom-up, one stored top-down, the 8-bit gray FourCC ``Y800``, and the 16-bit gray
FourCC ``Y16`` (ADR-0160). The frames are noise, so no native registration fits on them:
every movie is extracted with one saved map, fitted on a spot movie of the same geometry,
and the intensity detector. The map and the options are the same for both movies, so any
difference in the traces is a difference in the frames that extraction read.

A ``tether batch`` folder gives ``.avi`` files, an AVI beside its TIFF export is refused by
the rule of #1388, and a compressed or color AVI fails with the reader's message (the
committed FFmpeg files ``mjpeg.avi`` and ``bgr24.avi`` of ``scripts/make_avi_fixtures.py``).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
tifffile = pytest.importorskip("tifffile")

from _avi_synth import write_avi  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.imaging.calibrate import read_calibration, save_map  # noqa: E402
from tether.imaging.extract import read_molecules, read_traces  # noqa: E402
from tether.io.adapters import open_movie_source  # noqa: E402
from tether.io.filename import ConditionKey  # noqa: E402
from tether.io.frames import open_extraction_movie  # noqa: E402
from tether.io.movie import EXTRACTED_CONTAINERS  # noqa: E402
from tether.project.batch_inputs import expand_movie_arguments  # noqa: E402
from tether.project.extract import ExtractOptions, extract_movie  # noqa: E402

AVI = Path(__file__).resolve().parent / "fixtures" / "avi"

# A lab movie name, so the condition parsed from it is a real one (#1388's _NAME).
_NAME = "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010"
# The condition that name must parse to, built from its fields rather than from the
# parser, so a parser change mapping both names to one wrong condition fails (#1641).
# /molecules stores it as bytes.
_CONDITION_ID = (
    ConditionKey(
        construct_variant="Bla UCKOPSB T-box",
        ligand="tRNA",
        ligand_concentration=600.0,
        ligand_concentration_unit="nM",
    )
    .condition_id()
    .encode()
)
# Two 32-px halves; 66 px wide so a DIB row (66 bytes) carries 2 bytes of padding.
_SHAPE = (64, 66)
_N_FRAMES = 32
_WINDOW = 17  # the smallest odd window that holds the 8-px background ring
# The frames are noise: the intensity detector with a low threshold finds spots in them,
# and donor-anchored colocalization keeps each donor spot whatever the acceptor shows.
_OPTIONS = ["--detection-mode", "intensity", "--detection-threshold", "0.3"]
_OPTIONS += ["--colocalization", "donor-anchored", "--window", str(_WINDOW)]
# Each form the reader reads: the writer's keywords and the pixel type of the frames.
_FORMS = {
    "dib-bottom-up": ({}, np.uint8),
    "dib-top-down": ({"bottom_up": False}, np.uint8),
    "y800": ({"fourcc": b"Y800"}, np.uint8),
    "y16": ({"fourcc": b"Y16 "}, np.uint16),
}


@pytest.fixture(scope="module", params=sorted(_FORMS))
def form(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture(scope="module")
def frames(form: str) -> np.ndarray:
    dtype = _FORMS[form][1]
    rng = np.random.default_rng(1499)
    high = 256 if dtype == np.uint8 else 65536
    return rng.integers(0, high, size=(_N_FRAMES, *_SHAPE)).astype(dtype)


@pytest.fixture(scope="module")
def channel_map(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A map fitted natively on a spot movie of the same geometry, saved to ``.npz``."""
    folder = tmp_path_factory.mktemp("map")
    rows, cols = np.mgrid[0 : _SHAPE[0], 0 : _SHAPE[1]]
    donor = np.array([[8.0, 10.0], [16.0, 30.0], [24.0, 50.0], [10.0, 44.0]])
    frame = np.full(_SHAPE, 80.0)
    for x, y in np.vstack([donor, donor + np.array([33.0, 0.0])]):
        frame += 400.0 * np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * 1.5**2))
    stack = np.ascontiguousarray(np.broadcast_to(frame, (12, *_SHAPE)), dtype=">u2")
    calibration = folder / "calibration.tif"
    tifffile.imwrite(calibration, stack, photometric="minisblack", byteorder=">")
    project = folder / "calibration.tether"
    summary = extract_movie(calibration, project, options=ExtractOptions(window=_WINDOW))
    return save_map(read_calibration(project, summary.calibration_id), folder / "map.npz")


@pytest.fixture
def original(tmp_path: Path, frames: np.ndarray, form: str) -> Path:
    """The AVI movie under a lab movie name, in a folder of its own."""
    path = tmp_path / "avi" / f"{_NAME}.avi"
    path.parent.mkdir()
    return write_avi(path, frames, **_FORMS[form][0])


@pytest.fixture
def tiff_export(tmp_path: Path, frames: np.ndarray) -> Path:
    """The TIFF of the same frames, under the same name, in a folder of its own."""
    path = tmp_path / "tif" / f"{_NAME}.tif"
    path.parent.mkdir()
    tifffile.imwrite(path, frames, photometric="minisblack")
    return path


def _assert_same_extraction(a: Path, b: Path) -> None:
    traces_a, traces_b = read_traces(a), read_traces(b)
    assert traces_a, "read_traces returned no datasets"
    assert sorted(traces_a) == sorted(traces_b)
    for name in traces_a:
        assert traces_a[name].size > 0, name
        assert traces_a[name].dtype == traces_b[name].dtype, name
        np.testing.assert_array_equal(traces_a[name], traces_b[name], err_msg=name)
    mols_a, mols_b = read_molecules(a), read_molecules(b)
    np.testing.assert_array_equal(mols_a["donor_xy"], mols_b["donor_xy"])
    np.testing.assert_array_equal(mols_a["acceptor_xy"], mols_b["acceptor_xy"])
    # One condition, parsed from the movie's name with its container suffix stripped.
    assert set(mols_a["condition_id"]) == set(mols_b["condition_id"])
    assert len(set(mols_a["condition_id"])) == 1
    assert set(mols_a["condition_id"]) == {_CONDITION_ID}


# --- extraction: the AVI movie and its TIFF give the same traces ------------------------


def test_avi_is_an_extracted_container() -> None:
    assert "AVI" in EXTRACTED_CONTAINERS


def test_extraction_reads_the_avi_frames_through_read_frames(
    original: Path, frames: np.ndarray
) -> None:
    with open_extraction_movie(original) as movie:
        assert movie.container == "AVI"
        assert movie.shape == frames.shape
        assert movie.data.dtype == frames.dtype
        np.testing.assert_array_equal(movie.data, frames)


def test_tether_extract_gives_the_same_traces_for_the_avi_and_its_tiff(
    original: Path, tiff_export: Path, channel_map: Path, tmp_path: Path
) -> None:
    outs = []
    for movie in (original, tiff_export):
        out = tmp_path / f"from-{movie.suffix[1:]}.tether"
        args = ["extract", str(movie), "-o", str(out), "--map", str(channel_map), *_OPTIONS]
        assert main(args) == 0
        outs.append(out)
    assert len(read_molecules(outs[0])) > 0, "the comparison must hold molecules"
    _assert_same_extraction(*outs)


def test_the_application_command_gives_the_same_traces(
    original: Path, tiff_export: Path, channel_map: Path, tmp_path: Path
) -> None:
    """The application runs the ``extract`` service command; it reads AVI the same way."""
    from tether.services.extract import ExtractRequest, run  # noqa: PLC0415

    outs = []
    for movie in (original, tiff_export):
        out = tmp_path / f"app-{movie.suffix[1:]}.tether"
        request = ExtractRequest(
            movie=str(movie),
            output=str(out),
            map_path=str(channel_map),
            detection_mode="intensity",
            detection_threshold=0.3,
            colocalization="donor-anchored",
            window=_WINDOW,
        )
        result = run(request)
        assert result.summary is not None
        assert result.summary.n_molecules > 0
        outs.append(out)
    _assert_same_extraction(*outs)


# --- tether batch ----------------------------------------------------------------------


def test_a_batch_folder_gives_the_avi_movie(original: Path) -> None:
    assert expand_movie_arguments([str(original.parent)]) == (original,)


def test_tether_batch_refuses_an_avi_beside_its_tiff_export(
    original: Path, tiff_export: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``x.avi`` beside ``x.tif`` is one movie in two containers: the rule of #1388."""
    both = tmp_path / "both"
    both.mkdir()
    (both / original.name).write_bytes(original.read_bytes())
    (both / tiff_export.name).write_bytes(tiff_export.read_bytes())
    out = tmp_path / "out"
    assert main(["batch", str(both), "-d", str(out), "--no-idealize"]) != 0
    err = capsys.readouterr().err
    assert "one name in two containers" in err
    assert original.name in err
    assert tiff_export.name in err
    assert not out.exists() or not any(out.iterdir())


# --- a compressed or color AVI ---------------------------------------------------------

_REFUSED = [
    ("mjpeg.avi", "Motion JPEG"),
    ("bgr24.avi", "each pixel is a 24-bit color value"),
]


@pytest.mark.parametrize(("fixture", "message"), _REFUSED)
def test_a_refused_avi_fails_with_the_readers_message(
    fixture: str, message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "refused.tether"
    assert main(["extract", str(AVI / fixture), "-o", str(out)]) != 0
    err = capsys.readouterr().err
    assert message in err
    assert "extraction does not read" not in err
    assert not out.exists()


@pytest.mark.parametrize("fixture", [name for name, _ in _REFUSED])
def test_the_refusal_is_the_one_the_reader_raises(fixture: str) -> None:
    """Extraction adds nothing to the reader's refusal: the two messages are one."""
    path = AVI / fixture
    with pytest.raises(ValueError) as direct:
        open_movie_source(path)
    with pytest.raises(ValueError) as extracted, open_extraction_movie(path):
        pass  # pragma: no cover
    assert type(extracted.value) is type(direct.value)
    assert str(extracted.value) == str(direct.value)
