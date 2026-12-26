# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Several named series on one figure, for all fourteen plot renderers (#371, ADR-0132, #1085).

Each acceptance criterion of #371 has its tests here:

* every renderer takes an ordered sequence of ``(label, result)`` and draws legend- or
  panel-labelled series, and a one-series sequence draws **the same bytes** as the bare
  result that ``tests/test_plot_export.py`` checks artist by artist;
* the series take their colours from the one named cycle, and re-rendering one
  composition is byte-reproducible;
* the heatmaps, the TDP and the raw FRET cloud (and the per-condition overlay and the
  event raster, whose series cannot share an axis either) are small multiples;
* two series on different grids are refused with the reason, never resampled;
* the parameters of each series reach the provenance file, per series.

The colour check reuses the contrast floor and the colour-vision model of
``tests/test_gui_theme.py`` (WCAG 2.x 3 : 1 for graphical objects; Machado et al. 2009
matrices and CIEDE2000 ≥ 10), applied against the white export background.
"""

from __future__ import annotations

import base64
import io
import itertools
import json
import re
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")

from matplotlib.collections import LineCollection, QuadMesh  # noqa: E402
from matplotlib.patches import Rectangle, StepPatch  # noqa: E402
from PIL import Image  # noqa: E402

from _analysis_store import MEANS, build_store_with_model  # noqa: E402
from test_gui_theme import _MACHADO, CVD_FLOOR, LINE_FLOOR, _ciede2000, _lab  # noqa: E402
from test_plot_export import (  # noqa: E402
    STATES,
    _anticorr_population,
    _grid_points,
    _sync_pairs,
    _two_condition_overlay,
)
from tether.analysis import plot_export as pe  # noqa: E402
from tether.analysis.cloud import (  # noqa: E402
    AlphaShape,
    alpha_shape,
    k_rmse_elbow,
    population_raw_fret_cloud,
)
from tether.analysis.crosscorr import population_cross_correlation  # noqa: E402
from tether.analysis.dwell import population_dwell_times  # noqa: E402
from tether.analysis.histogram import (  # noqa: E402
    population_apparent_e_histogram,
    population_apparent_e_histogram_ci,
    population_model_gaussian_overlay,
    population_time_signal_histogram2d,
    transition_sync_histogram2d,
)
from tether.analysis.state_number import population_state_number  # noqa: E402
from tether.analysis.successive import population_successive_frame_cloud  # noqa: E402
from tether.analysis.tdp import (  # noqa: E402
    population_transition_density,
    smooth_transition_density,
)
from tether.analysis.transition_prob import population_transition_prob_histogram  # noqa: E402
from tether.gui import theme  # noqa: E402

PINNED = "2026-01-01T00:00:00+00:00"

#: A second population: the same three molecules visit the states in another order, so
#: every result has the shape and grid of the first but different values.
OTHER_STATES = STATES[:, ::-1].copy()

OVERLAID = ("h1", "dwell", "tprob", "statenum", "xcorr", "alpha", "elbow")
SMALL_MULTIPLES = ("h2", "tdp", "cloud", "percond", "sync", "anticorr", "succ")
KINDS = OVERLAID + SMALL_MULTIPLES
#: The kinds that draw their values as a grid of coloured cells, with ``pcolormesh``.
HEATMAPS = ("h2", "tdp", "cloud", "sync", "succ")

RENDER = {
    "h1": pe.render_histogram1d,
    "h2": pe.render_histogram2d,
    "tdp": pe.render_transition_density,
    "dwell": pe.render_dwell_survival,
    "tprob": pe.render_transition_prob,
    "statenum": pe.render_state_number,
    "cloud": pe.render_raw_fret_cloud,
    "xcorr": pe.render_cross_correlation,
    "percond": pe.render_per_condition_histograms,
    "sync": pe.render_transition_sync_histogram2d,
    "alpha": pe.render_alpha_shape,
    "elbow": pe.render_state_number_elbow,
    "anticorr": pe.render_population_anticorrelation,
    "succ": pe.render_successive_frame_cloud,
}


def _results(proj, shift: float) -> dict[str, object]:
    """One result of each kind; ``shift`` changes the synthetic ones, never their grid."""
    rng = np.random.default_rng(int(shift * 10))
    overlay = _two_condition_overlay()
    if shift:
        first = overlay.histograms[0]
        counts = np.asarray(first.histogram.counts)[::-1].copy()
        flipped = replace(first, histogram=replace(first.histogram, counts=counts))
        overlay = replace(overlay, histograms=(flipped,) + overlay.histograms[1:])
    population = _anticorr_population()
    if shift:
        population = replace(population, molecules=population.molecules[::-1])
    return {
        "h1": population_apparent_e_histogram(proj),
        "h2": population_time_signal_histogram2d(proj, time_bins=6),
        "tdp": population_transition_density(proj, "vbconhmm"),
        "dwell": population_dwell_times(proj, "vbconhmm", state=1)[1],
        "tprob": population_transition_prob_histogram(proj, "vbconhmm", 0, 1),
        "statenum": population_state_number(proj, "vbconhmm"),
        "cloud": population_raw_fret_cloud(proj),
        "xcorr": population_cross_correlation(proj),
        "percond": overlay,
        "sync": transition_sync_histogram2d(_sync_pairs()[:1] if shift else _sync_pairs()),
        "alpha": alpha_shape(_grid_points() * (1.0 - 0.2 * shift), alpha=10.0),
        "elbow": k_rmse_elbow(
            np.repeat([0.2, 0.5, 0.8], 50) + rng.normal(0.0, 0.01 + 0.02 * shift, 150)
        ),
        "anticorr": population,
        "succ": population_successive_frame_cloud(proj),
    }


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    """``{kind: (wild_type, mutant)}`` results for every renderer."""
    base = tmp_path_factory.mktemp("series")
    proj_a, _ = build_store_with_model(base, STATES, MEANS, name="wt.tether")
    proj_b, _ = build_store_with_model(base, OTHER_STATES, MEANS, name="mut.tether")
    a, b = _results(proj_a, 0.0), _results(proj_b, 1.0)
    return {k: (a[k], b[k]) for k in KINDS}


def _two(results, kind):
    wt, mut = results[kind]
    return [("WT", wt), ("mutant", mut)]


#: The series each shared export draws: the bare wild type, the wild type as a one-series
#: sequence, and the wild type and the mutant as two series.
SHARED_FORMS = ("bare", "one", "two")


@pytest.fixture(scope="module")
def exported(results, tmp_path_factory):
    """``exported(kind, form)``: one export per module of a figure several tests export alike.

    Writing a figure to PDF, SVG and PNG is where these tests spend their time (#1907), and
    several tests export the very same figure with the very same arguments only to read the
    files back. Each such export is made once, on first use, into a directory of its own,
    and every later caller gets the same `PlotExportResult`. The files are read-only for the
    tests: a test reads them and never writes, moves or deletes one. A test whose figure or
    arguments differ in any way still draws and exports its own.
    """
    base = tmp_path_factory.mktemp("shared-exports")
    done: dict[tuple[str, str], pe.PlotExportResult] = {}

    def get(kind: str, form: str) -> pe.PlotExportResult:
        if form not in SHARED_FORMS:
            raise ValueError(f"no shared export of form {form!r}")
        if (kind, form) not in done:
            wt, _ = results[kind]
            series = {"bare": wt, "one": [("WT", wt)], "two": _two(results, kind)}[form]
            done[kind, form] = _export(RENDER[kind](series), base / f"{kind}-{form}")
        return done[kind, form]

    return get


def _export(fig, stem, parameters=None):
    return pe.export_figure(
        fig,
        stem,
        tether_export="plot:t",
        source="s",
        parameters=parameters or {},
        created_utc=PINNED,
    )


def _sidecar(result) -> dict:
    return json.loads(result.provenance_path.read_text(encoding="utf-8"))


def _panels(fig) -> list:
    """The data axes of a figure, without the colour bars."""
    return [ax for ax in fig.axes if ax.get_label() != "<colorbar>"]


# ------------------------------------------------- AC 1: one series is today's figure


@pytest.mark.parametrize("kind", KINDS)
def test_a_one_series_sequence_draws_the_bare_figure_byte_for_byte(results, exported, kind):
    wt, _ = results[kind]
    bare = exported(kind, "bare")
    one = exported(kind, "one")
    for fmt in pe.DEFAULT_PLOT_FORMATS:
        assert bare.paths[fmt].read_bytes() == one.paths[fmt].read_bytes(), fmt
    # The label is not drawn on a one-series figure, but it is recorded.
    (record,) = _sidecar(one)["parameters"]["series"]
    assert record["label"] == "WT"
    assert record["result"] == type(wt).__name__
    assert "series" not in _sidecar(bare)["parameters"]


@pytest.mark.parametrize("kind", OVERLAID)
def test_overlaid_series_are_drawn_in_one_axis_with_a_label_each(results, kind):
    fig = RENDER[kind](_two(results, kind))
    legend = _panels(fig)[0].get_legend()
    assert legend is not None
    texts = [t.get_text() for t in legend.get_texts()]
    assert any(t.startswith("WT") for t in texts), texts
    assert any(t.startswith("mutant") for t in texts), texts


@pytest.mark.parametrize("kind", OVERLAID)
def test_a_series_label_starting_with_an_underscore_keeps_its_legend_entry(results, kind):
    # Matplotlib's automatic legend skips labels that start with "_"; a caller's own
    # series name must not lose its entry that way while its curve is still drawn.
    wt, mut = results[kind]
    fig = RENDER[kind]([("_control", wt), ("mutant", mut)])
    texts = [t.get_text() for t in _panels(fig)[0].get_legend().get_texts()]
    assert any(t.startswith("_control") for t in texts), texts
    assert any(t.startswith("mutant") for t in texts), texts


@pytest.mark.parametrize("kind", SMALL_MULTIPLES)
def test_series_that_cannot_share_an_axis_are_small_multiples(results, exported, kind):
    fig = RENDER[kind](_two(results, kind))
    panels = _panels(fig)
    assert [ax.get_title() for ax in panels] == ["WT", "mutant"]
    if kind in ("h2", "tdp", "cloud", "sync"):
        # One heatmap per panel, never two on one axis, and one colour bar for all.
        for ax in panels:
            assert len([c for c in ax.collections if isinstance(c, QuadMesh)]) == 1
        meshes = [c for ax in panels for c in ax.collections if isinstance(c, QuadMesh)]
        assert len({(m.norm.vmin, m.norm.vmax) for m in meshes}) == 1
        assert len([ax for ax in fig.axes if ax.get_label() == "<colorbar>"]) == 1
    display = _sidecar(exported(kind, "two"))["parameters"]["display"]
    assert display["series_layout"] == "small_multiples"


def test_the_two_dimensional_panels_show_each_series_own_values(results):
    wt, mut = results["tdp"]
    fig = pe.render_transition_density([("WT", wt), ("mutant", mut)])
    for ax, d in zip(_panels(fig), (wt, mut), strict=True):
        (mesh,) = [c for c in ax.collections if isinstance(c, QuadMesh)]
        np.testing.assert_array_equal(np.asarray(mesh.get_array()), np.asarray(d.counts).T)
    # The shared log scale spans every panel's bins.
    norm = _panels(fig)[0].collections[0].norm
    pooled = np.concatenate([np.ravel(wt.counts), np.ravel(mut.counts)])
    assert norm.vmax == pytest.approx(float(pooled.max()))


@pytest.mark.parametrize("form", ["bare", "two"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_vector_file_holds_the_cells_of_each_heatmap_as_one_image(results, exported, kind, form):
    # #2317: with one shape for each cell, a program that smooths the edge of every shape
    # lets the background show as thin lines between the cells.
    fig = RENDER[kind](results[kind][0] if form == "bare" else _two(results, kind))
    drawn = [c for ax in _panels(fig) for c in ax.collections if isinstance(c, QuadMesh)]
    assert len(drawn) == (kind in HEATMAPS) * (1 if form == "bare" else 2)
    # A colour bar is a mesh too, which Matplotlib already writes as an image.
    meshes = [c for ax in fig.axes for c in ax.findobj(QuadMesh)]
    files = exported(kind, form).paths
    svg = files["svg"].read_text(encoding="utf-8")
    assert 'id="QuadMesh' not in svg
    assert svg.count("<image ") == len(meshes)
    pdf = files["pdf"].read_bytes()
    assert pdf.count(b"/Subtype /Image") == len(meshes)
    # Only the cells are images: the axes, the text and the lines are still shapes.
    assert svg.count('id="matplotlib.axis_') == 2 * len(fig.axes)
    assert svg.count('id="text_') >= 3
    assert ('id="QuadContourSet_' in svg) == (kind in ("cloud", "succ"))
    assert b"/Type /Font" in pdf


def _colours(rgba: np.ndarray) -> np.ndarray:
    """The distinct 8-bit RGBA colours of an image, one row each (packed, so it is quick)."""
    packed = np.unique(np.ascontiguousarray(rgba, dtype="uint8").view("uint32"))
    return packed.view("uint8").reshape(-1, 4).astype(int)


@pytest.mark.parametrize("figsize", [pe.DEFAULT_FIGSIZE, (4.8, 3.6)])
@pytest.mark.parametrize("kind", HEATMAPS)
def test_the_image_of_a_heatmap_is_sharp_and_has_the_colours_of_the_png(
    results, tmp_path, kind, figsize
):
    fig = RENDER[kind](results[kind][0], figsize=figsize)
    result = pe.export_figure(
        fig,
        tmp_path / kind,
        tether_export="plot:t",
        source="s",
        parameters={},
        formats=("svg", "png"),
        created_utc=PINNED,
    )
    ax = fig.axes[0]
    (mesh,) = [c for c in ax.collections if isinstance(c, QuadMesh)]
    svg = result.paths["svg"].read_text(encoding="utf-8")
    encoded = re.findall(r'<image [^>]*?base64,([^"]*)"', svg)[0]
    image = np.asarray(Image.open(io.BytesIO(base64.b64decode(encoded))).convert("RGBA"))
    # It has the pixels of the PNG: DEFAULT_EXPORT_DPI over the size of the axes, whatever
    # the size of the figure. Each side is rounded out to whole pixels.
    box = ax.get_window_extent()
    size = np.array([box.height, box.width]) * pe.DEFAULT_EXPORT_DPI / fig.dpi
    np.testing.assert_allclose(image.shape[:2], size, atol=4)
    # Each pixel has the colour of one cell, never a mix of two, so the edges are sharp and
    # no background shows. The two conversions to 8 bits can differ by one step.
    drawn = _colours(image)
    cells = _colours(mesh.to_rgba(mesh.get_array(), bytes=True))
    steps = np.abs(drawn[:, None, :] - cells[None, :, :]).max(axis=2).min(axis=1)
    assert steps.max() <= 1
    png = _colours(np.asarray(Image.open(result.paths["png"]).convert("RGBA")))
    assert {tuple(c) for c in drawn} <= {tuple(c) for c in png}


def test_a_smoothed_tdp_is_one_series_but_never_one_of_several(results, tmp_path):
    wt, mut = results["tdp"]
    view = smooth_transition_density(wt)
    bare = _export(pe.render_transition_density(view), tmp_path / "bare")
    one = _export(pe.render_transition_density([("WT", view)]), tmp_path / "one")
    for fmt in pe.DEFAULT_PLOT_FORMATS:
        assert bare.paths[fmt].read_bytes() == one.paths[fmt].read_bytes(), fmt
    with pytest.raises(ValueError, match="'WT' is a smoothed transition density"):
        pe.render_transition_density([("WT", view), ("mutant", mut)])


def test_a_condition_keeps_its_colour_in_every_panel():
    one = _two_condition_overlay()
    reordered = replace(one, histograms=one.histograms[::-1])
    fig = pe.render_per_condition_histograms([("A", one), ("B", reordered)])
    colours = []
    for ax in _panels(fig):
        steps = [p for p in ax.patches if isinstance(p, StepPatch)]
        colours.append({p.get_label().split(" ")[0]: p.get_edgecolor() for p in steps})
    assert colours[0] == colours[1]


def test_each_kde_curve_takes_its_series_line_style_past_four_series(results):
    # Colour repeats after four series; the line style is what keeps the fifth KDE curve
    # apart from the first, so it must match its own histogram's style.
    wt, _ = results["tprob"]
    assert wt.kde_x is not None
    fig = pe.render_transition_prob([(f"s{k}", wt) for k in range(5)])
    ax = fig.axes[0]
    kde = ax.lines
    assert len(kde) == 5
    for k, line in enumerate(kde):
        style = pe.series_style(k)
        assert line.get_color() == style.color
        assert line.get_linestyle() == style.linestyle
    assert (kde[0].get_color(), kde[0].get_linestyle()) != (
        kde[4].get_color(),
        kde[4].get_linestyle(),
    )


def test_state_number_series_are_grouped_bars(results):
    wt, mut = results["statenum"]
    fig = pe.render_state_number([("WT", wt), ("mutant", mut)])
    ax = fig.axes[0]
    bars = [p for p in ax.patches if isinstance(p, Rectangle)]
    by_colour: dict[tuple, list] = {}
    for b in bars:
        by_colour.setdefault(tuple(b.get_facecolor()), []).append(b)
    assert len(by_colour) == 2
    for (label, c), group in zip((("WT", wt), ("mutant", mut)), by_colour.values(), strict=True):
        assert [b.get_height() for b in group] == list(np.asarray(c.counts)), label


def test_histogram_series_draw_their_band_and_model_in_their_colour(tmp_path):
    proj, _ = build_store_with_model(tmp_path, STATES, MEANS)
    ci = population_apparent_e_histogram_ci(proj, n_resamples=20)
    model = population_model_gaussian_overlay(proj, "vbconhmm")
    fig = pe.render_histogram1d([("WT", ci), ("again", ci.histogram)], overlay=[model, None])
    ax = fig.axes[0]
    steps = [p for p in ax.patches if isinstance(p, StepPatch)]
    assert [p.get_label() for p in steps] == [
        f"WT (N = {ci.n_molecules})",
        f"again (N = {ci.n_molecules})",
    ]
    (model_line,) = ax.lines
    assert model_line.get_color() == pe.SERIES_COLORS[0]
    np.testing.assert_array_equal(model_line.get_ydata(), model.total)
    labels = [t.get_text() for t in ax.get_legend().get_texts()]
    assert f"WT: {ci.ci_level:.0%} CI" in labels and "WT: model" in labels
    note = f"Pointwise {ci.ci_level:.0%} CI of molecules (technical variation only)"
    assert note in [t.get_text() for t in ax.texts]


# ------------------------------------------------ AC 2: one named, deterministic cycle


def test_series_take_the_named_cycle_in_order():
    assert pe.SERIES_COLOR_CYCLE == "okabe-ito-4"
    styles = [pe.series_style(k) for k in range(17)]
    assert [s.color for s in styles[:4]] == list(pe.SERIES_COLORS)
    assert {s.linestyle for s in styles[:4]} == {"-"}
    assert styles[4] == pe.SeriesStyle(pe.SERIES_COLORS[0], "--", "//")
    assert len(set(styles[:16])) == 16
    assert styles[16] == styles[0]
    with pytest.raises(ValueError, match="negative"):
        pe.series_style(-1)


def test_the_drawn_colours_are_the_cycle(results):
    wt, mut = results["xcorr"]
    series = [(f"s{k}", wt if k % 2 else mut) for k in range(5)]
    ax = pe.render_cross_correlation(series).axes[0]
    curves = ax.lines[2:]  # after the y = 0 and lag = 0 reference lines
    assert [(c.get_color(), c.get_linestyle()) for c in curves] == [
        (pe.series_style(k).color, pe.series_style(k).linestyle) for k in range(5)
    ]


def test_every_cycle_colour_reaches_3_to_1_on_the_white_export():
    for colour in pe.SERIES_COLORS:
        assert theme.contrast_ratio(colour, "#ffffff") >= LINE_FLOOR, colour


@pytest.mark.parametrize("vision", ["normal", *sorted(_MACHADO)])
def test_every_two_cycle_colours_stay_apart_under_colour_vision_deficiency(vision):
    labs = {c: _lab(c, vision) for c in pe.SERIES_COLORS}
    for a, b in itertools.combinations(pe.SERIES_COLORS, 2):
        assert _ciede2000(labs[a], labs[b]) >= CVD_FLOOR, (vision, a, b)


@pytest.mark.parametrize("kind", KINDS)
def test_re_rendering_a_composition_is_byte_reproducible(results, exported, tmp_path, kind):
    # The first render is the module's shared one, drawn earlier in the session; the
    # second is drawn here, so the two renders stay two.
    first = exported(kind, "two")
    second = _export(RENDER[kind](_two(results, kind)), tmp_path / "b")
    for fmt in pe.DEFAULT_PLOT_FORMATS:
        assert first.paths[fmt].read_bytes() == second.paths[fmt].read_bytes(), fmt


# ------------------------------------------------- AC 4: different grids are refused


def _off_grid(results):
    """``{kind: (series, grid key the refusal must name)}`` with the mutant off-grid."""
    out = {}
    wt, mut = results["h1"]
    out["h1"] = (replace(mut, bin_edges=np.asarray(mut.bin_edges) * 0.5), "bin edges")
    wt, mut = results["h2"]
    out["h2"] = (replace(mut, time_dt=0.1), "frame time")
    wt, mut = results["tdp"]
    out["tdp"] = (replace(mut, signal_range=(0.0, 0.5)), "signal range")
    wt, mut = results["dwell"]
    out["dwell"] = (replace(mut, dt=0.05), "frame time")
    wt, mut = results["tprob"]
    out["tprob"] = (replace(mut, final_state=2), "init → final pair")
    wt, mut = results["statenum"]
    out["statenum"] = (replace(mut, states=np.asarray(mut.states) + 1), "state numbers")
    wt, mut = results["cloud"]
    out["cloud"] = (replace(mut, time_range=(0.0, 99.0)), "time range")
    wt, mut = results["xcorr"]
    out["xcorr"] = (replace(mut, normalize="none"), "normalization")
    wt, mut = results["percond"]
    out["percond"] = (replace(mut, value_range=(0.0, 2.0)), "value range")
    wt, mut = results["sync"]
    out["sync"] = (replace(mut, density=not mut.density), "density")
    wt, mut = results["succ"]
    out["succ"] = (replace(mut, grid=np.asarray(mut.grid) * 0.5), "density grid")
    return out


@pytest.mark.parametrize(
    "kind",
    ["h1", "h2", "tdp", "dwell", "tprob", "statenum", "cloud", "xcorr", "percond", "sync", "succ"],
)
def test_series_on_different_grids_are_refused_with_the_reason(results, kind):
    wt, _ = results[kind]
    mutant, key = _off_grid(results)[kind]
    with pytest.raises(ValueError, match="not on the grid") as caught:
        RENDER[kind]([("WT", wt), ("mutant", mutant)])
    message = str(caught.value)
    assert key in message and "'mutant'" in message and "does not resample" in message


def test_alpha_shapes_with_clouds_of_two_frame_times_are_refused(results):
    cloud_a, cloud_b = results["cloud"]
    shape_a, shape_b = results["alpha"]
    with pytest.raises(ValueError, match="frame time"):
        pe.render_alpha_shape(
            [("WT", shape_a), ("mutant", shape_b)],
            cloud=[cloud_a, replace(cloud_b, time_dt=0.1)],
        )
    with pytest.raises(ValueError, match="contradicts the cloud of series 'WT'"):
        pe.render_alpha_shape(
            [("WT", shape_a), ("mutant", shape_b)], cloud=[cloud_a, None], time_dt=0.5
        )


def test_elbow_series_may_probe_different_k(results):
    wt, mut = results["elbow"]
    # The first series probes only the low k and the second only the high k, so the
    # second probes k the first never does: ticks taken from either series alone fail.
    low = replace(
        wt, k_values=np.asarray(wt.k_values)[:3], rmse=np.asarray(wt.rmse)[:3], elbow_k=None
    )
    high = replace(
        mut, k_values=np.asarray(mut.k_values)[2:], rmse=np.asarray(mut.rmse)[2:], elbow_k=None
    )
    low_k = set(np.asarray(low.k_values).tolist())
    high_k = set(np.asarray(high.k_values).tolist())
    assert high_k - low_k, "the second series must probe a k the first does not"
    assert low_k - high_k, "the first series must probe a k the second does not"
    ax = pe.render_state_number_elbow([("low", low), ("high", high)]).axes[0]
    assert list(ax.get_xticks()) == sorted(low_k | high_k)


# ------------------------------------------------ AC 5: parameters travel per series


@pytest.mark.parametrize("kind", KINDS)
def test_each_series_parameters_reach_the_provenance_file(results, exported, kind):
    sidecar = _sidecar(exported(kind, "two"))
    records = sidecar["parameters"]["series"]
    assert [r["label"] for r in records] == ["WT", "mutant"]
    wt, mut = results[kind]
    for record, result in zip(records, (wt, mut), strict=True):
        assert record["result"] == type(result).__name__
        assert record["parameters"]
        assert record["display"]


def test_the_grid_and_counts_of_each_series_are_recorded(results, exported):
    wt, mut = results["h1"]
    sidecar = _sidecar(exported("h1", "two"))
    for record, h in zip(sidecar["parameters"]["series"], (wt, mut), strict=True):
        params = record["parameters"]
        assert params["bin_edges"] == np.asarray(h.bin_edges).tolist()
        assert params["value_range"] == list(h.value_range)
        assert params["n_molecules"] == h.n_molecules
        assert "counts" not in params  # data, not a parameter
    assert [r["display"]["color"] for r in sidecar["parameters"]["series"]] == list(
        pe.SERIES_COLORS[:2]
    )
    display = sidecar["parameters"]["display"]
    assert display == {"series_layout": "overlay", "series_cycle": "okabe-ito-4"}


def test_the_model_parameters_of_each_series_are_recorded(results, exported, tmp_path):
    # Two overlays that differ only in their model must not leave identical records:
    # the Gaussian means, variances and weights are parameters, the sampled curve is not.
    proj, _ = build_store_with_model(tmp_path, STATES, MEANS)
    model = population_model_gaussian_overlay(proj, "vbconhmm")
    shifted = replace(model, means=np.asarray(model.means) + 0.05)
    wt, mut = results["h1"]
    fig = pe.render_histogram1d([("WT", wt), ("mutant", mut)], overlay=[model, shifted])
    records = _sidecar(_export(fig, tmp_path / "m"))["parameters"]["series"]
    for record, m in zip(records, (model, shifted), strict=True):
        overlay = record["overlay"]
        assert overlay["means"] == np.asarray(m.means).tolist()
        assert overlay["variances"] == np.asarray(m.variances).tolist()
        assert overlay["frac"] == np.asarray(m.frac).tolist()
        assert "total" not in overlay and "components" not in overlay
    assert records[0]["overlay"] != records[1]["overlay"]
    # A dwell fit's rates and amplitudes are recorded; its sampled survival is not.
    dwell = results["dwell"]
    records = _sidecar(exported("dwell", "two"))
    for record, a in zip(records["parameters"]["series"], dwell, strict=True):
        fit = record["parameters"]["fit"]
        for key in ("rates", "amplitudes"):
            expected = [None if not np.isfinite(v) else float(v) for v in getattr(a.fit, key)]
            assert fit[key] == expected, key
        assert "model_survival" not in fit


def test_a_non_finite_parameter_is_recorded_as_null_in_strict_json(results, tmp_path):
    # An empty alpha shape carries alpha = NaN on purpose; JSON has no NaN token, so the
    # provenance file records null and stays readable by a strict JSON reader.
    wt, _ = results["alpha"]
    empty = AlphaShape.no_region(2)
    result = _export(pe.render_alpha_shape([("WT", wt), ("flat", empty)]), tmp_path / "a")

    def refuse(token):
        raise ValueError(f"non-standard JSON token {token}")

    sidecar = json.loads(result.provenance_path.read_text(encoding="utf-8"), parse_constant=refuse)
    flat = sidecar["parameters"]["series"][1]["parameters"]
    assert flat["alpha"] is None
    assert flat["n_points"] == 2


def test_the_caller_adds_its_own_parameters_per_series(results, tmp_path):
    fig = pe.render_dwell_survival(_two(results, "dwell"))
    given = [{"selection": "wt v1", "include_stale": False}, {"selection": "mut v2", "dt": 1.0}]
    records = _sidecar(_export(fig, tmp_path / "d", parameters={"series": given}))["parameters"][
        "series"
    ]
    assert records[0]["selection"] == "wt v1" and records[0]["include_stale"] is False
    assert records[1]["selection"] == "mut v2" and records[1]["label"] == "mutant"


def test_a_caller_series_entry_may_not_contradict_the_figure(results, tmp_path):
    with pytest.raises(ValueError, match="contradicts series 'WT'"):
        _export(
            pe.render_cross_correlation(_two(results, "xcorr")),
            tmp_path / "x",
            parameters={"series": [{"label": "wild type"}, {}]},
        )
    with pytest.raises(ValueError, match="one dict per drawn series"):
        _export(
            pe.render_cross_correlation(_two(results, "xcorr")),
            tmp_path / "y",
            parameters={"series": [{}]},
        )


def test_a_bare_figure_passes_the_callers_series_entry_through(results, tmp_path):
    wt, _ = results["xcorr"]
    sidecar = _sidecar(
        _export(pe.render_cross_correlation(wt), tmp_path / "z", parameters={"series": "mine"})
    )
    assert sidecar["parameters"]["series"] == "mine"


def test_small_multiples_keep_the_tdp_colour_scale_in_the_display_record(results, tmp_path):
    fig = pe.render_transition_density(_two(results, "tdp"), color_scale="linear")
    display = _sidecar(_export(fig, tmp_path / "t"))["parameters"]["display"]
    assert display["color_scale"] == "linear"
    assert display["series_color_scale"] == "shared"


# ------------------------------------------------------------- malformed series


@pytest.mark.parametrize(
    ("series", "error", "match"),
    [
        ([], ValueError, "at least one series"),
        ("WT", TypeError, "ordered sequence"),
        ([("WT",)], TypeError, r"\(label, CrossCorrelation\) pair"),
        ([("", None)], ValueError, "non-empty string label"),
        ([("WT", 1)], TypeError, "is a int, not a CrossCorrelation"),
    ],
)
def test_malformed_series_are_refused(series, error, match):
    with pytest.raises(error, match=match):
        pe.render_cross_correlation(series)


def test_two_series_may_not_share_a_label(results):
    wt, mut = results["xcorr"]
    with pytest.raises(ValueError, match="two series are labelled 'WT'"):
        pe.render_cross_correlation([("WT", wt), ("WT", mut)])


def test_one_overlay_cannot_belong_to_several_series(results, tmp_path):
    proj, _ = build_store_with_model(tmp_path, STATES, MEANS)
    model = population_model_gaussian_overlay(proj, "vbconhmm")
    with pytest.raises(ValueError, match="one overlay cannot belong to 2 series"):
        pe.render_histogram1d(_two(results, "h1"), overlay=model)
    with pytest.raises(ValueError, match="1 overlays were given for 2 series"):
        pe.render_histogram1d(_two(results, "h1"), overlay=[model])


def test_the_alpha_boundaries_of_several_series_are_overlaid(results):
    wt, mut = results["alpha"]
    ax = pe.render_alpha_shape([("WT", wt), ("mutant", mut)]).axes[0]
    boundaries = [c for c in ax.collections if isinstance(c, LineCollection)]
    assert [c.get_label() for c in boundaries] == ["WT", "mutant"]
    for c, s in zip(boundaries, (wt, mut), strict=True):
        assert len(c.get_segments()) == s.n_boundary_edges


# ------------------------------------------ the CodeRabbit review of be20624 (#371)


@pytest.mark.parametrize("kind", KINDS)
def test_a_label_with_a_dollar_sign_is_drawn_as_literal_text(results, tmp_path, kind):
    # A label is the caller's name for a selection. Matplotlib would parse "$\unknown$"
    # as math text and fail on save; the label is drawn literally and recorded as given.
    wt, mut = results[kind]
    labels = [r"$\unknown$", "cost $5"]
    fig = RENDER[kind]([(labels[0], wt), (labels[1], mut)])
    result = pe.export_figure(
        fig, tmp_path / "d", tether_export="plot:t", source="s", parameters={}, created_utc=PINNED
    )
    assert set(result.paths) == {"pdf", "svg", "png"}
    assert [r["label"] for r in _sidecar(result)["parameters"]["series"]] == labels


def test_a_caller_may_not_claim_a_model_or_cloud_that_was_not_drawn(results, tmp_path):
    fig = pe.render_histogram1d(_two(results, "h1"))
    with pytest.raises(ValueError, match="contradicts series 'WT'.*overlay"):
        _export(fig, tmp_path / "h", parameters={"series": [{"overlay": {"means": [0.5]}}, {}]})
    wt, mut = results["alpha"]
    fig = pe.render_alpha_shape([("WT", wt), ("mutant", mut)])
    with pytest.raises(ValueError, match="contradicts series 'mutant'.*cloud"):
        _export(fig, tmp_path / "a", parameters={"series": [{}, {"cloud": {"n_samples": 9}}]})
    records = _sidecar(_export(fig, tmp_path / "b"))["parameters"]["series"]
    assert [r["cloud"] for r in records] == [None, None]


def test_a_cloudless_boundary_beside_a_cloud_stays_inside_the_axis(results):
    cloud, _ = results["cloud"]
    beside, _ = results["alpha"]
    lo, hi = cloud.time_range
    outside = alpha_shape(_grid_points() * [5.0, 1.0] + [hi + 1.0, 0.0], alpha=10.0)
    assert not outside.is_empty
    ax = pe.render_alpha_shape([("WT", beside), ("outside", outside)], cloud=[cloud, None]).axes[0]
    ends = np.asarray(outside.boundary_edges).reshape(-1, 2)
    x_lo, x_hi = ax.get_xlim()
    assert x_lo <= lo and x_hi >= float(ends[:, 0].max())
    # With every series' cloud given, the limits stay the clouds' ranges.
    ax = pe.render_alpha_shape([("WT", beside), ("again", beside)], cloud=[cloud, cloud]).axes[0]
    assert ax.get_xlim() == pytest.approx(cloud.time_range)


def test_a_grid_refusal_names_the_first_unequal_value(results):
    wt, mut = results["h1"]
    edges = np.asarray(wt.bin_edges, dtype="float64").copy()
    edges[1] += 1e-3
    moved = replace(mut, bin_edges=edges)
    with pytest.raises(ValueError, match=r"bin edges has .* at index 1, not "):
        pe.render_histogram1d([("WT", wt), ("mutant", moved)])


def test_a_grid_refusal_tells_apart_values_a_short_form_prints_alike(results):
    wt, mut = results["h1"]
    edges = np.asarray(wt.bin_edges, dtype="float64").copy()
    edges[1] = 0.02500001
    first = replace(wt, bin_edges=edges)
    moved_edges = edges.copy()
    moved_edges[1] = 0.02500002
    moved = replace(mut, bin_edges=moved_edges)
    with pytest.raises(ValueError, match=r"has 0\.02500002 at index 1, not 0\.02500001"):
        pe.render_histogram1d([("WT", first), ("mutant", moved)])


@pytest.mark.parametrize("kind", KINDS)
def test_a_one_series_record_says_it_is_drawn_as_the_bare_result(results, exported, kind):
    wt, _ = results[kind]
    records = _sidecar(exported(kind, "one"))["parameters"]["series"]
    assert records[0]["display"] == {"as_bare_result": True}


def test_unfitted_dwell_series_past_four_differ_by_marker(results, tmp_path):
    wt, mut = results["dwell"]
    unfitted = [(f"s{k}", replace(wt if k % 2 else mut, fit=None)) for k in range(5)]
    fig = pe.render_dwell_survival(unfitted)
    markers = [line.get_marker() for line in fig.axes[0].get_lines()]
    assert markers[0] == "o" and markers[4] == "s"
    records = _sidecar(_export(fig, tmp_path / "d"))["parameters"]["series"]
    assert [r["display"]["marker"] for r in records] == ["o", "o", "o", "o", "s"]


def test_clouds_without_a_density_record_no_shared_colour_scale(results, exported, tmp_path):
    wt, mut = results["cloud"]
    bare = [("WT", replace(wt, density=None)), ("mutant", replace(mut, density=None))]
    display = _sidecar(_export(pe.render_raw_fret_cloud(bare), tmp_path / "c"))["parameters"][
        "display"
    ]
    assert display == {"series_layout": "small_multiples"}
    display = _sidecar(exported("cloud", "two"))["parameters"]["display"]
    assert display["series_color_scale"] == "shared"


def test_a_non_finite_value_the_caller_adds_is_recorded_as_null(results, tmp_path):
    def refuse(token):
        raise ValueError(f"non-standard JSON token {token}")

    given = [{"rate": float("nan"), "levels": [1.0, float("inf")]}, {"t": (np.float64("nan"),)}]
    fig = pe.render_cross_correlation(_two(results, "xcorr"))
    result = _export(fig, tmp_path / "x", parameters={"series": given})
    records = json.loads(result.provenance_path.read_text(encoding="utf-8"), parse_constant=refuse)
    first, second = records["parameters"]["series"]
    assert first["rate"] is None and first["levels"] == [1.0, None]
    assert second["t"] == [None]
    wt, _ = results["xcorr"]
    result = _export(
        pe.render_cross_correlation(wt),
        tmp_path / "y",
        parameters={"series": [{"r": float("nan")}]},
    )
    sidecar = json.loads(result.provenance_path.read_text(encoding="utf-8"), parse_constant=refuse)
    assert sidecar["parameters"]["series"] == [{"r": None}]


def test_a_named_smoothed_tdp_records_its_interpolation_grid(results, tmp_path):
    tdp, _ = results["tdp"]
    smoothed = smooth_transition_density(tdp)
    fig = pe.render_transition_density([("WT", smoothed)])
    params = _sidecar(_export(fig, tmp_path / "s"))["parameters"]["series"][0]["parameters"]
    assert params["grid"] == np.asarray(smoothed.grid).tolist()
    assert "values" not in params


# ------------------------------- #1418: a bare successive-frame cloud keeps its provenance


def test_a_bare_successive_cloud_writes_its_analysis_provenance(results, exported, tmp_path):
    cloud, _ = results["succ"]
    out = pe.export_figure(
        pe.render_successive_frame_cloud(cloud),
        tmp_path / "bare",
        tether_export="plot:t",
        source="s",
        parameters={},
        created_utc=PINNED,
        data_csv=True,
    )
    params = _sidecar(out)["parameters"]
    assert "series" not in params
    analysis = params["analysis"]
    assert analysis["analysis"] == "successive_frame_cloud"
    keys = analysis["parameters"]["molecule_keys"]
    assert keys == cloud.provenance["parameters"]["molecule_keys"] and keys
    # The same record a one-series sequence writes under its series.
    (record,) = _sidecar(exported("succ", "one"))["parameters"]["series"]
    assert record["analysis"] == analysis


def test_a_bare_successive_cloud_draws_the_same_image_with_its_record(results, exported, tmp_path):
    cloud, _ = results["succ"]
    recorded = exported("succ", "bare")
    unrecorded = pe.render_successive_frame_cloud(cloud)
    delattr(unrecorded, pe._ANALYSIS_ATTR)
    plain = _export(unrecorded, tmp_path / "b")
    assert "analysis" not in _sidecar(plain)["parameters"]
    for fmt in pe.DEFAULT_PLOT_FORMATS:
        assert recorded.paths[fmt].read_bytes() == plain.paths[fmt].read_bytes(), fmt


def test_a_caller_may_repeat_but_not_contradict_a_bare_cloud_analysis(results, tmp_path):
    cloud, _ = results["succ"]
    same = _export(
        pe.render_successive_frame_cloud(cloud),
        tmp_path / "same",
        parameters={"analysis": _sidecar_analysis(cloud)},
    )
    assert _sidecar(same)["parameters"]["analysis"] == _sidecar_analysis(cloud)
    with pytest.raises(ValueError, match=r"parameters\['analysis'\] contradicts"):
        _export(
            pe.render_successive_frame_cloud(cloud),
            tmp_path / "other",
            parameters={"analysis": {"analysis": "something_else"}},
        )


def _sidecar_analysis(cloud) -> dict:
    """The cloud's analysis provenance as the provenance file writes it (strict JSON)."""
    return json.loads(json.dumps(pe._finite(cloud.provenance)))
