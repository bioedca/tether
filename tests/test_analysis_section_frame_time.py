# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Analyze section binds ``dt`` from the movies' verified frame times (#376).

Headless ``pytest-qt`` tests (``QT_QPA_PLATFORM=offscreen``). A two-movie store (rows 0-1 in
``mov-1``, rows 2-3 in ``mov-2``) is drawn as the dwell-time survival. They check:

* by default the section reads the frame times with the shell's ``_movie_frame_times`` (the
  #911 record), and only for a plot with a time axis or a rate;
* a shared verified frame time draws the dwell axis in seconds and the status line names it;
* movies with different frame times show the refusal in the preview, never a figure;
* no verified frame time draws the axis in frames, with the warning shown above the figure.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

from tether.services.plots import ALL_MOLECULES, PlotSeries

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

MODEL = "vbconhmm"
DWELL = "population_dwell_times"


@pytest.fixture
def two_movies(tmp_path):
    import h5py

    from _analysis_store import build_store_with_model

    n, t = 4, 40
    states = np.array([[(j // (4 + i)) % 2 for j in range(t)] for i in range(n)])
    project, _keys = build_store_with_model(
        tmp_path, states, np.array([0.25, 0.75]), model_name=MODEL
    )
    with h5py.File(project.path, "r+") as handle:
        table = handle["molecules"]["table"][:]
        table["movie_id"][2:] = b"mov-2"
        handle["molecules"]["table"][:] = table
    return project.path


def _section(qtbot, frame_times=None, status=None):
    from tether.gui.analysis_section import AnalysisSection

    page = AnalysisSection(status=status, frame_times=frame_times)
    qtbot.addWidget(page.widget)
    return page


def _dwell_axis(page) -> str:
    return page.figure.axes[-1].get_xlabel()


def test_the_section_reads_the_shells_verified_frame_times_by_default(
    qtbot, two_movies, monkeypatch
) -> None:
    from tether.gui import shell

    calls: list[object] = []

    def reader(path):
        calls.append(path)
        return {"mov-1": 0.05, "mov-2": 0.05}

    monkeypatch.setattr(shell, "_movie_frame_times", reader)
    page = _section(qtbot)
    try:
        page.set_project(two_movies)
        page.set_plot("population_apparent_e_histogram")
        page.add_series(PlotSeries(ALL_MOLECULES, None))
        assert calls == []  # no time axis: the frame times are not read
        page.set_plot(DWELL)
        page.set_model(MODEL)
        outcome = page.refresh()
        assert calls and all(str(c) == str(two_movies) for c in calls)
        assert outcome.drawn, outcome.missing
        assert outcome.frame_times[0].dt == 0.05
        assert _dwell_axis(page) == "Dwell time (s)"
    finally:
        page.close()


def test_a_shared_frame_time_draws_seconds_and_the_status_names_it(qtbot, two_movies) -> None:
    lines: list[str] = []
    page = _section(qtbot, frame_times=lambda _p: {"mov-1": 0.1, "mov-2": 0.1}, status=lines.append)
    try:
        page.set_project(two_movies)
        page.set_plot(DWELL)
        page.set_model(MODEL)
        page.add_series(PlotSeries(ALL_MOLECULES, None))
        assert page.figure is not None, page.empty_text
        assert _dwell_axis(page) == "Dwell time (s)"
        assert page.stale_warning_text is None
        assert lines and "0.1 s per frame" in lines[-1]
    finally:
        page.close()


def test_movies_with_different_frame_times_show_the_refusal(qtbot, two_movies) -> None:
    page = _section(qtbot, frame_times=lambda _p: {"mov-1": 0.1, "mov-2": 0.05})
    try:
        page.set_project(two_movies)
        page.set_plot(DWELL)
        page.set_model(MODEL)
        page.add_series(PlotSeries(ALL_MOLECULES, None))
        assert page.figure is None
        assert page.canvas is None
        assert "different frame times" in page.empty_text
        assert "mov-2: 0.05 s per frame" in page.empty_text
    finally:
        page.close()


def test_no_verified_frame_time_draws_frames_with_a_visible_warning(qtbot, two_movies) -> None:
    lines: list[str] = []
    page = _section(qtbot, frame_times=lambda _p: {}, status=lines.append)
    try:
        page.set_project(two_movies)
        page.set_plot(DWELL)
        page.set_model(MODEL)
        page.add_series(PlotSeries(ALL_MOLECULES, None))
        assert page.figure is not None, page.empty_text
        assert _dwell_axis(page) == "Dwell time (frames)"
        warning = page.stale_warning_text
        assert warning is not None and "per frame, not per second" in warning
        assert lines and "in frames" in lines[-1]
    finally:
        page.close()
