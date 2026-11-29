# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A failed ``add_movie_to_project`` leaves the canonical project as it was (#1600).

``add_movie_to_project`` writes in several separate steps: ``write_calibration``,
``write_extraction``, the recorded inputs of the new trace generation (#1503), the
metadata origins and the unfinished marks of the project stages. Each step here is
let run on the staged copy and then made to fail, and the canonical file must come
out byte-for-byte unchanged, with no staged sibling left beside it, so that the same
call made again appends the movie in full instead of being refused as a duplicate.

The unguarded path does not exist: ``publish_guard=None`` is refused before the first
write step is reached.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("skimage")
pytest.importorskip("h5py")
pytest.importorskip("tifffile")

from test_project_append import _movie_b, _options, _project_with_a  # noqa: E402, PLC2701
from tether.io.generations import active_generation  # noqa: E402
from tether.project import extract as project_extract  # noqa: E402
from tether.project import lock  # noqa: E402
from tether.project.extract import ExtractionError, add_movie_to_project  # noqa: E402
from tether.project.jobs import read_recorded_inputs  # noqa: E402

#: Every write step of an append, by the name ``tether.project.extract`` calls it by.
_WRITE_STEPS = (
    "write_calibration",
    "write_extraction",
    "record_inputs_in",
    "_write_metadata_origins",
    "_mark_project_stages_unfinished",
)


class _Injected(RuntimeError):
    """The failure a test injects into one write step."""


def _staged_copies(project: Path) -> list[str]:
    """The sibling copies a guarded write stages beside ``project`` (``mkstemp``)."""
    return sorted(p.name for p in project.parent.glob(f".{project.name}.*.tmp"))


def _fail_after(monkeypatch: pytest.MonkeyPatch, step: str) -> list[object]:
    """Let ``step`` write, then raise; return the list of paths it was called on."""
    real = getattr(project_extract, step)
    seen: list[object] = []

    def fail(path, *args, **kwargs):  # noqa: ANN001, ANN202 - mirrors each step
        seen.append(path)
        real(path, *args, **kwargs)
        raise _Injected(f"{step} failed")

    monkeypatch.setattr(project_extract, step, fail)
    return seen


@pytest.mark.parametrize("step", _WRITE_STEPS)
def test_a_failed_write_step_leaves_the_project_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    project = _project_with_a(tmp_path)
    movie = _movie_b(tmp_path)
    original = project.read_bytes()

    # The injection is scoped to its own context: undoing the test's ``monkeypatch``
    # would also undo the conftest's private user-state directory, and the retry's
    # lock would then be taken in the real user profile.
    with monkeypatch.context() as injected:
        seen = _fail_after(injected, step)
        with (
            lock.publish_lock(project) as guard,
            pytest.raises(ExtractionError, match=f"{step} failed"),
        ):
            add_movie_to_project(project, movie, options=_options(), publish_guard=guard)

    assert seen, f"{step} was never reached"
    assert all(Path(path) != project for path in seen), "the step wrote into the canonical file"
    assert project.read_bytes() == original
    assert _staged_copies(project) == [], "a staged copy was left beside the project"

    # The failure left nothing behind, so the same call appends the movie in full.
    with lock.publish_lock(project) as guard:
        summary = add_movie_to_project(project, movie, options=_options(), publish_guard=guard)
    generation = active_generation(project, summary.movie_id).generation_id
    recorded = {
        (row.upstream_node, row.upstream_instance)
        for row in read_recorded_inputs(project)
        if row.node == "trace_generation" and row.instance == generation
    }
    assert recorded == {("source_movie", summary.movie_id), ("map", summary.movie_id)}


def test_an_unguarded_append_is_refused_before_any_write_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project_with_a(tmp_path)
    movie = _movie_b(tmp_path)
    original = project.read_bytes()
    reached = [_fail_after(monkeypatch, step) for step in _WRITE_STEPS]

    with pytest.raises(ExtractionError, match="writer lock"):
        add_movie_to_project(project, movie, options=_options(), publish_guard=None)

    assert not any(reached), "an unguarded append reached a write step"
    assert project.read_bytes() == original
    assert _staged_copies(project) == []
