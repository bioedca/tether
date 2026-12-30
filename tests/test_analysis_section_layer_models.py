# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Analyze gives each layer a model of its own (#2225).

Headless ``pytest-qt`` tests of the page on a real store with a fit of each of two conditions.
They check that:

* **One for each layer** proposes the fit of each condition, changes nothing until the person
  confirms, and gives the model and the states of before when it is cleared;
* the model and state choices are those of the selected layer, with the levels of its own fit;
* the page says what each layer reads, what it lacks and which layer was fitted again;
* a plot of common states is refused in the list and in the preview, and the form stays;
* a new fit, a new layer, a removed layer and another project change no choice of a layer;
* a composition keeps the form, and `tether plot` writes the files that the window writes;
* the new box is reached by the keyboard, and shares the line of the label;
* a dark theme draws the lines over a heatmap in the color of its title.
"""

from __future__ import annotations

import importlib.util
import json

import pytest

from test_analysis_layer_models import DWELL, E_PLOT, NUMBER, PROB, TDP, add_model, build
from tether.analysis.saved_selection import SavedSelection
from tether.services import PlotRequest
from tether.services.exports import run_plot
from tether.services.plots import PlotSeries

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

WHEN = "2026-01-05T00:00:00+00:00"


@pytest.fixture
def store(tmp_path):
    return build(tmp_path)


@pytest.fixture
def page(qtbot, store):
    """The page with a layer for each condition, and the answers to its question."""
    from tether.gui.analysis_section import AnalysisSection

    project, keys = store
    section = AnalysisSection(idealize_now=lambda: None)
    qtbot.addWidget(section.widget)
    section.asked = []
    section.answer = True
    section._ask_layer_models = lambda *words: section.asked.append(words) or section.answer
    section.set_project(project.path)
    section.set_plot(DWELL)
    section.set_model("every")
    for label, part in (("WT", keys[:3]), ("Mutant", keys[3:])):
        section.add_series(PlotSeries(label, SavedSelection(label, str(project.path), tuple(part))))
    section.remove_series(0)
    yield section
    section.close()


def _models(section) -> list[str | None]:
    return [s.model and s.model.name for s in section.series]


def _select(section, row: int) -> None:
    section.layers.setCurrentRow(row)


def _choose(section, model: str) -> None:
    """Choose ``model`` in the list, as a person does for the selected layer."""
    section.model_combo.setCurrentText(model)


def test_the_page_proposes_and_the_person_confirms(page) -> None:
    before = page.outcome.export_parameters()
    page.answer = False
    page.layer_models_box.click()
    assert page.asked == [
        (
            "Use the fit of each condition for its layer?",
            "WT: of-mut\nMutant: second\n\nState 0 of one fit is not state 0 of another.",
            "OK",
        )
    ]
    assert not page.layer_models_box.isChecked()
    assert _models(page) == [None, None]
    assert page.outcome.export_parameters() == before

    page.answer = True
    page.layer_models_box.click()
    assert page.layer_models_box.isChecked()
    assert _models(page) == ["of-mut", "second"]
    assert [fit.model_name for fit in page.outcome.fits] == ["of-mut", "second"]
    assert page._model_label.text() == "Model of the layer"

    page.layer_models_box.click()
    assert not page.layer_models_box.isChecked() and _models(page) == [None, None]
    assert page.model_name == "every" and page.model_combo.isEnabled()
    assert page.outcome.export_parameters() == before


def test_the_choices_are_those_of_the_selected_layer(page) -> None:
    page.state_boxes["state"].setValue(1)
    page.layer_models_box.click()
    _select(page, 0)
    assert page.model_name == "of-mut"
    # Each layer starts with the first state of its own fit: a state of another model says nothing.
    assert page.state_choice.count() == 3
    page.state_choice.setCurrentIndex(2)
    assert dict(page.series[0].model.states)["state"] == 2
    assert dict(page.series[1].model.states)["state"] == 0
    assert [r.state for _, r in page.outcome.results] == [2, 0]
    _select(page, 1)
    assert page.model_name == "second"
    assert [page.state_choice.itemText(i)[:8] for i in range(2)] == ["E ≈ 0.30", "E ≈ 0.70"]
    assert page.state_choice.currentData() == 0
    # Another model for the layer starts with its first state, and the other layer keeps its own.
    page.state_choice.setCurrentIndex(1)
    _choose(page, "every")
    assert _models(page) == ["of-mut", "every"]
    assert [r.state for _, r in page.outcome.results] == [2, 0]
    _select(page, -1)
    assert page.model_name is None
    assert not page.model_combo.isEnabled() and not page.state_choice.isEnabled()
    page.layer_models_box.click()
    assert page.state_boxes["state"].value() == 1 and page.state_choice.isEnabled()


def test_the_page_says_what_each_layer_reads_and_lacks(page) -> None:
    page.layer_models_box.click()
    first, second = page.model_text.splitlines()
    assert first.startswith("Layer WT: model of-mut: 3 states, fit of ")
    assert second.startswith("Layer Mutant: model second: 2 states, fit of ")
    # The line of the button says it once, and a figure of its own has it as a warning.
    assert "have no fit" not in (page.stale_warning_text or "")
    assert "Layer 'Mutant': 1 of its 3 molecule(s) have no fit" in page.outcome.warnings[0]
    assert page.unfitted_text == "No fit in the model of the layer — Mutant: 1 molecule(s)."
    assert page.populations[0].left_out == ()
    assert page.populations[1].left_out == ((1, "have no fit in its model"),)
    assert page.layers.item(0).text() == "WT — of-mut"
    page.set_plot(E_PLOT)  # reads no model
    assert page.model_text is None and page.layers.item(0).text() == "WT"
    assert page.layer_models_box.isHidden()
    page.set_plot(TDP)
    assert not page.layer_models_box.isHidden()
    assert [fit.model_name for fit in page.outcome.fits] == ["of-mut", "second"]


def test_a_plot_of_common_states_is_refused_and_the_form_stays(page) -> None:
    page.layer_models_box.click()
    assert page.plot_needs(NUMBER) == "Needs one model for all layers"
    assert page.plot_needs(PROB) is None
    page.set_plot(NUMBER)
    assert "needs states that are common to all layers" in page.empty_text
    assert page.layer_models_box.isChecked() and _models(page) == ["of-mut", "second"]
    page.set_plot(DWELL)
    assert page.outcome.drawn


def test_a_new_layer_takes_the_fit_of_its_condition(page, store) -> None:
    project, keys = store
    page.layer_models_box.click()
    page.add_series(PlotSeries("part", SavedSelection("p", str(project.path), tuple(keys[:2]))))
    assert _models(page) == ["of-mut", "second", "of-mut"] and page.outcome.drawn
    assert page.notice_text == "Layer part reads model of-mut, the fit of its condition."
    assert page.model_text.splitlines()[0].startswith("Layers WT, part: model of-mut: 3 states")
    assert len(page.model_text.splitlines()) == 2


def test_a_new_layer_of_two_conditions_has_no_model_until_one_is_chosen(page, store) -> None:
    project, keys = store
    page.layer_models_box.click()
    chosen = SavedSelection("part", str(project.path), tuple(keys[2:4]))
    page.add_series(PlotSeries("part", chosen))
    assert _models(page) == ["of-mut", "second", None]
    assert "'part' has none" in page.empty_text
    assert page.plot_needs(DWELL) == "Needs an idealization model, and none is chosen"
    assert page.layers.item(2).text() == "part — no model"
    assert page.model_text.splitlines()[2] == "Layer part: no model is chosen."
    _choose(page, "of-mut")
    assert page.outcome.drawn and _models(page)[2] == "of-mut"
    page.remove_series(2)
    assert _models(page) == ["of-mut", "second"]
    assert page.model_name == "second"  # the row that Qt selects now


def test_the_question_says_why_a_layer_has_no_proposal(page, store) -> None:
    import h5py

    project, _ = store
    with h5py.File(project.path, "r+") as f:
        del f["idealization/second"]
    page.add_series(PlotSeries("both", None))
    page.layer_models_box.click()
    assert page.asked[0][1].splitlines()[:3] == [
        "WT: of-mut",
        "Mutant: no fit of its condition alone. Choose a model for it.",
        "both: it holds more than one condition. Choose a model for it.",
    ]
    assert _models(page) == ["of-mut", None, None]


def test_with_nothing_to_propose_the_question_offers_the_choice(page) -> None:
    for _ in range(2):
        page.remove_series(0)
    page.add_series(PlotSeries("All molecules", None))
    page.layer_models_box.click()
    [(question, _, accept)] = page.asked
    assert question == "Tether has no model to propose. Choose a model for each layer yourself?"
    assert accept == "Choose models"
    assert page.layer_models_box.isChecked() and _models(page) == [None]


def test_the_question_names_the_condition_of_a_layer_with_another_name(page) -> None:
    page.set_label(0, "cond-5737d5e582e0")
    page.layer_models_box.click()
    assert page.asked[0][1].splitlines()[:2] == [
        "cond-5737d5e582e0 (wt): of-mut",
        "Mutant: second",
    ]


def test_the_models_chosen_by_hand_come_back_with_the_box(page, store) -> None:
    project, _ = store
    page.layer_models_box.click()
    _select(page, 1)
    _choose(page, "every")
    page.state_choice.setCurrentIndex(1)
    page.layer_models_box.click()
    page.set_label(1, "Changed")
    page.layer_models_box.click()
    question, lines, accept = page.asked[1]
    assert (question, accept) == ("Use these models for the layers?", "OK")
    assert lines.splitlines()[:2] == [
        "WT: of-mut",
        "Changed (mut): every, as before. The fit of its condition is second.",
    ]
    assert _models(page) == ["of-mut", "every"]
    assert dict(page.series[1].model.states)["state"] == 1
    # A fit that has fewer states since then starts the layer again.
    page.layer_models_box.click()
    add_model(project.path, "every", range(6), (0.4,), when="2026-04-01")
    page.layer_models_box.click()
    assert page.outcome.drawn, page.empty_text
    assert dict(page.series[1].model.states)["state"] == 0
    assert "Layer Changed: model every does not have state 1." in page.model_change_text
    # Another project brings nothing back.
    page.layer_models_box.click()
    page.set_project(None)
    assert page._own_models == {}


def test_a_model_that_nobody_chose_gives_way_to_a_newer_fit(page, store) -> None:
    project, _ = store
    page.layer_models_box.click()  # both layers read what Tether proposed
    _select(page, 1)
    page.state_choice.setCurrentIndex(1)
    page.layer_models_box.click()
    page.layer_models_box.click()
    assert page.asked[1][1].splitlines()[:2] == [
        "WT: of-mut",
        "Mutant: second, with the states chosen before",
    ]
    assert dict(page.series[1].model.states)["state"] == 1
    page.state_choice.setCurrentIndex(0)  # as at the start, so there is nothing to say
    page.layer_models_box.click()
    add_model(project.path, "new-wt", range(3), (0.2, 0.8), condition="wt", when="2026-04-01")
    page.layer_models_box.click()
    assert page.asked[2][0] == "Use the fit of each condition for its layer?"
    assert page.asked[2][1].splitlines()[:2] == ["WT: new-wt", "Mutant: second"]
    assert _models(page) == ["new-wt", "second"]


@pytest.mark.parametrize("change", ["rename", "model", "remove", "clear the box"])
def test_the_notice_about_a_new_layer_goes_when_it_is_no_longer_true(page, store, change) -> None:
    project, keys = store
    page.layer_models_box.click()
    page.add_series(PlotSeries("part", SavedSelection("p", str(project.path), tuple(keys[:2]))))
    page.state_choice.setCurrentIndex(1)
    page.set_color(2, "#112233")
    assert page.notice_text.startswith("Layer part reads model of-mut")  # still true
    {
        "rename": lambda: page.set_label(2, "Third"),
        "model": lambda: _choose(page, "every"),
        "remove": lambda: page.remove_series(2),
        "clear the box": page.layer_models_box.click,
    }[change]()
    assert not page.notice_text


def test_with_no_layer_or_no_answer_from_the_project_the_box_stays_clear(page, monkeypatch) -> None:
    from tether.gui import analysis_section

    def unreadable(*_a):
        raise OSError("no such file")

    monkeypatch.setattr(analysis_section, "layer_proposals", unreadable)
    page.layer_models_box.click()
    assert page.notice_text == "Tether cannot read the fits of the conditions: no such file"
    for _ in range(2):
        page.remove_series(0)
    page.layer_models_box.click()
    assert page.notice_text.startswith("Add a selection to the layer list")
    assert page.asked == [] and not page.layer_models_box.isChecked()
    page.add_series(PlotSeries("All molecules", None))
    assert not page.notice_text


def test_a_new_fit_changes_no_layer_and_a_fit_again_names_the_layer(page, store) -> None:
    project, _ = store
    page.layer_models_box.click()
    add_model(project.path, "fresh", range(6), (0.2, 0.8), when="2026-04-01")
    page.read_new_fit("fresh")
    page.refresh()
    assert _models(page) == ["of-mut", "second"]
    assert page.model_change_text == "The project has a new fit, model fresh. No layer uses it."
    page.layer_models_box.click()  # the words are of the other form, so they go
    assert page.model_change_text is None
    page.layer_models_box.click()
    _select(page, 1)
    _choose(page, "fresh")
    assert page.model_change_text is None
    with pytest.raises(KeyError, match="gone"):
        page.read_new_fit("gone")
    add_model(project.path, "of-mut", range(3), (0.2, 0.8), condition="wt", when="2026-04-02")
    page.refresh()
    first, second = page.model_text.splitlines()
    assert "Layer WT: model of-mut: 2 states" in first
    assert "It was fitted again. Before: 3 states" in first
    assert "fitted again" not in second


def test_a_fit_of_one_condition_shown_in_analyze_goes_to_its_layers(page, store) -> None:
    project, keys = store
    page.layer_models_box.click()
    _select(page, 0)
    add_model(project.path, "new-mut", range(3, 6), (0.2, 0.8), condition="mut", when="2026-04-01")
    page.set_model("new-mut")  # what Show in Analyze does
    assert _models(page) == ["of-mut", "new-mut"] and page.model_name == "of-mut"
    assert page.model_change_text is None and page.outcome.drawn
    page.remove_series(1)
    page.set_model("second")
    assert _models(page) == ["of-mut"]
    assert page.model_change_text == "The project has a new fit, model second. No layer uses it."
    add_model(project.path, "of-wt", range(3), (0.2, 0.8), condition="wt", when="2026-04-02")
    page.set_model("of-wt")
    assert _models(page) == ["of-wt"] and page.model_name == "of-wt"  # the selected layer
    page.set_model("of-mut")
    page.set_model("every")  # a fit of all molecules records no condition
    assert _models(page) == ["of-mut"]
    with pytest.raises(KeyError, match="gone"):
        page.set_model("gone")


@pytest.mark.parametrize("opened", [False, True])
def test_a_fit_with_fewer_states_starts_the_layer_again_and_says_so(
    page, store, tmp_path, opened
) -> None:
    project, _ = store
    page.layer_models_box.click()
    _select(page, 0)
    page.state_choice.setCurrentIndex(2)
    path = tmp_path / "own.json"
    assert page.save_composition(path) is not None
    add_model(project.path, "of-mut", range(3), (0.2, 0.8), condition="wt", when="2026-04-02")
    if opened:
        assert page.open_composition(path) is not None
    else:
        page.refresh()
    assert page.outcome.drawn, page.empty_text
    assert dict(page.series[0].model.states)["state"] == 0
    assert page.state_choice.count() == 2 and page.state_choice.currentData() == 0
    words = "Layer WT: model of-mut does not have state 2. The plot now uses: State 0."
    assert words in page.model_change_text
    page.state_choice.setCurrentIndex(1)  # another state is chosen, so the words go
    assert page.model_change_text is None


def test_a_composition_keeps_the_form_and_the_command_writes_the_same_files(
    page, store, tmp_path
) -> None:
    project, _ = store
    page.layer_models_box.click()
    _select(page, 0)
    page.state_choice.setCurrentIndex(2)
    drawn = page.outcome.export_parameters()
    path = tmp_path / "own.json"
    assert page.save_composition(path) is not None, page.notice_text
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 10
    app, command = tmp_path / "app", tmp_path / "command"
    app.mkdir()
    command.mkdir()
    assert page.export_figure(app / "fig", created_utc=WHEN) is not None

    page.set_project(project.path)  # the page starts again, with one model
    assert not page.layer_models_box.isChecked() and page.model_combo.isEnabled()
    chosen = page.model_name
    page.state_boxes["state"].setValue(1)
    assert page.open_composition(path) is not None
    assert page.notice_text == "Opened own.json."
    assert page.layer_models_box.isChecked() and page.layers.currentRow() == 0
    assert page.model_name == "of-mut" and page.state_choice.currentData() == 2
    assert page.outcome.export_parameters() == drawn
    page.layer_models_box.click()
    assert page._own_models["WT"].states[0] == ("state", 2)  # the file has a person's choice
    assert page.model_name == chosen and page.outcome.drawn
    assert page.state_boxes["state"].value() == 1  # the state of the plot before, too

    request = PlotRequest(
        composition=str(path), output=str(command / "fig"), formats=("pdf", "svg", "png")
    )
    run_plot(request, created_utc=WHEN)
    files = {
        folder: {p.name: p.read_bytes() for p in folder.iterdir() if p.suffix != ".guard"}
        for folder in (app, command)
    }
    assert files[app] == files[command] and len(files[app]) == 4


def test_a_save_before_the_draw_and_a_model_that_is_gone(page, store, tmp_path) -> None:
    import h5py

    project, _ = store
    page.layer_models_box.click()
    path = tmp_path / "own.json"
    # Fitted again after the last draw: the file names the fit that the figure shows (#2149).
    add_model(project.path, "of-mut", range(3), (0.2, 0.8), condition="wt", when="2026-04-02")
    assert page.save_composition(path) is not None
    saved = json.loads(path.read_text(encoding="utf-8"))
    entries = saved.get("series") or saved["parameters"]["series"]
    assert entries[0]["model"]["fit"]["n_states"] == 3
    page.open_composition(path)
    assert "another fit of model of-mut of layer 'WT'" in page.notice_text
    with h5py.File(project.path, "r+") as f:
        del f["idealization/second"]
    page.open_composition(path)
    assert "no idealization model 'second' of layer 'Mutant'" in page.notice_text
    assert _models(page) == ["of-mut", "second"]  # no other model is used in its place
    assert "Layer 'Mutant'" in page.empty_text
    # A plot that reads no model saves none.
    page.set_plot(E_PLOT)
    plain = tmp_path / "plain.json"
    assert page.save_composition(plain) is not None
    assert json.loads(plain.read_text(encoding="utf-8"))["version"] < 10
    page.set_plot(DWELL)
    page.open_composition(plain)
    assert not page.layer_models_box.isChecked()


def test_a_save_needs_a_model_for_each_layer(page, tmp_path) -> None:
    path = tmp_path / "own.json"
    page.use_layer_models([None, None])
    assert page.save_composition(path) is None and not path.exists()
    said = "Choose a model for WT, Mutant to save a composition with one model for each layer."
    assert page.notice_text == said
    page.use_layer_models(["of-mut", None])
    assert page.save_composition(path) is None
    assert page.notice_text.startswith("Choose a model for Mutant to save")
    page.set_plot(E_PLOT)  # reads no model
    assert page.save_composition(path) is not None


def test_the_words_about_a_missing_model_go_when_they_are_no_longer_true(page, tmp_path) -> None:
    def refuse(*models) -> None:
        page.set_plot(DWELL)
        page.use_layer_models(models)
        assert page.save_composition(tmp_path / "own.json") is None
        assert page.notice_text.startswith("Choose a model for ")

    refuse(None, None)
    _select(page, 0)
    _choose(page, "of-mut")
    assert page.notice_text.startswith("Choose a model for Mutant to save")
    _select(page, 1)
    _choose(page, "second")
    assert page.notice_text == ""
    refuse("of-mut", None)
    page.set_plot(E_PLOT)
    assert page.notice_text == ""
    refuse("of-mut", None)
    page.set_label(1, "M2")
    assert page.notice_text.startswith("Choose a model for M2 to save")
    page.layer_models_box.click()
    assert page.notice_text == ""
    refuse("of-mut", None)
    page.remove_series(1)
    assert page.notice_text == ""
    # Other words in that place stay.
    page.use_layer_models([None])
    assert page.save_composition(tmp_path / "own.json") is None
    page._notice.setText("Saved.")
    page.use_layer_models(["of-mut"])
    assert page.notice_text == "Saved."


def test_a_save_asks_for_the_models_before_it_asks_for_a_file(page, tmp_path, monkeypatch) -> None:
    from pyqtgraph.Qt import QtWidgets

    out, asked = tmp_path / "own.json", []
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getSaveFileName",
        lambda *a, **k: asked.append(a) or (str(out), ""),
    )
    page.use_layer_models(["of-mut", None])
    page.save_button.click()
    assert not asked and page.notice_text.startswith("Choose a model for Mutant to save")
    page.use_layer_models(["of-mut", "second"])
    page.save_button.click()
    assert len(asked) == 1 and out.exists()


def test_a_state_that_the_page_cannot_show_is_refused(page, tmp_path) -> None:
    page.layer_models_box.click()
    path = tmp_path / "own.json"
    page.save_composition(path)
    text = path.read_text(encoding="utf-8").replace('"state": 0', '"state": 100', 1)
    path.write_text(text, encoding="utf-8")
    assert page.open_composition(path) is None
    assert "the section cannot show state 100" in page.notice_text


def test_the_box_is_reached_by_tab_beside_the_label(page, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    box = page.layer_models_box
    assert box.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus
    assert box.accessibleDescription() and box.toolTip()
    page.widget.show()
    page.widget.resize(900, 700)
    label = page._model_label
    assert abs(box.geometry().center().y() - label.geometry().center().y()) <= 1
    assert box.geometry().left() >= label.geometry().right()
    box.setFocus()
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Space)
    assert box.isChecked() and page.asked


def test_a_dark_theme_draws_the_lines_of_a_heatmap_in_the_color_of_its_title(page) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import to_hex

    from tether.analysis.plot_export import _FitText
    from tether.gui import theme

    page.layer_models_box.click()
    page.set_plot(TDP)
    figure = page.figure
    [lines] = [t for t in figure.texts if isinstance(t, _FitText)]
    canvas = FigureCanvasAgg(figure)
    with theme.figure_colors(figure, theme.theme("dark")):
        canvas.draw()
        ink = to_hex(figure._suptitle.get_color())
        assert to_hex(lines.get_color()) == ink != "#000000"
    canvas.draw()  # as an export does
    assert to_hex(lines.get_color()) == "#000000"


def test_what_is_reset_with_the_form(page, store) -> None:
    project, _ = store
    page.layer_models_box.click()
    _select(page, -1)
    _choose(page, "every")  # no layer is selected, so none changes
    assert _models(page) == ["of-mut", "second"] and page.model_name is None
    page.state_boxes["final_state"].setValue(2)
    assert dict(page.series[0].model.states)["final_state"] == 1
    # A model chosen for the layers again starts each of them again.
    page.use_layer_models(["every", None])
    assert page.layers.currentRow() == 0 and _models(page) == ["every", None]
    _select(page, 1)
    page.state_boxes["final_state"].setValue(2)
    assert page.series[1].model is None
    page.use_one_model()
    assert page.model_name == "every"
    page.set_project(None)
    assert not page.layer_models_box.isChecked()


def test_the_question_shows_plain_text_and_ok_takes_the_models(page, monkeypatch) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.analysis_section import AnalysisSection

    shown = []

    def answer(box):
        ok = QtWidgets.QMessageBox.StandardButton.Ok
        shown.append((box.text(), box.informativeText(), box.textFormat(), box.button(ok).text()))
        return ok

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", answer)
    assert AnalysisSection._ask_layer_models(page, "Use them?", "WT: <b>m</b>", "Choose")
    assert shown == [
        (
            "Use them?",
            "WT: <b>m</b>",
            QtCore.Qt.TextFormat.PlainText,
            "Choose",
        )
    ]
