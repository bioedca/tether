# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The capability records against what live tMAVEN writes for each sidecar key (#938)."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from _sidecar_gate import SIDECAR, requires_sidecar
from tether.analysis.capabilities import model_family
from tether.idealize import run_vbfret

pytestmark = pytest.mark.sidecar

SMD = Path(__file__).parent / "fixtures" / "smd_4mol.hdf5"


@pytest.fixture(params=["vbconhmm", "ebhmm", "vbgmm_vbhmm", "kmeans_vbhmm", "vbfret", "vbgmm"])
def key(request) -> str:
    """One sidecar key of each family. A fixture, because the gate's stand-in takes no argument."""
    return request.param


@requires_sidecar
def test_the_record_is_what_tmaven_writes(tmp_path, key) -> None:
    smd = tmp_path / "in.hdf5"
    shutil.copy(SMD, smd)
    model = run_vbfret(
        smd, sidecar_python=SIDECAR, model_type=key, nstates=2, nrestarts=1, seed=1
    ).model
    family = model_family(key)
    assert model.model_type == family.tmaven_type
    assert (model.tmatrix is not None) is family.transition_output
    # vbFRET keeps the score of each trace, so its model has no one score.
    assert (model.elbo is not None) is (family.score.startswith("ELBO") and key != "vbfret")
    assert np.isfinite(np.asarray(model.variances)).all() == (key != "vbfret")
