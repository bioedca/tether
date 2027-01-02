# SPDX-FileCopyrightText: 2027 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The figure of Analyze in a small window (#2641).

The legend and the texts of a dwell-time plot go under it where they have no room in the axes, the
panels of a transition-density plot take fewer columns, and no name of a model makes the page
wider. All of this is the preview alone: an exported figure and the other plots do not change.
"""

from __future__ import annotations

import warnings
from itertools import combinations

import numpy as np
import pytest

from tether.services.plots import PlotSeries, compose_plot, matplotlib_defaults

pytestmark = pytest.mark.gui

DWELL = "population_dwell_times"
TDP = "population_transition_density"
HISTOGRAM = "population_model_gaussian_overlay"
MODEL = "vbconhmm"
SHORT = ["WT", "Mutant", "WT 2", "Mutant 2"]
LONG = [f"{name} of a condition with a long name, day 1"[:40].ljust(40, "x") for name in SHORT]


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    from _analysis_store import build_store_with_model

    states = np.array([[(j // (4 + i)) % 2 for j in range(60)] for i in range(6)])
    means = np.array([0.25, 0.75])
    built, keys = build_store_with_model(tmp_path_factory.mktemp("small"), states, means)
    return built.path, keys


def _layers(store, names):
    from tether.analysis.saved_selection import SavedSelection

    path, keys = store
    return [
        PlotSeries(name, SavedSelection(f"S{k}", path, keys[k : k + 3]))
        for k, name in enumerate(names)
    ]


@pytest.fixture
def show(qtbot, store):
    """Show the page with a plot of the named layers, at a size or as small as it goes.

    Only Qt draws the figure, and a layout that had no room for the axes is an error.
    """
    from tether.gui.analysis_section import AnalysisSection

    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    page.set_project(store[0])

    def settle() -> None:
        sizes = [None]

        def steady() -> bool:
            sizes.append((page.canvas.size().toTuple(), page._preview.minimumHeight()))
            bbox, ratio = page.figure.bbox, page.canvas.device_pixel_ratio
            return (
                sizes[-1] == sizes[-2]
                and page.canvas.height() >= page._preview.minimumHeight()
                and bbox.height == pytest.approx(page.canvas.height() * ratio, abs=1)
                and not page.canvas._draw_pending
            )

        qtbot.waitUntil(steady)

    def shown(plot_id, names=None, size=None):
        if names is not None:
            while page.series:
                page.remove_series(0)
            for layer in _layers(store, names):
                page.add_series(layer)
        page.set_plot(plot_id)
        smallest = page.widget.minimumSizeHint()
        page.widget.resize(*(size or (smallest.width(), smallest.height())))
        with warnings.catch_warnings():
            warnings.filterwarnings("error", message="constrained_layout not applied")
            if not page.widget.isVisible():
                with qtbot.waitExposed(page.widget):
                    page.widget.show()
            settle()
        return page

    yield shown
    page.close()


def _pixels(page, artist):
    """The box of ``artist`` in pixels of the window."""
    return artist.get_window_extent().frozen().scaled(1 / page.canvas.device_pixel_ratio, 1)


def _texts(figure):
    """The legend and the texts that a dwell-time plot can have inside its axes."""
    from matplotlib.text import Annotation

    axes = figure.axes[0]
    return [axes.get_legend(), *(t for t in axes.texts if isinstance(t, Annotation))]


def _on_a_curve(figure, box) -> bool:
    for axes in figure.axes:
        for line in axes.lines:
            path = line.get_transform().transform_path(line.get_path())
            markers = line.get_linestyle() == "None"
            if box.count_contains(path.vertices) if markers else path.intersects_bbox(box, False):
                return True
    return False


def _numbers(axis, limits) -> list:
    low, high = sorted(limits)
    ticks = [tick for tick in axis.get_major_ticks() if low <= tick.get_loc() <= high]
    return [tick.label1.get_window_extent() for tick in ticks if tick.label1.get_visible()]


def _assert_readable(figure) -> list:
    """Each text is whole, clear of the others, the curves, the footer and the axis labels.

    The numbers of an axis are clear of each other too.
    """
    for axes in figure.axes:
        for numbers in (
            _numbers(axes.xaxis, axes.get_xlim()),
            _numbers(axes.yaxis, axes.get_ylim()),
        ):
            assert not any(a.overlaps(b) for a, b in combinations(numbers, 2))
    assert len(_numbers(figure.axes[1].yaxis, figure.axes[1].get_ylim())) >= 2
    boxes = [artist.get_window_extent() for artist in _texts(figure)]
    labels = [ax.xaxis.label for ax in figure.axes] + [ax.yaxis.label for ax in figure.axes]
    others = [label.get_window_extent() for label in labels if label.get_text()]
    others += [text.get_window_extent() for text in figure.texts]  # the footer
    assert len(others) >= 4
    for box in boxes:
        assert box.x0 >= 0 and box.y0 >= 0
        assert box.x1 <= figure.bbox.width and box.y1 <= figure.bbox.height
        assert not _on_a_curve(figure, box)
        assert not any(box.overlaps(other) for other in others)
    assert not any(a.overlaps(b) for a, b in combinations(boxes, 2))
    return boxes


@pytest.mark.parametrize("names", [None, SHORT[:2], SHORT[:3], SHORT, LONG])
def test_the_smallest_page_has_the_legend_under_the_dwell_time_plot(show, names) -> None:
    page = show(DWELL, names)
    figure, ratio = page.figure, page.canvas.device_pixel_ratio
    boxes = _assert_readable(figure)
    assert not any(box.overlaps(axes.bbox) for box in boxes for axes in figure.axes)
    assert figure.axes[0].bbox.height / ratio >= 120  # as high as with no legend under it
    said = [text.get_text() for text in figure.axes[0].get_legend().get_texts()]
    assert len(said) == 2 * len(names or [1])


@pytest.mark.parametrize("names", [SHORT, LONG])
def test_four_layers_at_1000_by_900_are_readable(show, names) -> None:
    page = show(DWELL, names, (1000, 900))
    _assert_readable(page.figure)
    assert page.figure.axes[0].bbox.height / page.canvas.device_pixel_ratio > 140
    entries = [t.get_window_extent() for t in page.figure.axes[0].get_legend().get_texts()]
    columns = {round(entry.x0) for entry in entries}
    assert len(columns) == (2 if names is SHORT else 1)  # as many as have room
    assert all(entries[k].x0 == entries[k + 1].x0 for k in range(0, 8, 2))  # a layer in one


@pytest.mark.parametrize(
    "plot_id",
    [
        "population_apparent_e_histogram",
        "per_condition_apparent_e_histograms",
        "population_fret_cloud_alpha_shape",
        "population_successive_frame_cloud",
        HISTOGRAM,
    ],
)
def test_any_other_plot_keeps_the_layout_of_an_export(store, plot_id) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from tether.services.plots import footer_height, place_preview_texts, prepare_preview
    from tether.services.plots import preview_height as least_height

    def places(preview):
        figure = compose_plot(store[0], plot_id, _layers(store, SHORT), model_name=MODEL).figure
        FigureCanvasAgg(figure)
        for axes in figure.axes:
            for writing in (*axes.texts, axes.get_legend()):
                if writing is not None:
                    writing.set_in_layout(False)
        figure.set_size_inches(2.9, 5)
        if preview:
            prepare_preview(figure, plot_id)
            assert least_height(figure, 200) == 200 + footer_height(figure)
            place_preview_texts(figure)
        with matplotlib_defaults():
            figure.canvas.draw()
            legends = [ax.get_legend() for ax in figure.axes if ax.get_legend() is not None]
            texts = [text for axes in figure.axes for text in axes.texts]
            return [a.get_window_extent().extents for a in (*figure.axes, *legends, *texts)]

    assert np.array(places(True)) == pytest.approx(np.array(places(False)), abs=0.5)


def test_the_legend_of_one_layer_goes_back_to_its_place_under_the_rate(store) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from tether.services.plots import place_preview_texts, prepare_preview, preview_height

    figure = compose_plot(store[0], DWELL, _layers(store, ["WT"]), model_name=MODEL).figure
    FigureCanvasAgg(figure)
    axes, legend = figure.axes[0], figure.axes[0].get_legend()
    axes.texts[0].remove()  # the rate, which a curve with no fit does not have
    figure.set_size_inches(9, 7)
    prepare_preview(figure, DWELL)
    preview_height(figure, 200)
    place_preview_texts(figure)
    figure.canvas.draw()
    box = axes.transAxes.inverted().transform_bbox(legend.get_window_extent())
    assert box.y0 > 0.5 and box.y1 < 0.93  # as `_name_and_color` places it


def test_the_legend_goes_back_into_a_plot_with_room(show) -> None:
    def places(figure):
        boxes = [artist.get_window_extent() for artist in _texts(figure)]
        return [figure.axes[0].bbox.contains(box.x0, box.y0) for box in boxes]

    assert places(show(DWELL, SHORT[:2]).figure) == [False] * 2
    page = show(DWELL, size=(1400, 1000))
    assert places(page.figure) == [True] * 2
    _assert_readable(page.figure)
    # Everything is where a figure of this size has it that no window drew.
    plain = compose_plot(page.project, DWELL, page.series, model_name=MODEL)
    for writing in _texts(plain.figure):
        writing.set_in_layout(False)
    with matplotlib_defaults():  # as the window draws
        plain.figure.set_dpi(page.figure.dpi)
        plain.figure.set_size_inches(page.figure.get_size_inches())
        plain.figure.draw_without_rendering()
        for mine, other in zip(_texts(page.figure), _texts(plain.figure), strict=True):
            ours, theirs = mine.get_window_extent(), other.get_window_extent()
            assert ours.extents == pytest.approx(theirs.extents, abs=2)


@pytest.mark.parametrize("width", [2.6, 2.82, 9])
def test_the_title_of_one_layer_is_whole_in_a_narrow_figure(store, width) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from tether.services.plots import place_preview_texts, prepare_preview, preview_height

    figure = compose_plot(store[0], DWELL, _layers(store, ["WT"]), model_name=MODEL).figure
    FigureCanvasAgg(figure)
    figure.set_size_inches(width, 4)
    prepare_preview(figure, DWELL)
    figure.set_size_inches(width, max(preview_height(figure, 200), 400) / 100)
    place_preview_texts(figure)
    figure.canvas.draw()
    axes = figure.axes[0]
    title = axes.title.get_window_extent()
    assert axes.title.get_text() == "Dwell survival — state 0"
    assert title.x0 >= 0 and title.x1 <= figure.bbox.width
    if width == 9:  # with room, it is over the middle of the plot, as in a file
        middle = (title.x0 + title.x1) / 2
        assert middle == pytest.approx((axes.bbox.x0 + axes.bbox.x1) / 2, abs=1)


@pytest.mark.parametrize("names", [None, SHORT[:2], SHORT[:3], SHORT])
def test_the_smallest_page_has_density_panels_to_read(show, names) -> None:
    """A panel is 120 pixels high, or as high as the labels and the color bar leave it wide."""
    figure, ratio = (page := show(TDP, names)).figure, page.canvas.device_pixel_ratio
    panels = figure.axes[:-1]  # the last one is the color bar
    assert len(panels) == len(names or [1])
    least = min(120, page.canvas.width() - 140)
    assert least >= 60
    for axes in panels:
        assert axes.bbox.width == pytest.approx(axes.bbox.height)
        assert axes.bbox.height / ratio >= least - 2
    shown = [
        label.get_window_extent()
        for axes in panels
        for label in (axes.xaxis.label, axes.yaxis.label)
        if label.get_visible()
    ]
    assert len(shown) > len(panels)
    assert not any(a.overlaps(b) for a, b in combinations(shown, 2))
    for axes in panels:  # each column has its numbers at the bottom, and each row at the left
        assert any(tick.label1.get_visible() for tick in axes.yaxis.get_major_ticks())
    assert any(tick.label1.get_visible() for tick in panels[-1].xaxis.get_major_ticks())


def test_the_density_panels_take_their_columns_again_in_a_wide_page(show, store) -> None:
    assert show(TDP, SHORT[:3]).figure.axes[0].get_gridspec().ncols == 1
    page = show(TDP, size=(1000, 900))
    figure = page.figure
    titles = [axes.title.get_window_extent() for axes in figure.axes[:-1]]
    labels = [axes.xaxis.label.get_window_extent() for axes in figure.axes[:-1]]
    assert not any(title.overlaps(label) for title in titles for label in labels)
    plain = compose_plot(store[0], TDP, page.series, model_name=MODEL).figure
    plain.set_dpi(figure.dpi)
    plain.set_size_inches(figure.get_size_inches())
    for text in (text for axes in plain.axes for text in axes.texts):
        text.set_in_layout(False)
    for drawn in (plain, figure):
        for _ in range(3):  # a layout moves the axes a little at the first draws
            drawn.draw_without_rendering()
    assert figure.axes[0].get_gridspec().ncols == 2
    for mine, other in zip(figure.axes, plain.axes, strict=True):
        assert mine.get_position().extents == pytest.approx(other.get_position().extents, abs=0.01)
        assert mine.get_tightbbox().extents == pytest.approx(other.get_tightbbox().extents, abs=6)


@pytest.mark.parametrize(("limits", "shape"), [((0.4, 0.6), 0.2 / 1.5), ((-4.0, 5.0), 6.0)])
def test_density_panels_with_limits_of_their_own_are_as_high_as_they_can_be(
    store, limits, shape
) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from tether.services.plots import place_preview_texts, prepare_preview, preview_height

    figure = compose_plot(
        store[0], TDP, _layers(store, SHORT), model_name=MODEL, settings={"y_range": limits}
    ).figure
    FigureCanvasAgg(figure)
    figure.set_size_inches(6.3, 4)
    prepare_preview(figure, TDP)
    figure.set_size_inches(6.3, max(preview_height(figure, 200), 400) / 100)
    place_preview_texts(figure)
    figure.canvas.draw()
    panel = figure.axes[0].bbox
    assert panel.height / panel.width == pytest.approx(shape, rel=0.02)
    if shape < 1:  # a wide panel is low, so it gets the whole width
        assert figure.axes[0].get_gridspec().ncols == 1 and panel.width > 400
    else:  # and a high one does not make the page as high as its limits ask
        assert 200 < panel.height <= 242


def test_the_density_panels_of_a_page_that_was_wide_have_their_labels_in_the_figure(show) -> None:
    show(TDP, SHORT, (1400, 1000))
    figure = show(TDP).figure
    titles = [axes.title.get_window_extent() for axes in figure.axes[:-1]]
    labels = [axes.yaxis.label.get_window_extent() for axes in figure.axes[:-1]]
    assert all(label.x0 >= 0 for label in labels)
    assert not any(
        a.overlaps(b) for a, b in combinations([figure._suptitle.get_window_extent(), *titles], 2)
    )
    assert not any(title.overlaps(axes.bbox) for title in titles for axes in figure.axes[:-1])


@pytest.fixture
def dark():
    from tether.gui import theme

    before = theme.mode()
    yield theme.set_mode("dark")
    theme.set_mode(before)


@pytest.mark.parametrize("plot_id", [DWELL, TDP])
def test_a_dark_theme_reaches_each_number_when_the_page_grows(show, dark, plot_id) -> None:
    from matplotlib.colors import to_hex

    page = show(plot_id, SHORT)
    inks = []

    def look(_event) -> None:  # during a draw, which alone has the colors of the theme
        axes = page.figure.axes[0]
        labels = [*axes.get_xticklabels(), *axes.get_yticklabels()]
        inks.append({to_hex(label.get_color()) for label in labels})

    page.canvas.mpl_connect("draw_event", look)
    show(plot_id, size=(1000, 900))
    show(plot_id)
    show(plot_id, size=(1000, 900))
    assert inks and all(ink == {dark.color("text")} for ink in inks)


@pytest.mark.parametrize("plot_id", [DWELL, TDP])
def test_an_export_does_not_know_the_window(show, store, tmp_path, plot_id) -> None:
    when, written = "2027-01-01T00:00:00Z", []
    for name, size in (("small", None), ("wide", (1400, 1000))):
        page = show(plot_id, SHORT[:2], size)
        written.append(page.export_figure(tmp_path / name, created_utc=when).paths["png"])
    assert written[0].read_bytes() == written[1].read_bytes()


def test_a_long_name_of_a_model_does_not_make_the_page_wider(qtbot, tmp_path) -> None:
    from _analysis_store import build_store_with_model
    from tether.gui.analysis_section import AnalysisSection

    states = np.array([[(j // (4 + i)) % 2 for j in range(40)] for i in range(3)])
    widths = {}
    for name in ("short", "a_model_with_a_long_name_" * 3 + "and_no_space"):
        place = tmp_path / str(len(name))
        place.mkdir()
        means = np.array([0.25, 0.75])
        built, _keys = build_store_with_model(place, states, means, model_name=name)
        page = AnalysisSection()
        qtbot.addWidget(page.widget)
        try:
            page.set_project(built.path)
            page.set_plot(DWELL)
            with qtbot.waitExposed(page.widget):
                page.widget.show()
            page.widget.resize(page.widget.minimumSizeHint())
            qtbot.wait(20)  # the layouts take the size
            widths[len(name)] = page.widget.minimumSizeHint().width(), page.widget.width()
            line = page._model_line
            assert name in page.model_text and line.isVisible()
            assert line.height() >= line.heightForWidth(line.width())  # the whole name shows
        finally:
            page.close()
    assert list(widths) == [5, 87] and len(set(widths.values())) == 1, widths


@pytest.mark.parametrize("plot", [DWELL, TDP])
def test_the_settings_of_the_computer_change_nothing_in_a_small_page(show, plot) -> None:
    from matplotlib import rc_context

    places = []
    # A figure takes its size of text when it is made, and its font each time it is measured.
    for settings in ({}, {"font.size": 20, "font.sans-serif": ["DejaVu Sans Mono"]}):
        with rc_context(settings):
            show(HISTOGRAM)
            page = show(plot, SHORT)
            boxes = [axes.get_position() for axes in page.figure.axes]
            places.append([page.canvas.height(), *(box.extents for box in boxes)])
    (height, *mine), (other, *theirs) = places
    assert height == other
    # A second paint of the same figure moves the axes by a part of a pixel.
    assert np.array(mine) * height == pytest.approx(np.array(theirs) * height, abs=0.5)
