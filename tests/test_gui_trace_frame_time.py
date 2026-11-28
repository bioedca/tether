# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The trace view takes each movie's frame time from the #911 record (#1517), headless.

A frame time given on the Import dock lives in ``/movies/metadata/<movie_id>``, and the frozen
``/movies/table.frame_time`` keeps the file's value. The rule (PRD §7.4, #941): a seconds axis
comes only from a **verified** frame time, a file's own or a user's after the separate confirm.
A given, not yet confirmed value leaves the frame-index axis, and the Import dock shows it as
"from you, not verified". After a confirm the loaded traces take the value without reopening the
project, and a reopened project reads it again from the record.
"""

from __future__ import annotations

import pytest

pytest.importorskip("numpy")
pytest.importorskip("h5py")

import h5py  # noqa: E402

from _gui_harness import build_project, needs_qt  # noqa: E402


def _table_frame_times(path) -> list[float]:
    with h5py.File(path, "r") as f:
        return [float(v) for v in f["movies/table"]["frame_time"]]


def test_only_a_verified_record_gives_the_traces_a_frame_time(tmp_path) -> None:
    from tether.gui.shell import traces_from_store
    from tether.project.movie_metadata import confirm_frame_time, set_frame_time

    project = build_project(tmp_path)
    (movie_id,) = {str(m) for m in _movie_ids(project.path)}
    assert {v.frame_time for v in traces_from_store(project)} == {None}

    set_frame_time(project.path, movie_id, 0.05)  # given, not verified
    assert {v.frame_time for v in traces_from_store(project)} == {None}

    confirm_frame_time(project.path, movie_id)
    assert [v.frame_time for v in traces_from_store(project)] == [pytest.approx(0.05)] * 3
    assert _table_frame_times(project.path) == [0.0]  # the frozen field is not rewritten


def _movie_ids(path) -> list[str]:
    with h5py.File(path, "r") as f:
        return [
            m.decode() if isinstance(m, bytes) else str(m) for m in f["movies/table"]["movie_id"]
        ]


@needs_qt
def test_a_confirmed_frame_time_reaches_the_trace_dock_without_reopening(section_shell) -> None:
    shell = section_shell("prepare")
    dock = shell.trace_dock
    page = shell.import_page
    (time,) = page.frame_times
    assert not dock.seconds_available

    assert page.give_frame_time(time.movie_id, 0.1)
    assert not dock.seconds_available  # not verified: frame index only
    assert all(t.frame_time is None for t in shell._traces)

    assert page.confirm_frame_time(time.movie_id)
    assert dock.seconds_available
    assert dock.trace.frame_time == pytest.approx(0.1)
    assert all(t.frame_time == pytest.approx(0.1) for t in shell._traces)
    dock.set_time_mode("seconds")
    assert dock.time_mode == "seconds"

    # A corrected value is a new, unverified one: the seconds axis goes until it is confirmed.
    assert page.give_frame_time(time.movie_id, 0.2)
    assert not dock.seconds_available and dock.time_mode == "frames"
    assert page.confirm_frame_time(time.movie_id)
    assert dock.trace.frame_time == pytest.approx(0.2)

    path = shell.project_path
    assert _table_frame_times(path) == [0.0]
    reopened = section_shell("prepare", project=path)
    assert reopened.trace_dock.trace.frame_time == pytest.approx(0.2)
