# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The cancel and the stages of an extraction, without a window (#354).

* a run tells each stage as it starts, with the stages done and the stages of that run; a run
  with a map file leaves out the stages of the native fit;
* a cancel at any stage of a new project, an added movie or a new generation raises what the
  token raises, and leaves the destination and its folder as they were;
* a cancel stops the checksum of a movie between two blocks;
* a failure and Ctrl+C leave no temporary file either;
* a cancel after the publish keeps the movie and stops the feature values only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

from test_project_append import (  # noqa: E402, PLC2701
    _movie_a,
    _movie_b,
    _project_with_a,
    _read,
)
from tether.gui.tasks import CancelToken, TaskCancelled  # noqa: E402
from tether.project import extract as core  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.extract import EXTRACTION_STAGES  # noqa: E402
from tether.project.preview import STAGES  # noqa: E402
from tether.services import CommandFailed, ExtractRequest  # noqa: E402
from tether.services.extract import FEATURES_STAGE, publish_into_project, run  # noqa: E402


class _Recorder:
    """The stages of a run, and a token that is cancelled as the stage ``at`` starts."""

    def __init__(self, at: str | None = None) -> None:
        self.at, self.token = at, CancelToken()
        self.seen: list[tuple[str, int, int]] = []

    def __call__(self, name: str, done: int, total: int) -> None:
        if not self.seen or self.seen[-1][0] != name:
            self.seen.append((name, done, total))
        if name == self.at:
            self.token.cancel()

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(name for name, _done, _total in self.seen)


def _request(movie: Path, output: Path, **fields) -> ExtractRequest:
    return ExtractRequest(movie=str(movie), output=str(output), **fields)


def _state(folder: Path) -> dict[str, bytes]:
    """The files of ``folder`` and their bytes, without the lock files that a lock leaves."""
    return {
        path.name: path.read_bytes()
        for path in folder.iterdir()
        if path.is_file() and ".tether.lock" not in path.name
    }


def _publish(project: Path, movie: Path, watch: _Recorder, **kwargs):
    with lock.publish_lock(project) as guard:
        return publish_into_project(
            _request(movie, project),
            publish_guard=guard,
            cancel=watch.token,
            on_stage=watch,
            **kwargs,
        )


def test_the_stages_are_the_previews_between_the_read_and_the_write() -> None:
    assert ("read", *STAGES, "write") == EXTRACTION_STAGES


def test_a_run_tells_each_stage_as_it_starts(tmp_path) -> None:
    watch = _Recorder()
    result = run(
        _request(_movie_a(tmp_path), tmp_path / "new.tether"), cancel=watch.token, on_stage=watch
    )
    assert result.summary.n_molecules > 0
    assert watch.seen == [(name, done, 9) for done, name in enumerate(EXTRACTION_STAGES)]


def test_a_map_file_run_leaves_out_the_stages_of_the_fit(tmp_path) -> None:
    from tether.imaging.calibrate import read_calibration, save_map

    movie = _movie_a(tmp_path)
    made = run(_request(movie, tmp_path / "first.tether")).summary
    fitted = read_calibration(tmp_path / "first.tether", made.calibration_id)
    map_file = save_map(fitted, tmp_path / "map.npz")
    watch = _Recorder()
    run(
        _request(movie, tmp_path / "new.tether", map_path=str(map_file)),
        on_stage=watch,
    )
    names = ("read", "split", "detect", "colocalize", "extract", "write")
    assert watch.seen == [(name, done, 6) for done, name in enumerate(names)]


@pytest.mark.parametrize("stage", EXTRACTION_STAGES)
@pytest.mark.parametrize("into", ["new project", "added movie", "new generation"])
def test_a_cancel_at_any_stage_leaves_everything_as_it_was(tmp_path, into, stage) -> None:
    watch = _Recorder(at=stage)
    movie = _movie_b(tmp_path)
    if into == "new project":
        before = _state(tmp_path)
        with pytest.raises(TaskCancelled):
            run(_request(movie, tmp_path / "new.tether"), cancel=watch.token, on_stage=watch)
    else:
        project = _project_with_a(tmp_path)
        before = _state(tmp_path)
        with pytest.raises(TaskCancelled):
            _publish(project, movie if into == "added movie" else _movie_a(tmp_path), watch)
    assert watch.names == EXTRACTION_STAGES[: EXTRACTION_STAGES.index(stage) + 1]
    assert _state(tmp_path) == before


def test_a_cancel_stops_the_checksum_between_two_blocks(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(core, "_HASH_CHUNK", 1024)
    movie = _movie_a(tmp_path)
    assert movie.stat().st_size > 10 * 1024
    token, reads = CancelToken(), []

    def check() -> None:
        reads.append(True)
        if len(reads) == 3:
            token.cancel()
        token.raise_if_cancelled()

    with pytest.raises(TaskCancelled):
        core._hash_movie(movie, check)
    assert len(reads) == 3


@pytest.mark.parametrize("error", [OSError("the disk is full"), KeyboardInterrupt()])
def test_a_write_that_stops_leaves_no_temporary_file(tmp_path, monkeypatch, error) -> None:
    movie = _movie_a(tmp_path)
    before = _state(tmp_path)

    def stops(*_args, **_kwargs):
        assert list(tmp_path.glob("new.tether.*.tmp"))
        raise error

    monkeypatch.setattr(core, "_record_generation_inputs", stops)
    expected = CommandFailed if isinstance(error, OSError) else KeyboardInterrupt
    with pytest.raises(expected):
        run(_request(movie, tmp_path / "new.tether"))
    assert _state(tmp_path) == before


def test_a_cancel_after_the_publish_stops_the_feature_values_only(tmp_path) -> None:
    project, movie = _project_with_a(tmp_path), _movie_b(tmp_path)
    watch = _Recorder(at=FEATURES_STAGE)
    result = _publish(project, movie, watch, compute_features=True)
    assert result.appended and result.n_feature_values is None
    assert result.feature_error == "cancelled"
    assert len(_read(project)["movies"]) == 2
    names = (*EXTRACTION_STAGES, FEATURES_STAGE)
    assert watch.seen == [(name, done, 10) for done, name in enumerate(names)]
