# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``export_plot``: the files of a composed figure, with no Qt module (#377, FR-PLOT).

The tests draw two series of a small store with ``compose_plot`` and check:

* the four files are written, with the footer and with a provenance record for each series: its
  frame time and the source of it, and its stale-fit choice;
* a copy of a drawn figure, made with ``pickle``, exports to the same bytes for each plot of the
  registry: the Analyze section exports such a copy;
* the stamp at the bottom edge covers no axis label;
* an equal figure gives the same bytes at the same ``created_utc``;
* a failed export leaves the earlier files as they were, and no temporary name.
"""

from __future__ import annotations

import json
import pickle
import re
from dataclasses import replace

import numpy as np
import pytest

from tether.services.exports import export_plot, figure_files, figure_stem
from tether.services.plots import PLOTS, PlotOutcome, PlotSeries, compose_plot

MODEL = "vbconhmm"
WHEN = "2026-01-01T00:00:00+00:00"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    """Six molecules of one movie with a two-state model; molecules 1 and 4 have stale fits."""
    from _analysis_store import build_store_with_model

    n, t = 6, 40
    states = np.array([[(j // (4 + i)) % 2 for j in range(t)] for i in range(n)])
    project, keys = build_store_with_model(
        tmp_path_factory.mktemp("export"),
        states,
        np.array([0.25, 0.75]),
        stale=[False, True, False, False, True, False],
        model_name=MODEL,
    )
    return project.path, keys


def _outcome(store, plot_id: str, **changes: object) -> PlotOutcome:
    path, keys = store
    outcome = compose_plot(
        path,
        plot_id,
        [PlotSeries("early", keys[:3], include_stale=True), PlotSeries("late", keys[3:])],
        model_name=MODEL,
        frame_times={"mov-1": 0.05},
        **changes,
    )
    assert outcome.drawn, outcome.missing
    return outcome


def _bytes(stem) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in figure_files(stem)}


def test_the_four_files_carry_the_footer_and_a_record_for_each_series(store, tmp_path) -> None:
    from tether import __version__

    outcome = _outcome(store, "population_dwell_times")
    result = export_plot(store[0], outcome, tmp_path / "dwell", created_utc=WHEN)
    assert sorted(tmp_path.glob("dwell*")) == sorted(figure_files(tmp_path / "dwell"))
    assert (*result.paths.values(), result.provenance_path) == figure_files(tmp_path / "dwell")
    svg = result.paths["svg"].read_text(encoding="utf-8")
    kind = "plot:population_dwell_times"
    # The footer names the version (#946), so its last line has the kind and the time only.
    assert outcome.footer.endswith(f"Tether {__version__}.")
    drawn = " ".join(" ".join(re.findall("<!-- (.*?) -->", svg, flags=re.DOTALL)).split())
    assert f"{outcome.footer} {kind} · {WHEN}" in drawn

    record = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert (record["tether_export"], record["source_project"]) == (kind, store[0].name)
    parameters = record["parameters"]
    assert parameters["footer"] == {"default": outcome.footer, "shown": outcome.footer}
    assert parameters["model_name"] == MODEL
    assert parameters["outputs"] == {f: f"dwell.{f}" for f in ("pdf", "svg", "png")}
    early, late = parameters["series"]
    assert [early["label"], late["label"]] == ["early", "late"]
    for series in (early, late):
        frame_time = series["frame_time"]
        assert (frame_time["dt"], frame_time["time_unit"]) == (0.05, "s")
        assert frame_time["source"].startswith("verified frame time")
    assert (early["include_stale"], late["include_stale"]) == (True, False)


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_a_copy_of_the_figure_exports_to_the_same_bytes(store, tmp_path, plot_id) -> None:
    """The figure with every record on it survives ``pickle``, whatever the plot."""
    from tether.analysis.plot_export import export_figure

    outcome = _outcome(store, plot_id)
    copy = pickle.loads(pickle.dumps(outcome.figure))
    written = []
    for name, figure in (("own", outcome.figure), ("copy", copy)):
        (tmp_path / name).mkdir()
        out = export_figure(
            figure,
            tmp_path / name / "plot",
            tether_export=f"plot:{plot_id}",
            source="exp.tether",
            parameters=outcome.export_parameters(),
            formats=("png",),
            dpi=50,
            created_utc=WHEN,
            data_csv=True,
        )
        written.append({p.name: p.read_bytes() for p in (tmp_path / name).iterdir()})
        assert out.data_paths
    assert written[0] == written[1]


@pytest.mark.parametrize(
    "plot_id", ["per_condition_apparent_e_histograms", "population_transition_sync_histogram2d"]
)
@pytest.mark.parametrize("footer", [None, ""])
def test_the_stamp_covers_no_axis_label(store, tmp_path, monkeypatch, plot_id, footer) -> None:
    """Without room for it, the stamp of a plot with a long id runs into the axis label.

    The stamp is a line of the footer, or of its own when the footer is hidden (#946). It is
    looked at as each file is written, because the footer has it only then.
    """
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    outcome = _outcome(store, plot_id, settings={"footer": footer})
    figure, write, seen = outcome.figure, outcome.figure.savefig, []

    def look_and_write(*args, **kwargs) -> None:
        canvas = FigureCanvasAgg(figure)
        canvas.draw()
        renderer = canvas.get_renderer()
        stamps = [t for t in figure.texts if "plot:" in t.get_text() or WHEN in t.get_text()]
        for box in (stamp.get_window_extent(renderer) for stamp in stamps):
            for ax in figure.axes:
                assert not ax.xaxis.label.get_window_extent(renderer).overlaps(box)
        seen.append(len(stamps))
        write(*args, **kwargs)

    monkeypatch.setattr(figure, "savefig", look_and_write)
    export_plot(store[0], outcome, tmp_path / "plot", created_utc=WHEN)
    assert seen == [1 if footer is None else 2] * 3


def test_an_equal_figure_exports_to_the_same_bytes(store, tmp_path) -> None:
    files = []
    for name in ("first", "second"):
        (tmp_path / name).mkdir()
        outcome = _outcome(store, "population_apparent_e_histogram")
        export_plot(store[0], outcome, tmp_path / name / "a1", created_utc=WHEN)
        files.append(_bytes(tmp_path / name / "a1"))
    assert files[0] == files[1]


@pytest.mark.parametrize("step", ["render", "publish"])
def test_a_failed_export_keeps_the_earlier_files(store, tmp_path, monkeypatch, step) -> None:
    from tether.analysis import plot_export
    from tether.services import exports

    stem = tmp_path / "a1"
    export_plot(store[0], _outcome(store, "population_state_number"), stem, created_utc=WHEN)
    before = _bytes(stem)
    names = sorted(p.name for p in tmp_path.iterdir())

    def refuse(*_args, **_kwargs):
        raise OSError("the disk is full")

    if step == "render":  # after the figure files were written, before the provenance file
        monkeypatch.setattr(plot_export, "write_provenance_sidecar", refuse)
    else:  # after two of the four files are in place
        real, done = exports.os.replace, []

        def third_fails(source, target):
            if ".previous-" not in str(source) and ".previous-" not in str(target):
                done.append(target)
                if len(done) == 3:
                    refuse()
            real(source, target)

        monkeypatch.setattr(exports.os, "replace", third_fails)
    with pytest.raises(OSError, match="the disk is full"):
        export_plot(store[0], _outcome(store, "population_apparent_e_histogram"), stem)
    monkeypatch.undo()
    assert _bytes(stem) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == names


def test_an_outcome_with_no_figure_is_refused_with_its_reason(store, tmp_path) -> None:
    missing = replace(_outcome(store, "population_state_number"), figure=None, missing="No model.")
    with pytest.raises(ValueError, match="No model"):
        export_plot(store[0], missing, tmp_path / "none")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("text", "stem"),
    [
        ("fig", "fig"),
        ("fig.pdf", "fig"),
        ("fig.PNG", "fig"),
        ("fig.provenance.json", "fig"),
        ("fig.v2", "fig.v2"),
        ("fig.v2.svg", "fig.v2"),
        (".pdf", ".pdf"),
    ],
)
def test_a_stem_loses_only_the_ending_of_an_exported_file(tmp_path, text, stem) -> None:
    assert figure_stem(tmp_path / text) == tmp_path / stem


def test_the_files_are_the_formats_that_export_figure_writes(tmp_path) -> None:
    from tether.analysis.plot_export import DEFAULT_PLOT_FORMATS

    names = [p.name for p in figure_files(tmp_path / "fig.v2")]
    assert names == [*(f"fig.v2.{f}" for f in DEFAULT_PLOT_FORMATS), "fig.v2.provenance.json"]
