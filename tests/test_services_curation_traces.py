# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the curation view reads and draws, below the GUI (#1504).

The application's traces, its overlap view and its trace panel reach the core through
[`tether.services.curation`][]: [`curation_traces`][tether.services.curation.curation_traces],
[`overlap_lookup`][tether.services.curation.overlap_lookup],
[`apparent_fret`][tether.services.curation.apparent_fret] and
[`cross_correlation`][tether.services.curation.cross_correlation]. These tests drive each one
with no Qt; ``tests/test_shell_overlap.py`` and ``tests/test_shell_load_project.py`` drive
them through the window.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")

from _analysis_store import build_store_with_channels  # noqa: E402
from test_shell_overlap import _WINDOW, _build_store  # noqa: E402, PLC2701
from tether.analysis.crosscorr import cross_correlation as core_cross_correlation  # noqa: E402
from tether.fret.efficiency import apparent_fret as core_apparent_fret  # noqa: E402
from tether.io.schema import create_project  # noqa: E402
from tether.services import curation  # noqa: E402


def test_curation_traces_reads_each_row_with_its_windows(tmp_path: Path) -> None:
    rng = np.random.default_rng(3)
    donor = rng.uniform(400.0, 800.0, size=(2, 12))
    acceptor = rng.uniform(200.0, 600.0, size=(2, 12))
    project, keys = build_store_with_channels(tmp_path, donor, acceptor, windows=[(2, 9), (0, 12)])

    traces = curation.curation_traces(project.path)

    assert [t.molecule_key for t in traces] == keys
    calibration = curation.calibration_windows(project.path)
    for i, trace in enumerate(traces):
        assert trace.frame_range == (0, 12)
        np.testing.assert_allclose(trace.donor, donor[i])
        np.testing.assert_allclose(trace.acceptor, acceptor[i])
        assert trace.donor.dtype == np.float64
        assert trace.calibration_window == tuple(int(v) for v in calibration[i])
    assert [t.window for t in traces] == [(2, 9), (0, 12)]


def test_curation_traces_refuses_an_unknown_quantity_and_reads_an_empty_project(
    tmp_path: Path,
) -> None:
    empty = create_project(tmp_path / "empty.tether")
    with pytest.raises(ValueError, match="intensity_quantity must be one of"):
        curation.curation_traces(empty, intensity_quantity="denoised")
    assert curation.curation_traces(empty) == ()


def test_overlap_lookup_uses_the_stored_radius_unless_one_is_given(tmp_path: Path) -> None:
    # Two molecules 8 px apart overlap at the stored radius 5 (8 < 10), not at 3 (8 > 6).
    coords = np.array([[10.0, 10.0], [18.0, 10.0]])
    patches = np.arange(2 * _WINDOW * _WINDOW, dtype="float32").reshape(2, _WINDOW, _WINDOW)
    project, keys = _build_store(tmp_path / "r.tether", coords, patches, disk_radius=5.0)

    stored = curation.overlap_lookup(project.path)(keys[0])
    assert stored is not None
    assert stored.aperture_radius == pytest.approx(5.0)
    assert stored.nn_distance == pytest.approx(8.0)
    assert stored.overlaps is True
    assert stored.nn_molecule_key == keys[1]
    np.testing.assert_array_equal(stored.patch, patches[0])

    given = curation.overlap_lookup(project.path, aperture_radius=3.0)(keys[0])
    assert given is not None
    assert given.overlaps is False
    assert curation.overlap_lookup(project.path)("not-a-key") is None


def test_the_trace_values_are_the_core_functions() -> None:
    rng = np.random.default_rng(5)
    donor = rng.uniform(100.0, 900.0, size=80)
    acceptor = rng.uniform(100.0, 900.0, size=80)

    np.testing.assert_array_equal(
        curation.apparent_fret(donor, acceptor), core_apparent_fret(donor, acceptor)
    )
    ours = curation.cross_correlation(donor, acceptor, max_lag=10)
    theirs = core_cross_correlation(donor, acceptor, max_lag=10)
    np.testing.assert_array_equal(ours.values, theirs.values)
    np.testing.assert_array_equal(ours.lags, theirs.lags)

    donor[3] = np.nan
    with pytest.raises(ValueError):
        curation.cross_correlation(donor, acceptor, max_lag=10)
