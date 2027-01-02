# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""What each fit can be used for (#938): the records, the routing rule and the mark.

The routing result of every pair of family and output is written out here by hand, from the
rules of PRD §7.4 (diagram G04), so a changed record or rule fails a named pair.
"""

from __future__ import annotations

import json
import re
from collections import UserList
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("matplotlib")

import numpy as np  # noqa: E402

from _analysis_store import build_store_with_model  # noqa: E402
from tether import analysis  # noqa: E402
from tether.analysis import plot_export  # noqa: E402
from tether.analysis.capabilities import (  # noqa: E402
    FAMILIES,
    NO_PARITY_EVIDENCE,
    OUTPUTS,
    capability_table,
    missing_frame_interval,
    missing_requirement,
    model_family,
    parity_mark,
    parity_statement,
)
from tether.analysis.rate_bounds import model_rate_bounds  # noqa: E402
from tether.idealize._sidecar_runner import _DISPATCH  # noqa: E402
from tether.services.plots import PlotSeries, compose_plot  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ALL = ["population", "signal", "dwell", "transition_density", "rates"]
#: The outputs that each stored model type can supply.
AVAILABLE = {
    "vbconhmm": ALL,
    "vbconhmm_modelselection": ALL,
    "vb Consensus HMM": ALL,
    "ebhmm": ALL,
    "ebhmm_modelselection": ALL,
    "eb HMM": ALL,
    "vbgmm_vbhmm": ALL,
    "vb GMM + vb HMM": ALL,
    "kmeans_vbhmm": ALL,
    "kmeans + vb HMM": ALL,
    "vbfret": ALL[:4],
    "vb HMM_model selection": ALL[:4],
    "vbgmm": ALL[:2],
    "vb GMM": ALL[:2],
    "mlgmm": ALL[:2],
    "ml GMM": ALL[:2],
    "kmeans": ALL[:2],
    "threshold": ALL[:2],
    "kmeans_mlhmm": ALL,
    "kmeans + ml HMM": ALL,
    "threshold_vbhmm": ALL[:4],
    "threshold + vb HMM": ALL[:4],
    "threshold_vbconhmm": ALL[:4],
    "threshold + vbConsensus": ALL[:4],
    "mlhmm": ALL[:4],
    "ml HMM": ALL[:4],
}
#: The model types whose fits no committed check compares with a reference. "vb GMM" is a fit
#: of tMAVEN's own loop, which fails the check that the "vbgmm" key passes (ADR-0138).
MARKED = {
    "vb GMM",
    "vbgmm_vbhmm",
    "vb GMM + vb HMM",
    "kmeans_vbhmm",
    "kmeans + vb HMM",
    "vbfret",
    "vb HMM_model selection",
    "mlgmm",
    "ml GMM",
    "kmeans",
    "threshold",
    "kmeans_mlhmm",
    "kmeans + ml HMM",
    "threshold_vbhmm",
    "threshold + vb HMM",
    "threshold_vbconhmm",
    "threshold + vbConsensus",
    "mlhmm",
    "ml HMM",
}
NEEDS = {
    "dwell": "an ordered state path",
    "transition_density": "an ordered state path",
    "rates": "a supported transition output",
}


def test_every_family_the_sidecar_runs_has_one_record() -> None:
    keys = [key for family in FAMILIES for key in family.keys]
    assert sorted(keys) == sorted(_DISPATCH)
    names = [name for family in FAMILIES for name in {*family.keys, family.tmaven_type}]
    assert len(set(names)) == len(names)
    assert set(names) == set(AVAILABLE)


@pytest.mark.parametrize("output", ALL)
@pytest.mark.parametrize("model_type", AVAILABLE)
def test_the_rule_routes_each_pair_of_family_and_output(model_type, output) -> None:
    missing = missing_requirement(model_type, output)
    if output in AVAILABLE[model_type]:
        assert missing is None
    else:
        assert NEEDS[output] in missing
        assert repr(model_type) in missing


@pytest.mark.parametrize("output", ALL)
def test_with_no_fit_only_the_population_and_signal_plots_are_available(output) -> None:
    missing = missing_requirement(None, output)
    if output in ("population", "signal"):
        assert missing is None
    else:
        assert NEEDS[output] in missing


def test_a_type_with_no_record_is_not_refused_but_has_the_mark() -> None:
    assert model_family("hierarchical HMM") is None
    assert [missing_requirement("hierarchical HMM", output) for output in OUTPUTS] == [None] * 5
    assert parity_mark("hierarchical HMM") == NO_PARITY_EVIDENCE


def test_an_unknown_output_is_an_error() -> None:
    with pytest.raises(KeyError):
        missing_requirement("vbconhmm", "lifetime")


def test_only_a_verified_frame_interval_of_each_series_permits_rates_per_second() -> None:
    assert missing_frame_interval({"a": 0.1, "b": 0.1}) is None
    need = "a rate in s⁻¹ needs a verified frame interval, and "
    assert missing_frame_interval({"a": 0.1, "b": None}) == f"{need}'b' has none"
    assert missing_frame_interval({"a": None, "b": None}) == f"{need}'a', 'b' have none"
    assert missing_frame_interval({}) == f"{need}there is none"


@pytest.mark.parametrize("model_type", AVAILABLE)
def test_the_mark_is_on_each_model_type_with_no_parity_check(model_type) -> None:
    marked = model_type in MARKED
    assert parity_mark(model_type) == (NO_PARITY_EVIDENCE if marked else None)
    assert (parity_statement(model_type) == NO_PARITY_EVIDENCE) is marked


def test_each_cited_check_is_committed() -> None:
    cited = [family.parity_evidence for family in FAMILIES if family.parity_evidence]
    assert len(cited) == 3
    for evidence in cited:
        records = re.findall(r"ADR-(\d{4})", evidence)
        assert records
        for number in records:
            assert list((ROOT / "docs" / "adr").glob(f"{number}-*.md"))
        frozen = re.match(r"(schema/\S+) \$\.(\S+)", evidence)
        if frozen:
            data = json.loads((ROOT / frozen[1]).read_text(encoding="utf-8"))
            for part in frozen[2].split("."):
                data = data[part]
            assert data["state_mean_abs_delta_max"] > 0


def test_the_reference_page_has_the_table_that_the_code_makes() -> None:
    page = (ROOT / "docs" / "reference" / "exports.md").read_text(encoding="utf-8")
    assert capability_table() in page, f"put this table on the page:\n{capability_table()}"


# --------------------------------------------------------------- the outputs of a stored fit


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    """One four-molecule, two-state store for each model type that the tests below draw."""
    states = np.array([[(j // (4 + i)) % 2 for j in range(40)] for i in range(4)])
    base = tmp_path_factory.mktemp("capabilities")
    return {
        name: build_store_with_model(
            base, states, np.array([0.2, 0.8]), model_name=name, name=f"{name}.tether"
        )[0].path
        for name in ("vbconhmm", "vbgmm_vbhmm", "vbgmm")
    }


#: The population functions that read an ordered state path, and their other arguments.
PATH_FUNCTIONS = {
    "population_dwell_times": (),
    "population_transition_density": (),
    "population_transition_prob_histogram": (0, 1),
    "population_transition_sync_histogram2d": (),
}


@pytest.mark.parametrize("name", PATH_FUNCTIONS)
def test_a_mixture_is_refused_each_output_that_reads_a_state_path(stores, name) -> None:
    with pytest.raises(ValueError, match="model 'vbgmm': .* needs an ordered state path"):
        getattr(analysis, name)(stores["vbgmm"], "vbgmm", *PATH_FUNCTIONS[name])
    outcome = compose_plot(stores["vbgmm"], name, [PlotSeries("All")], model_name="vbgmm")
    assert outcome.figure is None
    assert "needs an ordered state path" in outcome.missing


def test_a_mixture_is_refused_a_rate(stores) -> None:
    with pytest.raises(ValueError, match="needs a supported transition output"):
        model_rate_bounds(stores["vbgmm"], "vbgmm", dt=0.1)


def test_a_mixture_still_draws_its_populations(stores) -> None:
    for name in ("population_model_gaussian_overlay", "population_state_number"):
        assert compose_plot(stores["vbgmm"], name, [PlotSeries("All")], model_name="vbgmm").drawn


def _tables(result) -> dict[str, dict[str, str]]:
    """The ``# key: value`` header of each data table that an export wrote."""
    headers = {}
    for name, path in result.data_paths.items():
        lines = [x for x in path.read_text(encoding="utf-8").splitlines() if x.startswith("# ")]
        headers[name] = dict(line[2:].split(": ", 1) for line in lines)
    return headers


@pytest.mark.parametrize(
    "plot_id", [*PATH_FUNCTIONS, "population_model_gaussian_overlay", "population_state_number"]
)
@pytest.mark.parametrize("model_type", ["vbconhmm", "vbgmm_vbhmm"])
def test_each_table_and_the_provenance_file_show_the_parity_evidence(
    stores, tmp_path, model_type, plot_id
) -> None:
    outcome = compose_plot(stores[model_type], plot_id, [PlotSeries("All")], model_name=model_type)
    result = plot_export.export_figure(
        outcome.figure,
        tmp_path / "plot",
        tether_export="plot:t",
        source="exp.tether",
        parameters=outcome.export_parameters(),
        formats=("svg",),
        data_csv=True,
    )
    expected = {model_type: parity_statement(model_type)}
    assert (expected[model_type] == NO_PARITY_EVIDENCE) == (model_type == "vbgmm_vbhmm")
    sidecar = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert sidecar["parameters"]["parity_evidence"] == expected
    jsonschema = pytest.importorskip("jsonschema")
    schema = ROOT / "docs" / "reference" / "tether-provenance-schema.json"
    jsonschema.validate(sidecar, json.loads(schema.read_text(encoding="utf-8")))
    for header in _tables(result).values():
        assert json.loads(header["parity_evidence"]) == expected


def _export(figure, stem, **parameters):
    return plot_export.export_figure(
        figure,
        stem,
        tether_export="plot:t",
        source="exp.tether",
        parameters=parameters,
        formats=("svg",),
        data_csv=True,
    )


def test_a_bare_or_smoothed_result_and_two_fits_on_one_figure_are_marked(stores, tmp_path) -> None:
    tdps = {
        name: analysis.population_transition_density(stores[name], name)
        for name in ("vbconhmm", "vbgmm_vbhmm")
    }
    smoothed = analysis.smooth_transition_density(tdps["vbgmm_vbhmm"], interp_res=20)
    for k, drawn in enumerate((tdps["vbgmm_vbhmm"], smoothed)):
        result = _export(plot_export.render_transition_density(drawn), tmp_path / str(k))
        shown = json.loads(_tables(result)["data"]["parity_evidence"])
        assert shown == {"vbgmm_vbhmm": NO_PARITY_EVIDENCE}
    # A renderer takes any sequence of series, not only a list or a tuple.
    for k, series in enumerate((list(tdps.items()), UserList(tdps.items()))):
        both = _export(plot_export.render_transition_density(series), tmp_path / f"both{k}")
        assert json.loads(_tables(both)["data"]["parity_evidence"]) == {
            name: parity_statement(name) for name in tdps
        }


def test_a_figure_from_no_fit_names_no_parity_evidence(stores, tmp_path) -> None:
    histogram = analysis.population_apparent_e_histogram(stores["vbgmm"])
    result = _export(plot_export.render_histogram1d(histogram), tmp_path / "a1")
    sidecar = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    assert "parity_evidence" not in sidecar["parameters"]
    assert "parity_evidence" not in _tables(result)["data"]


def test_a_figure_from_no_fit_refuses_a_parity_claim(stores, tmp_path) -> None:
    figure = plot_export.render_histogram1d(
        analysis.population_apparent_e_histogram(stores["vbgmm"])
    )
    with pytest.raises(ValueError, match="parity_evidence"):
        _export(figure, tmp_path / "a1", parity_evidence={"vbconhmm": "checked"})
    assert not list(tmp_path.iterdir())


def test_a_caller_cannot_contradict_the_parity_evidence(stores, tmp_path) -> None:
    figure = plot_export.render_state_number(
        analysis.population_state_number(stores["vbgmm_vbhmm"], "vbgmm_vbhmm")
    )
    with pytest.raises(ValueError, match="parity_evidence"):
        _export(figure, tmp_path / "c1", parity_evidence={"vbgmm_vbhmm": "checked"})
    assert not list(tmp_path.iterdir())
