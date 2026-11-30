# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""One damaged movie-metadata record touches only its own movie's frame time (#1612), headless.

The trace load reads each movie's verified frame time from ``/movies/metadata/<movie_id>``
(#1517). Before #1612 one damaged record decided for the whole project: a missing attribute
emptied the map, so every movie lost its verified frame time, and an origin outside
``ORIGINS`` raised out of ``traces_from_store``, so the traces did not load at all. Now that
movie alone has no frame time (a frame-index axis), the others keep theirs, and the damage is
reported as a warning, never shown as a verified value.
"""

from __future__ import annotations

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402

from _gui_harness import build_project, needs_qt  # noqa: E402

_GOOD, _BAD = "mov-1", "mov-2"


def _two_movie_project(tmp_path):
    """Four molecules: two on ``mov-1`` (0.05 s), two on ``mov-2`` (0.1 s), both confirmed."""
    from tether.project.movie_metadata import confirm_frame_time, set_frame_time

    project = build_project(tmp_path, n=4)
    with h5py.File(project.path, "r+") as f:
        movies = f["movies/table"]
        row = movies[0]
        row["movie_id"] = _BAD
        movies.resize((2,))
        movies[1] = row
        molecules = f["molecules/table"][:]
        molecules["movie_id"][2:] = _BAD.encode()
        f["molecules/table"][:] = molecules
    for movie_id, seconds in ((_GOOD, 0.05), (_BAD, 0.1)):
        set_frame_time(project.path, movie_id, seconds)
        confirm_frame_time(project.path, movie_id)
    return project


def _damage(path, *, drop: str | None = None, origin: str | None = None) -> None:
    with h5py.File(path, "r+") as f:
        attrs = f[f"movies/metadata/{_BAD}"].attrs
        if drop is not None:
            del attrs[drop]
        if origin is not None:
            attrs["frame_time_origin"] = origin


def _by_movie(views) -> dict[str, list[float | None]]:
    out: dict[str, list[float | None]] = {}
    for view in views:
        out.setdefault(view.movie_id, []).append(view.frame_time)
    return out


def test_the_fixture_gives_each_movie_its_own_verified_frame_time(tmp_path) -> None:
    from tether.gui.shell import _movie_frame_times, traces_from_store

    project = _two_movie_project(tmp_path)
    assert _movie_frame_times(project.path) == {_GOOD: 0.05, _BAD: 0.1}
    assert _by_movie(traces_from_store(project)) == {_GOOD: [0.05] * 2, _BAD: [0.1] * 2}


def test_a_record_missing_an_attribute_hides_only_its_own_frame_time(tmp_path) -> None:
    from tether.gui.shell import _movie_frame_times, traces_from_store

    project = _two_movie_project(tmp_path)
    _damage(project.path, drop="pixel_size_um")

    assert _movie_frame_times(project.path) == {_GOOD: 0.05, _BAD: None}
    assert _by_movie(traces_from_store(project)) == {_GOOD: [0.05] * 2, _BAD: [None] * 2}


def test_a_record_with_an_invalid_origin_still_lets_the_traces_load(tmp_path) -> None:
    from tether.gui.shell import _movie_frame_times, traces_from_store

    project = _two_movie_project(tmp_path)
    _damage(project.path, origin="bogus")

    assert _movie_frame_times(project.path) == {_GOOD: 0.05, _BAD: None}
    assert _by_movie(traces_from_store(project)) == {_GOOD: [0.05] * 2, _BAD: [None] * 2}


def test_the_per_movie_reader_names_the_damaged_record(tmp_path) -> None:
    from tether.project.movie_metadata import read_movie_metadata, read_movie_metadata_each
    from tether.services.movie_import import read_frame_times_each

    project = _two_movie_project(tmp_path)
    _damage(project.path, origin="bogus")

    records, damaged = read_movie_metadata_each(project.path)
    assert list(records) == [_GOOD]
    assert list(damaged) == [_BAD] and "bogus" in damaged[_BAD]
    with pytest.raises(ValueError, match="bogus"):  # the strict reader keeps refusing it
        read_movie_metadata(project.path)

    times, damaged = read_frame_times_each(project.path)
    assert [(t.movie_id, t.seconds, t.verified) for t in times] == [(_GOOD, 0.05, True)]
    assert list(damaged) == [_BAD]


@needs_qt
@pytest.mark.gui
@pytest.mark.parametrize(
    "damage", [{"drop": "pixel_size_um"}, {"origin": "bogus"}], ids=["missing", "origin"]
)
def test_opening_a_project_reports_the_damaged_record(section_shell, tmp_path, damage) -> None:
    from tether.gui.messages import Level

    project = _two_movie_project(tmp_path)
    _damage(project.path, **damage)
    shell = section_shell("prepare", project=project.path)

    assert _by_movie(shell._traces) == {_GOOD: [0.05] * 2, _BAD: [None] * 2}
    warnings = [m.text for m in shell.messages.history if m.level is Level.WARNING]
    assert any(_BAD in text and "frame time" in text.lower() for text in warnings), warnings
    assert not any(_GOOD in text for text in warnings), warnings


@needs_qt
@pytest.mark.gui
def test_opening_a_project_reads_the_frame_time_records_once(
    section_shell, tmp_path, monkeypatch
) -> None:
    """The warning comes from the read the traces used, not a second one after install (#1644).

    A second read could raise something other than a ``ServiceError`` after the project was
    installed, so ``load_project`` would raise instead of returning it, and the file could
    change in between, so the warning could disagree with the installed frame times.
    """
    from tether.gui.messages import Level
    from tether.services import movie_import

    project = _two_movie_project(tmp_path)
    _damage(project.path, origin="bogus")
    shell = section_shell("prepare", project=False)
    real = movie_import.read_frame_times_each
    calls: list[object] = []

    def once_then_fail(path):
        calls.append(path)
        if len(calls) > 1:
            raise RuntimeError("the frame-time records were read a second time")
        return real(path)

    monkeypatch.setattr(movie_import, "read_frame_times_each", once_then_fail)

    assert shell.load_project(project.path) is not None
    assert len(calls) == 1
    assert _by_movie(shell._traces) == {_GOOD: [0.05] * 2, _BAD: [None] * 2}
    warnings = [m.text for m in shell.messages.history if m.level is Level.WARNING]
    assert any(_BAD in text and "frame time" in text.lower() for text in warnings), warnings
    assert not any(_GOOD in text for text in warnings), warnings
