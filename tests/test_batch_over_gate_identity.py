# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``--policy fail --overwrite`` refuses another movie's over-gate checkpoint (#1617).

The batch extract stage decided the registration gate before the checkpoint identity
check (#1538). A saved extraction over its gate was therefore never identity-checked, and
``--overwrite`` re-extracted into it whichever movie it was made from. The maintainer's
decision on #1617 is option (a): the identity check applies to a checkpoint the gate
rejects too, so another movie's project is refused even with ``--overwrite``. The run
(:func:`~tether.project.batch.run_batch`) and the dry-run plan
(:func:`tether.services.batch.plan`, over
:func:`~tether.project.batch_inputs.describe_checkpoint`) must agree.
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
from tether.project.batch import (  # noqa: E402
    POLICY_FAIL,
    POLICY_WARN,
    STAGE_CORRECT,
    STAGE_EXTRACT,
    STATUS_BLOCKED,
    STATUS_DONE,
    STATUS_FAILED,
    MovieJob,
    run_batch,
)


def _extract_over_gate(movie_path, output_path, **_kwargs):
    """Write a checkpoint with the movie's ``/movies/table`` row and an over-gate profile."""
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
        group.attrs["profile_json"] = json.dumps({"registration_rms_px": 0.9, "rms_gate": 0.5})
    return SimpleNamespace(n_molecules=3, low_confidence_registration=False)


def _never_extract(movie_path, output_path, **_kwargs):
    raise AssertionError(f"extract runner was invoked for {output_path!r} (expected refusal)")


def _correct(output_path, **_kwargs):
    with h5py.File(output_path, "r+") as f:
        f.require_group("settings/correction")
    return "corrected"


def _movie(folder: Path, name: str, payload: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(payload)
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _over_gate_checkpoint(tmp_path: Path) -> tuple[Path, Path]:
    """Run ``dir1/x.tif`` into ``out/x.tether`` under ``warn``, leaving it over its gate."""
    out = tmp_path / "out"
    out.mkdir()
    movie = _movie(tmp_path / "dir1", "x.tif", b"first movie bytes")
    summary = run_batch(
        [MovieJob(movie, out / "x.tether")],
        policy=POLICY_WARN,
        idealize=False,
        _extract=_extract_over_gate,
        _correct=_correct,
    )
    assert summary.n_failed == 0
    return movie, out


def _action(movie: Path, out: Path, **extra: object) -> str:
    request = services.BatchRequest(movies=(str(movie),), out_dir=str(out), idealize=False, **extra)
    (planned,) = services.batch.plan(request).movies
    assert planned.output == out / "x.tether"
    return planned.action


@pytest.mark.parametrize("overwrite", [False, True], ids=["resume", "overwrite"])
def test_another_movies_over_gate_checkpoint_is_refused_under_policy_fail(
    tmp_path: Path, overwrite: bool
) -> None:
    _, out = _over_gate_checkpoint(tmp_path)
    other = _movie(tmp_path / "dir2", "x.sif", b"a different movie")
    before = _digest(out / "x.tether")

    summary = run_batch(
        [MovieJob(other, out / "x.tether")],
        policy=POLICY_FAIL,
        overwrite=overwrite,
        idealize=False,
        _extract=_never_extract,
        _correct=_correct,
    )

    stages = summary.results[0].stages
    assert stages[STAGE_EXTRACT].status == STATUS_FAILED
    error = stages[STAGE_EXTRACT].error or ""
    assert "x.tif" in error  # the movie the checkpoint was made from
    assert str(other) in error  # the movie selected now
    assert stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert _digest(out / "x.tether") == before  # the other movie's project is untouched


@pytest.mark.parametrize("overwrite", [False, True], ids=["resume", "overwrite"])
def test_the_plan_names_the_other_movie_for_an_over_gate_checkpoint(
    tmp_path: Path, overwrite: bool
) -> None:
    _, out = _over_gate_checkpoint(tmp_path)
    other = _movie(tmp_path / "dir2", "x.sif", b"a different movie")

    action = _action(other, out, policy="fail", overwrite=overwrite)

    assert action == (
        "exists, extracted from x.tif: will fail "
        "(choose another destination, or move the existing project)"
    )


def test_the_same_movies_over_gate_checkpoint_is_still_extracted_again(tmp_path: Path) -> None:
    movie, out = _over_gate_checkpoint(tmp_path)

    assert (
        _action(movie, out, policy="fail", overwrite=True)
        == "exists, over the gate: will be extracted again (--overwrite)"
    )
    assert (
        _action(movie, out, policy="fail")
        == "exists, over the gate: extract will fail again (policy=fail)"
    )

    calls: list[Path] = []

    def _extract_again(movie_path, output_path, **kwargs):
        calls.append(Path(movie_path))
        return _extract_over_gate(movie_path, output_path, **kwargs)

    summary = run_batch(
        [MovieJob(movie, out / "x.tether")],
        policy=POLICY_FAIL,
        overwrite=True,
        idealize=False,
        _extract=_extract_again,
        _correct=_correct,
    )

    assert calls == [movie]  # the same movie's rejected checkpoint is re-extracted
    stages = summary.results[0].stages
    assert stages[STAGE_EXTRACT].status in {STATUS_DONE, STATUS_FAILED}
    assert "was extracted from" not in (stages[STAGE_EXTRACT].error or "")
