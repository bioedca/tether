# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A corrected-E histogram names its quantity on the figure, its data and its provenance (#362).

The axis label, the legend, the data table's unit and the export's provenance all say which
FRET efficiency a histogram pooled, and how many molecules a corrected histogram left out for
want of a valid correction. Histograms of the two efficiencies never share an axis.
"""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("matplotlib")

from tether.analysis import plot_export as pe  # noqa: E402
from tether.analysis.histogram import apparent_e_histogram, model_gaussian_overlay  # noqa: E402
from tether.analysis.plot_data import PlottedData, data_tables  # noqa: E402

PINNED = "2026-12-07T00:00:00Z"


def _hist(efficiency: str = "apparent", n_uncorrected: int = 0):
    rng = np.random.default_rng(5)
    base = apparent_e_histogram(rng.uniform(0.0, 1.0, 400))
    return replace(base, n_molecules=8, efficiency=efficiency, n_uncorrected=n_uncorrected)


def test_a_corrected_histogram_labels_its_axis_and_notes_what_it_left_out() -> None:
    fig = pe.render_histogram1d(_hist("corrected", n_uncorrected=3))
    (ax,) = fig.axes
    assert ax.get_xlabel() == "Corrected FRET efficiency $E$"
    texts = [t.get_text() for t in ax.texts]
    assert "3 molecules without a valid correction left out" in texts


def test_an_apparent_histogram_keeps_its_label_and_shows_no_note() -> None:
    fig = pe.render_histogram1d(_hist())
    (ax,) = fig.axes
    assert ax.get_xlabel() == "Apparent FRET efficiency $E$"
    assert not any("without a valid correction" in t.get_text() for t in ax.texts)


def test_one_molecule_left_out_is_singular() -> None:
    fig = pe.render_histogram1d(_hist("corrected", n_uncorrected=1))
    assert "1 molecule without a valid correction left out" in [
        t.get_text() for t in fig.axes[0].texts
    ]


def test_overlaid_corrected_series_name_the_molecules_left_out_in_the_legend() -> None:
    fig = pe.render_histogram1d([("WT", _hist("corrected", 2)), ("mutant", _hist("corrected", 0))])
    (ax,) = fig.axes
    assert ax.get_xlabel() == "Corrected FRET efficiency $E$"
    legend = [t.get_text() for t in ax.get_legend().get_texts()]
    assert any(t.startswith("WT") and "2 molecules without a valid correction" in t for t in legend)
    assert any(t.startswith("mutant") and "without a valid correction" not in t for t in legend)


def test_series_of_the_two_efficiencies_are_refused_with_the_reason() -> None:
    with pytest.raises(ValueError, match="FRET efficiency"):
        pe.render_histogram1d([("apparent", _hist()), ("corrected", _hist("corrected"))])


def test_the_provenance_and_the_data_table_name_the_efficiency(tmp_path) -> None:
    hist = _hist("corrected", n_uncorrected=2)
    # The Analyze page draws a one-series sequence, whose record carries its parameters.
    fig = pe.render_histogram1d([("all", hist)])
    result = pe.export_figure(
        fig, tmp_path / "h", tether_export="plot:h", source="s", parameters={}, created_utc=PINNED
    )
    sidecar = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    (record,) = sidecar["parameters"]["series"]
    assert record["parameters"]["efficiency"] == "corrected"
    assert record["parameters"]["n_uncorrected"] == 2

    (table,) = data_tables(PlottedData("render_histogram1d", hist, {}))
    units = dict(zip(table.columns, table.units, strict=True))
    assert units["bin_left"] == "dimensionless (corrected FRET efficiency E)"
    (apparent,) = data_tables(PlottedData("render_histogram1d", _hist(), {}))
    assert "apparent" in dict(zip(apparent.columns, apparent.units, strict=True))["bin_left"]


def _model():
    return model_gaussian_overlay(np.array([0.3, 0.7]), np.full(2, 0.01), np.full(2, 0.5))


@pytest.mark.parametrize(
    ("hist", "overlay"),
    [
        pytest.param(_hist("corrected"), _model(), id="bare"),
        pytest.param([("all", _hist("corrected"))], [_model()], id="one-series"),
        pytest.param(
            [("WT", _hist("corrected")), ("mutant", _hist("corrected"))],
            [None, _model()],
            id="several-series",
        ),
    ],
)
def test_a_model_overlay_is_refused_on_a_corrected_histogram(hist, overlay) -> None:
    # The model's states were fitted on apparent E: on a corrected axis they would mix the two.
    with pytest.raises(ValueError, match="fitted on apparent E"):
        pe.render_histogram1d(hist, overlay=overlay)


def test_an_apparent_histogram_keeps_its_overlay_and_a_corrected_one_draws_without() -> None:
    assert pe.render_histogram1d(_hist(), overlay=_model()).axes[0].get_lines()
    pe.render_histogram1d([("WT", _hist("corrected")), ("mutant", _hist("corrected"))])
