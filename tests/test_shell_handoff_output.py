# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The application's **Hand to tMAVEN…** never writes into a file it did not check (#1774).

The shell's hand-off goes through the store-backed seam to
[`tether.project.handoff.hand_off_to_tmaven`][], which writes the SMD beside the output
and publishes it only if the output name still holds what it held when the hand-off
started. These tests drive the loaded shell, not a fake seam.
"""

from __future__ import annotations

import importlib.util

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _loaded(shell, tmp_path):
    from _analysis_store import build_store_with_channels

    rng = np.random.default_rng(1774)
    donor = rng.uniform(400.0, 800.0, size=(3, 12))
    acceptor = rng.uniform(200.0, 600.0, size=(3, 12))
    project, _ = build_store_with_channels(tmp_path, donor, acceptor)
    assert shell.load_project(project.path) is not None
    return project


def test_hand_off_keeps_a_project_placed_at_the_output_during_the_run(
    shell, tmp_path, monkeypatch
) -> None:
    import h5py

    import tether.project.handoff as core
    from tether.io.schema import create_project

    _loaded(shell, tmp_path)
    out = tmp_path / "handoff.hdf5"
    real = core.read_molecules

    def read_then_place(path):
        result = real(path)
        create_project(out)
        return result

    monkeypatch.setattr(core, "read_molecules", read_then_place)

    assert shell.hand_off_to_tmaven(out) is None
    assert "Hand-off failed" in shell.status_message
    assert str(out) in shell.status_message
    with h5py.File(out, "r") as store:
        assert "dataset" not in store


def test_hand_off_refuses_a_project_at_the_output(shell, tmp_path) -> None:
    from tether.io.schema import create_project

    _loaded(shell, tmp_path)
    other = create_project(tmp_path / "other.hdf5")
    held = other.read_bytes()

    assert shell.hand_off_to_tmaven(other) is None
    assert "is a .tether project" in shell.status_message
    assert other.read_bytes() == held


def test_hand_off_still_replaces_an_earlier_export(shell, tmp_path) -> None:
    from tether.idealize.smd import read_smd

    _loaded(shell, tmp_path)
    out = tmp_path / "handoff.hdf5"
    assert shell.hand_off_to_tmaven(out, molecule_keys=None) is not None
    first = read_smd(out).molecule_keys

    manifest = shell.hand_off_to_tmaven(out, molecule_keys=first[:1])
    assert manifest is not None
    assert read_smd(out).molecule_keys == first[:1]
