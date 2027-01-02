# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""By what count the pinned tMAVEN divides the state variances of a ``vbgmm_vbhmm`` fit (#2682).

This module records what tMAVEN does. It does not say that the value is right. #2186 holds the
report and the decision, and a change that corrects the value edits this module.

The key ``vbgmm_vbhmm`` is fitted through Tether's runner on two trace sets. For each state the
stored variance is compared with the sum of the squared differences between the data and the
state mean, divided two ways: by the count of all fitted frames, and by the count of the frames
of the state.

The state of a frame is the one that tMAVEN gave it when it added the squares: the state with the
largest responsibility (``result.r``) in the mixture fit. The model file does not keep it, so the
child reads it inside the fit, just before tMAVEN overwrites it. The stored state path is a second
assignment, and it puts some frames between two close states in the other one. The first version
of this module used the path, and two states of the RF2-core set then missed the rule (1.8 % and
1.9 %, against 0.1 %).

The rule was written before the first fit, and no limit changes after it:

* A state agrees with a division when the relative difference is at most `AGREES`.
* Only a state with less than `LARGEST_SHARE` of the frames counts, because the two divisions
  are close to each other for the rest.

tMAVEN replaces a frame outside its clip range with a random value, which the comparison cannot
know. So no frame of either set is outside that range, and the test checks this before the fit.
The measured table is in ``docs/validation.md``.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pytest

from _sidecar_gate import SIDECAR, requires_sidecar
from tether.idealize import _sidecar_runner, read_model, read_smd, states_from_idealized, write_smd
from tether.idealize.smd import DEFAULT_GROUP

pytestmark = pytest.mark.sidecar

SMD = Path(__file__).parent / "fixtures" / "rf2_core_wtprensec_smd.hdf5"
SMD_SHA256 = "caef96af49c02a2c16729c5ddf32dcf8cb221e4d2c76841c9c9e08818da17926"
#: Of the acceptor counts of `_simulated`, as little-endian 64-bit integers.
SIMULATED_SHA256 = "9134a8347ce46242427536dbcd65345045a345697876c9383cddead76bf0e2b4"

AGREES = 1e-3
LARGEST_SHARE = 0.9

SEED = 1
NSTATES = 3
NRESTARTS = 2
CLIP = (-1.0, 2.0)
#: The clip settings are tMAVEN's defaults. The runner reads each one back, so the range that
#: the test checks is the range of the fit. Without ``nstates_min`` the key tries 1 to 6 states.
PREFS = {
    "modeler.clip": True,
    "modeler.clip_min": CLIP[0],
    "modeler.clip_max": CLIP[1],
    "modeler.vbhmm.nstates_min": NSTATES,
    "modeler.vbhmm.nstates_max": NSTATES,
}

#: Run by the sidecar interpreter: RUNNER SMD GROUP MODEL STATES, then the settings as JSON. It
#: calls the runner that Tether calls, and saves the state of each frame.
_CHILD = """
import importlib.util, json, sys
import numpy as np
runner_path, smd, group, model, states, settings = sys.argv[1:]
spec = importlib.util.spec_from_file_location("runner", runner_path)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
from tmaven.controllers.modeler.modeler import controller_modeler
overwrite = controller_modeler.recast_rs

def recast_rs(self, result):
    np.save(states, result.r.argmax(axis=1))
    overwrite(self, result)

controller_modeler.recast_rs = recast_rs
runner.run(smd, group, "vbgmm_vbhmm", model_out=model, **json.loads(settings))
"""

#: The simulated set: a three-state chain with Gaussian noise, and a rare third state.
TRUE_MEANS = np.array([0.2, 0.5, 0.8])
TRUE_VARIANCES = np.array([0.05, 0.08, 0.06]) ** 2
POPULATIONS = np.array([0.6, 0.3, 0.1])
SWITCH = 0.05
SIMULATION_SEED = 2682
N_TRACES, N_FRAMES = 60, 300
#: Donor plus acceptor of each simulated frame. Whole counts make the input exact to check.
TOTAL = 10_000


class TraceSet(NamedTuple):
    raw: np.ndarray
    pre: np.ndarray
    post: np.ndarray


def _fret(traces: TraceSet) -> list[np.ndarray]:
    """The FRET of the fitted frames of each trace, as tMAVEN's ``calc_relative`` gives it."""
    fret = traces.raw[..., 1] / (traces.raw.sum(axis=2) + 1e-300)
    return [row[a:b] for row, a, b in zip(fret, traces.pre, traces.post, strict=True)]


def _inside_the_clip_range(fret: np.ndarray) -> bool:
    return bool(np.all((fret >= CLIP[0]) & (fret <= CLIP[1])))


def _measured() -> TraceSet:
    """The public RF2-core traces with no fitted frame outside the clip range."""
    assert hashlib.sha256(SMD.read_bytes()).hexdigest() == SMD_SHA256
    smd = read_smd(SMD)
    traces = TraceSet(smd.raw, smd.pre_list, smd.post_list)
    kept = np.array([_inside_the_clip_range(fret) for fret in _fret(traces)])
    assert (kept.size, kept.sum()) == (204, 201)
    return TraceSet(*(values[kept] for values in traces))


def _simulated() -> TraceSet:
    """A Markov chain that keeps its state, or draws one from `POPULATIONS`, at each frame."""
    rng = np.random.Generator(np.random.PCG64(SIMULATION_SEED))
    drawn = np.searchsorted(np.cumsum(POPULATIONS)[:-1], rng.random((N_TRACES, N_FRAMES)))
    switches = rng.random((N_TRACES, N_FRAMES)) < SWITCH
    switches[:, 0] = True
    last_switch = np.maximum.accumulate(np.where(switches, np.arange(N_FRAMES), 0), axis=1)
    states = np.take_along_axis(drawn, last_switch, axis=1)
    noise = rng.standard_normal(states.shape) * np.sqrt(TRUE_VARIANCES)[states]
    acceptor = np.rint((TRUE_MEANS[states] + noise) * TOTAL).astype("<i8")
    assert hashlib.sha256(acceptor.tobytes()).hexdigest() == SIMULATED_SHA256
    raw = np.stack([TOTAL - acceptor, acceptor], axis=2).astype("float64")
    return TraceSet(raw, np.zeros(N_TRACES, "int64"), np.full(N_TRACES, N_FRAMES))


@pytest.fixture(params=[_measured, _simulated], ids=["rf2-core", "simulated"])
def traces(request: pytest.FixtureRequest) -> TraceSet:
    return request.param()


@requires_sidecar
def test_each_state_variance_is_divided_by_the_count_of_all_frames(
    traces: TraceSet, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Record what tMAVEN does, not what is right: #2186 decides on the value."""
    fret = _fret(traces)
    assert all(_inside_the_clip_range(values) for values in fret)

    smd = write_smd(tmp_path / "in.hdf5", traces.raw, pre_list=traces.pre, post_list=traces.post)
    out, states = tmp_path / "model.hdf5", tmp_path / "states.npy"
    settings = {"nstates": NSTATES, "nrestarts": NRESTARTS, "seed": SEED, "prefs": PREFS}
    argv = [_sidecar_runner.__file__, smd, DEFAULT_GROUP, out, states, json.dumps(settings)]
    command = [str(SIDECAR), "-c", _CHILD, *map(str, argv)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    model, state_of = read_model(out), np.load(states)
    assert (model.model_type, model.nstates) == ("vb GMM + vb HMM", NSTATES)
    assert model.ran.tolist() == list(range(len(fret)))

    values = np.concatenate(fret)
    assert state_of.shape == values.shape
    path = states_from_idealized(model.idealized, model.means)
    report, by_all, by_own = [], [], []
    for state in np.argsort(model.means):
        squares = (values[state_of == state] - model.means[state]) ** 2
        if not squares.size:
            continue
        stored = model.variances[state]
        over_all, over_own = squares.sum() / values.size, squares.mean()
        report.append(
            f"[vbgmm_vbhmm variance] mean {model.means[state]:.4f}, frames {squares.size} of "
            f"{values.size} ({np.sum(path == state)} on the stored path): stored {stored:.6g}, "
            f"squares / all frames {over_all:.6g}, squares / frames of the state {over_own:.6g}"
        )
        if squares.size < LARGEST_SHARE * values.size:
            by_all.append(abs(stored / over_all - 1) <= AGREES)
            by_own.append(abs(stored / over_own - 1) <= AGREES)
    with capsys.disabled():
        print("", *report, sep="\n", file=sys.stderr, flush=True)

    assert len(by_all) >= 2, "too few states count under the rule"
    assert all(by_all), "\n".join(report)
    assert not any(by_own), "\n".join(report)
