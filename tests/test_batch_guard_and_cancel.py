# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A batch run into one project under the caller's lock check, and one that is cancelled (#645)."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
h5py = pytest.importorskip("h5py")
pytest.importorskip("tifffile")

from test_batch_into import (  # noqa: E402, PLC2701
    _folder,
    _idealize_recorder,
    _into_jobs,
    _movies,
    _n_molecules,
)
from test_project_append import _no_stage_left  # noqa: E402, PLC2701
from tether.gui.tasks import CancelToken  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.batch import BatchProgress, MovieJob, run_batch_into  # noqa: E402
from tether.project.extract import EXTRACTION_STAGES  # noqa: E402
from tether.services.base import RequestRefused  # noqa: E402
from tether.services.batch import BatchRequest, run  # noqa: E402


class _CancelAt(BatchProgress):
    """Cancel the run when movie ``movie`` starts stage ``stage``; keep every stage told."""

    def __init__(self, token: CancelToken, movie: int = 0, stage: str = "") -> None:
        self.token, self.at, self.movie, self.stages = token, (movie, stage), 0, []

    def movie_started(self, index: int, total: int, job: MovieJob) -> None:
        self.movie = index

    def extract_stage(self, name: str, done: int, total: int) -> None:
        self.stages.append((self.movie, name, done, total))
        if (self.movie, name) == self.at:
            self.token.cancel()


def _request(folder: Path, project: Path, **fields) -> BatchRequest:
    return BatchRequest(movies=(str(folder),), into=str(project), idealize=False, **fields)


def test_a_run_under_the_lock_of_its_caller_takes_no_lock_and_makes_no_project(
    tmp_path: Path, monkeypatch
) -> None:
    folder, project = _folder(tmp_path, 3), tmp_path / "P.tether"
    checks: list[str] = []

    absent = run(_request(folder, project), guard=lambda: checks.append("absent")).summary
    assert absent.n_failed == 3 and not project.exists()

    first = BatchRequest(movies=(str(folder / "movie_000.tif"),), into=str(project), idealize=False)
    assert run(first).summary.n_ok == 1
    with lock.publish_lock(project) as held:
        nonce = lock.read_lock(project).nonce
        with monkeypatch.context() as patch:
            patch.setattr(lock, "publish_lock", lambda *_: pytest.fail("a second writer claim"))

            def guard() -> None:
                held()
                checks.append(lock.read_lock(project).nonce)

            summary = run(_request(folder, project), guard=guard).summary
    assert summary.n_ok == 3 and len(_movies(project)) == 3
    assert summary.results[0].stages["extract"].status == "skipped"
    assert sum(result.n_molecules for result in summary.results) == _n_molecules(project)
    assert all(result.n_molecules for result in summary.results)
    assert set(checks) <= {"absent", nonce} and nonce in checks


def test_a_lost_lock_of_the_caller_fails_the_movies_and_writes_nothing(tmp_path: Path) -> None:
    folder, project = _folder(tmp_path, 2), tmp_path / "P.tether"
    run(BatchRequest(movies=(str(folder / "movie_000.tif"),), into=str(project), idealize=False))
    before = project.read_bytes()

    def lost() -> None:
        raise lock.LockError("the lock is not ours")

    summary = run(_request(folder, project), guard=lost).summary
    assert "the lock is not ours" in summary.results[1].failures[0].error
    assert project.read_bytes() == before


def test_a_cancelled_run_keeps_the_movies_that_are_in_and_a_later_one_does_the_rest(
    tmp_path: Path,
) -> None:
    folder, project = _folder(tmp_path, 3), tmp_path / "P.tether"
    token = CancelToken()
    watch = _CancelAt(token, 2, "write")

    cut = run(_request(folder, project), progress=watch, cancel=token).summary
    assert (cut.cancelled, cut.n_movies, cut.n_not_reached) == (True, 1, 2)
    assert "correct" not in cut.results[0].stages
    assert "Cancelled: 2 movie(s) not reached; run the same movies again" in cut.format_report()
    assert len(_movies(project)) == 1
    _no_stage_left(project)
    names = [name for movie, name, _, _ in watch.stages if movie == 1]
    assert names == list(EXTRACTION_STAGES)
    assert [done for movie, _, done, _ in watch.stages if movie == 1] == list(range(len(names)))

    rest = run(_request(folder, project), cancel=CancelToken()).summary
    assert not rest.cancelled and "Cancelled" not in rest.format_report()
    assert [r.stages["extract"].status for r in rest.results] == ["skipped", "done", "done"]
    assert all(r.stages["correct"].status == "done" for r in rest.results)


def test_a_cancel_in_the_correction_defers_the_idealization(tmp_path: Path) -> None:
    movies, project = sorted(_folder(tmp_path, 2).iterdir()), tmp_path / "P.tether"
    jobs = _into_jobs(project, *movies)
    token, calls = CancelToken(), []

    def correct(*_args, **_kwargs) -> str:
        token.cancel()
        return "corrected"

    cut = run_batch_into(
        jobs, project, cancel=token, _correct=correct, _idealize=_idealize_recorder(calls)
    )
    assert cut.cancelled and cut.n_not_reached == 0 and not calls
    assert [r.stages["idealize"].status for r in cut.results] == ["deferred", "deferred"]

    rest = run_batch_into(jobs, project, cancel=CancelToken(), _idealize=_idealize_recorder(calls))
    assert len(calls) == 1 and not rest.cancelled


@pytest.mark.parametrize("observer", [{"guard": lambda: None}, {"cancel": CancelToken()}])
def test_only_a_run_into_one_project_takes_a_guard_or_a_cancel(tmp_path: Path, observer) -> None:
    request = BatchRequest(movies=(str(_folder(tmp_path, 1)),), out_dir=str(tmp_path / "out"))
    with pytest.raises(RequestRefused, match="only a run with --into"):
        run(request, **observer)
    assert not (tmp_path / "out").exists()
