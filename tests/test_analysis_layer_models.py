# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A plot that reads a model of its own for each layer (#2225, ADR-0124).

No test needs Qt. They run on a real store with two conditions, a fit of each condition alone and
a fit of all molecules, and check that:

* each layer of a dwell-time, a transition-density and a transition plot is drawn from its own
  fit, with the numbers that the population function gives for that fit;
* the figure, the footer, the tables and the provenance give the model, the number of states and
  their levels of each layer;
* a molecule that is not in the model of its layer is counted, and no other model is read for it;
* a layer that curation leaves with no molecule stops the plot, also with one model for all layers;
* a plot that needs common states is refused, and a layer with no model or a wrong state is named;
* the fit to propose for a layer is found by the condition that the fit records, never by a name;
* the composition file keeps the model of each layer in format version 10, and an older file is as
  it was; `tether plot` draws the file to the figure of the window and `tether open-composition`
  names each model.
"""

from __future__ import annotations

import csv
import json
from dataclasses import replace
from pathlib import Path

import h5py
import numpy as np
import pytest

from tether.analysis.saved_selection import SavedSelection
from tether.cli import main
from tether.project.idealize import FitCondition, write_idealization_model
from tether.project.labels import CurationLabel
from tether.services import PlotRequest, RequestRefused, SaveCompositionRequest, run
from tether.services import plots as service
from tether.services.compositions import (
    PlotComposition,
    _refit,
    read_composition,
    series_text,
)
from tether.services.exports import export_plot, run_plot
from tether.services.plots import (
    COMMON_STATE_PLOTS,
    PLOTS,
    LayerModel,
    PlotSeries,
    compose_plot,
    plot_region,
    region_molecules,
)

pytest.importorskip("matplotlib")

from tether.analysis.plot_export import _FitText, _NoteText  # noqa: E402

DWELL = "population_dwell_times"
TDP = "population_transition_density"
SYNC = "population_transition_sync_histogram2d"
PROB = "population_transition_prob_histogram"
OVERLAY = "population_model_gaussian_overlay"
NUMBER = "population_state_number"
E_PLOT = "population_apparent_e_histogram"

#: The levels of each model. ``of-mut`` is the fit of the condition "wt", in spite of its name.
LEVELS = {"every": (0.2, 0.8), "of-mut": (0.15, 0.5, 0.85), "second": (0.3, 0.7)}
WHEN = {"every": "2026-01-01", "of-mut": "2026-01-02", "second": "2026-01-03"}
N_FRAMES = 60


def add_model(path, name, rows, levels, *, condition=None, when="2026-01-01", stay=4) -> None:
    """Store the model ``name`` over the molecules at ``rows``, each with its own dwells."""
    from _analysis_store import fresh_input_hashes, read_molecules, to_str

    table = read_molecules(path)
    keys = [to_str(k) for k in table["molecule_key"]]
    ids = [to_str(x) for x in table["molecule_id"]]
    hashes = fresh_input_hashes(path)
    n = len(levels)
    paths = np.array([[(j // (stay + i)) % n for j in range(N_FRAMES)] for i in rows])
    write_idealization_model(
        path,
        model_name=name,
        model_type="vbconhmm",
        nstates=n,
        dtype="FRET",
        means=np.array(levels),
        variances=np.full(n, 0.01),
        tmatrix=None,
        norm_tmatrix=None,
        elbo=1.0,
        idealized=np.array(levels)[paths],
        state_paths=paths,
        molecule_keys=[keys[i] for i in rows],
        molecule_ids=[ids[i] for i in rows],
        input_hashes=[hashes[i] for i in rows],
        intensity_quantity="corrected",
        selected_by="fixed",
        elbo_by_nstates=None,
        app_version="test",
        created_utc=f"{when}T00:00:00+00:00",
        overwrite=True,
        frac=np.full(n, 1 / n),
        condition=None if condition is None else FitCondition(condition, condition),
    )


def build(folder, *, name="two.tether"):
    """A project of six molecules, three of each condition; ``second`` lacks the last one."""
    from _analysis_store import build_store_with_model

    folder.mkdir(parents=True, exist_ok=True)
    states = np.array([[(j // (4 + i)) % 2 for j in range(N_FRAMES)] for i in range(6)])
    project, keys = build_store_with_model(
        folder, states, np.array(LEVELS["every"]), model_name="every", name=name
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules/table"][:]
        table["condition_id"] = [b"wt"] * 3 + [b"mut"] * 3
        f["molecules/table"][:] = table
    add_model(project.path, "of-mut", range(3), LEVELS["of-mut"], condition="wt", when="2026-01-02")
    add_model(project.path, "second", (3, 4), LEVELS["second"], condition="mut", when="2026-01-03")
    return project, keys


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    """The project and its keys, for tests that only read it."""
    return build(tmp_path_factory.mktemp("layers"))


def layers(project, keys, *models, states=((), ())):
    """One layer for each condition; ``models`` names the model of each (default: its own fit)."""
    names = models or ("of-mut", "second")
    return [
        PlotSeries(
            label,
            SavedSelection(label, str(project.path), tuple(keys[part])),
            model=None if name is None else LayerModel(name, tuple(options)),
        )
        for label, part, name, options in zip(
            ("WT", "Mutant"), (slice(0, 3), slice(3, 6)), names, states, strict=True
        )
    ]


def _texts(figure) -> str:
    """The words under the title of each panel, and under that of the figure."""
    texts = [t for ax in figure.axes for t in ax.texts]
    texts += [t for t in figure.texts if isinstance(t, _FitText)]
    return "\n".join(t.get_text() for t in texts)


# --- the numbers of each layer -------------------------------------------------------------------


def test_each_layer_of_a_dwell_time_plot_is_drawn_from_its_own_fit(store) -> None:
    from tether.analysis import population_dwell_times

    project, keys = store
    chosen = layers(project, keys, states=((("state", 2),), (("state", 1),)))
    outcome = compose_plot(project.path, DWELL, chosen)
    assert outcome.drawn, outcome.missing
    for (label, drawn), (name, state, part) in zip(
        outcome.results, (("of-mut", 2, keys[:3]), ("second", 1, keys[3:])), strict=True
    ):
        own = population_dwell_times(project, name, state=state, molecule_keys=part)[state]
        np.testing.assert_array_equal(drawn.survival, own.survival)
        assert (drawn.n_dwells, drawn.n_molecules) == (own.n_dwells, own.n_molecules), label
    assert [r.n_molecules for _, r in outcome.results] == [3, 2]


def test_each_panel_of_a_transition_density_plot_is_drawn_from_its_own_fit(store) -> None:
    from tether.analysis import population_transition_density

    project, keys = store
    outcome = compose_plot(project.path, TDP, layers(project, keys))
    for (_, drawn), name, part in zip(
        outcome.results, ("of-mut", "second"), (keys[:3], keys[3:]), strict=True
    ):
        own = population_transition_density(project, name, molecule_keys=part)
        np.testing.assert_array_equal(drawn.counts, own.counts)
    # The lines under the title of the figure give the fit of each panel.
    said = _texts(outcome.figure).replace("\n", " ")
    assert "WT: of-mut, 3 states at apparent E 0.15, 0.50, 0.85" in said
    assert "Mutant: second, 2 states at apparent E 0.30, 0.70" in said


def _four(project, keys, *models):
    """Four layers, two of each condition, with their models."""
    pairs = layers(project, keys) + layers(project, keys)
    return [
        replace(entry, label=f"{entry.label} {n}", model=LayerModel(name))
        for n, (entry, name) in enumerate(zip(pairs, models, strict=True))
    ]


@pytest.mark.parametrize("plot", [TDP, DWELL])
@pytest.mark.parametrize("size", [(5.6, 5.2), (6.4, 4.8), (12.0, 6.5)])
def test_the_lines_of_four_layers_touch_nothing_and_leave_the_plot_its_height(
    store, plot, size
) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.text import Text

    project, keys = store

    def drawn(chosen, **options):
        figure = compose_plot(project.path, plot, chosen, **options).figure
        canvas = FigureCanvasAgg(figure)
        figure.set_size_inches(size)
        canvas.draw()
        # The page gives the plot the height of the footer and of the lines besides its own.
        more = service.footer_height(figure) / figure.dpi
        figure.set_size_inches(size[0], size[1] + more)
        for _ in range(3):  # a window draws the same figure many times
            canvas.draw()
        return figure, figure.axes[0].bbox.height

    plain = [replace(entry, model=None) for entry in _four(project, keys, *["every"] * 4)]
    _, shared = drawn(plain, model_name="every")
    figure, height = drawn(_four(project, keys, "of-mut", "second", "of-mut", "second"))
    assert height > 0.9 * shared
    notes = [t for ax in figure.axes for t in ax.texts if isinstance(t, _NoteText)]
    [lines] = [t for t in figure.texts if isinstance(t, _FitText)] or notes
    box = lines.get_window_extent()
    assert box.x0 >= 0 and box.x1 <= figure.bbox.width and box.y0 >= figure.axes[0].bbox.y1
    titles = [ax.title for ax in figure.axes] + [figure._suptitle or lines]
    for other in {*titles, *notes} - {lines}:
        if other.get_text():
            assert not box.overlaps(Text.get_window_extent(other)), other.get_text()


def test_a_transition_plot_takes_the_pair_of_states_of_each_fit(store) -> None:
    project, keys = store
    pairs = ((("init_state", 1), ("final_state", 2)), (("init_state", 0), ("final_state", 1)))
    chosen = layers(project, keys, states=pairs)
    outcome = compose_plot(project.path, PROB, chosen)
    assert outcome.drawn, outcome.missing
    assert [(r.init_state, r.final_state) for _, r in outcome.results] == [(1, 2), (0, 1)]
    legend = [t.get_text() for t in outcome.figure.axes[0].get_legend().get_texts()]
    assert legend[0].startswith("WT · 1 → 2") and legend[1].startswith("Mutant · 0 → 1")
    # The title names no pair of its own, and with one model for all layers it still does.
    assert outcome.figure.axes[0].get_title() == "Transition probability per frame"
    shared = compose_plot(project.path, PROB, layers(project, keys, None, None), model_name="every")
    assert "\\to" in shared.figure.axes[0].get_title()
    assert compose_plot(project.path, SYNC, chosen).drawn


@pytest.mark.parametrize("plot", [s.id for s in PLOTS if s.needs_model])
def test_every_plot_of_a_model_reads_one_for_each_layer_or_says_why_not(store, plot) -> None:
    project, keys = store
    outcome = compose_plot(project.path, plot, layers(project, keys))
    if plot not in COMMON_STATE_PLOTS:
        assert outcome.drawn, outcome.missing
        assert [fit.model_name for fit in outcome.fits] == ["of-mut", "second"]
        # ``second`` holds two of the three molecules of its layer, and the plot draws those.
        assert [len(entry.molecule_ids) for entry in outcome.molecules] == [3, 2]
        assert "WT" in _texts(outcome.figure) or plot in (TDP, SYNC)
        return
    assert not outcome.drawn and outcome.fits == ()
    assert "needs states that are common to all layers" in outcome.missing
    assert "of-mut, second" in outcome.missing
    # Two layers that read the same model have common states.
    same = compose_plot(project.path, plot, layers(project, keys, "every", "every"))
    assert same.drawn


def test_a_plot_with_no_model_draws_the_layers_as_before(store) -> None:
    project, keys = store
    own = compose_plot(project.path, E_PLOT, layers(project, keys))
    plain = compose_plot(project.path, E_PLOT, layers(project, keys, None, None))
    assert own.drawn and own.fits == ()
    assert own.export_parameters() == plain.export_parameters()


def test_the_stale_fits_and_the_error_bars_of_a_layer_are_those_of_its_model(tmp_path) -> None:
    project, keys = build(tmp_path)
    with h5py.File(project.path, "r+") as f:
        hashes = f["idealization/of-mut/input_hash"]
        hashes[0] = b"another input"
    outcome = compose_plot(project.path, DWELL, layers(project, keys), intervals=True)
    assert [(e.model_name, e.stale) for e in outcome.staleness] == [("of-mut", 1), ("second", 0)]
    assert [r.n_molecules for _, r in outcome.results] == [2, 2]
    assert len(outcome.intervals) == 2
    assert [len(entry.molecule_ids) for entry in outcome.molecules] == [2, 2]


# --- what a layer lacks --------------------------------------------------------------------------


def test_a_molecule_with_no_fit_in_the_model_of_its_layer_is_counted(store) -> None:
    project, keys = store
    outcome = compose_plot(project.path, DWELL, layers(project, keys))
    assert outcome.warnings[0] == (
        "Layer 'Mutant': 1 of its 3 molecule(s) have no fit in its model 'second'. "
        "No other model is used for them."
    )
    assert [(f.n_molecules, f.n_without_fit) for f in outcome.fits] == [(3, 0), (3, 1)]
    footer = outcome.footer.replace("\n", " ")
    assert "1 of 3 molecules have no fit in it" in footer
    assert "1 of 3 molecules have no fit in it" in _texts(outcome.figure).replace("\n", " ")
    # The model of all molecules holds the last one, and the layer does not read it.
    assert dict(outcome.results)["Mutant"].n_molecules == 2


def test_the_histogram_of_a_layer_holds_the_molecules_of_its_model(store) -> None:
    from tether.analysis import population_apparent_e_histogram

    project, keys = store
    outcome = compose_plot(project.path, OVERLAY, layers(project, keys))
    histogram, _ = dict(outcome.results)["Mutant"]
    own = population_apparent_e_histogram(project, molecule_keys=keys[3:5])
    np.testing.assert_array_equal(histogram.counts, own.counts)
    # A layer of every molecule, and one model for the whole plot (#2638).
    every = compose_plot(project.path, OVERLAY, [PlotSeries("All", model=LayerModel("second"))])
    assert every.results[0][1][0].n_molecules == 2
    shared = compose_plot(
        project.path, OVERLAY, layers(project, keys, None, None)[1:], model_name="second"
    )
    assert shared.results[0][1][0].n_molecules == 2
    # The setting of one shared model does not add a molecule to a layer with its own.
    chosen = compose_plot(
        project.path, OVERLAY, layers(project, keys), settings={"only_fitted": False}
    )
    assert dict(chosen.results)["Mutant"][0].n_molecules == 2
    assert chosen.settings["only_fitted"] is True and chosen.without_fit == ()


def test_the_error_bars_and_the_part_of_a_histogram_read_the_same_molecules(store) -> None:
    project, keys = store
    outcome = compose_plot(project.path, OVERLAY, layers(project, keys), intervals=True)
    assert outcome.drawn, outcome.missing
    assert len(outcome.intervals) == 2
    for index, n in enumerate((3, 2)):
        found = region_molecules(project.path, outcome, index, plot_region((-1e3, 1e3)))
        listed = {m.molecule_id for m in found.molecules} | {i for i, _ in found.others}
        assert listed == set(outcome.molecules[index].molecule_ids) and len(listed) == n


def test_a_key_with_and_without_a_fit_gives_no_histogram(tmp_path) -> None:
    project, keys = build(tmp_path)
    with h5py.File(project.path, "r+") as f:  # the last molecule, with no fit, takes the key
        table = f["molecules/table"][:]
        table["molecule_key"][5] = table["molecule_key"][4]
        f["molecules/table"][:] = table
    mutant = layers(project, keys[:5] + keys[4:5])[1:]
    outcome = compose_plot(project.path, OVERLAY, mutant)
    assert not outcome.drawn
    assert "1 of its molecules share a key with a molecule that has no fit" in outcome.missing
    # Dwell times join the fit by the molecule, so they need no key of its own.
    assert compose_plot(project.path, DWELL, mutant).results[0][1].n_molecules == 2
    # A rejected molecule is not in the histogram, so it is no obstacle.
    with h5py.File(project.path, "r+") as f:
        table = f["molecules/table"][:]
        table["curation_label"][5] = int(CurationLabel.REJECT)
        f["molecules/table"][:] = table
    outcome = compose_plot(project.path, OVERLAY, mutant)
    assert outcome.results[0][1][0].n_molecules == 2


def test_a_shared_key_that_a_stale_fit_leaves_out_is_no_obstacle(tmp_path) -> None:
    project, keys = build(tmp_path)
    with h5py.File(project.path, "r+") as f:
        table = f["molecules/table"][:]
        table["molecule_key"][5] = table["molecule_key"][4]
        f["molecules/table"][:] = table
        hashes = f["idealization/second/input_hash"]
        hashes[1] = b"another input"  # the fit of the molecule that shares its key
    [mutant] = layers(project, keys[:5] + keys[4:5])[1:]
    outcome = compose_plot(project.path, OVERLAY, [mutant])
    assert outcome.drawn, outcome.missing
    assert outcome.results[0][1][0].n_molecules == 1
    # With the stale fits, the histogram would read the key.
    outcome = compose_plot(project.path, OVERLAY, [replace(mutant, include_stale=True)])
    assert "1 of its molecules share a key" in outcome.missing


@pytest.mark.parametrize("plot", [DWELL, OVERLAY])
def test_a_layer_that_curation_leaves_empty_stops_the_plot(tmp_path, plot) -> None:
    project, keys = build(tmp_path)
    with h5py.File(project.path, "r+") as f:
        table = f["molecules/table"][:]
        table["curation_label"][:3] = int(CurationLabel.REJECT)
        f["molecules/table"][:] = table
    outcome = compose_plot(project.path, plot, layers(project, keys))
    assert not outcome.drawn
    assert "Layer 'WT' has no molecule that the plot can draw after curation." in outcome.missing
    assert compose_plot(project.path, plot, layers(project, keys), include_rejected=True).drawn
    # The layer that stops the plot comes before what another layer only lacks.
    add_model(project.path, "part", [3, 4], (0.2, 0.7))
    said = compose_plot(project.path, plot, layers(project, keys, "of-mut", "part")).missing
    assert said.index("Layer 'WT'") < said.index("Layer 'Mutant'")


@pytest.fixture(scope="module")
def rejected(tmp_path_factory):
    """The project of ``store`` with each molecule of WT rejected, for tests that only read it."""
    project, keys = build(tmp_path_factory.mktemp("rejected"))
    with h5py.File(project.path, "r+") as f:
        table = f["molecules/table"][:]
        table["curation_label"][:3] = int(CurationLabel.REJECT)
        f["molecules/table"][:] = table
    return project, keys


@pytest.mark.parametrize("plot", [s.id for s in PLOTS if s.needs_model])
def test_one_model_for_all_layers_stops_at_a_rejected_layer_in_the_same_words(
    rejected, plot
) -> None:
    project, keys = rejected
    plain = layers(project, keys, None, None)
    outcome = compose_plot(project.path, plot, plain, model_name="every")
    assert not outcome.drawn
    assert outcome.missing == (
        f"{service.plot_spec(plot).title} cannot be drawn. "
        "Layer 'WT' has no molecule that the plot can draw after curation."
    )
    own = compose_plot(project.path, plot, layers(project, keys, "every", "every"))
    assert own.missing == outcome.missing
    # The other layer alone is drawn, and so is WT with the rejected molecules.
    assert compose_plot(project.path, plot, plain[1:], model_name="every").drawn
    every = compose_plot(project.path, plot, plain, model_name="every", include_rejected=True)
    assert every.drawn, every.missing
    assert [len(entry.molecule_ids) for entry in every.molecules] == [3, 3]


def test_each_layer_that_curation_leaves_empty_is_named(rejected) -> None:
    project, keys = rejected
    first, second = layers(project, keys[:3] + keys[:3], None, None)
    outcome = compose_plot(project.path, DWELL, [first, second], model_name="every")
    assert "Layer 'WT' has no" in outcome.missing and "Layer 'Mutant' has no" in outcome.missing
    # A plot that reads no model is as it was.
    assert compose_plot(project.path, E_PLOT, [first, second]).drawn


def test_a_layer_with_no_molecule_in_its_model_is_not_drawn(store) -> None:
    project, keys = store
    outcome = compose_plot(project.path, DWELL, layers(project, keys, "second", "second"))
    assert not outcome.drawn
    assert "Layer 'WT': 3 of its 3 molecule(s) have no fit in its model 'second'" in outcome.missing


@pytest.mark.parametrize(
    ("models", "states", "said"),
    [
        (("of-mut", None), ((), ()), "'Mutant' has none. Select the layer and choose its"),
        (("of-mut", "gone"), ((), ()), "Layer 'Mutant': "),
        (("of-mut", "second"), ((("state", 2),), (("state", 2),)), "Layer 'Mutant': "),
    ],
)
def test_the_layer_that_cannot_be_drawn_is_named(store, models, states, said) -> None:
    project, keys = store
    outcome = compose_plot(project.path, DWELL, layers(project, keys, *models, states=states))
    assert not outcome.drawn
    assert said in outcome.missing and "'WT'" not in outcome.missing


def test_one_model_for_the_plot_and_one_for_each_layer_are_not_mixed(store) -> None:
    project, keys = store
    with pytest.raises(ValueError, match="one model for all its series, or one for each"):
        compose_plot(project.path, DWELL, layers(project, keys), model_name="every")


def test_a_state_of_the_plot_is_recorded_for_a_layer_that_names_none(store) -> None:
    project, keys = store
    chosen = layers(project, keys, states=((("state", 2),), ()))
    outcome = compose_plot(project.path, DWELL, chosen, states={"state": 1})
    assert [result.state for _, result in outcome.results] == [2, 1]
    assert [dict(fit.states) for fit in outcome.fits] == [{"state": 2}, {"state": 1}]


# --- the words and the records -------------------------------------------------------------------


def test_the_footer_the_provenance_and_the_table_give_the_fit_of_each_layer(
    store, tmp_path
) -> None:
    project, keys = store
    outcome = compose_plot(project.path, DWELL, layers(project, keys, states=((("state", 2),), ())))
    footer = outcome.footer
    assert "State model of each series. WT: of-mut, " in footer
    assert "3 states at apparent E 0.15, 0.50, 0.85" in footer
    assert "2 states at apparent E 0.30, 0.70" in footer
    assert "States of different fits are not the same states." in footer
    written = export_plot(project.path, outcome, tmp_path / "fig", formats=("svg",), data_csv=True)
    record = json.loads(written.provenance_path.read_text(encoding="utf-8"))
    schema = Path(__file__).parents[1] / "docs/reference/tether-provenance-schema.json"
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(record, json.loads(schema.read_text(encoding="utf-8")))
    parameters = record["parameters"]
    assert "model_name" not in parameters
    first, second = (entry["model"] for entry in parameters["series"])
    assert first == {
        "name": "of-mut",
        "type": "vbconhmm",
        "n_states": 3,
        "state_levels": [0.15, 0.5, 0.85],
        "states": {"state": 2},
        "created_utc": "2026-01-02T00:00:00+00:00",
        "molecules": 3,
        "molecules_without_fit": 0,
    }
    assert (second["name"], second["states"], second["molecules_without_fit"]) == (
        "second",
        {"state": 0},
        1,
    )
    tables = [Path(path).read_text(encoding="utf-8") for path in written.data_paths.values()]
    assert any('"name": "of-mut"' in text for text in tables)
    rows = [row for row in csv.reader(tables[0].splitlines()) if row and row[0][0] != "#"]
    assert len(rows) > 2


def test_a_fit_with_states_of_each_trace_or_no_level_is_put_in_words() -> None:
    from tether.analysis.footer import LayerFit

    own = LayerFit("WT", "m", "vbfret", None, (float("nan"),))
    assert own.text() == "m, each trace has its own states"
    assert own.record()["state_levels"] == [None]
    part = LayerFit("WT", "m", "vbconhmm", 2, (0.2, None), n_molecules=1, n_without_fit=1)
    assert part.text() == ("m, 2 states at apparent E 0.20, ?; 1 of 1 molecule have no fit in it")


def test_layers_with_one_fit_share_a_line_and_a_long_name_is_cut_in_it() -> None:
    from tether.analysis.footer import LayerFit, fit_lines

    long = "a-construct-with-a-very-long-name-" + "x" * 60 + "_vbconhmm_K3"
    fits = [LayerFit(label, "m", "vbconhmm", 2, (0.2, 0.8)) for label in ("WT", "WT 2", "WT 3")]
    other = LayerFit("Mutant", long, "vbconhmm", 1, (0.4,))
    first, second = fit_lines([*fits, other])
    assert first == "WT, WT 2, WT 3: m, 2 states at apparent E 0.20, 0.80"
    assert second.startswith("Mutant: a-construct") and "_K3, 1 state at" in second
    assert "…" in second and len(second) < 80
    # Two names that would look the same stay whole, and a layer that lacks fits has its own line.
    lines = fit_lines(
        [other, replace(other, label="B", model_name=long.replace("name-x", "name-y"))]
    )
    assert long in lines[0] and "name-y" in lines[1]
    assert len(fit_lines([fits[0], replace(fits[1], n_molecules=3, n_without_fit=1)])) == 2


# --- which fit is a layer's own ------------------------------------------------------------------


def test_the_proposed_fit_is_the_one_that_records_the_condition(tmp_path) -> None:
    project, keys = build(tmp_path)
    path = project.path
    assert service.condition_fits(path) == {"wt": ["of-mut"], "mut": ["second"]}
    both = [*layers(project, keys, None, None), PlotSeries("all", None)]
    # A layer of two conditions has no fit of its condition.
    proposed = service.layer_proposals(path, both)
    assert [p.model for p in proposed] == ["of-mut", "second", None]
    assert [p.condition_id for p in proposed] == ["wt", "mut", None]
    assert [p.n_conditions for p in proposed] == [1, 1, 2]
    # The newest fit of a condition is proposed; one with the name of a condition is not.
    add_model(path, "wt", range(6), (0.2, 0.8), when="2026-02-01")
    add_model(path, "newer", range(3), (0.2, 0.8), condition="wt", when="2026-01-09")
    assert [p.model for p in service.layer_proposals(path, both)] == ["newer", "second", None]
    with h5py.File(path, "r+") as f:
        del f["idealization/second"]
    assert [p.model for p in service.layer_proposals(path, both)] == ["newer", None, None]


def test_a_layer_of_a_part_of_the_plot_keeps_the_model_of_its_source(store) -> None:
    project, keys = store
    source = layers(project, keys)[0]
    outcome = compose_plot(project.path, DWELL, layers(project, keys))
    region = service.plot_region((0.0, 30.0))
    found = service.region_molecules(project.path, outcome, 0, region)
    assert service.region_layer(project.path, source, found, "part").model == source.model


# --- the composition file ------------------------------------------------------------------------


def _save(project, chosen, path, plot=DWELL, **fields):
    return run(
        SaveCompositionRequest(
            path=str(path),
            project=str(project.path),
            plot=plot,
            series=tuple(series_text(s) for s in chosen),
            **fields,
        )
    )


def test_the_file_keeps_the_model_the_states_and_the_fit_of_each_layer(store, tmp_path) -> None:
    project, keys = store
    chosen = layers(project, keys, states=((("state", 2),), (("state", 1),)))
    path = tmp_path / "own.json"
    _save(project, chosen, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 10
    parameters = data["parameters"]
    assert (parameters["model_name"], parameters["states"], parameters["fit"]) == (None, {}, None)
    series = data["series"] if "series" in data else parameters["series"]
    assert series[0]["model"] == {
        "name": "of-mut",
        "states": {"state": 2},
        "fit": {"n_states": 3, "created_utc": "2026-01-02T00:00:00+00:00"},
    }
    again = read_composition(path)
    assert [s.model.name for s in again.series] == ["of-mut", "second"]
    assert again.to_dict() == data
    # The fit that the application sends is kept, although the project has another one now.
    fit = service.ModelFit(4, "2025-12-31T00:00:00+00:00")
    sent = [chosen[0], PlotSeries("m", chosen[1].selection, model=LayerModel("second", (), fit))]
    _save(project, sent, tmp_path / "sent.json")
    kept = read_composition(tmp_path / "sent.json")
    assert kept.series[1].model.fit == fit
    assert _refit(kept) == (
        f"The file was saved with another fit of model second of layer 'm': {fit.text()}."
    )
    assert _refit(again) is None


def test_a_plot_with_one_model_has_the_file_of_before(store, tmp_path) -> None:
    project, keys = store
    path = tmp_path / "one.json"
    _save(project, layers(project, keys, None, None), path, model="every")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 8
    assert "model" not in json.dumps(data.get("series", data["parameters"].get("series")))
    assert read_composition(path).series[0].model is None


def _changed(data: dict, change) -> dict:
    copy = json.loads(json.dumps(data))
    change(copy, copy["series"] if "series" in copy else copy["parameters"]["series"])
    return copy


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda d, s: s[0].update(model=None), "one model for all series, or one for each"),
        (lambda d, s: d["parameters"].update(model_name="every"), "one model for all series"),
        (lambda d, s: s[0].pop("model"), "'color' and 'model' only"),
        (lambda d, s: s[1].update(model="second"), "'Mutant': its 'model' must be null"),
        (lambda d, s: s[1]["model"].pop("fit"), "'Mutant': its 'model' must be null"),
        (lambda d, s: s[1]["model"].update(name=""), "'name' of its model must be a text"),
        (lambda d, s: s[1]["model"].update(states={"state": "1"}), "an integer"),
        (lambda d, s: s[1]["model"].update(states={"init_state": 1}), "takes no state option"),
        (lambda d, s: s[1]["model"].update(states={"state": -1}), "0 or more"),
        (lambda d, s: d.update(version=9), "'include_stale' and 'color' only"),
    ],
)
def test_a_file_that_mixes_or_breaks_the_models_is_refused(store, tmp_path, change, said) -> None:
    project, keys = store
    path = tmp_path / "own.json"
    _save(project, layers(project, keys), path)
    PlotComposition.from_dict(json.loads(path.read_text(encoding="utf-8")))
    broken = _changed(json.loads(path.read_text(encoding="utf-8")), change)
    with pytest.raises(ValueError, match=said):
        PlotComposition.from_dict(broken)


def test_a_model_for_a_layer_of_a_plot_that_reads_none_is_refused(store, tmp_path) -> None:
    project, keys = store
    with pytest.raises(RequestRefused, match="reads no model"):
        _save(project, layers(project, keys), tmp_path / "e.json", plot=E_PLOT)
    assert not (tmp_path / "e.json").exists()


# --- the commands --------------------------------------------------------------------------------


def test_the_command_draws_the_figure_of_the_window_and_names_each_model(
    store, tmp_path, capsys
) -> None:
    project, keys = store
    chosen = layers(project, keys, states=((("state", 2),), ()))
    _save(project, chosen, tmp_path / "own.json")
    drawn = compose_plot(project.path, DWELL, chosen)
    stamp = "2026-01-05T00:00:00+00:00"
    window = export_plot(
        project.path, drawn, tmp_path / "window", formats=("png",), created_utc=stamp
    )
    request = PlotRequest(composition=str(tmp_path / "own.json"), output=str(tmp_path / "same.png"))
    run_plot(request, created_utc=stamp)
    assert (tmp_path / "same.png").read_bytes() == window.paths["png"].read_bytes()
    out = tmp_path / "command.png"
    assert main(["plot", str(tmp_path / "own.json"), "-o", str(out)]) == 0
    printed, warned = capsys.readouterr()
    assert "model of-mut, 3 states at apparent E 0.15, 0.50, 0.85" in printed
    assert (
        "model second, 2 states at apparent E 0.30, 0.70; 1 of 3 molecules have no fit" in printed
    )
    assert "Layer 'Mutant': 1 of its 3 molecule(s) have no fit in its model 'second'" in warned
    assert main(["open-composition", str(tmp_path / "own.json")]) == 0
    printed = capsys.readouterr().out
    assert "model of-mut, state 2" in printed and "model second" in printed


def test_a_new_fit_is_named_with_its_layer_and_another_project_drops_the_fits(
    tmp_path, capsys
) -> None:
    project, keys = build(tmp_path / "a")
    other, _ = build(tmp_path / "b", name="other.tether")
    wt = service.selection_presets(project.path)["condition"]
    chosen = [PlotSeries(s.name, s, model=LayerModel("every")) for s in wt]
    assert chosen
    _save(project, chosen, tmp_path / "own.json")
    add_model(project.path, "every", range(6), (0.2, 0.5, 0.8), when="2026-03-01")
    argv = ["plot", str(tmp_path / "own.json"), "-o", str(tmp_path / "fig.svg")]
    assert main(argv) == 0
    warned = capsys.readouterr().err
    for series in chosen:
        assert f"another fit of model every of layer {series.label!r}" in warned
    (tmp_path / "out").mkdir()
    result = run(
        PlotRequest(
            composition=str(tmp_path / "own.json"),
            output=str(tmp_path / "out" / "fig.svg"),
            project=str(other.path),
        )
    )
    assert result.refit is None
    assert [s.model for s in result.composition.series] == [LayerModel("every")] * len(chosen)
    assert result.outcome.fits[0].n_states == 2
