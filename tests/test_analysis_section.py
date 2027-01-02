# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Analyze section's page (#374): plot list, layer list, one Matplotlib preview.

Headless ``pytest-qt`` tests (``QT_QPA_PLATFORM=offscreen``). The section builds no napari
``Viewer``, so they run on all three operating systems, macOS included. They check:

* every entry of the plot registry is reachable from the section's plot list;
* adding two selections gives two named, removable series in the layer list, and removing
  one draws the plot again without it;
* the preview canvas holds the very ``Figure`` the registry's renderer drew (one renderer);
* a model-derived plot on a project with no model shows what is missing, never a figure;
* the model choice and the state boxes show only for a plot that reads them;
* *Save composition…* and *Open composition…* give back the same layer list, name a series
  whose molecules are missing and leave it out, and refuse a file of another version (#1438);
* a model-derived plot badges each series that left stale fits out, the opt-out of one series
  draws them and says so, and the model-Gaussian overlay over stale fits shows a warning
  above the figure (#375);
* each plot of the registry declares whether it reads E, and the apparent-E banner heads
  exactly the plots that do: the state-number and cross-correlation plots carry none (#1977);
* after **Finish curation**, each layer draws without the undecided molecules a finish leaves
  out and states the rule in words, and a layer with nothing to say reads as before (#1927).
* the dwell-time plot lists each state by its E level, lowest first, and choosing one draws
  the curve of that state's index; the line above the figure gives the dwells and molecules
  of the population function, and R² only where a fit is drawn, with no verdict (#1976);
* the pointer reads the value under it on the histogram, the heatmap and the
  transition-density plot; a display setting, a layer's color and its name draw the plot
  again and come back with a composition; each default is the registered one; and no color,
  name, limit or smoothing changes the numbers an export writes (#1975);
* the preview is drawn in the colours of the window theme and follows a change of it, while
  the figure keeps the export's colours and an exported file is the same in every theme
  (#1936, ADR-0174);
* the plot list has three groups, no PRD code in an entry, a line on what each plot shows and
  the reason an entry's needs are not met; the code is in the Expert tooltip only (#1974).
* a plot whose molecules lack a fit says so and offers **Idealize now…**, which opens the
  dialog of **Process → Idealize project…**, and the plot is drawn when the fit ends (#1978);
* a change of the bins moves no other setting, a layer's swatch keeps its color in a selected
  row, a heatmap with nothing to count says "No data" and draws no color field, and the note of
  the alpha shape and the stamp of an export lie on no other text or line (#2150);
* a project selects the same model when it opens, whatever project was open before (#2209);
* an open plot follows the selection of an active fit, and an opened composition keeps the fit
  that it was saved with (#939);
* the line on the molecules of the layers opens the project once, whatever their number (#2306);
* a change to a model without a chosen state draws the plot in its starting states and says so,
  and a layer row that is too long ends in an ellipsis (#2410).
"""

from __future__ import annotations

import importlib.util
import shutil
import threading
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

import test_shell_idealize_project as fits
from test_analysis_footer import drawn_footer
from test_scan import _request as _scan_request
from test_scan import frozen  # noqa: F401
from test_scan import sidecar as scan_sidecar  # noqa: F401
from tether.services.plots import ALL_MOLECULES, COLOR_PLOTS, PLOTS, PlotOutcome, PlotSeries

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

MODEL = "vbconhmm"


@pytest.fixture
def modelled(tmp_path):
    """A four-molecule store with a two-state model, and its keys."""
    from _analysis_store import build_store_with_model

    n, t = 4, 40
    states = np.array([[(j // (4 + i)) % 2 for j in range(t)] for i in range(n)])
    project, keys = build_store_with_model(
        tmp_path, states, np.array([0.25, 0.75]), model_name=MODEL
    )
    return project.path, keys


@pytest.fixture
def section(qtbot):
    from tether.gui.analysis_section import AnalysisSection

    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    yield page
    page.close()


def _open(section, path) -> None:
    """Open ``path`` and take out its default layer, so the test builds its own layer list."""
    section.set_project(path)
    if section.series:
        assert section.series_labels == [ALL_MOLECULES]  # the default layer (#1973)
        section.remove_series(0)


def _saved(path, name, keys):
    from tether.analysis.saved_selection import SavedSelection

    return PlotSeries(name, SavedSelection(name, path, keys))


def _all_texts(figure) -> str:
    from matplotlib.text import Text

    return " ".join(t.get_text() for t in figure.findobj(Text))


def test_every_registry_plot_is_reachable_from_the_plot_list(section) -> None:
    combo = section.plot_combo
    listed = [combo.itemData(i) for i in range(combo.count())]
    assert sorted(i for i in listed if i is not None) == sorted(spec.id for spec in PLOTS)
    for spec in PLOTS:
        section.set_plot(spec.id)
        assert section.plot_id == spec.id
        assert combo.currentText() == spec.title  # with no PRD code (#1974, #2142)


def test_two_selections_are_two_named_removable_series(section, modelled) -> None:
    path, keys = modelled
    _open(section, path)
    section.add_series(_saved(path, "early", keys[:2]))
    section.add_series(_saved(path, "late", keys[2:]))
    layers = section.layers
    assert [layers.item(i).text() for i in range(layers.count())] == ["early", "late"]
    assert section.series_labels == ["early", "late"]
    assert [label for label, _ in section.outcome.results] == ["early", "late"]
    texts = _all_texts(section.figure)
    assert "early" in texts and "late" in texts

    # Remove "early" with the button: the plot is drawn again over "late" alone.
    layers.setCurrentRow(0)
    assert section.remove_button.isEnabled()
    first_figure = section.figure
    section.remove_button.click()
    assert section.series_labels == ["late"]
    assert layers.count() == 1 and layers.item(0).text() == "late"
    assert section.figure is not first_figure
    assert [label for label, _ in section.outcome.results] == ["late"]
    assert "early" not in _all_texts(section.figure)
    assert section.outcome.results[0][1].n_molecules == 2


def test_a_repeated_name_gets_a_distinct_label(section, modelled) -> None:
    path, _keys = modelled
    _open(section, path)
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.series_labels == [ALL_MOLECULES, "All molecules (2)", "All molecules (3)"]
    assert section.outcome.drawn


def test_the_preview_canvas_holds_the_figure_the_renderer_drew(section, modelled) -> None:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg

    path, _keys = modelled
    _open(section, path)
    section.set_plot("population_transition_density")
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    canvas = section.canvas
    assert isinstance(canvas, FigureCanvasQTAgg)
    assert canvas.figure is section.figure is section.outcome.figure
    assert section.figure.canvas is canvas
    assert section.empty_text is None


@pytest.fixture
def window_theme():
    """Set the window theme, and give the session its own back after the test."""
    from tether.gui import theme

    before = theme.mode()
    yield theme.set_mode
    theme.set_mode(before)


def _margin(canvas) -> str:
    """The colour of the drawn preview's first pixel, in its margin."""
    from matplotlib.colors import to_hex

    return to_hex(np.asarray(canvas.buffer_rgba())[0, 0] / 255)


def _paper_and_ink(figure) -> list[tuple[str, str]]:
    """Each colour a theme may lend: of every text, and of every face of a patch."""
    from matplotlib.colors import to_hex
    from matplotlib.patches import Patch
    from matplotlib.text import Text

    texts = [("text", to_hex(t.get_color())) for t in figure.findobj(Text)]
    return texts + [("face", to_hex(p.get_facecolor())) for p in figure.findobj(Patch)]


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_the_preview_takes_the_theme_and_an_export_does_not(
    section, modelled, window_theme, tmp_path, plot_id
) -> None:
    """ADR-0174: the theme colours one draw; the figure and its files stay as exported."""
    from tether.analysis.plot_export import export_figure

    def exported(name: str) -> bytes:
        out = export_figure(
            section.figure,
            tmp_path / name,
            tether_export=f"plot:{plot_id}",
            source="exp.tether",
            parameters={},
            created_utc="2026-01-01T00:00:00Z",
            formats=("png",),
            stamp=False,
        )
        return out.paths["png"].read_bytes()

    path, _keys = modelled
    window_theme("light")
    _open(section, path)
    section.set_plot(plot_id)
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    section.figure.draw_without_rendering()
    section.figure.set_layout_engine("none")  # it moves an axes a little at each draw
    own, light = _paper_and_ink(section.figure), exported("light")

    active = window_theme("tokyo-night")
    section.canvas.draw()
    assert _margin(section.canvas) == active.color("plot-background")
    assert _paper_and_ink(section.figure) == own
    assert exported("dark") == light


def test_the_preview_follows_a_theme_change_without_making_the_plot_again(
    qtbot, section, modelled, window_theme
) -> None:
    path, _keys = modelled
    window_theme("light")
    section.set_project(path)
    section.widget.resize(900, 700)  # room for the margin that `_margin` reads
    section.widget.show()
    figure, canvas = section.figure, section.canvas
    canvas.draw()
    for name in ("gruvbox-dark", "rose-pine-dawn", "dark"):
        paper = window_theme(name).color("plot-background")
        qtbot.waitUntil(lambda paper=paper: _margin(canvas) == paper, timeout=5000)
    assert section.figure is figure and section.canvas is canvas


def _draws(canvas) -> list[str]:
    """A list that gets the margin's colour at each draw of the preview from now on."""
    seen: list[str] = []
    canvas.mpl_connect("draw_event", lambda _event: seen.append(_margin(canvas)))
    return seen


def test_a_preview_that_is_not_on_the_screen_is_drawn_when_it_is_shown(
    qtbot, section, modelled, window_theme
) -> None:
    """#2259: each draw that is due while the page is hidden waits, and one draw shows them all."""
    from pyqtgraph.Qt import QtWidgets

    path, _keys = modelled
    window_theme("light")
    section.widget.resize(900, 700)  # room for the margin that `_margin` reads
    section.set_project(path)
    replaced = _draws(section.canvas)
    QtWidgets.QApplication.processEvents()
    section.set_plot("population_transition_density")  # a new figure, on a new canvas
    canvas = section.canvas
    drawn = _draws(canvas)
    QtWidgets.QApplication.processEvents()
    dark = window_theme("dark").color("plot-background")
    QtWidgets.QApplication.processEvents()
    assert (replaced, drawn) == ([], [])

    section.widget.show()
    qtbot.waitUntil(lambda: bool(drawn), timeout=5000)
    assert set(drawn) == {dark}
    assert canvas.figure is section.figure

    section.widget.hide()
    QtWidgets.QApplication.processEvents()
    drawn.clear()
    light = window_theme("light").color("plot-background")
    QtWidgets.QApplication.processEvents()
    assert drawn == []
    section.widget.show()
    qtbot.waitUntil(lambda: bool(drawn), timeout=5000)
    assert set(drawn) == {light}


def test_a_draw_that_is_due_when_the_page_closes_raises_nothing(section, modelled) -> None:
    """#2259: Matplotlib's timer still fires after Qt deleted the canvas.

    An error out of the slot of a timer stays set in PySide, and the next call that looks for
    a Python override can crash, so the canvas must not raise there.
    """
    from matplotlib.backends.qt_compat import _isdeleted
    from pyqtgraph.Qt import QtCore, QtWidgets

    path, _keys = modelled
    section.set_project(path)
    canvas = section.canvas
    section.close()
    QtCore.QCoreApplication.sendPostedEvents(None, int(QtCore.QEvent.Type.DeferredDelete))
    assert _isdeleted(canvas)
    canvas._draw_idle()  # what the timer calls
    QtWidgets.QApplication.processEvents()  # and the timer itself


def test_the_theme_leaves_the_data_and_the_marks_on_it_alone(section, modelled) -> None:
    """The series colours, the ink over a heat map and the event peaks are the export's."""
    from matplotlib.colors import to_hex

    from tether.gui import theme

    path, _keys = modelled
    _open(section, path)
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    seen = {}
    for plot_id in ("population_time_signal_histogram2d", "population_raw_fret_cloud"):
        section.set_plot(plot_id)
        (note,) = section.figure.axes[0].texts
        own = to_hex(note.get_color())
        with theme.figure_colors(section.figure, theme.theme("dark")):
            seen[plot_id] = (own, to_hex(note.get_color()))
    assert set(seen.values()) == {("#ffffff", "#ffffff"), ("#000000", "#000000")}

    section.set_plot("population_anticorrelation_events")
    ax = section.figure.axes[0]
    (peaks,) = [line for line in ax.lines if line.get_label() == "peak"]
    with theme.figure_colors(section.figure, theme.theme("dark")):
        assert to_hex(peaks.get_color()) == "#000000"
        assert to_hex(ax.title.get_color()) == theme.theme("dark").color("text")


def _tick_colors(figure) -> set[str]:
    """The colours of the visible tick labels and tick lines of ``figure``."""
    from matplotlib.colors import to_hex

    parts = [
        part
        for ax in figure.axes
        for axis in (ax.xaxis, ax.yaxis)
        for tick in (*axis.get_major_ticks(), *axis.get_minor_ticks())
        for part in (tick.label1, tick.label2, tick.tick1line, tick.tick2line)
    ]
    return {to_hex(part.get_color()) for part in parts if part.get_visible()}


def test_the_ticks_have_the_ink_of_the_theme_after_each_resize(
    qtbot, section_shell, modelled, window_theme, tmp_path
) -> None:
    """#2705: an axis keeps the ticks that a small plot does not need, for a later draw."""
    path, _keys = modelled
    ink = window_theme("dark").color("text")
    shell = section_shell("analyze", project=path)
    section = shell.analysis_section
    section.set_plot("population_transition_density")
    figure = section.figure
    drawn: list[set[str]] = []
    figure.canvas.mpl_connect("draw_event", lambda _event: drawn.append(_tick_colors(figure)))
    shell.window.resize(1366, 768)
    shell.show()
    qtbot.waitUntil(lambda: bool(drawn), timeout=5000)
    for size in ((900, 520), (1600, 950), (800, 480), (1366, 768)):
        before = len(drawn)
        shell.window.resize(*size)
        qtbot.waitUntil(lambda before=before: len(drawn) > before, timeout=5000)
    assert drawn == [{ink}] * len(drawn)

    drawn.clear()
    for inches in ((4, 3), (10, 6)):  # an export at another size needs other ticks
        figure.set_size_inches(*inches)
        figure.savefig(tmp_path / "plot.png")
    assert drawn == [{"#000000"}] * len(drawn) and len(drawn) >= 2


def test_a_model_plot_without_a_model_shows_what_is_missing(section, tmp_path) -> None:
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(1)
    project, _keys = build_store_with_channels(
        tmp_path, rng.uniform(1, 2, (2, 20)), rng.uniform(1, 2, (2, 20))
    )
    _open(section, project.path)
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.figure is not None  # the A1 histogram needs no model
    section.set_plot("population_dwell_times")
    assert section.figure is None and section.canvas is None
    assert section.empty_text == (
        "Dwell-time survival needs an idealization model, and this project has none. "
        "Idealize the molecules in Curate and correct first."
    )
    assert section.model_combo.count() == 0


def test_the_model_and_states_show_only_for_a_plot_that_reads_them(section, modelled) -> None:
    path, _keys = modelled
    _open(section, path)
    assert section.model_name == MODEL
    boxes = section.state_boxes
    section.set_plot("population_apparent_e_histogram")
    assert section.model_combo.isHidden()
    assert all(box.isHidden() for box in boxes.values())
    assert section.state_choice.isHidden()
    section.set_plot("population_transition_prob_histogram")
    assert not section.model_combo.isHidden()
    assert not boxes["init_state"].isHidden() and not boxes["final_state"].isHidden()
    assert section.state_choice.isHidden()
    section.set_plot("population_dwell_times")
    # The dwell-time state is chosen by its E level; its index box stays hidden (#1976).
    assert not section.state_choice.isHidden() and boxes["init_state"].isHidden()
    assert boxes["state"].isHidden()


def test_a_state_box_draws_the_chosen_state(section, modelled) -> None:
    path, _keys = modelled
    _open(section, path)
    section.set_plot("population_dwell_times")
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.outcome.results[0][1].state == 0
    section.state_boxes["state"].setValue(1)
    assert section.outcome.results[0][1].state == 1
    section.state_boxes["state"].setValue(7)
    assert section.figure is None
    assert "the state 7 is not one" in section.empty_text


def test_the_add_menu_offers_all_molecules_and_the_presets(section, modelled) -> None:
    path, keys = modelled
    assert not section.add_button.isEnabled()
    section.set_project(path)
    assert section.add_button.isEnabled()
    menu = section.add_menu
    menu.aboutToShow.emit()
    actions = menu.actions()
    assert [a.text() for a in actions] == [
        ALL_MOLECULES,
        "By condition",
        "By movie",
        "By source file",
        "By decision",
        "By category",
        "By tag",
    ]
    by_movie = actions[2].menu().actions()
    assert len(by_movie) == 1 and by_movie[0].text().endswith(f"({len(keys)})")
    by_movie[0].trigger()
    assert len(section.series) == 2  # after the default layer (#1973)
    assert section.outcome.results[1][1].n_molecules == len(keys)
    # No molecule has a category or a tag yet: those menus say so.
    assert [a.text() for a in actions[5].menu().actions()] == ["(none)"]
    assert [a.text() for a in actions[6].menu().actions()] == ["(none)"]


def test_a_new_project_empties_the_layer_list(section, modelled, tmp_path) -> None:
    path, _keys = modelled
    section.set_project(path)
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.layers.count() == 1
    section.set_project(None)
    assert section.series == () and section.layers.count() == 0
    assert section.empty_text == "Open a project to draw a plot."


@pytest.mark.parametrize("then", ["another", "the-same", "closed"])
def test_the_line_under_the_composition_buttons_goes_with_its_project(
    section, modelled, tmp_path, then
) -> None:
    path, _keys = modelled
    other = tmp_path / "other.tether"
    shutil.copy(path, other)
    section.set_project(path)
    out = tmp_path / "frames.json"
    assert section.save_composition(out) is not None, section.notice_text
    assert section.open_composition(out) is not None, section.notice_text
    opened = section.notice_text
    assert opened.startswith("Opened frames.json")
    # A change in the open project keeps the line.
    section.set_plot("population_transition_density")
    section.refresh()
    section.read_new_fit(MODEL)
    section.refresh()
    assert section.notice_text == opened

    section.set_project({"another": other, "the-same": path, "closed": None}[then])
    assert section.notice_text == ""


@pytest.mark.parametrize("then", ["another", "closed"])
def test_a_limit_still_typed_when_the_project_goes_leaves_no_line(
    qtbot, section, dynamic_path, tmp_path, then
) -> None:
    from pyqtgraph.Qt import QtWidgets

    other = tmp_path / "other.tether"
    shutil.copy(dynamic_path, other)
    section.set_project(dynamic_path)
    with qtbot.waitExposed(section.widget):
        section.widget.show()
    low, _high = section.setting_fields["x_range"]
    low.setFocus()
    low.lineEdit().setText("2.0")  # not entered: the box reads it when it loses the focus
    section.set_project(other if then == "another" else None)
    assert section.notice_text == ""
    if then == "closed":
        assert QtWidgets.QApplication.focusWidget() is not low
        return
    # The number typed for the project before is gone, so to leave the box later adds no line.
    assert low.value() == -0.25 and section.settings == {}
    section.plot_combo.setFocus()
    assert section.notice_text == "" and section.settings == {}


@pytest.mark.parametrize(
    ("before", "models"),
    [
        (["vbgmm"], [MODEL]),
        (["vbgmm"], ["ebhmm", "vbgmm"]),
        (["ebhmm", "vbgmm"], ["ebhmm", "vbgmm"]),
    ],
    ids=["one-model", "another-list", "the-same-list"],
)
def test_a_project_selects_the_same_model_whatever_was_open_before(
    section, modelled, tmp_path, monkeypatch, before, models
) -> None:
    from tether.gui import analysis_section

    path, _keys = modelled
    other = tmp_path / "other.tether"
    shutil.copy(path, other)
    lists = {path: models, other: before}
    monkeypatch.setattr(analysis_section, "idealization_models", lambda project: lists[project])
    section.set_project(path)  # the first project of this page
    first = section.model_name
    assert first == models[0]

    section.set_project(other)
    section.set_model(before[-1])
    section.set_project(path)
    assert section.model_name == first

    # The open project opened again: the same rule. A new draw or a new fit keeps the choice.
    section.set_model(models[-1])
    section.refresh()
    assert section.model_name == models[-1]
    lists[path] = ["added", *models]
    section.refresh()
    assert section.model_combo.count() == len(models) + 1
    assert section.model_name == models[-1]
    section.set_project(path)
    assert section.model_name == "added"


def test_an_open_plot_follows_the_active_fit_and_a_composition_keeps_its_own(
    section,
    frozen,  # noqa: F811
    scan_sidecar,  # noqa: F811
    tmp_path,
) -> None:
    from tether.services import scan
    from tether.services import scan_compare as compare

    path, _ = frozen
    scan.run(_scan_request(path))
    stored = "m"  # the model of this project under /idealization
    fit = "scan_candidates/all_vbconhmm_K{}".format

    def select(nstates: int) -> None:
        name = f"all_vbconhmm_K{nstates}"
        given = {"project": str(path), "analysis_set": "WT", "candidate": name, "by": "A"}
        compare.select(compare.SelectFitRequest(report=str(tmp_path / "fits.json"), **given))

    section.set_project(path)
    section.set_plot("population_dwell_times")
    assert section.model_name == stored
    select(3)
    section.refresh()
    assert section.model_name == fit(3) and section.outcome.drawn
    assert section.model_change_text == f"Plot now uses model {fit(3)} (previously {stored})."
    saved = tmp_path / "saved.json"
    assert section.save_composition(saved) is not None
    select(2)
    section.refresh()
    assert section.model_name == fit(2) and section.outcome.drawn
    # A choice of the person stays until the next selection.
    section.set_model(stored)
    section.refresh()
    assert section.model_name == stored and section.model_change_text is None

    section.open_composition(saved)
    assert section.model_name == fit(3) and section.outcome.drawn
    assert "is not the active fit" in section.stale_warning_text
    select(1)
    section.refresh()
    assert section.model_name == fit(3) and section.model_change_text is None
    section.set_model(fit(1))
    section.refresh()
    listed = [section.model_combo.itemText(i) for i in range(section.model_combo.count())]
    assert listed == [fit(1), stored]


def test_a_replaced_fit_leaves_the_list_when_another_model_is_chosen(
    section,
    frozen,  # noqa: F811
    scan_sidecar,  # noqa: F811
    tmp_path,
    qtbot,
) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.services import scan
    from tether.services import scan_compare as compare

    path, _ = frozen
    scan.run(_scan_request(path))
    combo = section.model_combo

    def select(nstates: int) -> None:
        name = f"all_vbconhmm_K{nstates}"
        given = {"project": str(path), "analysis_set": "WT", "candidate": name, "by": "A"}
        compare.select(compare.SelectFitRequest(report=str(tmp_path / "fits.json"), **given))

    def listed() -> list[str]:
        return [combo.itemText(i) for i in range(combo.count())]

    select(3)
    section.set_project(path)
    section.set_plot("population_dwell_times")
    replaced, stored = listed()
    saved = tmp_path / "saved.json"
    assert section.save_composition(saved) is not None
    select(2)
    section.open_composition(saved)
    active = "scan_candidates/all_vbconhmm_K2"
    assert listed() == [active, stored, replaced] and section.model_name == replaced
    # The same model chosen again: the composition keeps its fit.
    combo.activated.emit(combo.currentIndex())
    section.refresh()
    assert section.model_name == replaced and section.outcome.drawn
    # Another one, chosen with the keyboard as a person does.
    qtbot.keyClick(combo, QtCore.Qt.Key.Key_Home)
    assert section.model_name == active and section.outcome.drawn
    assert listed() == [active, stored]
    assert "is not the active fit" not in (section.stale_warning_text or "")


def test_the_shared_model_comes_back_when_another_fit_took_its_place(
    section,
    frozen,  # noqa: F811
    scan_sidecar,  # noqa: F811
    tmp_path,
) -> None:
    from tether.services import scan
    from tether.services import scan_compare as compare

    path, _ = frozen
    scan.run(_scan_request(path))

    def select(nstates: int) -> str:
        name = f"all_vbconhmm_K{nstates}"
        given = {"project": str(path), "analysis_set": "WT", "candidate": name, "by": "A"}
        compare.select(compare.SelectFitRequest(report=str(tmp_path / "fits.json"), **given))
        return f"scan_candidates/{name}"

    first = select(3)
    section.set_project(path)
    section.set_plot("population_dwell_times")
    assert section.model_name == first
    stored = section.model_combo.itemText(1)
    saved = tmp_path / "saved.json"
    assert section.save_composition(saved) is not None
    # Another fit is selected while each layer has its own model.
    section.use_layer_models([stored])
    second = select(2)
    assert section.use_one_model().drawn
    assert section.model_name == first
    assert "is not the active fit" in section.stale_warning_text
    # The model that a composition pinned comes back too, and stays at the next selection.
    section.open_composition(saved)
    section.use_layer_models([second])
    assert section.use_one_model().drawn and section.model_name == first
    select(1)
    section.refresh()
    assert section.model_name == first
    # A model that is still the active one follows the next selection, as before.
    section.set_model(stored)
    section.use_layer_models([stored])
    section.use_one_model()
    assert section.model_name == stored
    third = select(3)
    section.refresh()
    assert section.model_name == third


def test_the_model_chosen_for_a_layer_comes_back_when_another_fit_took_its_place(
    section,
    frozen,  # noqa: F811
    scan_sidecar,  # noqa: F811
    tmp_path,
    monkeypatch,
) -> None:
    from tether.services import scan
    from tether.services import scan_compare as compare

    path, _ = frozen
    scan.run(_scan_request(path))

    def select(nstates: int) -> str:
        name = f"all_vbconhmm_K{nstates}"
        given = {"project": str(path), "analysis_set": "WT", "candidate": name, "by": "A"}
        compare.select(compare.SelectFitRequest(report=str(tmp_path / "fits.json"), **given))
        return f"scan_candidates/{name}"

    first = select(3)
    section.set_project(path)
    section.set_plot("population_dwell_times")
    section.use_layer_models([None])
    section.layers.setCurrentRow(0)
    section.model_combo.setCurrentText(first)
    section.state_boxes["state"].setValue(1)
    chosen = section.series[0].model
    assert (chosen.name, dict(chosen.states)["state"]) == (first, 1)
    section.use_one_model()
    select(2)
    asked = []
    monkeypatch.setattr(section, "_ask_layer_models", lambda *words: asked.append(words) or True)
    section.layer_models_box.click()
    assert f"{first}, as before" in asked[0][1]
    assert section.series[0].model == chosen
    assert section.outcome.drawn, section.outcome.missing
    assert "is not the active fit" in section.stale_warning_text


def test_a_project_opened_after_another_draws_a_plot_that_reads_its_model(
    section, modelled, tmp_path
) -> None:
    from _analysis_store import build_store_with_model

    states = np.array([[0, 0, 1, 1, 0, 0, 1, 1, 0, 0]] * 2)
    other, _keys = build_store_with_model(
        tmp_path, states, np.array([0.25, 0.75]), model_name="vbgmm", name="other.tether"
    )
    path, _keys = modelled
    section.set_project(other.path)
    assert section.model_name == "vbgmm"
    section.set_project(path)
    section.set_plot("population_dwell_times")
    assert section.model_name == MODEL
    assert section.outcome.drawn and section.empty_text is None


def test_an_unexpected_failure_is_shown_not_raised(section, modelled, monkeypatch) -> None:
    from tether.gui import analysis_section

    path, _keys = modelled
    _open(section, path)

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk went away")

    monkeypatch.setattr(analysis_section, "compose_plot", broken)
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.figure is None
    assert section.empty_text == "FRET-efficiency histogram cannot be drawn: disk went away"


def test_a_model_written_after_the_project_opened_can_be_chosen(
    section, modelled, monkeypatch
) -> None:
    # Codex review on #1377: a fit made in Curate and correct after the project opened must
    # reach the model choices, or the empty state would keep saying the project has none.
    from tether.gui import analysis_section

    path, _keys = modelled
    real = analysis_section.idealization_models
    monkeypatch.setattr(analysis_section, "idealization_models", lambda _project: [])
    _open(section, path)
    section.set_plot("population_dwell_times")
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.model_combo.count() == 0
    assert not section.outcome.drawn  # no model chosen, so nothing is drawn

    monkeypatch.setattr(analysis_section, "idealization_models", real)  # the fit lands
    section.refresh()
    assert section.model_name == MODEL
    assert section.outcome.drawn and section.empty_text is None


def test_showing_the_analyze_section_reads_the_model_choices_again(
    qtbot, modelled, monkeypatch
) -> None:
    from tether.gui import analysis_section
    from tether.gui.shell import TetherShell

    path, _keys = modelled
    real = analysis_section.idealization_models
    monkeypatch.setattr(analysis_section, "idealization_models", lambda _project: [])
    shell = TetherShell()
    qtbot.addWidget(shell.window)
    try:
        assert shell.load_project(path) is not None, shell.status_message
        page = shell.analysis_section
        page.set_plot("population_dwell_times")
        page.add_series(PlotSeries(ALL_MOLECULES, None))
        assert page.model_combo.count() == 0
        if shell.section == "analyze":
            shell.set_section("curate")
        monkeypatch.setattr(analysis_section, "idealization_models", real)  # the fit lands
        shell.set_section("analyze")
        assert page.model_name == MODEL
        assert page.outcome.drawn
    finally:
        shell.close()


def test_the_successive_frame_cloud_is_drawn_and_exported_with_its_numbers(
    section, modelled, tmp_path
) -> None:
    """#1085: the cloud of E(i) against E(i+1), under its own name, and its export."""
    import json

    from tether.analysis.plot_export import export_figure
    from tether.services.plots import plot_spec

    path, keys = modelled
    successive = plot_spec("population_successive_frame_cloud")
    assert successive.title != plot_spec("population_raw_fret_cloud").title
    assert "raw" not in successive.title.lower()
    _open(section, path)
    section.set_plot(successive.id)
    assert section.plot_combo.currentText() == successive.title
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.outcome.drawn, section.outcome.missing
    cloud = section.outcome.results[0][1]
    assert cloud.n_molecules == len(keys) and cloud.n_pairs > 0
    texts = _all_texts(section.figure)
    assert "Successive-frame FRET cloud" in texts and "Raw FRET cloud" not in texts
    assert section.canvas.figure is section.figure

    out = export_figure(
        section.figure,
        tmp_path / "succ",
        tether_export="plot:successive-frame-cloud",
        source=path.name,
        parameters={},
        data_csv=True,
    )
    assert set(out.data_paths) == {"data", "density", "levels", "centroids"}
    assert out.data_paths["levels"].read_text(encoding="utf-8").count("\n") > len(
        cloud.hdr_coverages
    )
    sidecar = json.loads(out.provenance_path.read_text(encoding="utf-8"))
    assert sidecar["tether_export"] == "plot:successive-frame-cloud"
    (record,) = sidecar["parameters"]["series"]
    assert record["label"] == ALL_MOLECULES
    assert record["result"] == "SuccessiveFrameCloud"
    analysis = record["analysis"]
    assert analysis["analysis"] == "successive_frame_cloud"
    assert analysis["parameters"]["molecule_keys"] == [str(k) for k in keys]
    assert analysis["n_pairs"] == cloud.n_pairs


# --- Save composition… and Open composition… (#1438) ----------------------------------


def test_a_saved_composition_opens_again_to_the_same_layer_list(
    section, modelled, tmp_path, qtbot, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    path, keys = modelled
    assert section.save_composition(tmp_path / "none.json") is None
    assert section.notice_text == "Open a project to save a composition."
    _open(section, path)
    assert section.save_composition(tmp_path / "none.json") is None
    assert "Add a selection" in section.notice_text
    assert not (tmp_path / "none.json").exists()
    section.add_series(_saved(path, "late", keys[2:]))
    section.add_series(_saved(path, "early", keys[:2]))
    section.set_plot("population_transition_prob_histogram")
    section.set_model(MODEL)
    section.state_boxes["init_state"].setValue(1)
    section.state_boxes["final_state"].setValue(0)
    out = tmp_path / "composition.json"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    qtbot.mouseClick(section.save_button, QtCore.Qt.MouseButton.LeftButton)
    assert out.is_file(), section.notice_text
    assert "Saved the composition" in section.notice_text
    saved = [(s.label, s.selection.molecule_keys) for s in section.series]

    # Change everything, then open the file again.
    _open(section, path)
    section.set_plot("population_apparent_e_histogram")
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *a, **k: (str(out), ""))
    qtbot.mouseClick(section.open_button, QtCore.Qt.MouseButton.LeftButton)
    assert section.notice_text.startswith("Opened composition.json"), section.notice_text
    assert section.plot_id == "population_transition_prob_histogram"
    assert section.model_name == MODEL
    assert section.state_boxes["init_state"].value() == 1
    assert section.state_boxes["final_state"].value() == 0
    layers = section.layers
    assert [layers.item(i).text() for i in range(layers.count())] == ["late", "early"]
    assert [(s.label, s.selection.molecule_keys) for s in section.series] == saved
    assert section.outcome.drawn
    assert [label for label, _ in section.outcome.results] == ["late", "early"]


def test_save_and_open_say_what_a_composition_is(
    section, modelled, tmp_path, monkeypatch, qtbot
) -> None:
    """Both buttons and the save dialog say what is saved: no data, no image (#1980)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.analysis_section import OPEN_COMPOSITION_TIP, SAVE_COMPOSITION_TIP

    for button, tip, verb in (
        (section.save_button, SAVE_COMPOSITION_TIP, "Save"),
        (section.open_button, OPEN_COMPOSITION_TIP, "Open"),
    ):
        assert button.toolTip() == tip
        assert button.statusTip() == tip
        assert tip.startswith(verb)
        assert "the plot, its layer list and its settings" in tip
        assert "no data and no image" in tip

    path, keys = modelled
    _open(section, path)
    section.add_series(_saved(path, "early", keys[:2]))
    out = tmp_path / "composition.json"
    titles: list[str] = []

    def ask(_parent, title, *_args, **_kwargs):
        titles.append(title)
        return str(out), ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", ask)
    qtbot.mouseClick(section.save_button, QtCore.Qt.MouseButton.LeftButton)
    assert out.is_file(), section.notice_text
    assert len(titles) == 1
    assert titles[0].startswith("Save composition")
    assert "its layers and its settings" in titles[0]
    assert "no data, no image" in titles[0]


def test_opening_names_missing_molecules_and_draws_nothing_for_them(
    section, modelled, tmp_path
) -> None:
    path, keys = modelled
    _open(section, path)
    section.add_series(_saved(path, "kept", keys[:2]))
    section.add_series(_saved(path, "ghost", [keys[2], "no-such-key"]))
    out = tmp_path / "c.json"
    assert section.save_composition(out) is not None
    _open(section, path)
    result = section.open_composition(out)
    assert result is not None
    assert "Left out ghost: 1 of its 2 molecules are not in" in section.notice_text
    assert "no-such-key" in section.notice_text
    assert section.series_labels == ["kept"]
    assert [label for label, _ in section.outcome.results] == ["kept"]


def test_a_composition_of_another_project_changes_nothing(section, modelled, tmp_path) -> None:
    from _analysis_store import build_store_with_model

    path, keys = modelled
    _open(section, path)
    section.add_series(_saved(path, "early", keys[:2]))
    out = tmp_path / "c.json"
    section.save_composition(out)
    states = np.array([[0, 1] * 10 for _ in range(2)])
    (tmp_path / "other").mkdir()
    other, other_keys = build_store_with_model(
        tmp_path / "other", states, np.array([0.25, 0.75]), model_name=MODEL
    )
    _open(section, other.path)
    section.add_series(_saved(other.path, "theirs", other_keys))
    section.open_composition(out)
    assert "open that project first" in section.notice_text
    assert section.series_labels == ["theirs"]


def test_a_file_of_an_unknown_version_is_refused_with_a_message(
    section, modelled, tmp_path
) -> None:
    import json

    from tether.services.compositions import COMPOSITION_VERSION

    path, keys = modelled
    _open(section, path)
    section.add_series(_saved(path, "early", keys[:2]))
    out = tmp_path / "c.json"
    section.save_composition(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    data["version"] = COMPOSITION_VERSION + 1
    out.write_text(json.dumps(data), encoding="utf-8")
    assert section.open_composition(out) is None
    assert "The composition was not opened" in section.notice_text
    assert f"version {COMPOSITION_VERSION + 1} is not supported" in section.notice_text
    assert section.series_labels == ["early"]


def test_a_composition_with_no_model_draws_with_no_model(section, modelled, tmp_path) -> None:
    from tether.services import SaveCompositionRequest, run
    from tether.services.compositions import series_text

    path, keys = modelled
    out = tmp_path / "c.json"
    series = series_text(_saved(path, "early", keys[:2]))
    run(
        SaveCompositionRequest(
            path=str(out), project=str(path), plot="population_state_number", series=(series,)
        )
    )
    _open(section, path)
    section.set_model(MODEL)
    section.open_composition(out)
    assert section.plot_id == "population_state_number"
    assert section.model_name is None
    assert not section.outcome.drawn
    assert "needs an idealization model" in section.empty_text


def test_a_state_the_section_cannot_show_is_refused_not_clamped(
    section, modelled, tmp_path
) -> None:
    from tether.services import SaveCompositionRequest, run
    from tether.services.compositions import series_text

    path, keys = modelled
    out = tmp_path / "c.json"
    run(
        SaveCompositionRequest(
            path=str(out),
            project=str(path),
            plot="population_dwell_times",
            series=(series_text(_saved(path, "early", keys[:2])),),
            model=MODEL,
            states=("state=150",),
        )
    )
    _open(section, path)
    section.add_series(_saved(path, "kept", keys))
    assert section.open_composition(out) is None
    assert "cannot show state 150" in section.notice_text
    assert section.series_labels == ["kept"]


def test_no_model_stays_no_model_when_the_model_list_changes(
    section, modelled, tmp_path, monkeypatch
) -> None:
    import tether.gui.analysis_section as page
    from tether.services import SaveCompositionRequest, run
    from tether.services.compositions import series_text

    path, keys = modelled
    out = tmp_path / "c.json"
    series = series_text(_saved(path, "early", keys[:2]))
    run(
        SaveCompositionRequest(
            path=str(out), project=str(path), plot="population_state_number", series=(series,)
        )
    )
    _open(section, path)
    section.open_composition(out)
    assert section.model_name is None
    # A fit writes a second model: the list is rebuilt, and the choice stays empty.
    monkeypatch.setattr(page, "idealization_models", lambda _p: ["another", MODEL])
    section.refresh()
    assert section.model_combo.count() == 2
    assert section.model_name is None
    assert not section.outcome.drawn


def test_no_model_stays_no_model_when_a_first_model_is_fitted(
    section, modelled, tmp_path, monkeypatch
) -> None:
    import tether.gui.analysis_section as page
    from tether.services import SaveCompositionRequest, run
    from tether.services.compositions import series_text

    path, keys = modelled
    out = tmp_path / "c.json"
    series = series_text(_saved(path, "early", keys[:2]))
    run(
        SaveCompositionRequest(
            path=str(out), project=str(path), plot="population_state_number", series=(series,)
        )
    )
    # The project lists no model when the composition opens …
    monkeypatch.setattr(page, "idealization_models", lambda _p: [])
    _open(section, path)
    section.open_composition(out)
    assert section.model_combo.count() == 0
    # … and a fit then writes the first one: it is listed, not chosen.
    monkeypatch.setattr(page, "idealization_models", lambda _p: [MODEL])
    section.refresh()
    assert section.model_combo.count() == 1
    assert section.model_name is None
    assert not section.outcome.drawn
    # A person's choice ends the pin.
    section.set_model(MODEL)
    assert section.model_name == MODEL


# --- stale fits (#375) ----------------------------------------------------------


@pytest.fixture
def stale_modelled(tmp_path):
    """A four-molecule store with a two-state model whose molecules 1 and 3 are stale."""
    from _analysis_store import build_store_with_model

    n, t = 4, 40
    states = np.array([[(j // (4 + i)) % 2 for j in range(t)] for i in range(n)])
    project, keys = build_store_with_model(
        tmp_path,
        states,
        np.array([0.25, 0.75]),
        stale=[False, True, False, True],
        model_name=MODEL,
    )
    return project.path, keys


def _row_texts(section) -> list[str]:
    layers = section.layers
    return [layers.item(i).text() for i in range(layers.count())]


def test_a_series_that_left_stale_fits_out_carries_a_badge(section, stale_modelled) -> None:
    path, keys = stale_modelled
    messages: list[str] = []
    section._status = messages.append
    _open(section, path)
    section.set_plot("population_state_number")
    section.add_series(_saved(path, "early", keys[:2]))
    section.add_series(_saved(path, "fresh", keys[2:3]))
    assert section.outcome.drawn
    assert _row_texts(section) == [
        "early — 1 stale excluded (inputs changed since the fit)",
        "fresh",
    ]
    assert section.series_labels == ["early", "fresh"]
    assert "early: 1 molecule(s), 1 stale excluded" in messages[-1]


def test_the_opt_out_of_one_series_draws_its_stale_fits_and_says_so(
    section, stale_modelled
) -> None:
    path, keys = stale_modelled
    _open(section, path)
    section.set_plot("population_state_number")
    section.add_series(_saved(path, "early", keys[:2]))
    section.add_series(_saved(path, "late", keys[2:]))
    box = section.stale_box
    assert box.isVisibleTo(section.widget) and not box.isChecked()
    before = [r.n_molecules for _, r in section.outcome.results]
    section.layers.setCurrentRow(0)
    box.click()  # the person's opt-out, for the selected series only
    assert box.isChecked()
    assert [s.include_stale for s in section.series] == [True, False]
    after = [r.n_molecules for _, r in section.outcome.results]
    assert before == [1, 1] and after == [2, 1]
    assert _row_texts(section)[0] == "early — includes 1 stale (inputs changed since the fit)"
    assert section.outcome.export_parameters()["series"][0]["include_stale"] is True
    # Selecting the other series shows its own choice.
    section.layers.setCurrentRow(1)
    assert not box.isChecked()
    section.set_include_stale(0, False)
    assert [r.n_molecules for _, r in section.outcome.results] == [1, 1]


def test_the_opt_out_shows_only_for_a_plot_that_reads_a_model(section, stale_modelled) -> None:
    path, keys = stale_modelled
    _open(section, path)
    section.set_plot("population_apparent_e_histogram")
    assert not section.stale_box.isVisibleTo(section.widget)
    section.set_plot("population_transition_density")
    assert section.stale_box.isVisibleTo(section.widget)
    # With no series selected, a click changes nothing and says to select one.
    section.stale_box.click()
    assert not section.stale_box.isChecked()
    assert "Select a series" in section.notice_text


def test_the_overlay_over_stale_fits_shows_a_warning(section, stale_modelled) -> None:
    path, keys = stale_modelled
    _open(section, path)
    section.set_plot("population_model_gaussian_overlay")
    section.add_series(_saved(path, "fresh", [keys[0], keys[2]]))
    assert section.outcome.drawn and section.stale_warning_text is None
    section.add_series(_saved(path, "mixed", keys[:2]))
    assert section.outcome.drawn
    assert section.stale_warning_text.startswith("'mixed' has 1 molecule(s) whose fit")
    from pyqtgraph.Qt import QtWidgets

    warning = section.widget.findChild(QtWidgets.QLabel, "analysis-stale-warning")
    assert warning is not None and warning.isVisibleTo(section.widget)


def test_a_refused_overlay_keeps_each_rows_badge(section, stale_modelled) -> None:
    # #1485: the overlay refuses for "stale", whose molecules are all stale, and the
    # rows still say what each series left out.
    path, keys = stale_modelled
    _open(section, path)
    section.set_plot("population_model_gaussian_overlay")
    section.add_series(_saved(path, "fresh", [keys[0], keys[2]]))
    section.add_series(_saved(path, "stale", [keys[1], keys[3]]))
    assert not section.outcome.drawn and section.canvas is None
    assert "cannot be drawn for 'stale'" in section.empty_text
    assert _row_texts(section) == [
        "fresh",
        "stale — 2 stale excluded (inputs changed since the fit)",
    ]


def test_a_saved_opt_out_opens_again_with_the_same_numbers(
    section, stale_modelled, tmp_path
) -> None:
    # #1482: the composition file (version 2) keeps each series' include-stale choice.
    path, keys = stale_modelled
    _open(section, path)
    section.set_plot("population_state_number")
    section.add_series(_saved(path, "early", keys[:2]))
    section.add_series(_saved(path, "late", keys[2:]))
    section.set_include_stale(0, True)
    before = [r.n_molecules for _, r in section.outcome.results]
    rows = _row_texts(section)
    out = tmp_path / "c.json"
    assert section.save_composition(out) is not None
    assert section.notice_text == "Saved the composition to c.json."
    section.set_include_stale(0, False)
    assert section.open_composition(out) is not None
    assert [s.include_stale for s in section.series] == [True, False]
    assert [r.n_molecules for _, r in section.outcome.results] == before == [2, 1]
    assert _row_texts(section) == rows
    section.layers.setCurrentRow(0)
    assert section.stale_box.isChecked()


# --- the apparent-E banner follows each plot's declaration (#1977) ------------------------

#: Two plots that draw no value of E, named in #1977: the banner must not head either.
_PLOTS_WITHOUT_E = ("population_state_number", "population_cross_correlation")


def _banner_shows(section) -> bool:
    from pyqtgraph.Qt import QtWidgets

    banner = section.widget.findChild(QtWidgets.QWidget, "analysis-apparent-e-warning")
    assert banner is not None
    return banner.isVisibleTo(section.widget)


def test_the_plots_of_1977_declare_that_they_read_no_e() -> None:
    from tether.services.plots import APPARENT_E_PLOTS

    assert {spec.id for spec in PLOTS} >= set(_PLOTS_WITHOUT_E)
    assert not set(_PLOTS_WITHOUT_E) & APPARENT_E_PLOTS


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_the_apparent_e_banner_follows_the_plots_declaration(section, modelled, plot_id) -> None:
    from tether.services.plots import APPARENT_E_PLOTS

    path, keys = modelled
    reads_e = plot_id in APPARENT_E_PLOTS
    _open(section, path)
    section.add_series(_saved(path, "all", keys))
    # Come to the plot from one that shows the opposite, through the plot list, so that a
    # banner left over from the previous plot, or one not raised for this plot, fails.
    start = "population_state_number" if reads_e else "population_apparent_e_histogram"
    combo = section.plot_combo
    combo.setCurrentIndex(combo.findData(start))
    assert _banner_shows(section) is not reads_e
    combo.setCurrentIndex(combo.findData(plot_id))
    assert section.plot_id == plot_id
    assert _banner_shows(section) is reads_e
    assert (section.apparent_e_warning_text is not None) is reads_e


def _drawn_colors(widget) -> set[str]:
    """Each colour that the drawn ``widget`` holds."""
    image = widget.grab().toImage()
    return {
        image.pixelColor(x, y).name() for y in range(image.height()) for x in range(image.width())
    }


def test_the_link_of_the_apparent_e_warning_follows_the_theme(
    qapp, section, modelled, window_theme
) -> None:
    """#2302: a label keeps the link color that was in force when its text was first drawn."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import theme

    theme.install(qapp)
    path, _keys = modelled
    active = window_theme("dark")
    section.set_project(path)
    section.set_plot("population_apparent_e_histogram")
    section.widget.show()
    label = section.widget.findChild(QtWidgets.QLabel, "analysis-apparent-e-text")
    text, link = label.text(), active.state("info")
    assert link in _drawn_colors(label)
    for name in ("light", "dark"):
        before, link = link, window_theme(name).state("info")
        drawn = _drawn_colors(label)
        assert link in drawn and before not in drawn, name
    assert label.text() == text


# --- a finished curation (#1927, ADR-0171) ---------------------------------------------------


def _finish(path, movie: str, undecided) -> None:
    from tether.project import Project
    from tether.project import curation_finishes as cf
    from tether.project.correction_states import Actor

    project = Project(path)
    with project.write_lock():
        cf.finish_curation(project, movie, undecided, Actor.person("A. Curator"))


def test_a_finish_that_leaves_undecided_out_draws_without_them_and_says_so(
    section, modelled
) -> None:
    import h5py

    from tether.project import curation_finishes as cf

    path, keys = modelled
    with h5py.File(path, "r+") as f:  # one accepted, three undecided
        table = f["molecules"]["table"][:]
        table["curation_label"][0] = 1
        f["molecules"]["table"][:] = table
    section.set_project(path)  # with its default layer, All molecules (#1973)
    section.set_plot("population_apparent_e_histogram")
    section.add_series(_saved(path, "first two", keys[:2]))
    layers = section.layers
    assert [layers.item(i).text() for i in range(2)] == [ALL_MOLECULES, "first two"]
    assert section.outcome.results[0][1].n_molecules == 4

    _finish(path, "mov-1", cf.Undecided.LEAVE_OUT)
    section.refresh()
    assert [layers.item(i).text() for i in range(2)] == [
        f"{ALL_MOLECULES} — accepted only; 3 undecided left out",
        "first two — accepted only; 1 undecided left out",
    ]
    assert [r.n_molecules for _, r in section.outcome.results] == [1, 1]
    # The population line counts them as left out, not as molecules the plot could not draw.
    assert section.populations[0].text() == (
        f"{ALL_MOLECULES}: 1 molecule(s), accepted and undecided; 3 undecided left out "
        "(curation finished); the plot draws all 1."
    )
    # The stored layers keep their molecules: the rule applies when they are drawn.
    assert section.series[0].selection is None
    assert set(section.series[1].selection.molecule_keys) == set(keys[:2])
    # With the box off, the words name the rejected molecules the layer draws too.
    section.set_include_rejected(True)
    assert layers.item(0).text() == f"{ALL_MOLECULES} — accepted and rejected; 3 undecided left out"


def test_a_finish_that_keeps_undecided_draws_them_and_says_so(section, modelled) -> None:
    from tether.project import curation_finishes as cf

    path, _keys = modelled
    section.set_project(path)  # with its default layer, All molecules (#1973)
    section.set_plot("population_apparent_e_histogram")
    _finish(path, "mov-1", cf.Undecided.KEEP)
    section.refresh()
    assert section.layers.item(0).text() == (
        f"{ALL_MOLECULES} — accepted and undecided; 4 undecided kept"
    )
    assert section.outcome.results[0][1].n_molecules == 4


def test_a_one_shot_selection_is_drawn_whole_under_a_finish(modelled) -> None:
    # Reading a layer's rule reads its selection: a generator of keys must not reach the
    # plot spent, whatever the layer's own rule is (#1927).
    from tether.gui.analysis_section import undecided_rule_series
    from tether.project import curation_finishes as cf

    path, keys = modelled
    _finish(path, "mov-1", cf.Undecided.KEEP)
    series = [PlotSeries("first two", (k for k in keys[:2]))]
    drawn, words, left_out = undecided_rule_series(path, series)
    assert drawn[0].selection == list(keys[:2])
    assert left_out == {} and words


def test_an_unreadable_finish_record_is_shown_not_drawn_around(
    section, modelled, monkeypatch
) -> None:
    """Greptile review on #2056: no plot silently draws molecules a finish leaves out."""
    from tether.services import curation_finish

    path, _keys = modelled
    _open(section, path)

    def broken(*_args, **_kwargs):
        raise RuntimeError("record went away")

    monkeypatch.setattr(curation_finish, "layer_rules", broken)
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.figure is None
    assert section.empty_text == "FRET-efficiency histogram cannot be drawn: record went away"


def test_the_rule_series_without_a_finish_are_the_series_themselves(modelled) -> None:
    from tether.gui.analysis_section import undecided_rule_series

    path, _keys = modelled
    series = [PlotSeries(ALL_MOLECULES, None)]
    assert undecided_rule_series(path, series) == (series, {}, {})
    assert undecided_rule_series(None, series) == (series, {}, {})


# --- the default layer, selections by value, and the population line (#1973) -----------


def test_a_project_with_molecules_opens_with_its_plot_drawn(section, modelled) -> None:
    path, keys = modelled
    messages: list[str] = []
    section._status = messages.append
    section.set_project(path)
    # No further action: one default layer, and the first plot drawn over it.
    assert section.series_labels == [ALL_MOLECULES] and section.layers.count() == 1
    assert section.series[0].selection is None
    assert section.plot_id == PLOTS[0].id
    assert section.outcome.drawn and section.canvas.figure is section.figure
    assert section.outcome.results[0][1].n_molecules == len(keys)
    assert messages == []  # opening a project keeps its own status-bar message
    (population,) = section.populations
    assert (population.selected, population.rejected, population.drawn) == (4, 0, 4)
    assert section.population_text == (
        "All molecules: 4 molecule(s), accepted and undecided; the plot draws all 4."
    )
    assert section.layers.item(0).toolTip() == section.population_text
    # All molecules from the menu is that default layer, not a copy of it.
    section.add_menu.aboutToShow.emit()
    section.add_menu.actions()[0].trigger()
    assert section.series_labels == [ALL_MOLECULES]
    assert messages and messages[-1].startswith(PLOTS[0].title)
    # Once the layer list is changed, a second All molecules is a series of its own.
    section.add_series(_saved(section.project, "early", keys[:2]))
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.series_labels == [ALL_MOLECULES, "early", "All molecules (2)"]


def test_a_plot_that_cannot_be_drawn_writes_its_own_status_line(section, tmp_path) -> None:
    from _analysis_store import build_store_with_channels

    channels = np.random.default_rng(1).uniform(1, 2, (2, 4, 20))
    path = build_store_with_channels(tmp_path, *channels)[0].path  # no fit
    messages: list[str] = []
    section._status = messages.append
    section.set_plot("population_dwell_times")
    assert not section.outcome.drawn and messages == []  # no project is open
    section.set_plot("population_apparent_e_histogram")
    section.set_project(path)
    assert section.outcome.drawn and messages == []  # opening keeps the project's message
    section.refresh()
    assert messages == ["FRET-efficiency histogram — All molecules: 4 molecule(s)"]
    # One line: it names the plot and points to the page, and leaves the reason there (#2210).
    section.set_plot("population_dwell_times")
    line = "Dwell-time survival — not drawn, and the page says why"
    assert not section.outcome.drawn and messages[1:] == [line]
    assert "needs an idealization model" in section.empty_text
    # A silent draw stays silent.
    section.refresh(announce=False)
    section.set_project(path)
    assert not section.outcome.drawn and messages[1:] == [line]


@pytest.mark.parametrize("spec", PLOTS, ids=lambda spec: spec.id)
def test_the_line_of_a_plot_that_is_not_drawn_is_information(spec) -> None:
    from tether.gui.analysis_section import _not_drawn_message
    from tether.gui.messages import Level, classify

    # The status bar holds a warning until it is dismissed, so no plot's line may be one.
    line = _not_drawn_message(PlotOutcome(spec.id, missing="refused"))
    assert line == f"{spec.title} — not drawn, and the page says why"
    assert classify(line) is Level.INFO


def test_a_project_with_no_molecules_opens_with_no_layer(section, tmp_path) -> None:
    from tether.project import Project

    path = tmp_path / "empty.tether"
    Project.create(path)
    section.set_project(path)
    assert section.series == () and section.layers.count() == 0
    assert "add a selection to the layer list" in section.empty_text
    assert section.population_text is None


@pytest.fixture
def labelled(modelled):
    """``modelled`` with one decision, category and tag pattern: what each selection holds.

    Molecule 0 is rejected and 1 accepted; 2 and 3 are undecided. Molecules 1 and 2 are in
    the category ``bound`` and 3 in ``free``; 0 and 2 carry the tag ``dim``, 3 ``edge``.
    """
    from tether.imaging.extract import read_molecules
    from tether.project import Project
    from tether.project.conditions import sync_conditions
    from tether.project.labels import accept, reject
    from tether.project.molecule_edits import add_molecule_tag

    path, keys = modelled
    reject(path, keys[0], labeler="test")
    accept(path, keys[1], labeler="test")
    sync_conditions(path)  # the category list lives on the /conditions row
    project = Project.open(path)
    (cid,) = {c.decode() for c in read_molecules(path)["condition_id"]}
    project.set_category_list(cid, ["bound", "free"])
    for key, name in ((keys[1], "bound"), (keys[2], "bound"), (keys[3], "free")):
        project.set_category(key, name, labeler="test")
    for key, tag in ((keys[0], "dim"), (keys[2], "dim"), (keys[3], "edge")):
        add_molecule_tag(path, key, tag, labeler="test")
    return path, keys


def _submenu(section, title) -> list[str]:
    """Return the item texts of the *Add selection* submenu ``title``."""
    section.add_menu.aboutToShow.emit()
    (action,) = [a for a in section.add_menu.actions() if a.text() == title]
    return [a.text() for a in action.menu().actions()]


def _choose(section, title, item) -> None:
    """Choose ``item`` from the *Add selection* submenu ``title``, as a click would."""
    section.add_menu.aboutToShow.emit()
    actions = section.add_menu.actions()  # held: the submenus live while it does
    (action,) = [a for a in actions if a.text() == title]
    sub = action.menu()
    (chosen,) = [a for a in sub.actions() if a.text() == item]
    chosen.trigger()


def test_a_layer_by_condition_has_the_label_of_the_condition(section, labelled) -> None:
    import h5py

    from tether.io.filename import ConditionKey
    from tether.project.conditions import register_condition

    path, keys = labelled
    wanted = [ConditionKey(construct_variant="WT", ligand=ligand) for ligand in ("Mg", "K & Ca")]
    for key in wanted:
        register_condition(path, key)
    with h5py.File(path, "r+") as f:
        table = f["molecules/table"][:]
        for i in range(len(keys)):
            table["condition_id"][i] = wanted[i // 2].condition_id()
        f["molecules/table"][:] = table
    _open(section, path)
    # A menu reads a lone "&" as a mnemonic, so the text of the entry has two (#2640).
    assert _submenu(section, "By condition") == ["WT Mg (2)", "WT K && Ca (2)"]
    _choose(section, "By condition", "WT K && Ca (2)")
    (series,) = section.series
    assert section.series_labels == [series.selection.name] == ["WT K & Ca"]
    assert section.layers.item(0).text() == "WT K & Ca"
    assert series.selection.filter.group == ("condition", wanted[1].condition_id())
    assert sorted(series.selection.molecule_keys) == sorted(keys[2:])


@pytest.mark.parametrize(
    ("title", "item", "members"),
    [
        ("By decision", "Accepted (1)", [1]),
        ("By decision", "Undecided (2)", [2, 3]),
        ("By decision", "Rejected (1)", [0]),
        ("By category", "bound (2)", [1, 2]),
        ("By category", "free (1)", [3]),
        ("By tag", "dim (2)", [0, 2]),
        ("By tag", "edge (1)", [3]),
    ],
)
def test_a_layer_by_decision_category_or_tag_draws_exactly_its_molecules(
    section, labelled, title, item, members
) -> None:
    path, keys = labelled
    _open(section, path)
    section.set_include_rejected(True)  # draw every decision, so N is the selection's
    _choose(section, title, item)
    (series,) = section.series
    assert sorted(series.selection.molecule_keys) == sorted(keys[i] for i in members)
    assert section.outcome.drawn, section.empty_text
    assert section.outcome.results[0][1].n_molecules == len(members)
    (population,) = section.populations
    assert population.selected == population.n == population.drawn == len(members)


def test_the_decision_menu_lists_decisions_in_their_order(section, labelled) -> None:
    path, _keys = labelled
    _open(section, path)
    assert list(_submenu(section, "By decision")) == [
        "Accepted (1)",
        "Undecided (2)",
        "Rejected (1)",
    ]
    assert list(_submenu(section, "By category")) == ["bound (2)", "free (1)"]
    assert list(_submenu(section, "By tag")) == ["dim (2)", "edge (1)"]


def _shared_key_rows():
    """Rows where two molecules share the key ``a`` (§7.10) but differ in decision and category."""
    from tether.services.plots import PopulationRow

    return (
        PopulationRow("a", 1, "bound", ("dim",)),
        PopulationRow("a", 0, "free", ("dim",)),
        PopulationRow("b", 1, "bound", ()),
        PopulationRow("c", -1, "", ("edge",)),
    )


def test_a_value_selection_never_holds_a_key_another_value_shares(monkeypatch) -> None:
    import tether.services.plots as plots

    monkeypatch.setattr(
        plots, "population_rows", lambda project, model_name=None: _shared_key_rows()
    )
    groups = plots.value_selections("p.tether")
    # A selection by key "a" would also draw the row of the other decision or category.
    assert [s.name for s in groups["decision"]] == ["Rejected"]
    assert [s.name for s in groups["category"]] == []
    assert [(s.name, s.molecule_keys) for s in groups["tag"]] == [("dim", ("a",)), ("edge", ("c",))]


def test_the_menu_names_a_value_it_cannot_offer(section, labelled, monkeypatch) -> None:
    import tether.gui.analysis_section as page
    import tether.services.plots as plots

    path, _keys = labelled
    _open(section, path)
    rows = lambda project, model_name=None: _shared_key_rows()  # noqa: E731
    monkeypatch.setattr(plots, "population_rows", rows)
    monkeypatch.setattr(page, "population_rows", rows)
    shared = "not offered (a molecule in it shares its key with one outside it)"
    assert _submenu(section, "By decision") == [
        f"Accepted: {shared}",
        f"Undecided: {shared}",
        "Rejected (1)",
    ]
    assert _submenu(section, "By category") == [f"bound: {shared}", f"free: {shared}"]
    assert _submenu(section, "By tag") == ["dim (1)", "edge (1)"]
    actions = section.add_menu.actions()
    (by_category,) = [a for a in actions if a.text() == "By category"]
    assert not any(a.isEnabled() for a in by_category.menu().actions())


def test_the_default_layer_names_its_rule_and_the_rejected_it_left_out(section, labelled) -> None:
    path, _keys = labelled
    section.set_project(path)
    assert section.outcome.results[0][1].n_molecules == 3
    assert section.population_text == (
        "All molecules: 3 molecule(s), accepted and undecided; 1 rejected left out; "
        "the plot draws all 3."
    )
    section.set_include_rejected(True)
    assert section.population_text == (
        "All molecules: 4 molecule(s) of every decision, rejected too; the plot draws all 4."
    )


def test_a_rejected_layer_says_why_it_draws_nothing(section, labelled) -> None:
    path, _keys = labelled
    _open(section, path)
    _choose(section, "By decision", "Rejected (1)")
    (population,) = section.populations
    assert (population.selected, population.rejected, population.n) == (1, 1, 0)
    assert section.population_text.startswith(
        "Rejected: 0 molecule(s), accepted and undecided; 1 rejected left out"
    )


def test_a_selection_that_only_names_its_keys_for_a_project_is_counted(section, labelled) -> None:
    path, keys = labelled

    class OfProject:
        """A ``MoleculeSelection`` as ADR-0109 defines it: ``molecule_keys_in`` and no more."""

        def molecule_keys_in(self, project):
            return keys[:3] if project.path == path else []

    _open(section, path)
    section.add_series(PlotSeries("set", OfProject()))
    section.add_series(PlotSeries("listed", [keys[1]]))
    assert section.outcome.drawn, section.empty_text
    ours, listed = section.populations
    assert (ours.selected, ours.rejected, ours.n, ours.drawn) == (3, 1, 2, 2)
    assert (listed.selected, listed.rejected, listed.n, listed.drawn) == (1, 0, 1, 1)
    assert section.population_text.splitlines() == [
        "set: 2 molecule(s), accepted and undecided; 1 rejected left out; the plot draws all 2.",
        "listed: 1 molecule(s), accepted and undecided; the plot draws all 1.",
    ]


def test_the_population_line_opens_the_project_once_for_all_its_layers(
    section, labelled, monkeypatch
) -> None:
    from tether.project import Project
    from tether.project import analysis_sets as sets
    from tether.project.correction_states import Actor, AnalysisMode

    path, keys = labelled
    person, project = Actor.person("A. Curator"), Project.open(path)
    chosen = {sets.OWNER: tuple(keys[1:])}
    definition = sets.AnalysisSetDefinition("WT", AnalysisMode.APPARENT, chosen)
    project.acquire_lock()
    saved = sets.save_analysis_set(project, definition, person)
    version = sets.freeze_analysis_set(project, saved.set_id, person)
    project.release_lock()
    opened = []
    real = Project.open.__func__
    monkeypatch.setattr(
        Project,
        "open",
        classmethod(lambda cls, *args, **kw: opened.append(args) or real(cls, *args, **kw)),
    )

    def opens() -> int:
        """How often one count of the layers opens the project."""
        opened.clear()
        section._count_populations(section.outcome)
        return len(opened)

    _open(section, path)
    section.add_series(PlotSeries("all", None))
    section.add_series(PlotSeries("listed", [keys[1]]))
    assert opens() == 0  # neither asks the project for its keys
    section.add_series(_saved(path, "saved 0", keys[:1]))
    assert opens() == 1
    section.add_series(PlotSeries("frozen", version))
    for n in range(1, 5):
        section.add_series(_saved(path, f"saved {n}", keys[:n]))
    assert len(section.series) == 8
    assert opens() == 1
    # Each layer still counts its own molecules (#2081).
    assert section.outcome.drawn, section.empty_text
    assert [p.selected for p in section.populations] == [4, 1, 1, 3, 1, 2, 3, 4]


def test_a_selection_that_is_refused_leaves_the_keys_of_those_before_it(labelled) -> None:
    from tether.services.plots import selected_keys

    path, keys = labelled
    taken = selected_keys(path, [None, _saved(path, "one", keys[:1]).selection, "k0"])
    assert next(taken) is None
    assert next(taken) == {keys[0]}
    with pytest.raises(TypeError, match="not a bare str"):
        next(taken)


def test_a_plot_that_draws_fewer_says_how_many_it_left_out_and_why(section, stale_modelled) -> None:
    path, _keys = stale_modelled
    section.set_project(path)
    section.set_plot("population_state_number")
    section.set_model(MODEL)
    (population,) = section.populations
    assert (population.n, population.drawn) == (4, 2)
    assert population.left_out == ((2, "have a stale fit (left out)"),)
    assert section.population_text == (
        "All molecules: 4 molecule(s), accepted and undecided; "
        "the plot draws 2 of 4: 2 have a stale fit (left out)."
    )
    assert section.outcome.results[0][1].n_molecules == 2
    row = section.layers.item(0)
    assert row.toolTip() == f"{row.text()}\n{section.population_text}"


def test_a_shortfall_takes_the_named_counts_then_the_plots_own_rule() -> None:
    from tether.gui.analysis_section import _shortfall

    known = [(25, "have no fit in the model 'm'"), (0, "have a stale fit (left out)")]
    assert _shortfall("population_transition_density", 57, 32, known) == (
        (25, "have no fit in the model 'm'"),
    )
    assert _shortfall("population_transition_density", 57, 27, known) == (
        (25, "have no fit in the model 'm'"),
        (5, "have no transition"),
    )
    # Counts that would exceed the shortfall are not shown as its cause.
    assert _shortfall("population_cross_correlation", 10, 8, known) == (
        (2, "give this plot nothing to draw"),
    )
    assert _shortfall("population_state_number", 4, 4, known) == ()


def test_the_uncorrected_count_is_read_through_a_confidence_band() -> None:
    import numpy as np

    from tether.analysis.histogram import Histogram1D, HistogramBootstrapCI
    from tether.gui.analysis_section import _n_uncorrected

    hist = Histogram1D(
        counts=np.zeros(2),
        bin_edges=np.array([0.0, 0.5, 1.0]),
        density=False,
        value_range=(0.0, 1.0),
        n_samples=0,
        n_molecules=3,
        per_molecule_equal_weight=False,
        efficiency="corrected",
        n_uncorrected=2,
    )
    band = HistogramBootstrapCI(
        histogram=hist,
        ci_low=np.zeros(2),
        ci_high=np.zeros(2),
        std=np.zeros(2),
        n_resamples=10,
        ci_level=0.95,
        seed=0,
    )
    assert _n_uncorrected(hist) == 2
    assert _n_uncorrected(band) == 2
    assert _n_uncorrected((band, None)) == 2
    assert _n_uncorrected(object()) == 0


def test_the_population_services_read_the_rows_and_freeze_the_value_selections(labelled) -> None:
    from tether.services.plots import population_rows, value_selections

    path, keys = labelled
    rows = population_rows(path)
    assert [r.molecule_key for r in rows] == keys
    assert [r.decision for r in rows] == [-1, 1, 0, 0]
    assert [r.category for r in rows] == ["", "bound", "bound", "free"]
    assert [r.tags for r in rows] == [("dim",), (), ("dim",), ("edge",)]
    assert {r.fitted for r in rows} == {None}  # no model asked
    assert {r.fitted for r in population_rows(path, MODEL)} == {True}
    groups = value_selections(path)
    assert {by: [s.name for s in sel] for by, sel in groups.items()} == {
        "decision": ["Accepted", "Undecided", "Rejected"],
        "category": ["bound", "free"],
        "tag": ["dim", "edge"],
    }
    (undecided,) = [s for s in groups["decision"] if s.name == "Undecided"]
    assert undecided.molecule_keys == (keys[2], keys[3]) and undecided.is_in(path)


# --- the dwell-time states by E level, and the counts behind the curve (#1976) -----------


@pytest.fixture
def three_levels(tmp_path):
    """A store whose model's states are not in E order: state 0 at 0.6, 1 at -0.12, 2 at 0.35."""
    from _analysis_store import build_store_with_model

    n, t = 5, 48
    states = np.array([[(j // (3 + i)) % 3 for j in range(t)] for i in range(n)])
    project, keys = build_store_with_model(
        tmp_path, states, np.array([0.6, -0.12, 0.35]), model_name=MODEL
    )
    return project.path, keys


def _choices(combo) -> list[tuple[str, int]]:
    return [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]


def test_the_dwell_state_chooser_lists_e_levels_in_ascending_order(section, three_levels) -> None:
    from tether.analysis.dwell import population_dwell_times
    from tether.analysis.plot_export import render_dwell_survival, set_figure_footer

    path, _keys = three_levels
    section.set_project(path)
    section.set_plot("population_dwell_times")
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    combo = section.state_choice
    assert _choices(combo) == [
        ("E ≈ -0.12 (state 1)", 1),
        ("E ≈ 0.35 (state 2)", 2),
        ("E ≈ 0.60 (state 0)", 0),
    ]
    # The plot starts on state 0, as before; the chooser shows it.
    assert combo.currentText() == "E ≈ 0.60 (state 0)"
    assert section.outcome.results[0][1].state == 0

    # Choosing the lowest level draws the curve the state index 1 drew.
    combo.setCurrentIndex(0)
    assert section.state_boxes["state"].value() == 1
    ((label, drawn),) = section.outcome.results
    expected = population_dwell_times(path, MODEL, state=1)[1]
    assert drawn.state == 1
    np.testing.assert_array_equal(drawn.tau, expected.tau)
    np.testing.assert_array_equal(drawn.survival, expected.survival)
    reference = render_dwell_survival([(label, expected)])
    set_figure_footer(reference, section.outcome.footer)  # each plot has one (#946)
    # The legend names the layer where the renderer says "survival" (#1975).
    named = _all_texts(reference).replace("survival single exp", f"{label} single exp")
    assert _all_texts(section.figure) == named

    # The index box set from elsewhere (an opened composition) moves the chooser too.
    section.state_boxes["state"].setValue(2)
    assert combo.currentText() == "E ≈ 0.35 (state 2)"
    # A state the model does not have selects nothing, and the preview says why.
    section.state_boxes["state"].setValue(7)
    assert combo.currentIndex() == -1
    assert section.figure is None and "the state 7 is not one" in section.empty_text


def test_the_dwell_state_chooser_is_empty_without_a_model(section, tmp_path) -> None:
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(3)
    project, _keys = build_store_with_channels(
        tmp_path, rng.uniform(1, 2, (2, 20)), rng.uniform(1, 2, (2, 20))
    )
    section.set_project(project.path)
    section.set_plot("population_dwell_times")
    assert section.state_choice.count() == 0
    assert section.dwell_counts_text is None


def test_the_dwell_plot_shows_the_counts_of_the_analysis_function(section, three_levels) -> None:
    from tether.analysis.dwell import population_dwell_times

    path, keys = three_levels
    _open(section, path)
    section.set_plot("population_dwell_times")
    assert section.dwell_counts_text is None  # nothing drawn yet
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    section.add_series(_saved(path, "first two", keys[:2]))
    section.state_choice.setCurrentIndex(1)  # E ≈ 0.35, state 2
    text = section.dwell_counts_text
    assert text is not None
    from tether.analysis.saved_selection import SavedSelection

    for label, selection in (
        (ALL_MOLECULES, None),
        ("first two", SavedSelection("first two", path, keys[:2])),
    ):
        expected = population_dwell_times(path, MODEL, state=2, molecule_keys=selection)[2]
        assert expected.n_dwells > 0 and expected.n_molecules > 0
        part = f"{label}: {expected.n_dwells} dwells from {expected.n_molecules} molecules"
        assert part in text
        fit = expected.fit
        if fit is not None and fit.success:
            assert f"{part}, {fit.model} exponential fit R² = {fit.r_squared:.3f}" in text
        else:
            assert f"{part}, no fit drawn" in text
    assert [r.n_dwells for _l, r in section.outcome.results] == [
        population_dwell_times(path, MODEL, state=2)[2].n_dwells,
        population_dwell_times(
            path, MODEL, state=2, molecule_keys=SavedSelection("first two", path, keys[:2])
        )[2].n_dwells,
    ]

    # Another plot shows no such line.
    section.set_plot("population_transition_density")
    assert section.dwell_counts_text is None


def test_the_dwell_counts_name_r_squared_only_where_a_fit_is_drawn() -> None:
    from tether.gui.analysis_section import _dwell_counts
    from tether.services.plots import PlotOutcome

    fitted = SimpleNamespace(
        n_dwells=6,
        n_molecules=1,
        fit=SimpleNamespace(model="single", r_squared=0.182, success=True),
    )
    failed = SimpleNamespace(
        n_dwells=1,
        n_molecules=1,
        fit=SimpleNamespace(model="single", r_squared=0.0, success=False),
    )
    outcome = PlotOutcome(
        "population_dwell_times",
        figure=object(),  # type: ignore[arg-type]
        results=(("a", fitted), ("b", failed)),
    )
    text = _dwell_counts(outcome)
    assert text == (
        "a: 6 dwells from 1 molecule, single exponential fit R² = 0.182; "
        "b: 1 dwell from 1 molecule, no fit drawn"
    )
    # No word of the line grades the fit: the numbers are shown, and the user judges.
    words = set(text.lower().replace(",", " ").replace(";", " ").split())
    assert not words & {"good", "bad", "poor", "reliable", "unreliable", "weak", "strong", "ok"}


def test_state_levels_reads_each_states_mean_by_index(three_levels) -> None:
    from tether.services.plots import state_levels

    path, _keys = three_levels
    assert state_levels(path, MODEL) == pytest.approx([0.6, -0.12, 0.35])
    with pytest.raises(KeyError):
        state_levels(path, "no-such-model")


# --- display settings, layer color and name, hover values (#1975) ----------------------

HISTOGRAM = "population_apparent_e_histogram"
HEATMAP = "population_time_signal_histogram2d"
TDP = "population_transition_density"


@pytest.fixture(scope="module")
def dynamic_path(tmp_path_factory):
    """A 30-molecule project like a Papylio one: four states and a few hundred transitions."""
    from _analysis_store import build_store_with_model

    rng = np.random.default_rng(1)
    stay = np.full((4, 4), 0.02)
    np.fill_diagonal(stay, 0.94)
    states = np.zeros((30, 160), dtype=int)
    for row in states:
        row[0] = rng.integers(4)
        for j in range(1, row.size):
            row[j] = rng.choice(4, p=stay[row[j - 1]])
    folder = tmp_path_factory.mktemp("dynamic")
    levels = np.array([0.15, 0.35, 0.55, 0.8])
    project, _keys = build_store_with_model(folder, states, levels, model_name=MODEL)
    return project.path


def _point(section, x: float, y: float, *, panel: int = 0) -> str:
    """Move the pointer to the data position ``(x, y)`` of a panel; return the value line."""
    from matplotlib.backend_bases import MouseEvent

    section.canvas.draw()
    at = section.figure.axes[panel].transData.transform((x, y))
    name = "motion_notify_event"
    section.canvas.callbacks.process(name, MouseEvent(name, section.canvas, *at))
    return section.hover_text


def _tables(section, folder) -> dict[str, str]:
    """Export the figure with its data; return each table without its header lines."""
    from tether.analysis.plot_export import export_figure

    folder.mkdir()
    result = export_figure(
        section.figure,
        folder / "plot",
        tether_export="plot:test",
        source="test",
        parameters=section.outcome.export_parameters(),
        formats=("svg",),
        data_csv=True,
    )
    return {
        name: "\n".join(
            line for line in path.read_text(encoding="utf-8").splitlines() if line[:1] != "#"
        )
        for name, path in result.data_paths.items()
    }


def _provenance(section, folder) -> dict:
    import json

    _tables(section, folder)
    return json.loads((folder / "plot.provenance.json").read_text(encoding="utf-8"))["parameters"]


def test_the_pointer_reads_the_bin_of_the_histogram(section, dynamic_path) -> None:
    from tether.gui.analysis_section import HOVER_IDLE

    section.set_project(dynamic_path)
    section.add_series(PlotSeries("Again", None))
    assert section.hover_text == HOVER_IDLE
    result = section.outcome.results[0][1]
    k = int(np.argmax(result.counts))
    middle = float(result.bin_edges[k : k + 2].mean())
    share = result.counts[k] / result.counts.sum()
    value = f"density {result.counts[k]:.4g} ({share:.2%} of the values in range)"
    assert _point(section, middle, 0.5) == (
        f"E {result.bin_edges[k]:.3f} to {result.bin_edges[k + 1]:.3f}"
        f" · All molecules: {value} · Again: {value}"
    )
    section.set_setting("density", False)
    counted = section.outcome.results[0][1].counts[k]
    assert counted == int(counted) > 1
    assert f"All molecules: {counted:g} counts" in _point(section, middle, 0.5)

    # Off the axes the line says how to read a value again.
    from matplotlib.backend_bases import MouseEvent

    name = "motion_notify_event"
    section.canvas.callbacks.process(name, MouseEvent(name, section.canvas, 1, 1))
    assert section.hover_text == HOVER_IDLE


@pytest.mark.parametrize("frame_time", [None, 0.1])
def test_the_pointer_reads_time_e_and_count_of_the_heatmap(qtbot, dynamic_path, frame_time) -> None:
    from tether.gui.analysis_section import AnalysisSection
    from tether.imaging.extract import read_molecules

    movies = {m.decode() for m in read_molecules(dynamic_path)["movie_id"]}
    page = AnalysisSection(frame_times=lambda _p: dict.fromkeys(movies, frame_time))
    qtbot.addWidget(page.widget)
    page.set_project(dynamic_path)
    page.set_plot(HEATMAP)
    result = page.outcome.results[0][1]
    j = int(np.argmax(result.counts[20]))
    e = result.signal_edges
    when = "Frame 20" if frame_time is None else "Time 2 s"
    x = 20.5 * (frame_time or 1.0)
    assert _point(page, x, float(e[j : j + 2].mean())) == (
        f"{when} · E {e[j]:.3f} to {e[j + 1]:.3f} · {result.counts[20, j]:g} counts"
    )
    page.close()


def test_the_pointer_reads_the_transitions_of_the_tdp_in_each_panel(section, dynamic_path) -> None:
    section.set_project(dynamic_path)
    section.set_plot(TDP)
    section.add_series(PlotSeries("Again", None))
    result = section.outcome.results[1][1]
    i, j = np.unravel_index(int(np.argmax(result.counts)), result.counts.shape)
    e = result.signal_edges
    text = _point(section, float(e[i : i + 2].mean()), float(e[j : j + 2].mean()), panel=1)
    assert text.startswith(
        f"From E {e[i]:.3f} to {e[i + 1]:.3f}, to E {e[j]:.3f} to {e[j + 1]:.3f} · "
        f"{result.counts[i, j]:g} transitions (drawn smoothed: "
    )


def test_a_plot_without_bins_reads_the_position_on_its_axes(section, dynamic_path) -> None:
    section.set_project(dynamic_path)
    section.set_plot("population_state_number")
    assert _point(section, 3.0, 2.0) == "Number of occupied states 3 · Molecules 2"


def test_the_defaults_are_the_registered_ones(section, dynamic_path) -> None:
    from tether.analysis.histogram import DEFAULT_NBINS, DEFAULT_SIGNAL_BINS
    from tether.analysis.tdp import DEFAULT_TDP_SIGNAL_BINS
    from tether.services import plots

    section.set_project(dynamic_path)
    section.set_detail_level("expert")
    fields = section.setting_fields
    for plot_id, bins in (
        (HISTOGRAM, DEFAULT_NBINS),
        (HEATMAP, DEFAULT_SIGNAL_BINS),
        (TDP, DEFAULT_TDP_SIGNAL_BINS),
    ):
        section.set_plot(plot_id)
        assert fields["bins"].value() == section.outcome.settings["bins"] == bins
    assert fields["smooth"].value() == plots.TDP_SMOOTH_BINS
    assert section.settings == {}


@pytest.fixture
def uneven_path(dynamic_path, tmp_path):
    """The project with traces of 40, 100 and 160 frames, and the keys of each length."""
    import shutil

    from tether.imaging.extract import read_molecules
    from tether.project.core import Project

    path = tmp_path / "uneven.tether"
    shutil.copy(dynamic_path, path)
    keys = [k.decode() for k in read_molecules(path)["molecule_key"]]
    by_length = {40: keys[:12], 100: keys[12:20], 160: keys[20:]}
    project = Project.open(path)
    for length, group in by_length.items():
        for key in group:
            project.set_analysis_window(key, 0, length)
    return path, by_length


def _cuts(outcome) -> list[str]:
    """What each panel of the heatmap says of the frames it leaves out, on one line."""
    return [
        "".join(t.get_text() for t in ax.texts if "Cut at" in t.get_text()).replace("\n", " ")
        for ax in outcome.figure.axes
        if ax.get_label() != "<colorbar>"
    ]


def test_the_heatmap_says_where_it_is_cut_and_can_show_the_full_length(
    section, uneven_path, monkeypatch
) -> None:
    from tether.services import plots

    path, _keys = uneven_path
    section.set_project(path)
    section.set_plot(HEATMAP)
    frames, full = (section.setting_fields[n] for n in ("time_bins", "full_length"))
    # 18 of the 30 traces reach frame 100. The later frames are not in the counts, and N stays.
    cut = section.outcome.results[0][1]
    assert cut.counts.shape[0] == section.outcome.settings["time_bins"] == 100
    assert frames.text() == "Automatic (100)" and not full.isChecked()
    assert _cuts(section.outcome) == [
        "Cut at frame 100: 10 of 30 traces go on, the longest to frame 160"
    ]

    full.setChecked(True)
    whole = section.outcome.results[0][1]
    assert section.settings == {"time_bins": "full"}
    assert whole.counts.shape[0] == section.outcome.settings["time_bins"] == 160
    assert frames.text() == "Full length (160)"
    assert _cuts(section.outcome) == [""]
    assert whole.n_molecules == cut.n_molecules == 30
    np.testing.assert_array_equal(whole.counts[:100], cut.counts)
    assert whole.counts[100:].sum() == whole.counts.sum() - cut.counts.sum() > 0

    # A number takes the place of the full length, and is a cut like any other.
    frames.setValue(50)
    assert not full.isChecked()
    assert _cuts(section.outcome) == [
        "Cut at frame 50: 18 of 30 traces go on, the longest to frame 160"
    ]
    frames.setValue(0)
    assert frames.text() == "Automatic (100)"
    monkeypatch.setattr(plots, "HEATMAP_COVERAGE", 0.8)
    assert section.refresh().settings["time_bins"] == 40


@pytest.mark.parametrize("silent", [160, 20])
def test_a_trace_with_no_signal_has_no_part_in_where_the_heatmap_is_cut(tmp_path, silent) -> None:
    from _analysis_store import build_store_with_model
    from tether.idealize import NO_STATE
    from tether.services.plots import compose_plot

    # 13 traces end at frame 60 and 12 at frame 120; five more have no signal in their window.
    ends = [60] * 13 + [120] * 12 + [silent] * 5
    states = np.full((30, 160), NO_STATE)
    for row, end in zip(states[:25], ends, strict=False):
        row[:end] = 1
    project, keys = build_store_with_model(
        tmp_path, states, np.array([0.2, 0.7]), windows=[(0, end) for end in ends]
    )
    for settings, frames, note in (
        ({}, 60, "Cut at frame 60: 12 of 25 traces go on, the longest to frame 120"),
        ({"time_bins": "full"}, 120, ""),
    ):
        outcome, with_signal = (
            compose_plot(project.path, HEATMAP, [PlotSeries("s", chosen)], settings=settings)
            for chosen in (None, keys[:25])
        )
        result = outcome.results[0][1]
        assert result.n_molecules == 25
        assert outcome.settings["time_bins"] == frames
        assert _cuts(outcome) == _cuts(with_signal) == [note]
        np.testing.assert_array_equal(result.counts, with_signal.results[0][1].counts)


@pytest.mark.parametrize("asked, frames", [(None, 100), ("full", 160), (70, 70)])
def test_compared_conditions_have_the_same_time_range(uneven_path, asked, frames) -> None:
    from tether.imaging.extract import read_molecules
    from tether.services.plots import compose_plot

    path, keys = uneven_path
    # Half of the first condition ends at frame 40, half of the second at frame 100.
    short = PlotSeries("short", keys[40][:8] + keys[160][:2])
    long = PlotSeries("long", keys[40][8:] + keys[100])
    movies = {m.decode() for m in read_molecules(path)["movie_id"]}
    settings = {} if asked is None else {"time_bins": asked}
    for series in ([short, long], [long, short]):
        outcome = compose_plot(
            path, HEATMAP, series, settings=settings, frame_times=dict.fromkeys(movies, 0.1)
        )
        first, second = (result for _, result in outcome.results)
        np.testing.assert_array_equal(first.time_edges, second.time_edges)
        assert first.counts.shape == second.counts.shape
        assert first.counts.shape[0] == outcome.settings["time_bins"] == frames
        panels = [ax for ax in outcome.figure.axes if ax.get_label() != "<colorbar>"]
        assert all(ax.get_xlim() == pytest.approx((0.0, frames / 10)) for ax in panels)
        # Each panel speaks of its own traces, in the unit of its axis.
        said = dict(zip([s.label for s in series], _cuts(outcome), strict=True))
        at = f"Cut at {frames / 10:g} s:"
        short_goes_on = f"{at} 2 of 10 traces go on, the longest to 16 s"
        long_goes_on = f"{at} 8 of 12 traces go on, the longest to 10 s"
        assert said == {
            "short": "" if asked == "full" else short_goes_on,
            "long": long_goes_on if asked == 70 else "",
        }


def test_the_tdp_of_a_few_hundred_transitions_covers_a_connected_area(
    section, dynamic_path
) -> None:
    from scipy.ndimage import label

    section.set_project(dynamic_path)
    section.set_plot(TDP)
    result = section.outcome.results[0][1]
    assert 200 <= result.n_transitions <= 900

    def drawn():
        mesh = section.figure.axes[0].collections[0]
        return np.asarray(mesh.get_array()) > mesh.norm.vmin

    parts, count = label(drawn())
    sizes = np.bincount(parts.ravel())[1:]
    # One area holds nearly every drawn pixel, and no part is a single pixel.
    assert sizes.max() >= 0.9 * sizes.sum() and sizes.min() > 50
    assert sizes.max() > 100 * np.count_nonzero(result.counts)
    assert "Smoothed for display (σ = 2 bins)" in _all_texts(section.figure)

    # With the smoothing off, the same counts are drawn as they are: single pixels.
    section.set_detail_level("expert")
    section.setting_fields["smooth"].setValue(0)
    np.testing.assert_array_equal(section.outcome.results[0][1].counts, result.counts)
    parts, count = label(drawn())
    assert count == np.count_nonzero(result.counts)
    assert "Smoothed" not in _all_texts(section.figure)


def test_a_setting_draws_the_plot_again_and_comes_back_with_a_composition(
    section, dynamic_path, tmp_path
) -> None:
    import json

    section.set_project(dynamic_path)
    fields = section.setting_fields
    before = section.figure
    fields["bin_width"].setValue(0.05)
    assert section.figure is not before
    assert section.outcome.results[0][1].counts.size == fields["bins"].value() == 30
    low, high = fields["x_range"]
    low.setValue(0.1)
    high.setValue(0.9)
    assert section.figure.axes[0].get_xlim() == (0.1, 0.9)
    section.set_label(0, "Wild type")
    section.set_color(0, "#AA00AA")
    chosen = {"bins": 30, "x_range": (0.1, 0.9)}
    assert section.settings == chosen
    out = tmp_path / "c.json"
    assert section.save_composition(out) is not None, section.notice_text
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["version"] == 4
    assert saved["parameters"]["settings"] == {"bins": 30, "x_range": [0.1, 0.9]}
    assert saved["series"][0]["color"] == "#aa00aa"

    assert section.reset_settings().settings["bins"] == 151
    assert section.settings == {}
    section.set_color(0, None)
    section.set_label(0, "Other")
    assert section.open_composition(out) is not None, section.notice_text
    assert section.settings == chosen
    assert (section.series[0].label, section.series[0].color) == ("Wild type", "#aa00aa")
    assert section.figure.axes[0].get_xlim() == (0.1, 0.9)
    assert fields["bins"].value() == 30


def test_a_composition_keeps_the_full_length_of_the_heatmap(section, uneven_path, tmp_path) -> None:
    path, _keys = uneven_path
    section.set_project(path)
    section.set_plot(HEATMAP)
    section.setting_fields["full_length"].setChecked(True)
    out = tmp_path / "c.json"
    assert section.save_composition(out) is not None, section.notice_text
    assert section.reset_settings().settings["time_bins"] == 100
    assert not section.setting_fields["full_length"].isChecked()
    assert section.open_composition(out) is not None, section.notice_text
    assert section.setting_fields["full_length"].isChecked()
    assert section.outcome.settings["time_bins"] == 160


def test_a_composition_with_no_setting_and_no_color_keeps_its_old_version(
    section, dynamic_path, tmp_path
) -> None:
    import json

    section.set_project(dynamic_path)
    section.set_setting("bins", 40)
    section.set_setting("bins", 151)  # the default again
    out = tmp_path / "c.json"
    assert section.save_composition(out) is not None, section.notice_text
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == 1


@pytest.mark.parametrize(
    ("settings", "reason"),
    [
        ({"bins": 0}, "is 1 to 1000"),
        ({"bins": 10**9}, "is 1 to 1000"),
        ({"bins": 12.5}, "is a number"),
        ({"smooth": 2}, "takes no setting 'smooth'"),
        ({"x_range": [1, 0]}, "a low and a higher limit"),
        ({"x_range": [0, float("nan")]}, "a low and a higher limit"),
        ({"density": 1}, "is true or false"),
        ([], "'settings' must be an object"),
    ],
)
def test_a_composition_with_a_bad_setting_is_refused(
    section, dynamic_path, tmp_path, settings, reason
) -> None:
    import json

    section.set_project(dynamic_path)
    section.set_setting("bins", 40)
    out = tmp_path / "c.json"
    section.save_composition(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    data["parameters"]["settings"] = settings
    out.write_text(json.dumps(data), encoding="utf-8")
    assert section.open_composition(out) is None
    assert reason in section.notice_text
    assert section.settings == {"bins": 40}


def test_a_refused_limit_says_why_and_keeps_the_plot(section, dynamic_path) -> None:
    section.set_project(dynamic_path)
    before = section.figure
    low, _high = section.setting_fields["x_range"]
    low.setValue(2.0)
    assert section.figure is before and section.settings == {}
    assert "low limit" in section.notice_text
    assert low.value() == -0.25
    # A logarithmic axis cannot start at 0: the page says so in place of the figure.
    section.set_plot("population_dwell_times")
    assert section.set_setting("y_range", (0.0, 1.0)).figure is None
    assert "logarithmic" in section.empty_text
    assert section.reset_settings().drawn


@pytest.mark.parametrize("plot_id", [HISTOGRAM, TDP, "population_dwell_times"])
def test_color_name_limits_and_smoothing_change_no_exported_number(
    section, dynamic_path, tmp_path, plot_id
) -> None:
    section.set_project(dynamic_path)
    section.set_plot(plot_id)
    before = _tables(section, tmp_path / "before")
    section.set_color(0, "#aa00aa")
    assert _tables(section, tmp_path / "color") == before
    section.set_setting("x_range", (0.1, 0.9))
    if plot_id == TDP:
        section.set_setting("smooth", 5.0)
    assert _tables(section, tmp_path / "limits") == before
    section.set_label(0, "Wild type")
    named = _tables(section, tmp_path / "named")
    assert {k: v.replace("Wild type", ALL_MOLECULES) for k, v in named.items()} == before


def test_an_export_records_the_settings_the_color_and_the_name(
    section, dynamic_path, tmp_path
) -> None:
    section.set_project(dynamic_path)
    section.set_plot(TDP)
    display = _provenance(section, tmp_path / "tdp")["display"]
    assert display["settings"]["smooth"] == 2.0
    assert display["smoothing"] == {"smooth": [2.0, 2.0], "interp_res": 0, "normalized": False}
    section.set_plot(HISTOGRAM)
    section.set_setting("x_range", (0.0, 1.0))
    section.set_label(0, "Wild type")
    section.set_color(0, "#aa00aa")
    record = _provenance(section, tmp_path / "a1")
    assert record["display"]["settings"] == {
        "bins": 151,
        "density": True,
        "x_range": [0.0, 1.0],
        "y_range": None,
        "intervals": False,
        "footer": None,
    }
    (series,) = record["series"]
    assert (series["label"], series["display"]["color"]) == ("Wild type", "#aa00aa")


def test_the_legend_and_the_plot_use_the_layers_name_and_color(section, dynamic_path) -> None:
    from matplotlib.colors import to_hex

    section.set_project(dynamic_path)
    legend = section.figure.axes[0].get_legend
    assert [t.get_text() for t in legend().get_texts()] == [ALL_MOLECULES]
    # The controls act on the selected layer.
    section.label_edit.setText("Wild type")
    section.label_edit.editingFinished.emit()
    section.set_color(0, "#aa00aa")
    axes = section.figure.axes[0]
    assert [t.get_text() for t in axes.get_legend().get_texts()] == ["Wild type"]
    assert to_hex(axes.patches[0].get_facecolor()) == "#aa00aa"
    assert not section.layers.item(0).icon().isNull()
    assert section.layers.item(0).text() == "Wild type"

    # A second layer of the same name gets its own; each is drawn in its own color.
    section.add_series(PlotSeries("Mutant", None))
    assert section.set_label(1, "Wild type").label == "Wild type (2)"
    axes = section.figure.axes[0]
    drawn = [to_hex(a.get_edgecolor()) for a in axes.patches]
    assert drawn == ["#aa00aa", "#d55e00"]
    handles = axes.get_legend().legend_handles
    assert [to_hex(h.get_color()) for h in handles] == drawn

    # Automatic color: the renderer's own again.
    section.layers.setCurrentRow(0)
    section.color_button.menu().actions()[1].trigger()
    assert section.series[0].color is None
    assert to_hex(section.figure.axes[0].patches[0].get_edgecolor()) == "#0072b2"


@pytest.mark.parametrize(
    "plot_id", sorted(set(COLOR_PLOTS) - {"population_fret_cloud_alpha_shape"})
)
def test_a_color_that_comes_again_colors_only_its_own_layer(dynamic_path, plot_id) -> None:
    from matplotlib.colors import to_rgba_array

    from tether.services.plots import compose_plot

    # The fifth and sixth layers have the colors of the first two, with another line style.
    layers = [PlotSeries(name, None) for name in "abcdef"]

    def drawn(series) -> list[list[tuple[str, str, str]]]:
        """The colors of every data artist and of every legend handle, in drawing order."""
        figure = compose_plot(dynamic_path, plot_id, series, model_name=MODEL).figure
        groups = []
        for ax in figure.axes:
            data = {*ax.lines, *ax.patches, *ax.collections}
            groups.append([a for a in ax.get_children() if a in data])
            groups.append(ax.get_legend().legend_handles if ax.get_legend() else [])
        gets = ("get_color", "get_facecolor", "get_edgecolor")
        return [
            [
                tuple(
                    str(np.round(to_rgba_array(getattr(a, get)()), 3))
                    for get in gets
                    if hasattr(a, get)
                )
                for a in group
            ]
            for group in groups
        ]

    before = drawn(layers)
    changed = []
    for k, layer in enumerate(layers):
        after = drawn([*layers[:k], replace(layer, color="#123456"), *layers[k + 1 :]])
        changed.append(
            [
                [i for i, pair in enumerate(zip(old, new, strict=True)) if pair[0] != pair[1]]
                for old, new in zip(before, after, strict=True)
            ]
        )
    # Each layer owns the same number of artists, drawn together and in the layers' order.
    assert any(changed[0])
    for group in range(len(before)):
        owned = [layer[group] for layer in changed]
        assert len({len(own) for own in owned}) == 1, owned
        assert sum(owned, []) == sorted(set(sum(owned, []))), owned


@pytest.mark.parametrize("empty", [(), (0, 2, 3), (1, 2, 3), (1, 2, 3, 4)])
def test_a_color_reaches_the_boundary_of_its_own_alpha_shape(empty) -> None:
    from matplotlib.colors import to_hex, to_rgba_array

    from tether.analysis.cloud import alpha_shape
    from tether.analysis.plot_export import render_alpha_shape
    from tether.services import plots

    grid = np.stack(np.meshgrid(np.linspace(0, 1, 5), np.linspace(0, 1, 5)), axis=-1).reshape(-1, 2)
    # An empty shape draws no boundary, and the fifth layer has the first one's color.
    results = [
        (name, alpha_shape(grid, alpha=1e-6 if k in empty else 1.0))
        for k, name in enumerate("abcdef")
    ]
    drawn = [k for k in range(6) if k not in empty]
    assert [k for k, (_, shape) in enumerate(results) if not shape.is_empty] == drawn
    for chosen in drawn:
        figure = render_alpha_shape(results, time_dt=1.0)
        layers = [
            PlotSeries(name, None, color="#123456" if k == chosen else None)
            for k, (name, _) in enumerate(results)
        ]
        plots._name_and_color(figure, "population_fret_cloud_alpha_shape", layers, results)
        (axes,) = figure.axes
        for artists in (axes.collections, axes.get_legend().legend_handles):
            colors = [to_hex(to_rgba_array(artist.get_color())[0]) for artist in artists]
            assert [k for k, c in zip(drawn, colors, strict=True) if c == "#123456"] == [chosen]


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_every_plot_draws_with_colors_a_name_and_limits(section, dynamic_path, plot_id) -> None:
    from matplotlib.colors import to_hex
    from matplotlib.text import Text

    section.set_project(dynamic_path)
    section.set_plot(plot_id)
    section.set_color(0, "#aa00aa")
    assert section.outcome.drawn, section.empty_text
    texts = section.figure.findobj(Text)
    assert not {"histogram", "survival", "RMSE"} & {t.get_text() for t in texts}
    # The color is the layer's alone: no title, note or axis line takes it.
    axes = section.figure.axes[0]
    assert "#aa00aa" not in {to_hex(t.get_color()) for t in texts}
    assert "#aa00aa" not in {to_hex(s.get_edgecolor()) for s in axes.spines.values()}
    used = set()
    for artist in [*axes.lines, *axes.patches, *axes.collections]:
        for get in ("get_color", "get_facecolor", "get_edgecolor"):
            colors = getattr(artist, get, lambda: "none")()
            for color in (
                np.atleast_2d(np.asarray(colors)) if not isinstance(colors, str) else [colors]
            ):
                if len(color):
                    used.add(to_hex(color))
    assert ("#aa00aa" in used) == (plot_id in COLOR_PLOTS)
    low, high = axes.get_xlim()
    section.set_setting("x_range", (low, (low + high) / 2))
    assert section.figure.axes[0].get_xlim() == pytest.approx((low, (low + high) / 2))


def test_the_y_limits_of_a_dwell_time_plot_leave_its_residuals_alone(section, dynamic_path) -> None:
    section.set_project(dynamic_path)
    section.set_plot("population_dwell_times")
    data, residuals = section.figure.axes[:2]
    assert residuals.get_ylabel() == "Resid."
    before = residuals.get_ylim()
    assert section.set_setting("y_range", (0.01, 0.5)).drawn
    data, residuals = section.figure.axes[:2]
    assert data.get_ylim() == (0.01, 0.5)
    assert residuals.get_ylim() == before


def test_a_setting_a_color_or_a_layer_that_cannot_be_drawn_is_refused_with_its_reason(
    dynamic_path, tmp_path
) -> None:
    from tether.services import RequestRefused, SaveCompositionRequest, run
    from tether.services.plots import compose_plot

    class Unreadable:
        def molecule_keys_in(self, _project):
            raise ValueError("its rule cannot be read")

    outcome = compose_plot(dynamic_path, HEATMAP, [PlotSeries("bad", Unreadable())])
    assert outcome.missing.endswith("cannot be drawn for 'bad': its rule cannot be read")
    with pytest.raises(ValueError, match="a series color is #rrggbb, not 'red'"):
        PlotSeries("red", None, color="red")
    target = tmp_path / "plot.json"
    with pytest.raises(RequestRefused, match="'bins=many' is not NAME=JSON"):
        run(
            SaveCompositionRequest(
                path=str(target),
                project=str(dynamic_path),
                plot=HISTOGRAM,
                series=("all",),
                settings=("bins=many",),
            )
        )
    assert not target.exists()


def test_the_detail_level_shows_the_common_settings_or_all(section, dynamic_path) -> None:
    assert section.shown_settings == []  # no project: nothing to set
    section.set_project(dynamic_path)
    section.set_plot(TDP)
    simple = ["bins", "x_range", "y_range"]
    assert section.shown_settings == simple
    section.set_detail_level("expert")
    assert section.shown_settings == ["bins", "bin_width", *simple[1:], "density", "smooth"]
    # One that was changed stays in view at Simple, so a changed plot is never unexplained.
    section.setting_fields["density"].setChecked(True)
    assert section.outcome.results[0][1].density
    section.set_detail_level("simple")
    assert section.shown_settings == [*simple, "density"]


def test_the_shell_passes_its_detail_level_to_the_plot_settings(qtbot, dynamic_path) -> None:
    from tether.gui.shell import TetherShell

    shell = TetherShell()
    qtbot.addWidget(shell.window)
    try:
        section = shell.analysis_section
        section.set_project(dynamic_path)
        shell.set_detail_level("expert")
        assert "density" in section.shown_settings
        shell.set_detail_level("simple")
        assert "density" not in section.shown_settings
    finally:
        shell.close()


def test_with_no_layer_selected_the_name_and_color_say_to_select_one(
    section, dynamic_path, monkeypatch
) -> None:
    from pyqtgraph.Qt import QtGui, QtWidgets

    section.set_project(dynamic_path)
    opened: list[str] = []

    def get_color(initial, *_a, **_k):
        opened.append(initial.name())
        return QtGui.QColor("#123456")

    monkeypatch.setattr(QtWidgets.QColorDialog, "getColor", get_color)
    choose = section.color_button.menu().actions()[0]
    choose.trigger()
    assert section.series[0].color == "#123456"
    choose.trigger()
    # The dialog opens on the color the series is drawn in, then on the chosen one.
    assert opened == ["#4c72b0", "#123456"]
    section.layers.setCurrentRow(-1)
    choose.trigger()
    assert "Select a series" in section.notice_text
    section.label_edit.setText("x")
    section.label_edit.editingFinished.emit()
    assert section.label_edit.text() == ""
    assert section.series_labels == [ALL_MOLECULES]


# --- the footer of the figure (#946) ------------------------------------------------------


def _footer_actions(section) -> dict[str, object]:
    return {action.text(): action for action in section.footer_button.menu().actions()}


@pytest.fixture
def footer_dialog(monkeypatch):
    """Answer the dialog of *Edit footer…*: record its text, then give ``answer``."""
    from pyqtgraph.Qt import QtWidgets

    dialog = SimpleNamespace(opened=[], answer=("", True), look=lambda _dialog: None)

    def answer(shown):
        dialog.opened.append(shown.textValue())
        dialog.look(shown)
        text, accepted = dialog.answer
        shown.setTextValue(text)
        return QtWidgets.QDialog.DialogCode(int(accepted))

    monkeypatch.setattr(QtWidgets.QInputDialog, "exec", answer)
    return dialog


def test_the_footer_can_be_edited_hidden_and_restored(section, dynamic_path, footer_dialog) -> None:
    section.set_project(dynamic_path)
    default = section.outcome.footer
    assert "apparent E" in default and drawn_footer(section.figure) == default
    button, actions = section.footer_button, _footer_actions(section)
    assert (button.text(), actions["Show footer"].isChecked()) == ("Default", True)

    footer_dialog.answer = ("Wild type at 25 °C.\n", True)
    actions["Edit footer…"].trigger()
    assert drawn_footer(section.figure) == "Wild type at 25 °C."
    assert section.outcome.footer == default  # the exports keep it
    assert button.text() == "Your text"

    actions["Show footer"].trigger()
    assert drawn_footer(section.figure) == "" and section.settings == {"footer": ""}
    assert (button.text(), actions["Show footer"].isChecked()) == ("Hidden", False)
    actions["Show footer"].trigger()  # the user's own text comes back
    assert drawn_footer(section.figure) == "Wild type at 25 °C."

    actions["Default footer"].trigger()
    assert drawn_footer(section.figure) == default and section.settings == {}
    assert footer_dialog.opened == [default]


def test_the_footer_dialog_starts_from_the_text_and_can_be_cancelled(
    section, dynamic_path, footer_dialog
) -> None:
    section.set_project(dynamic_path)
    default = section.outcome.footer
    section.set_setting("footer", "Mine.")
    section.show_footer(False)
    footer_dialog.answer = ("Not this.", False)
    assert section.edit_footer() is None and section.settings == {"footer": ""}
    assert footer_dialog.opened == ["Mine."]
    # A text that is too long is refused with its reason.
    footer_dialog.answer = ("x" * 2001, True)
    assert section.edit_footer() is None and section.settings == {"footer": ""}
    assert "at most 2000 characters" in section.notice_text
    # An empty text hides the footer; the default text is the default again, not a copy of it.
    footer_dialog.answer = (" ", True)
    assert drawn_footer(section.edit_footer().figure) == ""
    footer_dialog.answer = (default, True)
    assert section.edit_footer().drawn and section.settings == {}
    # A reset forgets the hidden text too.
    section.set_setting("footer", "Mine.")
    section.show_footer(False)
    section.reset_settings()
    section.show_footer(False)
    assert drawn_footer(section.show_footer(True).figure) == default


def test_the_footer_dialog_shows_the_whole_text(section, dynamic_path, footer_dialog) -> None:
    """A footer is one long line, so the dialog wraps it (live check of #2309)."""
    from pyqtgraph.Qt import QtWidgets

    def look(dialog) -> None:
        dialog.show()
        (field,) = dialog.findChildren(QtWidgets.QPlainTextEdit)
        assert field.isVisible() and dialog.windowTitle() == "Edit footer"
        assert field.horizontalScrollBar().maximum() == 0
        assert field.verticalScrollBar().maximum() == 0
        looked.append(dialog)

    looked: list = []
    footer_dialog.look, footer_dialog.answer = look, ("", False)
    section.set_project(dynamic_path)
    section.edit_footer()
    assert looked and len(footer_dialog.opened[0]) > 100


@pytest.fixture
def mac_section(qapp, qtbot, section, dynamic_path):
    """The section in sight, with the window's event filter and the Tab setting of a Mac."""
    from pyqtgraph.Qt import QtCore

    from tether.gui.app import install_wheel_guard

    section.set_project(dynamic_path)
    guard = install_wheel_guard(qapp)
    with qtbot.waitActive(section.widget):
        section.widget.show()
        section.widget.activateWindow()
    hints = qapp.styleHints()
    before = hints.tabFocusBehavior()
    hints.setTabFocusBehavior(QtCore.Qt.TabFocusBehavior(3))  # text controls and lists
    yield section
    hints.setTabFocusBehavior(before)
    qapp.removeEventFilter(guard)
    guard.setParent(None)
    guard.deleteLater()


def test_tab_reaches_add_selection_and_color_with_the_settings_of_a_mac(qtbot, mac_section) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    start = mac_section.label_edit
    start.setFocus()
    reached: list = []
    # The line about apparent E takes two presses, so only the first control ends the round.
    while start not in reached and len(reached) < 60:
        qtbot.keyClick(QtWidgets.QApplication.focusWidget(), QtCore.Qt.Key.Key_Tab)
        reached.append(QtWidgets.QApplication.focusWidget())
    buttons = {mac_section.add_button, mac_section.color_button, mac_section.footer_button}
    assert {start} | buttons <= set(reached)


@pytest.mark.parametrize("name", ["add_button", "color_button", "footer_button"])
def test_a_click_on_add_selection_or_color_leaves_the_keys_where_they_were(
    qtbot, mac_section, name
) -> None:
    """A layer name that was typed and not confirmed is kept, and the arrow keys choose a layer."""
    from pyqtgraph.Qt import QtCore

    section, button = mac_section, getattr(mac_section, name)
    menu, opened = button.menu(), []
    # The click returns when the menu closes.
    menu.aboutToShow.connect(
        lambda: QtCore.QTimer.singleShot(0, lambda: (opened.append(name), menu.close()))
    )
    section.add_series(PlotSeries("Second", section.series[0].selection))
    section.layers.setCurrentRow(1)
    section.label_edit.setFocus()
    section.label_edit.selectAll()
    qtbot.keyClicks(section.label_edit, "Typed name")
    qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: len(opened) == 1)
    assert section.series_labels == [ALL_MOLECULES, "Typed name"]
    # The window may not be active again yet, so ask it, not the application, for the focus.
    assert section.widget.focusWidget() is section.label_edit

    section.layers.setFocus()
    qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: len(opened) == 2)
    qtbot.keyClick(section.widget.focusWidget(), QtCore.Qt.Key.Key_Up)
    assert section.layers.currentRow() == 0


@pytest.mark.parametrize("restore", ["menu", "dialog"])
def test_a_restored_default_footer_forgets_the_hidden_text(
    section, dynamic_path, footer_dialog, restore
) -> None:
    section.set_project(dynamic_path)
    default = section.outcome.footer
    section.set_setting("footer", "Mine.")
    section.show_footer(False)
    if restore == "menu":
        _footer_actions(section)["Default footer"].trigger()
    else:
        footer_dialog.answer = (default, True)
        section.edit_footer()
    section.show_footer(False)
    assert drawn_footer(section.show_footer(True).figure) == default


def test_a_composition_keeps_the_edited_footer(section, dynamic_path, tmp_path) -> None:
    import json

    section.set_project(dynamic_path)
    section.set_setting("footer", "Mine.")
    out = tmp_path / "c.json"
    assert section.save_composition(out) is not None, section.notice_text
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == 6
    section.show_footer(False)
    assert section.open_composition(out) is not None, section.notice_text
    assert drawn_footer(section.figure) == "Mine."


# --- the plot chooser's groups, lines and reasons (#1974) ---------------------------------


def _entries(section) -> dict[str, int]:
    """Each plot's row in the chooser, by registry id."""
    combo = section.plot_combo
    return {
        combo.itemData(row): row for row in range(combo.count()) if combo.itemData(row) is not None
    }


def _reasons(section) -> dict[str, str | None]:
    return {plot_id: section.plot_needs(plot_id) for plot_id in _entries(section)}


def _open_list(section) -> None:
    """Open the plot list, which writes each entry's reason and tooltip, and close it."""
    section.plot_combo.showPopup()
    section.plot_combo.hidePopup()


def test_the_chooser_has_three_groups_and_no_prd_code(section) -> None:
    import re

    from tether.gui.analysis_section import PLOT_DESCRIPTIONS, PLOT_GROUPS

    combo = section.plot_combo
    rows = [(combo.itemText(row), combo.itemData(row)) for row in range(combo.count())]
    headings = [text for text, plot_id in rows if plot_id is None]
    assert headings == ["Population", "Kinetics", "Quality checks"] == list(PLOT_GROUPS)
    # Every plot of the registry is under one group and has its line.
    grouped = [plot_id for plot_ids in PLOT_GROUPS.values() for plot_id in plot_ids]
    assert [plot_id for _, plot_id in rows if plot_id is not None] == grouped
    assert sorted(grouped) == sorted(spec.id for spec in PLOTS) == sorted(PLOT_DESCRIPTIONS)
    for text, plot_id in rows:
        assert not re.search(r"\b[A-Z]\d+[a-z]?\b", text), text
        assert not re.search(r"\b[A-Z]\d+[a-z]?\b", PLOT_DESCRIPTIONS.get(plot_id, "")), plot_id
    # A heading cannot be chosen, and the first plot is chosen at the start.
    for row, (_, plot_id) in enumerate(rows):
        assert combo.model().item(row).isEnabled() is (plot_id is not None)
    assert section.plot_id == PLOTS[0].id


def test_the_arrow_keys_pass_over_a_heading(section, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.analysis_section import PLOT_GROUPS

    population, kinetics, _quality = PLOT_GROUPS.values()
    section.set_plot(population[-1])
    qtbot.keyClick(section.plot_combo, QtCore.Qt.Key.Key_Down)
    assert section.plot_id == kinetics[0]
    qtbot.keyClick(section.plot_combo, QtCore.Qt.Key.Key_Up)
    assert section.plot_id == population[-1]


def test_an_entry_says_what_it_needs_before_it_is_chosen(section, tmp_path, modelled) -> None:
    from pyqtgraph.Qt import QtCore

    from _analysis_store import build_store_with_channels

    combo = section.plot_combo
    tip = QtCore.Qt.ItemDataRole.ToolTipRole
    assert set(_reasons(section).values()) == {"Needs an open project"}

    rng = np.random.default_rng(1)
    (tmp_path / "bare").mkdir()
    project, _keys = build_store_with_channels(
        tmp_path / "bare", rng.uniform(1, 2, (2, 20)), rng.uniform(1, 2, (2, 20))
    )
    section.set_project(project.path)
    chosen = section.plot_id
    _open_list(section)
    rows = _entries(section)
    for spec in PLOTS:
        reason = section.plot_needs(spec.id)
        assert reason == ("Needs an idealization" if spec.needs_model else None), spec.id
        shown = combo.itemData(rows[spec.id], tip)
        assert ("Needs an idealization" in shown) is spec.needs_model, spec.id
        # The open list draws the reason as a line of its own, so the entry is taller.
        view = combo.view()
        height = view.sizeHintForIndex(combo.model().index(rows[spec.id], 0)).height()
        plain = view.sizeHintForIndex(combo.model().index(rows[PLOTS[0].id], 0)).height()
        assert (height > plain) is spec.needs_model, spec.id
    assert section.plot_id == chosen  # read with nothing chosen

    path, _keys = modelled
    section.set_project(path)
    _open_list(section)
    assert set(_reasons(section).values()) == {None}
    assert "Needs" not in combo.itemData(rows["population_dwell_times"], tip)


def test_a_one_state_model_does_not_meet_a_plot_of_transitions(section, tmp_path) -> None:
    from _analysis_store import build_store_with_model

    project, _keys = build_store_with_model(
        tmp_path, np.zeros((3, 40), dtype=int), np.array([0.4]), model_name=MODEL
    )
    section.set_project(project.path)
    needs = {plot_id for plot_id, reason in _reasons(section).items() if reason is not None}
    assert needs == {
        "population_transition_density",
        "population_transition_prob_histogram",
        "population_transition_sync_histogram2d",
    }
    assert section.plot_needs("population_transition_density") == (
        "Needs an idealization with two states or more"
    )


def test_a_draw_never_loads_the_model_for_the_reasons(section, modelled, monkeypatch) -> None:
    """Codex review on #2103: a draw of a plot with no model reads none for the plot list."""
    from tether.project import idealize

    path, _keys = modelled
    loaded: list[str] = []

    def count(name: str) -> None:
        real = getattr(idealize, name)

        def counted(project, model_name):
            loaded.append(model_name)
            return real(project, model_name)

        monkeypatch.setattr(idealize, name, counted)

    count("read_idealization")
    count("read_model_states")  # what the list reads (#2064)
    section.set_project(path)
    section.refresh()
    assert section.plot_id == PLOTS[0].id and section.outcome.drawn
    assert loaded == []
    # The list reads the model as it opens, once for the three plots that need its states.
    _open_list(section)
    assert loaded == [MODEL]


def test_the_open_list_draws_each_line_of_an_entry(section, qtbot, monkeypatch) -> None:
    """The delegate paints the name, the line and the reason; a heading keeps its own look."""
    from pyqtgraph.Qt import QtGui, QtWidgets

    from tether.gui.analysis_section import PLOT_DESCRIPTIONS

    _open_list(section)
    view = section.plot_combo.view()
    drawn: list[str] = []

    class _Painter(QtGui.QPainter):
        def drawText(self, *args) -> None:  # noqa: N802 - Qt override
            drawn.append(args[-1])

    index = section.plot_combo.model().index(_entries(section)["population_dwell_times"], 0)
    option = QtWidgets.QStyleOptionViewItem()
    option.initFrom(view)
    image = QtGui.QImage(600, 80, QtGui.QImage.Format.Format_ARGB32)
    painter = _Painter(image)
    try:
        section.plot_combo.itemDelegate().paint(painter, option, index)
    finally:
        painter.end()
    assert drawn == [
        "Dwell-time survival",
        PLOT_DESCRIPTIONS["population_dwell_times"],
        "Needs an open project",
    ]


def test_the_prd_code_is_in_the_tooltip_at_the_expert_level_only(qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    shell = TetherShell()
    qtbot.addWidget(shell.window)
    try:
        page = shell.analysis_section
        row = _entries(page)["population_transition_sync_histogram2d"]
        tip = QtCore.Qt.ItemDataRole.ToolTipRole
        _open_list(page)
        assert "A2b" not in page.plot_combo.itemData(row, tip)
        assert "A1" not in page.plot_combo.toolTip()
        shell.set_detail_level("expert")
        assert "PRD code: A1." in page.plot_combo.toolTip()  # with the list still closed
        _open_list(page)
        assert "PRD code: A2b." in page.plot_combo.itemData(row, tip)
        assert "A2b" not in page.plot_combo.itemText(row)
        # A plot with no code in the PRD names none.
        cloud = _entries(page)["population_raw_fret_cloud"]
        assert "PRD" not in page.plot_combo.itemData(cloud, tip)
        shell.set_detail_level("simple")
        _open_list(page)
        assert "A2b" not in page.plot_combo.itemData(row, tip)
    finally:
        shell.close()


def test_the_analysis_guide_lists_each_plot_as_the_chooser_does(section) -> None:
    from pathlib import Path

    from tether.gui.analysis_section import PLOT_DESCRIPTIONS, PLOT_GROUPS

    guide = Path(__file__).parents[1] / "docs" / "how-to" / "analyze.md"
    text = " ".join(guide.read_text("utf-8").split())
    needs = {spec.id: spec.needs_model for spec in PLOTS}
    rows = _entries(section)
    for group, plot_ids in PLOT_GROUPS.items():
        lines = []
        for plot_id in plot_ids:
            name = section.plot_combo.itemText(rows[plot_id])
            needed = " It needs a fit." if needs[plot_id] else ""
            lines.append(f"- **{name}**: {PLOT_DESCRIPTIONS[plot_id]}.{needed}")
        assert f"{group}: {' '.join(lines)}" in text


# --- Idealize now… (#1978) -----------------------------------------------------------------

#: The window and the fake sidecar of the "Idealize project…" tests.
fit_window = fits.shell
fit_sidecar = fits.sidecar


@pytest.fixture
def offers(qtbot):
    """A page that offers a fit, and the list each **Idealize now…** adds to."""
    from tether.gui.analysis_section import AnalysisSection

    asked: list[str] = []
    page = AnalysisSection(idealize_now=lambda: asked.append("asked"))
    qtbot.addWidget(page.widget)
    yield page, asked
    page.close()


def _unmodelled(tmp_path):
    """The path and the keys of a three-molecule project with no idealization model."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(1)
    project, keys = build_store_with_channels(
        tmp_path, rng.uniform(1, 2, (3, 24)), rng.uniform(1, 2, (3, 24))
    )
    return project.path, keys


def _fit_only(path, *rows: int) -> None:
    """Keep only the molecules at ``rows`` in the stored model, as a fit of those writes it."""
    import h5py

    with h5py.File(path, "r+") as f:
        model = f[f"idealization/{MODEL}"]
        for name in ("idealized", "input_hash", "molecule_id", "molecule_key", "state_path"):
            kept, dtype = model[name][list(rows)], model[name].dtype
            attrs = dict(model[name].attrs)
            del model[name]
            model.create_dataset(name, data=kept, dtype=dtype).attrs.update(attrs)


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_a_plot_that_needs_a_first_fit_offers_it(offers, tmp_path, plot_id) -> None:
    from tether.services.plots import plot_spec

    page, asked = offers
    page.set_plot(plot_id)
    assert page.idealize_button is None  # no project
    path, _keys = _unmodelled(tmp_path)
    page.set_project(path)
    if not plot_spec(plot_id).needs_model:
        assert page.idealize_button is None
        return
    title = plot_spec(plot_id).title
    assert page.empty_text == (
        f"{title} needs an idealization model, and this project has none. "
        "Choose Idealize now… to fit the molecules."
    )
    assert page.idealize_button.text() == "Idealize now…"
    page.idealize_button.click()
    assert asked == ["asked"]
    page.remove_series(0)
    assert page.idealize_button is None  # the plot lacks a series first


def test_a_failure_to_draw_is_not_replaced_by_the_offer(offers, tmp_path, monkeypatch) -> None:
    from tether.gui import analysis_section

    def fail(*_args, **_kwargs):
        raise RuntimeError("the disk is gone")

    page, _asked = offers
    page.set_project(_unmodelled(tmp_path)[0])
    monkeypatch.setattr(analysis_section, "compose_plot", fail)
    page.set_plot("population_dwell_times")
    assert "the disk is gone" in page.empty_text
    assert page.idealize_button is None


def test_a_layer_with_molecules_the_model_lacks_counts_them_and_offers_a_fit(
    offers, modelled
) -> None:
    from tether.project import Project

    page, asked = offers
    path, keys = modelled
    page.set_project(path)
    page.set_plot("population_state_number")
    page.set_model(MODEL)
    assert page.unfitted_text is None and page.idealize_button is None  # every one is fitted

    _fit_only(path, 0)
    page.refresh()
    page.add_series(PlotSeries("Fitted", [keys[0]]))
    assert page.outcome.drawn
    assert page.unfitted_text == "No fit in the model 'vbconhmm' — All molecules: 3 molecule(s)."
    page.add_series(PlotSeries("Last two", keys[2:]))
    line = "No fit in the model 'vbconhmm' — All molecules: 3 molecule(s); Last two: 2 molecule(s)."
    assert page.unfitted_text == line
    page.idealize_button.click()
    assert asked == ["asked"]

    # A plot that refuses a series with no fitted molecule still says which lack a fit.
    page.set_plot("population_model_gaussian_overlay")
    assert not page.outcome.drawn and page.unfitted_text == line
    # A plot that reads no model needs no fit.
    page.set_plot("population_apparent_e_histogram")
    assert page.unfitted_text is None and page.idealize_button is None

    # A rejected molecule is not in the plot, so it is not counted.
    Project.open(path).reject(keys[3])
    page.set_plot("population_state_number")
    assert "All molecules: 2 molecule(s); Last two: 1 molecule(s)." in page.unfitted_text


def test_a_page_with_no_way_to_fit_offers_nothing(section, modelled) -> None:
    path, _keys = modelled
    _fit_only(path, 0)
    section.set_project(path)
    section.set_plot("population_state_number")
    assert section.outcome.drawn
    assert section.unfitted_text is None and section.idealize_button is None


def test_idealize_now_opens_curates_dialog_and_the_plot_is_drawn_when_the_fit_ends(
    fit_window, qtbot, tmp_path, fit_sidecar
) -> None:
    shell = fit_window
    project, _keys = fits._store(tmp_path)
    assert shell.load_project(project.path) is not None, shell.status_message
    page = shell.analysis_section
    shell.set_section("analyze")
    page.set_plot("population_dwell_times")
    assert not page.outcome.drawn
    page.idealize_button.click()
    dialog = shell.idealize_dialog
    assert dialog is not None and dialog.dialog.isVisible()
    # The menu's action, in Curate and correct as here, shows this very dialog while it fits.
    (menu,) = shell.section_menus("analyze")
    here = menu.actions()[0]
    fit_sidecar.gate = threading.Event()
    try:
        dialog.ok_button.click()
        assert dialog.running
        for action in (shell.idealize_project_action, here):
            dialog.dialog.close()
            action.trigger()
            assert shell.idealize_dialog is dialog and dialog.dialog.isVisible()
    finally:
        fit_sidecar.gate.set()
    fits._wait_for_the_fit(shell, qtbot)
    assert dialog.state == "done"
    qtbot.waitUntil(lambda: page.outcome.drawn, timeout=fits.APPLY_LIMIT_MS)
    assert page.model_name == MODEL
    assert page.model_change_text is None  # the first model replaces none


def _drawn_keys(page, path) -> dict[str, list[str]]:
    """The keys each layer of ``page`` draws: those it holds that the plot's model fitted."""
    from tether.project.idealize import read_idealization

    fitted = set(read_idealization(path, page.model_name).molecule_keys)
    return {s.label: [k for k in s.selection.molecule_keys if k in fitted] for s in page.series}


def _exported(page, folder) -> dict:
    """The parameters in the provenance file of an export of the figure ``page`` shows."""
    import json

    from tether.analysis.plot_export import export_figure

    out = export_figure(
        page.figure,
        folder,
        tether_export="plot:state-number",
        source="two conditions",
        parameters=page.outcome.export_parameters(),
    )
    return json.loads(out.provenance_path.read_text(encoding="utf-8"))["parameters"]


def _export_summary(parameters) -> tuple[str, dict[str, int]]:
    counts = {s["label"]: s["parameters"]["n_molecules"] for s in parameters["series"]}
    return parameters["model_name"], counts


def test_two_conditions_keep_one_named_model_through_a_fit_an_export_and_a_reopen(
    fit_window, qtbot, tmp_path, fit_sidecar
) -> None:
    """The model of a plot of two conditions is named when **Idealize now…** changes it.

    The earlier model fitted an undecided molecule of the second condition and lacks an
    accepted one. The new fit takes the accepted molecules, so the condition keeps its N
    while its molecules change: only the model name tells the two figures apart.
    """
    import h5py

    from tether.project.conditions import sync_conditions
    from tether.project.labels import reject, unreject

    shell = fit_window
    project, keys = fits._stale_store(tmp_path, stale=[False] * 6)
    path = project.path
    reject(path, keys[5], labeler="test")
    unreject(path, keys[5], labeler="test")  # undecided
    _fit_only(path, 0, 1, 2, 3, 5)
    with h5py.File(path, "r+") as f:
        table = f["molecules/table"][:]
        table["condition_id"][:3] = "cond-a"
        table["condition_id"][3:] = "cond-b"
        f["molecules/table"][:] = table
    sync_conditions(path)

    assert shell.load_project(path) is not None, shell.status_message
    shell.set_section("analyze")
    page = shell.analysis_section
    page.remove_series(0)
    for item in _submenu(page, "By condition"):
        _choose(page, "By condition", item)
    first, second = page.series_labels
    assert [list(s.selection.molecule_keys) for s in page.series] == [keys[:3], keys[3:]]
    page.set_plot("population_state_number")
    page.set_model(MODEL)
    counts = {first: 3, second: 2}
    before = {first: keys[:3], second: [keys[3], keys[5]]}
    assert _drawn_keys(page, path) == before
    assert _export_summary(_exported(page, tmp_path / "before")) == (MODEL, counts)
    assert page.model_change_text is None

    page.idealize_button.click()
    shell.idealize_dialog.set_choice(fits._fit(method="ebhmm"))
    shell.idealize_dialog.ok_button.click()
    fits._wait_for_the_fit(shell, qtbot)
    line = "Plot now uses model ebhmm (previously vbconhmm)."
    qtbot.waitUntil(lambda: page.model_change_text == line, timeout=fits.APPLY_LIMIT_MS)

    # The figure that shows with the line is of the new model: same N, other molecules.
    after = {first: keys[:3], second: keys[3:5]}
    assert page.model_name == "ebhmm" and _drawn_keys(page, path) == after
    assert _export_summary(_exported(page, tmp_path / "after")) == ("ebhmm", counts)

    saved = tmp_path / "two-conditions.json"
    assert page.save_composition(saved) is not None, page.notice_text
    assert shell.close_project() and page.model_change_text is None
    assert shell.load_project(path) is not None, shell.status_message
    page.set_model(MODEL)
    assert page.open_composition(saved) is not None, page.notice_text
    assert page.model_name == "ebhmm" and _drawn_keys(page, path) == after
    assert _export_summary(_exported(page, tmp_path / "reopened")) == ("ebhmm", counts)
    assert page.model_change_text is None  # the file named the model of this plot


@pytest.mark.parametrize("opened_from", ["plot", "curate", "analyze"])
def test_the_plot_reads_the_new_model_only_when_it_asked_for_the_fit(
    fit_window, qtbot, tmp_path, fit_sidecar, opened_from
) -> None:
    shell = fit_window
    project, _keys = fits._stale_store(tmp_path, stale=[False, False, False])
    _fit_only(project.path, 0)
    assert shell.load_project(project.path) is not None, shell.status_message
    page = shell.analysis_section
    page.set_plot("population_state_number")
    page.set_model(MODEL)
    page.idealize_button.click()
    if opened_from == "curate":
        shell.idealize_project_action.trigger()  # a new dialog, opened from the menu
    elif opened_from == "analyze":
        (menu,) = shell.section_menus("analyze")
        menu.actions()[0].trigger()
    shell.idealize_dialog.set_choice(fits._fit(method="ebhmm"))
    shell.idealize_dialog.ok_button.click()
    fits._wait_for_the_fit(shell, qtbot)
    qtbot.waitUntil(lambda: page.model_combo.count() == 2, timeout=fits.APPLY_LIMIT_MS)
    if opened_from != "plot":
        assert page.model_name == MODEL
        assert page.unfitted_text is not None and page.model_change_text is None
        return
    assert page.model_name == "ebhmm"
    line = "Plot now uses model ebhmm (previously vbconhmm)."
    qtbot.waitUntil(lambda: page.model_change_text == line, timeout=fits.APPLY_LIMIT_MS)
    assert page.unfitted_text is None
    assert page.outcome.drawn and page.outcome.staleness[0].model_name == "ebhmm"
    # It shows for a plot that reads a model, and until another model is chosen.
    page.set_plot("population_apparent_e_histogram")
    assert page.model_change_text is None
    page.set_plot("population_dwell_times")
    page.set_model("ebhmm")  # the same model, as the dialog's "Show in Analyze" chooses it
    assert page.model_change_text == line
    page.set_model(MODEL)
    assert page.model_change_text is None
    page.set_model("ebhmm")
    assert page.model_change_text is None


# --- plot settings and empty plots (#2150) -----------------------------------


def test_a_change_of_the_bins_moves_no_other_setting(section, dynamic_path) -> None:
    section.set_project(dynamic_path)
    rows = section.shown_settings
    assert rows == ["bins", "x_range", "y_range", "intervals"]
    section.setting_fields["bins"].setValue(40)
    assert section.settings == {"bins": 40}
    assert section.shown_settings == rows
    # The Expert level still shows the width that belongs to the chosen number of bins.
    section.set_detail_level("expert")
    assert "bin_width" in section.shown_settings
    assert section.setting_fields["bin_width"].value() == pytest.approx(1.5 / 40)


def test_the_swatch_of_a_selected_layer_keeps_the_layers_color(section, dynamic_path) -> None:
    from pyqtgraph.Qt import QtGui

    section.set_project(dynamic_path)
    section.set_color(0, "#e69f00")
    icon = section.layers.item(0).icon()
    for mode in (QtGui.QIcon.Mode.Normal, QtGui.QIcon.Mode.Selected):
        image = icon.pixmap(12, 12, mode).toImage()
        assert image.pixelColor(image.width() // 2, image.height() // 2).name() == "#e69f00", mode


@pytest.fixture
def half_silent(tmp_path):
    """Four molecules: two at E = 0.6 and two with no signal; the path and the keys."""
    from _analysis_store import build_store_with_channels

    signal = np.array([1.0, 1.0, 0.0, 0.0])[:, None] * np.ones((4, 20))
    project, keys = build_store_with_channels(tmp_path, 400 * signal, 600 * signal)
    return project.path, keys


def _color_fields(figure) -> list[bool]:
    """Say for each panel, a color bar included, whether it draws a color field."""
    from matplotlib.collections import QuadMesh

    return [any(isinstance(c, QuadMesh) for c in ax.collections) for ax in figure.axes]


def test_a_heatmap_with_no_signal_says_no_data_and_draws_no_color(
    section, half_silent, window_theme
) -> None:
    from matplotlib.colors import to_hex

    path, keys = half_silent
    _open(section, path)
    section.set_plot(HEATMAP)
    section.add_series(_saved(path, "silent", keys[2:]))
    (axes,) = section.figure.axes  # no color bar: there is no color to read
    assert _color_fields(section.figure) == [False]
    assert [t.get_text() for t in axes.texts] == ["N = 0", "No data"]
    assert {to_hex(t.get_color()) for t in axes.texts} == {"#000000"}
    assert axes.get_ylim() == (-0.2, 1.2) and axes.get_xlim() == (0.0, 100.0)
    window_theme("dark")
    section.widget.grab()  # the preview draws it in a dark theme too

    # Beside a layer that has a signal, only the silent one says so; the scale is the other's.
    section.add_series(_saved(path, "bright", keys[:2]))
    silent, bright = section.figure.axes[:2]
    assert _color_fields(section.figure)[:2] == [False, True] and len(section.figure.axes) == 3
    assert "No data" in [t.get_text() for t in silent.texts]
    assert [t.get_text() for t in bright.texts] == ["N = 2"]


def test_a_heatmap_whose_values_are_all_out_of_range_says_so(section, tmp_path) -> None:
    from _analysis_store import build_store_with_channels

    # E = 3: finite, so the molecules count in N, and above the last bin.
    flat = np.ones((2, 20))
    project, _keys = build_store_with_channels(tmp_path, -200 * flat, 300 * flat)
    section.set_project(project.path)
    section.set_plot(HEATMAP)
    texts = [t.get_text() for t in section.figure.axes[0].texts]
    assert texts == ["N = 2", "No data in the range of the plot"]
    assert _color_fields(section.figure) == [False]


def test_a_synchronized_heatmap_with_no_transition_says_no_data(section, tmp_path) -> None:
    from _analysis_store import build_store_with_model

    still = np.zeros((3, 30), dtype=int)
    project, _keys = build_store_with_model(tmp_path, still, np.array([0.25, 0.75]))
    section.set_project(project.path)
    section.set_plot("population_transition_sync_histogram2d")
    assert section.outcome.drawn, section.empty_text
    assert _color_fields(section.figure) == [False]
    assert "No data" in [t.get_text() for t in section.figure.axes[0].texts]


def _box(artist):
    return artist.get_window_extent()


@pytest.mark.parametrize("layers", [1, 3])
def test_the_note_of_an_alpha_shape_is_clear_of_the_outline_and_the_title(
    section, dynamic_path, layers
) -> None:
    section.set_project(dynamic_path)
    for k in range(1, layers):
        section.add_series(PlotSeries(f"Layer {k}", None))
    section.set_plot("population_fret_cloud_alpha_shape")
    figure = section.figure
    axes = figure.axes[0]
    (note,) = [t for t in axes.texts if "α = " in t.get_text()]
    for size in ((6.4, 4.8), (4.0, 3.0)):
        figure.set_size_inches(size)
        figure.draw_without_rendering()
        assert not _box(note).overlaps(axes.bbox)
        assert not _box(note).overlaps(_box(axes.title))
        assert _box(axes.title).y1 <= figure.bbox.y1


@pytest.mark.parametrize(("footer", "texts"), [(None, 1), ("", 2)])
@pytest.mark.parametrize("plot_id", [HISTOGRAM, HEATMAP])
def test_the_stamp_of_an_export_is_clear_of_the_axis_label(
    section, dynamic_path, tmp_path, plot_id, footer, texts
) -> None:
    """The stamp is the last line of the footer (#946), or two texts when the footer is hidden."""
    from tether.analysis.plot_export import export_figure

    section.set_project(dynamic_path)
    section.set_plot(plot_id)
    section.set_setting("footer", footer)
    figure = section.figure
    export_figure(
        figure,
        tmp_path / "plot",
        tether_export=f"plot:{plot_id}",
        source="s",
        parameters={},
        formats=("png",),
    )
    figure.draw_without_rendering()
    assert len(figure.texts) == texts
    # Below it, not only beside it: a longer version or plot name would reach the label.
    label = _box(figure.axes[0].xaxis.label)
    assert all(_box(stamp).y1 < label.y0 for stamp in figure.texts)


# --- a model without a chosen state, and a long layer row (#2410) --------------

_DWELL = "population_dwell_times"
_PROBABILITY = "population_transition_prob_histogram"


def _fit(path, keys, name: str, n_states: int) -> None:
    """Write (or write again) the model ``name`` of ``n_states`` states over every molecule."""
    from _analysis_store import fresh_input_hashes, read_molecules, to_str
    from tether.project.idealize import write_idealization_model

    paths = np.array([[(j // (3 + i)) % n_states for j in range(48)] for i in range(len(keys))])
    means = np.linspace(0.2, 0.8, n_states)
    write_idealization_model(
        path,
        model_name=name,
        model_type="vbconhmm",
        nstates=n_states,
        dtype="FRET",
        means=means,
        variances=np.full(n_states, 0.01),
        tmatrix=None,
        norm_tmatrix=None,
        elbo=1.0,
        idealized=means[paths],
        state_paths=paths,
        molecule_keys=list(keys),
        molecule_ids=[to_str(x) for x in read_molecules(path)["molecule_id"]],
        input_hashes=fresh_input_hashes(path),
        intensity_quantity="corrected",
        selected_by="fixed",
        elbo_by_nstates=None,
        app_version="test",
        created_utc="2026-01-01T00:00:00Z",
        overwrite=True,
    )


@pytest.fixture
def two_models(three_levels):
    """The store of ``three_levels`` (three states) with a two-state model named ``two``."""
    path, keys = three_levels
    _fit(path, keys, "two", 2)
    return path, keys


def _states(section) -> dict[str, int]:
    return {name: box.value() for name, box in section.state_boxes.items()}


def test_the_window_applies_the_frame_time_rule_to_the_probability_plot(qtbot, modelled) -> None:
    """A probability per frame is drawn for one frame time, or with a warning (#2669)."""
    from tether.gui.analysis_section import AnalysisSection
    from tether.imaging.extract import read_molecules

    path, _keys = modelled
    (movie,) = {m.decode() for m in read_molecules(path)["movie_id"]}
    times = {movie: 0.1}
    page = AnalysisSection(frame_times=lambda _project: dict(times))
    qtbot.addWidget(page.widget)
    try:
        page.set_project(path)
        page.set_plot(_PROBABILITY)
        assert page.outcome.drawn, page.empty_text
        assert page.stale_warning_text is None
        assert "Frame time 0.1 s, verified" in _all_texts(page.outcome.figure)
        times[movie] = None
        page.refresh()
        assert page.outcome.drawn, page.empty_text
        assert "per frame of an unknown length" in page.stale_warning_text
        import h5py

        with h5py.File(path, "r+") as handle:
            table = handle["molecules/table"][:]
            table["movie_id"][2:] = b"another"
            handle["molecules/table"][:] = table
        times.update({movie: 0.1, "another": 0.05})
        page.refresh()
        assert not page.outcome.drawn
        assert "different frame times" in page.empty_text
    finally:
        page.close()


def test_a_model_without_the_chosen_state_draws_the_first_state_and_says_so(
    section, two_models
) -> None:
    path, _keys = two_models
    section.set_project(path)
    section.set_plot(_DWELL)
    section.set_model(MODEL)
    section.state_boxes["state"].setValue(2)
    assert section.outcome.drawn and section.model_change_text is None

    section.model_combo.setCurrentText("two")
    assert section.outcome.drawn, section.empty_text
    assert section.outcome.results[0][1].state == 0
    assert section.state_choice.currentData() == 0
    line = "Model two does not have state 2. The plot now uses: State 0."
    assert section.model_change_text == line
    # The line is about the plot that reads the state, and goes when another one is chosen.
    section.set_plot(_PROBABILITY)
    assert section.model_change_text is None and section.outcome.drawn
    section.set_plot(_DWELL)
    assert section.model_change_text == line
    section.state_boxes["state"].setValue(1)
    assert section.model_change_text is None
    # A state that the new model has does not change.
    section.set_model(MODEL)
    assert section.outcome.drawn and section.state_boxes["state"].value() == 1
    assert section.model_change_text is None


@pytest.mark.parametrize("before", [(2, 0), (0, 2), (2, 1)])
def test_both_states_of_a_transition_start_again_when_one_is_missing(
    section, two_models, before
) -> None:
    path, _keys = two_models
    section.set_project(path)
    section.set_plot(_PROBABILITY)
    section.set_model(MODEL)
    for name, value in zip(("init_state", "final_state"), before, strict=True):
        section.state_boxes[name].setValue(value)
    section.set_model("two")
    assert section.outcome.drawn, section.empty_text
    states = _states(section)
    assert (states["init_state"], states["final_state"]) == (0, 1)
    assert section.model_change_text == (
        "Model two does not have state 2. The plot now uses: From state 0, To state 1."
    )


def test_a_model_with_one_state_keeps_the_states_and_the_message(section, two_models) -> None:
    path, keys = two_models
    _fit(path, keys, "one", 1)
    section.set_project(path)
    section.set_plot(_PROBABILITY)
    section.set_model(MODEL)
    section.state_boxes["init_state"].setValue(2)
    section.set_model("one")
    assert not section.outcome.drawn and section.model_change_text is None
    assert "the from-state 2 is not one" in section.empty_text
    assert _states(section)["init_state"] == 2


def test_a_change_of_model_behind_another_plot_starts_the_states_again(section, two_models) -> None:
    path, _keys = two_models
    section.set_project(path)
    section.set_plot(_DWELL)
    section.set_model(MODEL)
    section.state_boxes["state"].setValue(2)
    section.set_plot("population_transition_density")
    section.set_model("two")
    section.set_plot(_DWELL)
    assert section.outcome.drawn and section.outcome.results[0][1].state == 0
    assert section.model_change_text.startswith("Model two does not have state 2.")


def test_each_plot_keeps_the_line_about_its_own_states(section, two_models) -> None:
    path, _keys = two_models
    section.set_project(path)
    section.set_plot(_PROBABILITY)
    section.set_model(MODEL)
    section.state_boxes["init_state"].setValue(2)
    section.set_plot(_DWELL)
    section.state_boxes["state"].setValue(2)
    section.set_model("two")
    dwell = "Model two does not have state 2. The plot now uses: State 0."
    assert section.model_change_text == dwell
    section.set_plot(_PROBABILITY)
    assert section.model_change_text == dwell.replace("State 0", "From state 0, To state 1")
    section.set_plot(_DWELL)
    assert section.model_change_text == dwell


def test_the_same_model_fitted_again_with_fewer_states_starts_the_states_again(
    section, two_models
) -> None:
    path, keys = two_models
    _fit(path, keys, "again", 3)
    section.set_project(path)
    section.set_plot(_DWELL)
    section.set_model("again")
    section.state_boxes["state"].setValue(2)
    assert section.outcome.drawn
    _fit(path, keys, "again", 2)
    section.refresh()
    assert section.outcome.drawn and section.outcome.results[0][1].state == 0
    assert section.model_change_text == (
        "Model again does not have state 2. The plot now uses: State 0."
    )
    # The line is about the fit that lacks the state, not about its name.
    _fit(path, keys, "again", 3)
    section.refresh()
    assert section.outcome.drawn and section.model_change_text is None


def test_a_model_that_cannot_be_read_at_first_still_starts_the_states_again(
    section, two_models, monkeypatch
) -> None:
    from tether.gui import analysis_section

    path, _keys = two_models
    section.set_project(path)
    section.set_plot(_DWELL)
    section.set_model(MODEL)
    section.state_boxes["state"].setValue(2)

    def unreadable(_project, _model):
        raise OSError("the file is in use")

    with monkeypatch.context() as patch:
        patch.setattr(analysis_section, "state_levels", unreadable)
        section.set_model("two")
        assert section.state_boxes["state"].value() == 2
    section.refresh()
    assert section.outcome.drawn and section.state_boxes["state"].value() == 0


def test_a_new_active_fit_with_fewer_states_starts_the_states_again(
    section,
    frozen,  # noqa: F811
    scan_sidecar,  # noqa: F811
    tmp_path,
) -> None:
    from tether.services import scan
    from tether.services import scan_compare as compare

    path, _ = frozen
    scan.run(_scan_request(path))

    def select(nstates: int) -> str:
        name = f"all_vbconhmm_K{nstates}"
        given = {"project": str(path), "analysis_set": "WT", "candidate": name, "by": "A"}
        compare.select(compare.SelectFitRequest(report=str(tmp_path / "fits.json"), **given))
        return f"scan_candidates/{name}"

    three = select(3)
    section.set_project(path)
    section.set_plot(_DWELL)
    assert section.model_name == three
    section.state_boxes["state"].setValue(2)
    two = select(2)
    section.refresh()
    assert section.model_name == two and section.state_boxes["state"].value() == 0
    assert section.outcome.drawn, section.empty_text
    assert section.model_change_text == (
        f"Plot now uses model {two} (previously {three}).\n"
        f"Model {two} does not have state 2. The plot now uses: State 0."
    )


def test_a_composition_with_a_state_its_model_lacks_is_still_refused(
    section, two_models, tmp_path
) -> None:
    from tether.services import SaveCompositionRequest, run
    from tether.services.compositions import series_text

    path, keys = two_models
    out = tmp_path / "c.json"
    run(
        SaveCompositionRequest(
            path=str(out),
            project=str(path),
            plot=_DWELL,
            series=(series_text(_saved(path, "early", keys[:2])),),
            model="two",
            states=("state=2",),
        )
    )
    section.set_project(path)
    section.set_plot(_DWELL)
    section.set_model(MODEL)
    section.open_composition(out)
    for _ in range(2):  # a later draw does not change it either
        assert not section.outcome.drawn and section.model_change_text is None
        assert "the state 2 is not one" in section.empty_text
        assert section.state_boxes["state"].value() == 2
        section.refresh()
    # Another model that lacks the state is a change of the person.
    _fit(path, keys, "other", 2)
    section.set_model("other")
    assert section.outcome.drawn and section.state_boxes["state"].value() == 0


def test_a_composition_whose_model_comes_later_keeps_its_state(
    section, two_models, tmp_path, monkeypatch
) -> None:
    from tether.gui import analysis_section
    from tether.services import SaveCompositionRequest, run
    from tether.services.compositions import series_text

    path, keys = two_models
    out = tmp_path / "c.json"
    run(
        SaveCompositionRequest(
            path=str(out),
            project=str(path),
            plot=_DWELL,
            series=(series_text(_saved(path, "early", keys[:2])),),
            model="two",
            states=("state=2",),
        )
    )
    real = analysis_section.idealization_models
    monkeypatch.setattr(analysis_section, "idealization_models", lambda _path: [MODEL])
    section.set_project(path)
    section.open_composition(out)
    assert section.model_name is None and not section.outcome.drawn
    monkeypatch.setattr(analysis_section, "idealization_models", real)
    section.refresh()
    assert section.model_name == "two" and section.state_boxes["state"].value() == 2
    assert "the state 2 is not one" in section.empty_text


def test_a_long_layer_row_fits_the_list_and_its_tooltip_has_the_whole_text(
    section, qtbot, tmp_path
) -> None:
    from pyqtgraph.Qt import QtCore

    from _analysis_store import build_store_with_model

    states = np.array([[(j // (4 + i % 5)) % 2 for j in range(24)] for i in range(40)])
    project, _keys = build_store_with_model(
        tmp_path, states, np.array([0.25, 0.75]), stale=[i < 39 for i in range(40)]
    )
    section.set_project(project.path)
    section.set_plot("population_transition_density")
    section.widget.resize(section.widget.sizeHint().width(), 700)
    with qtbot.waitExposed(section.widget):
        section.widget.show()
    layers = section.layers
    row = layers.item(0)
    badge = "39 stale excluded (inputs changed since the fit)"
    assert row.text() == f"{ALL_MOLECULES} — {badge}"
    assert not layers.horizontalScrollBar().isVisible()
    assert layers.horizontalScrollBar().maximum() == 0
    # The row ends where the list does, so Qt draws the ellipsis inside the list.
    assert layers.visualItemRect(row).width() <= layers.viewport().width()
    assert layers.textElideMode() == QtCore.Qt.TextElideMode.ElideRight
    assert row.toolTip() == f"{row.text()}\n{section.population_text}"
