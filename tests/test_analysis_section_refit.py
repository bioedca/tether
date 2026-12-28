# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Analyze names the model of its plot, and says when that model was fitted again (#2149).

Headless ``pytest-qt`` tests of the page on a real store with two stored models. They check that:

* a line above the figure names the model, its number of states and the time of its fit, also
  for the model that the page chose by itself after a restart;
* a new fit under the same name changes that line, and it gives the fit before;
* a composition records the fit it was drawn with, and the notice names it when the project
  has another one at the time the file is opened;
* a file with the same fit, or of an older format version, opens with no such notice.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime

import numpy as np
import pytest

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

MODEL = "vbconhmm"
OTHER = "ebhmm"
TDP = "population_transition_density"
HISTOGRAM = "population_apparent_e_histogram"
FIRST, SECOND = "2026-12-01T10:15:30+00:00", "2026-12-02T08:05:00+00:00"


def _fit(path, name: str, n_states: int, created: str, *, own_states: bool = False) -> None:
    """Store the model ``name`` of ``n_states`` states over every molecule, as a fit does."""
    from _analysis_store import fresh_input_hashes, read_molecules, to_str
    from tether.project.idealize import write_idealization_model

    table = read_molecules(path)
    keys = [to_str(k) for k in table["molecule_key"]]
    paths = np.array([[(j // (3 + i)) % n_states for j in range(40)] for i in range(len(keys))])
    means = np.linspace(0.2, 0.8, n_states)
    write_idealization_model(
        path,
        model_name=name,
        model_type="vbconhmm",
        nstates=n_states,
        dtype="FRET",
        means=np.full(n_states, np.nan) if own_states else means,
        variances=np.full(n_states, 0.01),
        tmatrix=None,
        norm_tmatrix=None,
        elbo=1.0,
        idealized=means[paths],
        state_paths=paths,
        molecule_keys=keys,
        molecule_ids=[to_str(x) for x in table["molecule_id"]],
        input_hashes=fresh_input_hashes(path),
        intensity_quantity="corrected",
        selected_by="fixed",
        elbo_by_nstates=None,
        app_version="test",
        created_utc=created,
        overwrite=True,
    )


def _local(stamp: str) -> str:
    return datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M %Z")


@pytest.fixture
def store(tmp_path):
    """A four-molecule store with a three-state model."""
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(2149)
    donor, acceptor = (rng.normal(m, 15.0, size=(4, 40)) for m in (600.0, 400.0))
    project, _keys = build_store_with_channels(tmp_path, donor, acceptor, name="refit.tether")
    _fit(project.path, MODEL, 3, FIRST)
    return project.path


@pytest.fixture
def section(qtbot, store):
    """The page on ``store``, with a plot that reads the model."""
    from tether.gui.analysis_section import AnalysisSection

    page = AnalysisSection()
    qtbot.addWidget(page.widget)
    page.set_project(store)
    page.set_plot(TDP)
    yield page
    page.close()


def _parameters(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["parameters"]


def test_the_plot_names_the_model_that_a_restart_chose(section, store, qtbot) -> None:
    from tether.gui.analysis_section import AnalysisSection

    _fit(store, OTHER, 2, SECOND)
    section.set_model(MODEL)
    assert section.model_text == f"Model {MODEL}: 3 states, fit of {_local(FIRST)}."

    page = AnalysisSection()  # the page after a restart, with no composition
    qtbot.addWidget(page.widget)
    try:
        assert page.model_text is None
        page.set_project(store)
        page.set_plot(TDP)
        assert page.outcome.drawn and page.outcome.staleness[0].model_name == OTHER
        assert page.model_text == f"Model {OTHER}: 2 states, fit of {_local(SECOND)}."
        page.set_plot(HISTOGRAM)  # reads no model
        assert page.model_text is None
    finally:
        page.close()


@pytest.mark.parametrize("n_states", [2, 3])
def test_a_new_fit_under_the_same_name_is_said(section, store, n_states) -> None:
    before = f"3 states, fit of {_local(FIRST)}."
    assert section.model_text == f"Model {MODEL}: {before}"
    _fit(store, MODEL, n_states, SECOND)
    section.read_new_fit(MODEL)
    section.refresh()
    now = f"Model {MODEL}: {n_states} states, fit of {_local(SECOND)}."
    assert section.model_text == f"{now} It was fitted again. Before: {before}"
    section.refresh()  # a later draw keeps the sentence
    section.set_plot(HISTOGRAM)
    section.set_plot(TDP)
    assert section.model_text.endswith(before)

    _fit(store, OTHER, 2, SECOND)
    section.set_model(OTHER)
    section.set_model(MODEL)
    assert section.model_text == now


def test_a_new_fit_takes_an_older_line_away(section, store) -> None:
    _fit(store, OTHER, 2, FIRST)
    section.read_new_fit(OTHER)
    section.refresh()
    assert section.model_change_text == f"Plot now uses model {OTHER} (previously {MODEL})."
    _fit(store, OTHER, 3, SECOND)
    section.refresh()
    assert section.model_change_text is None
    assert "It was fitted again. Before: 2 states" in section.model_text


def test_another_project_with_the_model_is_no_new_fit(section, tmp_path) -> None:
    from _analysis_store import build_store_with_model

    paths = np.array([[(j // 4) % 2 for j in range(40)] for _ in range(3)])
    project, _keys = build_store_with_model(
        tmp_path, paths, np.array([0.3, 0.7]), model_name=MODEL, name="second.tether"
    )
    section.set_project(project.path)
    assert section.model_text.startswith(f"Model {MODEL}: 2 states")
    assert "again" not in section.model_text


def test_a_composition_names_its_fit_after_a_new_fit(section, store, tmp_path) -> None:
    out = tmp_path / "three.json"
    assert section.save_composition(out) is not None, section.notice_text
    assert _parameters(out)["fit"] == {"n_states": 3, "created_utc": FIRST}
    section.open_composition(out)
    assert section.notice_text == "Opened three.json."  # the same fit

    _fit(store, MODEL, 2, SECOND)
    section.set_project(store)  # a restart
    assert section.open_composition(out) is not None
    assert section.outcome.drawn
    assert section.notice_text.splitlines() == [
        "Opened three.json.",
        f"The file was saved with another fit of model {MODEL}: 3 states, fit of {_local(FIRST)}.",
    ]
    assert section.model_text == f"Model {MODEL}: 2 states, fit of {_local(SECOND)}."


def test_a_composition_records_the_fit_of_the_figure_on_the_page(section, store, tmp_path) -> None:
    _fit(store, MODEL, 2, SECOND)  # after the draw, such as by the command line
    out = tmp_path / "drawn.json"
    assert section.save_composition(out) is not None, section.notice_text
    assert _parameters(out)["fit"] == {"n_states": 3, "created_utc": FIRST}


def test_a_save_before_the_queued_draw_records_the_fit_of_the_new_model(
    section, store, tmp_path
) -> None:
    _fit(store, OTHER, 2, SECOND)
    section.read_new_fit(OTHER)  # what Idealize now… calls; its draw is still queued
    out = tmp_path / "early.json"
    assert section.save_composition(out) is not None, section.notice_text
    assert _parameters(out)["model_name"] == OTHER
    assert _parameters(out)["fit"] == {"n_states": 2, "created_utc": SECOND}


def test_an_older_file_opens_with_no_word_of_its_fit(section, store, tmp_path) -> None:
    out = tmp_path / "old.json"
    assert section.save_composition(out) is not None, section.notice_text
    data = json.loads(out.read_text(encoding="utf-8"))
    data["version"] = 7
    del data["parameters"]["fit"]
    out.write_text(json.dumps(data), encoding="utf-8")
    _fit(store, MODEL, 2, SECOND)
    section.open_composition(out)
    assert section.notice_text == "Opened old.json."


def test_a_fit_with_states_of_each_trace_gives_no_number(section, store) -> None:
    _fit(store, MODEL, 3, SECOND, own_states=True)
    section.refresh()
    assert section.model_text.startswith(
        f"Model {MODEL}: each trace has its own states, fit of {_local(SECOND)}."
    )
