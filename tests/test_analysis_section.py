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
* a plot whose molecules lack a fit says so and offers **Idealize now…**, which opens the
  dialog of **Idealize → Idealize project…**, and the plot is drawn when the fit ends (#1978).
"""

from __future__ import annotations

import importlib.util
import threading

import numpy as np
import pytest

import test_shell_idealize_project as fits
from tether.services.plots import ALL_MOLECULES, PLOTS, PlotSeries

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
    assert listed == [spec.id for spec in PLOTS]
    assert len(listed) == 16
    for spec in PLOTS:
        section.set_plot(spec.id)
        assert section.plot_id == spec.id
        assert combo.currentText() == spec.title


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
        "Dwell-time survival (B2) needs an idealization model, and this project has none. "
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


def test_an_unexpected_failure_is_shown_not_raised(section, modelled, monkeypatch) -> None:
    from tether.gui import analysis_section

    path, _keys = modelled
    _open(section, path)

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk went away")

    monkeypatch.setattr(analysis_section, "compose_plot", broken)
    section.add_series(PlotSeries(ALL_MOLECULES, None))
    assert section.figure is None
    assert section.empty_text == "FRET-efficiency histogram (A1) cannot be drawn: disk went away"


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

    path, keys = modelled
    _open(section, path)
    section.add_series(_saved(path, "early", keys[:2]))
    out = tmp_path / "c.json"
    section.save_composition(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    data["version"] = 7
    out.write_text(json.dumps(data), encoding="utf-8")
    assert section.open_composition(out) is None
    assert "The composition was not opened" in section.notice_text
    assert "version 7 is not supported" in section.notice_text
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
    # With Exclude rejected off, the words name the rejected molecules the layer draws too.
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
    assert section.empty_text == "FRET-efficiency histogram (A1) cannot be drawn: record went away"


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
        "All molecules: 3 molecule(s), accepted and undecided; 1 rejected left out "
        "(Exclude rejected is on in Curate and correct); the plot draws all 3."
    )
    section.set_include_rejected(True)
    assert section.population_text == (
        "All molecules: 4 molecule(s) of every decision "
        "(Exclude rejected is off in Curate and correct); the plot draws all 4."
    )


def test_a_rejected_layer_says_why_it_draws_nothing(section, labelled) -> None:
    path, _keys = labelled
    _open(section, path)
    _choose(section, "By decision", "Rejected (1)")
    (population,) = section.populations
    assert (population.selected, population.rejected, population.n) == (1, 1, 0)
    assert section.population_text.startswith(
        "Rejected: 0 molecule(s), accepted and undecided; 1 rejected left out "
        "(Exclude rejected is on in Curate and correct)"
    )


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
    assert section.layers.item(0).toolTip() == section.population_text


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
    from tether.analysis.plot_export import render_dwell_survival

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
    assert _all_texts(section.figure) == _all_texts(reference)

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
    from types import SimpleNamespace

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
