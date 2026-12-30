# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A set version with biological replicates is drawn with the intervals over them (#946).

No caller passes the replicates: the figure reads them from the frozen version, as ADR-0180
asks. The tests draw the FRET histogram in the two places that a user has: the Analyze page and
``tether.services.snapshots.export_result``. The histogram with the band has the intervals without
a request, and the other one with **Error bars over replicates** (#2459). A finished curation does
not change what the page draws of a version. ``tether plot`` draws a saved composition with its
error bars.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import shutil

import numpy as np
import pytest

pytest.importorskip("matplotlib")
h5py = pytest.importorskip("h5py")

from _analysis_store import build_replicate_store  # noqa: E402
from test_analysis_footer import drawn_footer  # noqa: E402
from tether.analysis import footer as ft  # noqa: E402
from tether.analysis.replicates import ReplicateLevel  # noqa: E402
from tether.io.schema import TABLE  # noqa: E402
from tether.project import Project  # noqa: E402
from tether.project import analysis_sets as sets  # noqa: E402
from tether.project import curation_finishes as cf  # noqa: E402
from tether.project.correction_states import Actor, AnalysisMode  # noqa: E402
from tether.services.compositions import PlotComposition, read_composition  # noqa: E402
from tether.services.exports import PlotRequest, run_plot  # noqa: E402
from tether.services.plots import ALL_MOLECULES, PlotSeries  # noqa: E402
from tether.services.snapshots import export_result  # noqa: E402

BAND = "population_apparent_e_histogram_ci"
HISTOGRAM = "population_apparent_e_histogram"
ME = Actor.person("A. Curator")
NESTED = "The error bars are pointwise 95% CIs over biological replicates."
NESTED_LABEL = "Pointwise 95% CI, 3 biological replicates (nested)"
LEVEL = f"{ft.NESTED}: 3 biological replicates, 6 movies, 36 molecules."

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))


@pytest.fixture
def owner(tmp_path):
    """Six movies of three preparations, with every molecule undecided, and a set of them all."""
    project, movies = build_replicate_store(tmp_path)
    with h5py.File(project.path, "r+") as f:
        rows = np.concatenate([f["movies"][TABLE][()][:1]] * len(movies))
        rows["movie_id"] = [m.encode() for m in movies]
        rows["sha256"] = [str(i).encode() * 64 for i in range(len(movies))]
        del f["movies"][TABLE]
        f["movies"].create_dataset(TABLE, data=rows, maxshape=(None,))
        keys = tuple(k.decode() for k in f["molecules"][TABLE]["molecule_key"])
    replicates = {m: f"preparation {i // 2 + 1}" for i, m in enumerate(movies)}
    definition = sets.AnalysisSetDefinition(
        "days",
        AnalysisMode.APPARENT,
        {sets.OWNER: keys},
        kinetic=False,
        biological_replicates={sets.OWNER: replicates},
    )
    project = Project.open(project.path)
    project.acquire_lock()
    saved = sets.save_analysis_set(project, definition, ME)
    yield project, sets.freeze_analysis_set(project, saved.set_id, ME)
    project.release_lock()


def test_a_result_export_draws_the_intervals_of_the_set(owner, tmp_path) -> None:
    project, version = owner
    composition = PlotComposition(BAND, str(project.path), (PlotSeries("days", version),))
    out = export_result(project, composition, tmp_path / "result", ME)

    lines = out.files.data_paths["intervals"].read_text(encoding="utf-8").splitlines()
    rows = list(csv.DictReader(line for line in lines if not line.startswith("#")))
    assert rows and {row["level"] for row in rows} == {"nested"}
    assert any(float(row["ci_low"]) < float(row["value"]) < float(row["ci_high"]) for row in rows)
    parameters = json.loads(out.files.provenance_path.read_bytes())["parameters"]
    for text in (LEVEL, NESTED, "Analysis set: days, version 1."):
        assert text in out.snapshot.footer == parameters["footer"]["shown"]


@pytest.mark.gui
@pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
@pytest.mark.parametrize("finished", [False, True])
def test_the_page_draws_the_intervals_of_the_set(qtbot, owner, finished) -> None:
    from tether.gui.analysis_section import AnalysisSection

    project, version = owner
    if finished:
        cf.finish_curation(project, "m0", cf.Undecided.KEEP, ME)
    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    try:
        page.set_project(project.path)
        page.set_plot(BAND)
        assert page.outcome.drawn and not page.outcome.intervals  # the band from the molecules
        page.add_series(PlotSeries("days", version))
        page.remove_series(0)
        assert page.outcome.drawn, page.outcome.missing
        ((interval, *_),) = page.outcome.intervals
        assert interval.level is ReplicateLevel.NESTED
        for text in (LEVEL, NESTED, "Analysis set: days, version 1."):
            assert text in page.outcome.footer == drawn_footer(page.figure)
    finally:
        page.close()


@pytest.mark.gui
@pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")
def test_the_box_of_the_page_and_a_result_export_give_the_same_intervals(
    qtbot, owner, tmp_path
) -> None:
    """With the box on, a layer of a set version is nested in its biological replicates (#2459)."""
    from tether.gui.analysis_section import AnalysisSection

    project, version = owner
    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    try:
        page.set_project(project.path)
        page.set_plot(HISTOGRAM)
        page.add_series(PlotSeries("days", version))
        page.remove_series(0)
        assert page.outcome.drawn and not page.outcome.intervals
        page.setting_fields["intervals"].click()
        ((drawn,),) = page.outcome.intervals
        settings = page.settings
    finally:
        page.close()
    assert drawn.level is ReplicateLevel.NESTED and drawn.drawn
    assert drawn.label == NESTED_LABEL

    series = (PlotSeries("days", version),)
    composition = PlotComposition(
        HISTOGRAM, str(project.path), series, settings=tuple(settings.items())
    )
    out = export_result(project, composition, tmp_path / "result", ME)
    parameters = json.loads(out.files.provenance_path.read_bytes())["parameters"]
    assert parameters["series"][0]["intervals"] == [drawn.record()]
    lines = out.files.data_paths["intervals"].read_text(encoding="utf-8").splitlines()
    rows = list(csv.DictReader(line for line in lines if not line.startswith("#")))
    assert [float(row["ci_low"]) for row in rows] == drawn.low.tolist()
    assert [float(row["ci_high"]) for row in rows] == drawn.high.tolist()


@pytest.mark.parametrize(
    ("over", "label"),
    [
        ({}, "Pointwise 95% CI, 6 movies (technical variation only)"),
        ({"project": "copy.tether"}, "Pointwise 95% CI, 6 movies (technical variation only)"),
        ({"analysis_set": "days", "by": "A. Curator"}, NESTED_LABEL),
    ],
    ids=["its project", "another project", "a set"],
)
def test_tether_plot_draws_the_error_bars_of_a_saved_composition(
    owner, tmp_path, over, label
) -> None:
    """The file of version 9 keeps the box, and the data of the command decides the level."""
    project, _version = owner
    project.release_lock()  # the command takes it for the result snapshot
    if "project" in over:
        over = {"project": str(shutil.copy(project.path, tmp_path / over["project"]))}
    composition = PlotComposition(
        HISTOGRAM,
        str(project.path),
        (PlotSeries(ALL_MOLECULES, None),),
        settings=(("intervals", True),),
    )
    path = tmp_path / "plot.json"
    path.write_text(composition.to_text(), encoding="utf-8")
    assert json.loads(path.read_bytes())["version"] == 9
    assert read_composition(path) == composition

    out = tmp_path / "out"
    out.mkdir()
    result = run_plot(
        PlotRequest(composition=str(path), output=str(out / "fig.svg"), data_csv=True, **over)
    )
    ((drawn,),) = result.outcome.intervals
    assert drawn.drawn and drawn.label == label
    parameters = json.loads((out / "fig.provenance.json").read_bytes())["parameters"]
    assert parameters["series"][0]["intervals"] == [drawn.record()]
    assert result.files.data_paths["intervals"].is_file()
