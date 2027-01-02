# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Same-seed parity of three model families with standalone tMAVEN (#949, PRD §7.4).

The families are ``kmeans_vbhmm``, ``vbgmm_vbhmm`` and ``vbfret``. For each one, three results on
the same public traces, with the same settings and seed, must agree within
``_tmaven_standalone_child.LIMITS``:

* the committed values in ``tests/reference_data/tmaven_composites_parity.json``;
* the same values made again here by standalone tMAVEN (``tests/_tmaven_standalone_child.py``);
* the fit that Tether makes through its sidecar, as `run_vbfret` returns it.

Agreement shows that Tether passes the data, the settings and the result through unchanged. It
does not show that the model is right, or that two seeds agree. ``tests/test_parity.py`` checks the
committed file and the limits in the base matrix.

The state variances of ``vbgmm_vbhmm`` are **not** compared. tMAVEN divides them by the count of
all frames, and their row waits for the decision on #2186.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import h5py
import numpy as np
import pytest

import _tmaven_standalone_child as standalone
from _sidecar_gate import SIDECAR, requires_sidecar
from tether.idealize import NO_STATE, run_vbfret

pytestmark = pytest.mark.sidecar

REPO = Path(__file__).resolve().parents[1]
REFERENCE = REPO / "tests" / "reference_data" / "tmaven_composites_parity.json"
#: The traces: the RF2-ArfA extract, which ``standalone.SMD`` names too.
SMD = REPO / "tests" / "fixtures" / "rf2_core_wtprensec_smd.hdf5"
#: The model type that Tether stores for each family.
TYPES = {
    "kmeans_vbhmm": "kmeans + vb HMM",
    "vbgmm_vbhmm": "vb GMM + vb HMM",
    "vbfret": "vb HMM_model selection",
}
#: The outputs of a family that are not compared (#2186).
NOT_COMPARED = {"vbgmm_vbhmm": ("variances",)}


@pytest.fixture(scope="module")
def reference() -> dict:
    return json.loads(REFERENCE.read_text(encoding="utf-8"))


def _standalone_fit(family: str, seed: int, out: Path) -> dict:
    """Make the values of one family again with standalone tMAVEN."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(REPO / "src"), env.get("PYTHONPATH")) if p)
    done = subprocess.run(
        [str(SIDECAR), str(Path(standalone.__file__)), str(out), str(seed), family],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert done.returncode == 0 and "TETHER_STANDALONE_CHILD_OK" in done.stdout, (
        f"{done.stdout[-2000:]}\n{done.stderr[-2000:]}"
    )
    return json.loads(out.read_text(encoding="utf-8"))["families"][family]


def _tether_fit(family: str, record: dict, out: Path) -> dict:
    """Fit through Tether's sidecar and return the values in the form of the reference."""
    prefs = dict(record["settings"])
    nstates = prefs.pop("modeler.vbhmm.nstates", 2)  # vbgmm_vbhmm takes its range from prefs
    result = run_vbfret(
        SMD,
        model_type=family,
        nstates=nstates,
        seed=record["seed"],
        prefs=prefs,
        model_out=out,
        timeout=600.0,
    )
    model = result.model
    assert model.model_type == TYPES[family]
    per_trace = model.trace_level if family == "vbfret" else None
    sets = {"all": model} if per_trace is None else {str(i): m for i, m in per_trace.items()}
    with h5py.File(out, "r") as f:
        populations = {
            key: f["model/frac" if key == "all" else f"model/trace_level/{key}/frac"][()]
            for key in sets
        }
    of_traces = [] if per_trace else [t.elbo for t in model.trace_level.values()]
    paths = {}
    for molecule, path in result.state_paths.items():
        means = (model if per_trace is None else per_trace[molecule]).means
        rank = np.argsort(np.argsort(means, kind="stable"))
        paths[str(molecule)] = standalone.run_lengths(rank[path[path != NO_STATE]])
    return {
        "states": {
            key: standalone.states(
                m.means, m.variances, populations[key], m.norm_tmatrix, m.elbo, of_traces
            )
            for key, m in sets.items()
        },
        "paths": paths,
    }


@pytest.fixture(params=TYPES)
def family(request) -> str:
    """One family. A fixture, because the gate's stand-in takes no argument."""
    return request.param


@requires_sidecar
def test_tether_and_standalone_tmaven_agree_at_the_same_seed(
    family, reference, tmp_path, capsys
) -> None:
    record = reference["families"][family]
    fresh = _standalone_fit(family, record["seed"], tmp_path / "fresh.json")
    assert fresh["settings"] == record["settings"]
    tether = _tether_fit(family, record, tmp_path / "tether.hdf5")
    skip = NOT_COMPARED.get(family, ())
    pairs = {
        "standalone tMAVEN now vs the committed values": (record["values"], fresh["values"]),
        "Tether vs standalone tMAVEN now": (fresh["values"], tether),
        "Tether vs the committed values": (record["values"], tether),
    }
    found = {name: standalone.differences(*pair, skip=skip) for name, pair in pairs.items()}
    with capsys.disabled():
        for name, gaps in found.items():
            line = f"[parity] {family}, {name}: {json.dumps(gaps)}"
            print(f"\n{line}", file=sys.stderr, flush=True)
    past = {name: standalone.past_limit(gaps) for name, gaps in found.items()}
    assert not any(past.values()), f"{family}: past the limit: {past}"
