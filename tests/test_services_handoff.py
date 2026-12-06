# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The standalone-tMAVEN hand-off through [`tether.services.handoff`][], below the GUI (#1504).

``tests/test_handoff.py`` covers what the core writes and refuses; ``tests/test_shell.py``
drives the application's **Hand-off** menu. These tests pin the service between them: a
real outbound SMD read back as a return leg, and the two routes of the write.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")

from _analysis_store import build_store_with_channels  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.services import handoff  # noqa: E402


def test_a_handed_off_smd_reads_back_as_an_unchanged_return_leg(tmp_path: Path) -> None:
    rng = np.random.default_rng(7)
    donor = rng.uniform(400.0, 800.0, size=(3, 12))
    acceptor = rng.uniform(200.0, 600.0, size=(3, 12))
    project, keys = build_store_with_channels(tmp_path, donor, acceptor)
    smd = tmp_path / "out.hdf5"

    manifest = handoff.hand_off(project.path, keys[:2], out_path=smd)
    assert Path(manifest.path) == smd
    assert list(manifest.molecule_keys) == keys[:2]

    report = handoff.preview_return_leg(project.path, smd)
    assert [m.molecule_key for m in report.matched] == keys[:2]
    assert report.unmatched_returned == []

    applied = handoff.apply_return_leg(project.path, smd)  # nothing accepted, nothing written
    assert applied.windows_applied == [] and applied.classes_applied == []


def test_apply_writes_through_a_held_project_handle(tmp_path: Path, monkeypatch) -> None:
    from tether.io.schema import create_project

    project = Project(create_project(tmp_path / "p.tether"))
    seen: dict = {}

    def recording(self, smd_path, **kwargs):
        seen["self"], seen["smd"], seen["kwargs"] = self, smd_path, kwargs
        return "applied"

    monkeypatch.setattr(Project, "apply_reconcile", recording)
    result = handoff.apply_return_leg(
        project, "ret.hdf5", accept_windows=("id-a",), import_idealization=True
    )

    assert result == "applied"
    assert seen["self"] is project and seen["smd"] == "ret.hdf5"
    assert seen["kwargs"]["require_held_lock"] is True
    assert seen["kwargs"]["accept_windows"] == ("id-a",)
    assert seen["kwargs"]["import_idealization"] is True
    assert seen["kwargs"]["overwrite"] is False
