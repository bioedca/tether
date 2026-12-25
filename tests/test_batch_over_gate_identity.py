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
:func:`~tether.project.batch_inputs.describe_checkpoint`) must agree. They must agree too
when the project of the same movie holds review or generation history, which the run
refuses to replace (#2218).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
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


def _append_row(table: str, **values: object) -> Callable[[h5py.File], None]:
    """Return an edit that adds one row with ``values`` to ``/<table>/table``."""

    def edit(f: h5py.File) -> None:
        rows = f[table][TABLE]
        row = np.zeros(1, dtype=rows.dtype)
        for name in rows.dtype.names:  # the variable-length strings start as None
            if rows.dtype[name].kind == "O":
                row[name] = ""
        for name, value in values.items():
            row[name] = value
        rows.resize((len(rows) + 1,))
        rows[-1] = row[0]

    return edit


def _add_audit_log(name: str) -> Callable[[h5py.File], None]:
    """Return an edit that adds the audit log ``/settings/<name>`` with one row."""

    def edit(f: h5py.File) -> None:
        f["settings"].create_dataset(name, data=[1])

    return edit


def _break_generations(f: h5py.File) -> None:
    """Leave a ``/generations/table`` with no ``generation`` field to read."""
    del f["generations"][TABLE]
    f["generations"].create_dataset(TABLE, data=[1])


def _assert_plan_and_run_refuse(movie: Path, out: Path) -> str:
    """Check that the plan and the run both fail ``movie``; return the plan line."""
    project = out / "x.tether"
    before = _digest(project)

    action = _action(movie, out, policy="fail", overwrite=True)
    assert _digest(project) == before  # reading the plan changes nothing

    summary = run_batch(
        [MovieJob(movie, project)],
        policy=POLICY_FAIL,
        overwrite=True,
        idealize=False,
        _extract=_never_extract,
        _correct=_correct,
    )
    stages = summary.results[0].stages
    assert stages[STAGE_EXTRACT].status == STATUS_FAILED
    assert "runner was invoked" not in (stages[STAGE_EXTRACT].error or "")
    assert stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert _digest(project) == before
    return action


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param(_append_row("labels"), id="label-event"),
        pytest.param(_append_row("molecules", curation_label=1), id="curation-label"),
        pytest.param(_add_audit_log("molecule_audit"), id="molecule-audit"),
        pytest.param(_add_audit_log("tag_audit"), id="tag-audit"),
        pytest.param(_append_row("generations", generation=2), id="second-generation"),
    ],
)
def test_the_plan_refuses_an_over_gate_checkpoint_with_history(
    tmp_path: Path, edit: Callable[[h5py.File], None]
) -> None:
    movie, out = _over_gate_checkpoint(tmp_path)
    with h5py.File(out / "x.tether", "r+") as f:
        edit(f)

    assert _assert_plan_and_run_refuse(movie, out) == (
        "exists, over the gate: will fail; it holds review or generation history (labels, "
        "tags, an audit log or a later generation), which --overwrite would delete "
        "(choose another destination, or move the existing project)"
    )


def test_the_plan_refuses_an_over_gate_checkpoint_whose_history_cannot_be_read(
    tmp_path: Path,
) -> None:
    movie, out = _over_gate_checkpoint(tmp_path)
    with h5py.File(out / "x.tether", "r+") as f:
        _break_generations(f)

    action = _assert_plan_and_run_refuse(movie, out)

    assert action.startswith(
        "exists, over the gate: will fail; it cannot be checked for review or generation history: "
    )
