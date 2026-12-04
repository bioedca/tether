# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A checkpoint's recorded movie name is shown escaped when it is not printable (#1616).

When a batch output was extracted from another movie, the dry-run plan line and the
run's extract error both name that movie from the project's ``/movies/table`` ``uri``.
A stored ``uri`` holding a line break or a terminal control sequence must not reach the
terminal as is: both messages show it escaped, from one place
(:func:`tether.project.batch._checkpoint_movie_mismatch`), and a printable name is shown
unchanged.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402
import numpy as np  # noqa: E402

from tether import services  # noqa: E402
from tether.io.schema import MOVIES_DTYPE, TABLE, create_project  # noqa: E402
from tether.project import batch  # noqa: E402
from tether.project.batch import STAGE_EXTRACT, STATUS_FAILED, MovieJob, run_batch  # noqa: E402


def _extract_with_movie_row(movie_path, output_path, **_kwargs):
    """Write the checkpoint group plus the movie's ``/movies/table`` row, as extract does."""
    movie = Path(movie_path)
    create_project(output_path, overwrite=True)
    row = np.zeros(1, dtype=MOVIES_DTYPE)
    for name in MOVIES_DTYPE.names:  # the variable-length strings start as None
        if MOVIES_DTYPE[name].kind == "O":
            row[name] = ""
    row["movie_id"] = "m0"
    row["uri"] = movie.name
    row["sha256"] = hashlib.sha256(movie.read_bytes()).hexdigest()
    row["file_size"] = movie.stat().st_size
    with h5py.File(output_path, "r+") as f:
        table = f["movies"][TABLE]
        table.resize((1,))
        table[0] = row[0]
        group = f.require_group("settings/extraction")
        group.attrs["profile_json"] = json.dumps({"registration_rms_px": 0.25, "rms_gate": 0.5})
    return SimpleNamespace(n_molecules=3, low_confidence_registration=False)


def _correct(output_path, **_kwargs):
    with h5py.File(output_path, "r+") as f:
        f.require_group("settings/correction")
    return "corrected"


def _never_extract(movie_path, output_path, **_kwargs):
    raise AssertionError("a refused checkpoint is not extracted again")


def _movie(folder: Path, name: str, payload: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(payload)
    return path


def _checkpoint_recording(tmp_path: Path, uri: str) -> tuple[Path, Path]:
    """Make ``out/x.tether`` from ``dir1/x.tif``, then store ``uri`` as its movie's name."""
    out = tmp_path / "out"
    out.mkdir()
    first = _movie(tmp_path / "dir1", "x.tif", b"first movie bytes")
    summary = run_batch(
        [MovieJob(first, out / "x.tether")],
        idealize=False,
        _extract=_extract_with_movie_row,
        _correct=_correct,
    )
    assert summary.n_failed == 0
    with h5py.File(out / "x.tether", "r+") as f:
        table = f["movies"][TABLE]
        row = table[0]
        row["uri"] = uri
        table[0] = row
    return _movie(tmp_path / "dir2", "x.sif", b"a different movie"), out


def _plan_line(movie: Path, out: Path) -> str:
    request = services.BatchRequest(movies=(str(movie),), out_dir=str(out), idealize=False)
    (planned,) = services.batch.plan(request).movies
    return planned.action


def _run_error(movie: Path, out: Path) -> str:
    summary = run_batch(
        [MovieJob(movie, out / "x.tether")],
        idealize=False,
        _extract=_never_extract,
        _correct=_correct,
    )
    stage = summary.results[0].stages[STAGE_EXTRACT]
    assert stage.status == STATUS_FAILED
    return stage.error or ""


def _nonprinting(text: str) -> list[str]:
    return [ch for ch in text if not ch.isprintable()]


@pytest.mark.parametrize(
    ("uri", "shown"),
    [
        ("x\n.tif", r"x\n.tif"),
        ("\x1b[2Jx.tif", r"\x1b[2Jx.tif"),
        ("x\r\t.tif", r"x\r\t.tif"),
        ("x\u202e.tif", r"x\u202e.tif"),  # a bidi override is not printable either
    ],
    ids=["line-break", "ansi-escape", "carriage-return-tab", "bidi-override"],
)
def test_a_nonprinting_recorded_name_is_escaped_in_the_plan_and_the_run(
    tmp_path: Path, uri: str, shown: str
) -> None:
    other, out = _checkpoint_recording(tmp_path, uri)

    line = _plan_line(other, out)
    error = _run_error(other, out)

    for message in (line, error):
        assert _nonprinting(message) == []
        assert shown in message  # still names the recorded movie
    assert line.startswith("exists, extracted from ") and "will fail" in line
    assert "refusing to continue on another movie's data" in error


def test_a_printable_recorded_name_is_shown_as_it_is(tmp_path: Path) -> None:
    name = "café x.tif"  # non-ASCII but printable: left alone
    other, out = _checkpoint_recording(tmp_path, name)

    assert f"extracted from {name}:" in _plan_line(other, out)
    assert f"extracted from {name}, not from" in _run_error(other, out)


def test_the_name_is_escaped_in_the_one_place_both_messages_read(tmp_path: Path) -> None:
    other, out = _checkpoint_recording(tmp_path, "x\n.tif")

    assert batch._checkpoint_movie_mismatch(out / "x.tether", other) == r"x\n.tif"
