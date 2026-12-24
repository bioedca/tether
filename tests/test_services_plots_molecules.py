# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Each series of a composed plot records which molecules were read for it (#2121).

The store has one molecule for each way a molecule can stay out of a plot: a stale fit, a
rejection, no condition, and no idealized window in the model. Every other molecule adds to
every plot, so the recorded count must equal the N that the result states. That ties the
record to what each population function read, not to a second reading of the same rules.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest

pytest.importorskip("matplotlib")
h5py = pytest.importorskip("h5py")

from tether.analysis.plot_export import export_figure  # noqa: E402
from tether.analysis.saved_selection import SavedSelection  # noqa: E402
from tether.services.plots import (  # noqa: E402
    EFFICIENCY_PLOTS,
    PLOTS,
    PlotSeries,
    compose_plot,
    plot_spec,
)

MODEL = "vbconhmm"
STALE, REJECTED, NO_CONDITION, NO_WINDOW = 1, 2, 3, 4
N = 8
OVERLAY = "population_model_gaussian_overlay"
PER_CONDITION = "per_condition_apparent_e_histograms"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    """The store of the module docstring: its path, molecule keys and molecule ids."""
    from _analysis_store import build_store_with_model, to_str
    from tether.idealize import NO_STATE

    states = np.array([[(j // (4 + i)) % 2 for j in range(60)] for i in range(N)])
    project, keys = build_store_with_model(
        tmp_path_factory.mktemp("molecules"),
        states,
        np.array([0.2, 0.8]),
        stale=[i == STALE for i in range(N)],
        rejected=[i == REJECTED for i in range(N)],
        model_name=MODEL,
    )
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["condition_id"][NO_CONDITION] = b""
        f["molecules"]["table"][:] = table
        f["idealization"][MODEL]["state_path"][NO_WINDOW] = NO_STATE
        ids = [to_str(m) for m in table["molecule_id"]]
    return project.path, keys, ids


def _left_out(plot_id: str, *, include_stale: bool = False) -> set[int]:
    """The rows of the store that ``plot_id`` does not read."""
    out = {REJECTED}
    if plot_id == PER_CONDITION:
        out.add(NO_CONDITION)
    if plot_spec(plot_id).needs_model:
        if plot_id != OVERLAY:  # its histogram reads traces, fitted or not
            out.add(NO_WINDOW)
        if not include_stale:
            out.add(STALE)
    return out


def _stated_n(result) -> int | None:
    """The N that a result states, or ``None`` for the two that state none."""
    if isinstance(result, tuple):  # the overlay: (histogram, model curves)
        result = result[0]
    if hasattr(result, "molecule_counts"):
        return sum(result.molecule_counts.values())
    return getattr(result, "n_molecules", None)


def _export(outcome, stem) -> list[dict]:
    result = export_figure(
        outcome.figure,
        stem,
        tether_export="plot:test",
        source="exp.tether",
        parameters=outcome.export_parameters(),
        formats=("svg",),
    )
    return json.loads(result.provenance_path.read_text(encoding="utf-8"))["parameters"]["series"]


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_every_plot_records_the_molecules_of_each_series(store, plot_id, tmp_path) -> None:
    path, keys, ids = store
    series = [
        PlotSeries("all", None),
        PlotSeries("half", SavedSelection("half", path, tuple(keys[: N - 2]))),
        PlotSeries("with stale", None, include_stale=True),
    ]
    outcome = compose_plot(path, plot_id, series, model_name=MODEL)
    assert outcome.drawn, outcome.missing
    records = _export(outcome, tmp_path / "figure")
    assert [r["label"] for r in records] == ["all", "half", "with stale"]

    skipped = _left_out(plot_id)
    expected = [
        {ids[i] for i in range(N) if i not in skipped},
        {ids[i] for i in range(N - 2) if i not in skipped},
        {ids[i] for i in range(N) if i not in _left_out(plot_id, include_stale=True)},
    ]
    for record, wanted, (_, result) in zip(records, expected, outcome.results, strict=True):
        identity = record["molecule_identity"]
        assert identity["molecule_ids"] == sorted(wanted)
        assert identity["count"] == len(wanted)
        assert _stated_n(result) in (None, len(wanted))
        text = json.dumps(sorted(wanted), separators=(",", ":"))
        assert identity["sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()
        assert "uncorrected_identity" not in record


def test_rejected_molecules_are_recorded_when_they_are_drawn(store) -> None:
    path, _keys, ids = store
    outcome = compose_plot(
        path, "population_raw_fret_cloud", [PlotSeries("all")], include_rejected=True
    )
    (record,) = outcome.export_parameters()["series"]
    assert record["molecule_identity"]["molecule_ids"] == sorted(ids)


def test_the_identity_tells_two_selections_of_one_size_apart_and_ignores_order(
    store, tmp_path
) -> None:
    path, keys, _ids = store
    chosen = {
        "first": [keys[0], keys[5]],
        "reversed": [keys[5], keys[0]],
        "other": [keys[0], keys[6]],
    }
    identities = {}
    for name, selection in chosen.items():
        outcome = compose_plot(
            path, "population_state_number", [PlotSeries("s", selection)], model_name=MODEL
        )
        (record,) = _export(outcome, tmp_path / name)
        assert record["parameters"]["n_molecules"] == 2
        identities[name] = record["molecule_identity"]
    assert identities["first"] == identities["reversed"]
    assert identities["first"]["count"] == identities["other"]["count"]
    assert identities["first"]["sha256"] != identities["other"]["sha256"]


def test_equal_identities_do_not_mean_the_same_event_contributors(tmp_path) -> None:
    """The identity names the read cohort, not the molecules that make up the plotted N.

    In one fit A has the transition and B is flat. In the other fit it is the reverse. The two
    transition-density plots have the same N, bins and identity, from a different molecule each.
    """
    import shutil

    from _analysis_store import build_store_with_model

    tdp = "population_transition_density"
    moves, flat = [0] * 10 + [1] * 10, [0] * 20
    project, (a, b) = build_store_with_model(
        tmp_path, np.array([moves, flat]), np.array([0.2, 0.8]), model_name=MODEL
    )
    refit = tmp_path / "refit.tether"
    shutil.copy(project.path, refit)
    with h5py.File(refit, "r+") as f:
        f["idealization"][MODEL]["state_path"][...] = np.array([flat, moves])

    def draw(path, selection):
        outcome = compose_plot(path, tdp, [PlotSeries("s", selection)], model_name=MODEL)
        assert outcome.drawn, outcome.missing
        (record,) = outcome.export_parameters()["series"]
        return outcome.results[0][1], record["molecule_identity"]

    (first, first_id), (second, second_id) = draw(project.path, None), draw(refit, None)
    assert first.n_molecules == second.n_molecules == 1
    np.testing.assert_array_equal(first.counts, second.counts)
    assert first_id == second_id
    assert first_id["count"] == 2

    # Each molecule alone shows which one made the transition.
    assert [draw(project.path, [k])[0].n_molecules for k in (a, b)] == [1, 0]
    assert [draw(refit, [k])[0].n_molecules for k in (a, b)] == [0, 1]


@pytest.mark.parametrize("namesake", [0, REJECTED])
def test_a_per_condition_plot_records_an_unconditioned_molecule_it_reads(
    store, namesake, tmp_path
) -> None:
    """The plot selects by ``molecule_key``, which two molecules can share (PRD §7.10).

    A molecule with no condition is then read with its namesake that has one. That is so also
    when curation rejected the namesake, because the condition query reads no curation label.
    """
    import shutil

    path, keys, ids = store
    copy = tmp_path / "shared.tether"
    shutil.copy(path, copy)
    with h5py.File(copy, "r+") as f:
        table = f["molecules"]["table"][:]
        table["molecule_key"][NO_CONDITION] = keys[namesake].encode()
        f["molecules"]["table"][:] = table

    outcome = compose_plot(copy, PER_CONDITION, [PlotSeries("all")])
    assert outcome.drawn, outcome.missing
    (record,) = outcome.export_parameters()["series"]
    read = set(ids) - {ids[REJECTED]}
    assert _stated_n(outcome.results[0][1]) == len(read)
    assert record["molecule_identity"]["molecule_ids"] == sorted(read)


@pytest.mark.parametrize("plot_id", [spec.id for spec in PLOTS])
def test_the_record_is_of_the_read_that_was_drawn_and_not_of_a_later_store(
    store, plot_id, monkeypatch, tmp_path
) -> None:
    """A re-extraction that lands after the compute gives every molecule a new id.

    The figure shows the old traces, so the record must name the old molecules.
    """
    import shutil

    from tether.services import plots

    path, _keys, ids = store
    copy = tmp_path / "live.tether"
    shutil.copy(path, copy)
    finish = plots._name_and_color

    def replaced(*args):
        with h5py.File(copy, "r+") as f:
            table = f["molecules"]["table"][:]
            table["molecule_id"] = [f"new-{i}".encode() for i in range(N)]
            f["molecules"]["table"][:] = table
        finish(*args)

    monkeypatch.setattr(plots, "_name_and_color", replaced)
    outcome = compose_plot(copy, plot_id, [PlotSeries("all")], model_name=MODEL)
    assert outcome.drawn, outcome.missing
    (record,) = outcome.export_parameters()["series"]
    wanted = sorted(ids[i] for i in range(N) if i not in _left_out(plot_id))
    assert record["molecule_identity"]["molecule_ids"] == wanted


@pytest.mark.parametrize("plot_id", sorted(EFFICIENCY_PLOTS))
def test_a_corrected_histogram_records_the_molecules_it_left_out(
    store, plot_id, monkeypatch, tmp_path
) -> None:
    import shutil

    path, _keys, ids = store
    copy = tmp_path / "corrected.tether"
    shutil.copy(path, copy)
    corrected = {0, STALE, NO_CONDITION}
    with h5py.File(copy, "r+") as f:
        table = f["molecules"]["table"][:]
        for i in corrected:
            table["alpha"][i], table["gamma"][i] = 0.05, 1.1
            table["correction_method"][i] = b"corrected"
        f["molecules"]["table"][:] = table
    monkeypatch.setattr("tether.services.plots._corrected_refusal", lambda *_: None)

    outcome = compose_plot(copy, plot_id, [PlotSeries("all")], efficiency="corrected")
    assert outcome.drawn, outcome.missing
    (record,) = _export(outcome, tmp_path / "figure")
    left_out = set(range(N)) - corrected - {REJECTED}
    assert record["molecule_identity"]["molecule_ids"] == sorted(ids[i] for i in corrected)
    assert record["uncorrected_identity"]["molecule_ids"] == sorted(ids[i] for i in left_out)
    histogram = record["parameters"].get("histogram", record["parameters"])
    assert histogram["n_molecules"] == record["molecule_identity"]["count"]
    assert histogram["n_uncorrected"] == record["uncorrected_identity"]["count"]


def test_a_plot_that_is_not_drawn_records_no_molecules(store) -> None:
    path, _keys, _ids = store
    outcome = compose_plot(path, "population_state_number", [PlotSeries("all")], model_name="none")
    assert not outcome.drawn
    assert outcome.molecules == ()
