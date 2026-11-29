# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The dry-run plan applies the run's checkpoint identity check (#1549).

A batch run refuses an extraction checkpoint whose ``/movies/table`` checksum is not the
selected movie's (#1538). The dry-run plan described a checkpoint from its provenance
groups alone, so for a different movie of the same stem it promised a skip (or a resume)
that the run then refused. These tests build a real checkpoint with
:func:`~tether.project.batch.run_batch` and read the plan through
:func:`tether.services.batch.plan`, the function behind ``tether batch --dry-run``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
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
from tether.project.batch import MovieJob, run_batch  # noqa: E402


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


def _correct_fails(output_path, **_kwargs):
    raise RuntimeError("correction interrupted")


def _movie(folder: Path, name: str, payload: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(payload)
    return path


def _checkpoint(tmp_path: Path, *, correct: bool = True) -> tuple[Path, Path]:
    """Run ``dir1/x.tif`` into ``out/x.tether``; return the movie and the output folder."""
    out = tmp_path / "out"
    out.mkdir()
    movie = _movie(tmp_path / "dir1", "x.tif", b"first movie bytes")
    summary = run_batch(
        [MovieJob(movie, out / "x.tether")],
        idealize=False,
        _extract=_extract_with_movie_row,
        _correct=_correct if correct else _correct_fails,
    )
    assert summary.n_failed == (0 if correct else 1)  # a failed correct keeps the extraction
    return movie, out


def _action(movie: Path, out: Path, **extra: object) -> str:
    request = services.BatchRequest(movies=(str(movie),), out_dir=str(out), idealize=False, **extra)
    (planned,) = services.batch.plan(request).movies
    assert planned.output == out / "x.tether"
    return planned.action


@pytest.mark.parametrize("correct", [True, False], ids=["complete", "partial"])
def test_the_plan_for_a_different_same_stem_movie_names_the_conflict(
    tmp_path: Path, correct: bool
) -> None:
    _, out = _checkpoint(tmp_path, correct=correct)
    other = _movie(tmp_path / "dir2", "x.sif", b"a different movie")

    action = _action(other, out)

    assert "will fail" in action
    assert "x.tif" in action  # the movie the checkpoint was made from
    assert "skipped" not in action
    assert "resume" not in action
    # --overwrite does not change it: the run refuses another movie's checkpoint either way.
    assert _action(other, out, overwrite=True) == action


def test_the_plan_for_the_same_movie_is_unchanged(tmp_path: Path) -> None:
    movie, out = _checkpoint(tmp_path)
    assert _action(movie, out) == "exists, complete: will be skipped"

    moved = tmp_path / "elsewhere" / "x.tif"
    moved.parent.mkdir()
    shutil.copy2(movie, moved)  # the same content in another folder is the same movie
    assert _action(moved, out) == "exists, complete: will be skipped"


def test_the_partial_plan_for_the_same_movie_still_resumes(tmp_path: Path) -> None:
    movie, out = _checkpoint(tmp_path, correct=False)
    assert _action(movie, out) == "exists: will resume at correct"


def test_the_plan_and_the_run_share_one_identity_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    movie, out = _checkpoint(tmp_path)
    calls: list[tuple[Path, Path]] = []

    def mismatch(path: Path, selected: Path) -> str | None:
        calls.append((path, selected))
        return "sentinel.nd2"

    monkeypatch.setattr(batch, "_checkpoint_movie_mismatch", mismatch)

    action = _action(movie, out)

    assert calls == [(out / "x.tether", movie)]
    assert "sentinel.nd2" in action
    assert "will fail" in action


def test_an_unreadable_identity_plans_a_failure_not_a_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    movie, out = _checkpoint(tmp_path)

    def unreadable(_path: Path, _selected: Path) -> str | None:
        raise OSError("disk went away")

    monkeypatch.setattr(batch, "_checkpoint_movie_mismatch", unreadable)

    action = _action(movie, out)

    assert action.startswith("exists, will fail: cannot confirm which movie")
    assert "disk went away" in action


@pytest.mark.parametrize(
    ("overwrite", "expected"),
    [
        (False, "exists, over the gate: extract will fail again (policy=fail)"),
        (True, "exists, over the gate: will be extracted again (--overwrite)"),
    ],
)
def test_an_over_gate_checkpoint_under_policy_fail_plans_the_gate_not_the_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overwrite: bool, expected: str
) -> None:
    # As in the run, the gate decides first under --policy fail: a rejected checkpoint is
    # never identity-checked, so --overwrite extracts it again whoever's it was.
    _, out = _checkpoint(tmp_path)
    other = _movie(tmp_path / "dir2", "x.sif", b"a different movie")
    monkeypatch.setattr(batch, "_stored_extraction_is_over_gate", lambda _path: True)

    def never(_path: Path, _selected: Path) -> str | None:
        raise AssertionError("a checkpoint the gate rejects is not identity-checked")

    monkeypatch.setattr(batch, "_checkpoint_movie_mismatch", never)

    assert _action(other, out, policy="fail", overwrite=overwrite) == expected
