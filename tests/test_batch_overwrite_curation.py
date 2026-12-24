# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether batch --overwrite`` does not replace a project that holds curation (#2199).

An output with no finished extraction can still hold curation: an analysis-only import has
molecules that a curator labels and tags, and no ``/settings/extraction``. The maintainer's
decision on #2199 is to refuse. The movie fails, the error says why, and the project stays
byte-identical. An output with no curation is replaced as before. The run
(:func:`~tether.project.batch.run_batch`) and the dry-run plan
(:func:`tether.services.batch.plan`) must agree.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

for _module in ("numpy", "h5py", "scipy", "skimage", "tifffile"):
    pytest.importorskip(_module)

import h5py  # noqa: E402

from test_trace_generations import _movie_a, _options  # noqa: E402
from tether import services  # noqa: E402
from tether.idealize import read_smd  # noqa: E402
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.project import conditions, labels  # noqa: E402
from tether.project.analysis_import import (  # noqa: E402
    import_analysis_only_project,
    read_analysis_only_marker,
)
from tether.project.batch import (  # noqa: E402
    POLICIES,
    STAGE_CORRECT,
    STAGE_EXTRACT,
    STATUS_BLOCKED,
    STATUS_DONE,
    STATUS_FAILED,
    BatchSummary,
    MovieJob,
    run_batch,
)
from tether.project.molecule_edits import add_molecule_tag, set_analysis_window  # noqa: E402

_SMD = Path(__file__).parent / "fixtures" / "smd_4mol.hdf5"
_CURATION = "it holds curation (labels, tags or an audit log)"


def _key(project: Path) -> str:
    return read_molecules(project)["molecule_key"][0].decode()


def _label(project: Path) -> None:
    labels.accept(project, _key(project), labeler="curator")


def _tag(project: Path) -> None:
    add_molecule_tag(project, _key(project), "revisit", labeler="curator")


def _window(project: Path) -> None:
    """Log one row in ``/settings/molecule_audit``."""
    set_analysis_window(project, _key(project), 1, 9, labeler="curator")


_EDITS: dict[str, tuple[Callable[[Path], None], str]] = {
    "label": (_label, "labels/table"),
    "tag": (_tag, "settings/tag_audit"),
    "molecule-audit": (_window, "settings/molecule_audit"),
}


@pytest.fixture
def job(tmp_path: Path) -> MovieJob:
    """A movie whose output name is taken by an analysis-only import."""
    movie = _movie_a(tmp_path)
    output = tmp_path / f"{movie.stem}.tether"
    import_analysis_only_project(output, source=read_smd(_SMD), source_name=_SMD.name)
    return MovieJob(movie_path=movie, output_path=output)


def _run(job: MovieJob, policy: str) -> BatchSummary:
    return run_batch(
        [job], policy=policy, overwrite=True, idealize=False, extract_options=_options()
    )


def _planned_action(job: MovieJob, policy: str, *, overwrite: bool = True) -> str:
    request = services.BatchRequest(
        movies=(str(job.movie_path),),
        out_dir=str(job.output_path.parent),
        policy=policy,
        overwrite=overwrite,
        idealize=False,
    )
    (planned,) = services.batch.plan(request).movies
    assert planned.output == job.output_path
    return planned.action


def _assert_refused(job: MovieJob, policy: str, reason: str, remedy: str) -> None:
    before = job.output_path.read_bytes()

    stages = _run(job, policy).results[0].stages

    assert stages[STAGE_EXTRACT].status == STATUS_FAILED
    error = stages[STAGE_EXTRACT].error or ""
    assert reason in error and remedy in error
    assert stages[STAGE_CORRECT].status == STATUS_BLOCKED
    assert job.output_path.read_bytes() == before
    action = _planned_action(job, policy)
    assert action.startswith("exists, incomplete: will fail; ")
    assert reason in action and remedy in action
    # Without --overwrite the movie fails too, and the plan must not advise --overwrite.
    assert _planned_action(job, policy, overwrite=False) == action


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("edit", _EDITS)
def test_an_incomplete_output_with_curation_is_not_replaced(
    job: MovieJob, edit: str, policy: str
) -> None:
    write, log = _EDITS[edit]
    write(job.output_path)
    with h5py.File(job.output_path, "r") as f:  # this edit is the only history
        logs = [name for _, name in _EDITS.values() if name in f and len(f[name])]
    assert logs == [log]

    _assert_refused(job, policy, _CURATION, "move the existing project")


@pytest.mark.parametrize("policy", POLICIES)
def test_a_condition_audit_log_counts_as_curation(job: MovieJob, policy: str) -> None:
    with h5py.File(job.output_path, "r+") as f:
        conditions._append_condition_audit(
            f,
            event="rekey",
            from_id="a",
            to_id="b",
            n_molecules=4,
            labeler="curator",
            timestamp="2026-12-24T00:00:00Z",
            reason="",
        )

    _assert_refused(job, policy, _CURATION, "move the existing project")


def test_a_truncated_project_is_not_replaced(job: MovieJob) -> None:
    # Its curation cannot be read, so nobody can say that it holds none.
    _label(job.output_path)
    whole = job.output_path.read_bytes()
    job.output_path.write_bytes(whole[: len(whole) // 2])

    _assert_refused(job, "warn", "it cannot be checked for curation", "move or delete the file")


@pytest.mark.parametrize("policy", POLICIES)
def test_an_incomplete_output_without_curation_is_still_replaced(
    job: MovieJob, policy: str
) -> None:
    assert _planned_action(job, policy) == "exists, incomplete: will be overwritten (--overwrite)"

    stages = _run(job, policy).results[0].stages

    assert stages[STAGE_EXTRACT].status == STATUS_DONE
    assert read_analysis_only_marker(job.output_path) is None  # the extraction, not the import
    assert len(read_molecules(job.output_path)) == 3
