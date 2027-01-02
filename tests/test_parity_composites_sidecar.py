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
does not show that the model is right, or that two seeds agree.

The state variances of ``vbgmm_vbhmm`` are **not** compared. tMAVEN divides them by the count of
all frames, and their row waits for the decision on #2186.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from copy import deepcopy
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
    paths = {}
    for molecule, path in result.state_paths.items():
        means = (model if per_trace is None else per_trace[molecule]).means
        rank = np.argsort(np.argsort(means, kind="stable"))
        paths[str(molecule)] = standalone.run_lengths(rank[path[path != NO_STATE]])
    return {
        "states": {
            key: standalone.states(
                m.means, m.variances, populations[key], m.norm_tmatrix, m.elbo
            )
            for key, m in sets.items()
        },
        "paths": paths,
    }


@requires_sidecar
@pytest.mark.parametrize("family", TYPES)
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


def test_the_reference_names_the_committed_inputs_and_the_pinned_tmaven(reference) -> None:
    assert list(reference["families"]) == list(TYPES)
    assert REPO / reference["input"]["path"] == SMD
    for made_from in (reference["input"], reference["lock"]):
        content = (REPO / made_from["path"]).read_bytes()
        assert hashlib.sha256(content).hexdigest() == made_from["sha256"], made_from["path"]
    workflow = (REPO / ".github" / "workflows" / "sidecar.yml").read_text(encoding="utf-8")
    pin = workflow.split("tmaven.git@", 1)[1].split('"', 1)[0]
    assert len(pin) >= 7
    assert reference["tmaven_commit"].startswith(pin)
    for family, record in reference["families"].items():
        assert record["settings"] == standalone.FAMILIES[family][1]
        assert len({row["seed"] for row in record["seed_spread"]}) >= 5
        assert record["seed_spread"][0]["seed"] == record["seed"]


@pytest.mark.parametrize("output", [*standalone.LIMITS, "state_counts", "frames"])
def test_a_change_past_the_limit_of_one_output_is_found(reference, output) -> None:
    """Each output is moved to just past its limit, and only its own limit reports it."""
    values = reference["families"]["vbfret"]["values"]
    changed = deepcopy(values)
    trace = next(k for k, s in values["states"].items() if len(s["means"]) == 2)
    state = changed["states"][trace]
    if output == "frames":
        runs = changed["paths"][trace].split()
        first, length = runs[0].split("*")
        runs[0] = f"{1 - int(first)}*1 {first}*{int(length) - 1}"
        changed["paths"][trace] = " ".join(runs)
    elif output == "state_counts":
        state["means"].append(2.0)
    else:
        kind, limit = standalone.LIMITS[output]
        move = 1.01 * limit
        if output == "score":
            state[output] *= 1 + move
        elif output == "transition_matrix":
            state[output][0][0] += move
        else:
            state[output][0] += move * (state[output][0] if kind == "relative" else 1)
    assert standalone.past_limit(standalone.differences(values, values)) == {}
    past = standalone.past_limit(standalone.differences(values, changed))
    assert output in past
    if output != "state_counts":  # a set with another count has no output to compare
        assert set(past) == {output}
