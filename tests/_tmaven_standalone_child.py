# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Standalone tMAVEN fits: the reference values of the same-seed parity tests (#949).

Runs under ``$TETHER_SIDECAR_PYTHON`` only, with Tether's ``src`` on ``PYTHONPATH``, from the root
of the repository::

    python tests/_tmaven_standalone_child.py OUT.json SEEDS FAMILY [FAMILY ...]

It loads the public trace set `SMD` with tMAVEN's own loader, runs tMAVEN's own function of each
family with the settings in `FAMILIES`, and reads the results from tMAVEN's objects in memory. It
holds no model code of Tether, and it does not use Tether's runner, its writer or its reader.
One thing comes from Tether: ``seed_random_streams``, because "the same seed" means the same
random numbers on both sides (ADR-0075).

``SEEDS`` is a comma-separated list. The values of the first seed are written in full. Each other
seed gets a summary under ``seed_spread``, which is reported and is not a limit.

`LIMITS` and `differences` are here so that each test module that reads such a file compares it in
one way. They need only NumPy.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

import numpy as np

REPO = Path(__file__).resolve().parents[1]
#: The RF2-ArfA traces of the tMAVEN authors (Zenodo 10.5281/zenodo.17246323, CC-BY-4.0).
SMD = "tests/fixtures/rf2_core_wtprensec_smd.hdf5"
LOCK = "sidecar/conda-lock.yml"

#: The limits, written before the first run. The state mean (FRET), the relative score, the state
#: counts and the state paths are card ``b6-reference-values``; the others are the text of #949.
#: ``relative`` limits divide by the reference value. Counts and paths must be equal. A family
#: with shared states also has the score of the VB-HMM of each trace; their sum is the score that
#: a model scan shows for ``kmeans_vbhmm``, and it has the limit of a score.
LIMITS = {
    "means": ("absolute", 1e-6),
    "score": ("relative", 1e-6),
    "trace_score_sum": ("relative", 1e-6),
    "variances": ("relative", 1e-6),
    "populations": ("absolute", 1e-6),
    "transition_matrix": ("absolute", 1e-6),
}

#: Settings of every family. They differ from tMAVEN's defaults, so that a setting which did not
#: reach the fit would change it.
_COMMON = {
    "modeler.nrestarts": 3,
    "modeler.maxiters": 200,
    "modeler.converge": 1e-9,
    "modeler.clip_min": -0.5,
    "modeler.clip_max": 1.5,
    "modeler.vbhmm.prior.beta": 0.5,
}
#: The tMAVEN function and the settings of each family. ``vbfret`` has no function in tMAVEN's
#: menu (ADR-0110), so `_fit` calls the step ``tracelevel_vbhmm_modelselection`` for it.
FAMILIES = {
    "kmeans_vbhmm": ("run_kmeans_vbhmm", {**_COMMON, "modeler.vbhmm.nstates": 3}),
    "vbgmm_vbhmm": (
        "run_vbgmm_vbhmm_modelselection",
        {
            **_COMMON,
            "modeler.vbhmm.nstates_min": 2,
            "modeler.vbhmm.nstates_max": 3,
            "modeler.vbgmm.prior.beta": 0.5,
        },
    ),
    "vbfret": (None, {**_COMMON, "modeler.vbhmm.nstates": 3}),
}


def run_lengths(path) -> str:
    """Return a state path as ``state*frames`` runs, such as ``"0*12 1*3"``."""
    path = np.asarray(path, dtype="int64")
    starts = np.flatnonzero(np.r_[True, path[1:] != path[:-1]])
    lengths = np.diff(np.r_[starts, path.size])
    return " ".join(f"{path[s]}*{n}" for s, n in zip(starts, lengths))  # noqa: B905 - same size


def states(means, variances, populations, transition_matrix, score, trace_scores=()) -> dict:
    """Return the outputs of one set of states, from the lowest mean to the highest."""
    means = np.asarray(means, dtype="float64")
    order = np.argsort(means, kind="stable")
    return {
        "means": means[order].tolist(),
        "variances": np.asarray(variances)[order].tolist(),
        "populations": np.asarray(populations)[order].tolist(),
        "transition_matrix": np.asarray(transition_matrix)[np.ix_(order, order)].tolist(),
        "score": None if score is None else float(score),
        "trace_score_sum": float(sum(trace_scores)) if len(trace_scores) else None,
    }


def differences(reference: dict, values: dict, skip: tuple[str, ...] = ()) -> dict:
    """Return the largest difference of each output, ``inf`` where two sets cannot be compared.

    Both arguments are the ``values`` of one fit. ``state_counts`` is the number of sets of
    states (the ensemble, or a trace) with another count, and ``frames`` the number of frames in
    another state. Each frame of a path whose states have another count is in another state, as
    in ADR-0110. ``skip`` names the outputs that are not compared.
    """
    out = dict.fromkeys([name for name in LIMITS if name not in skip], 0.0)
    out.update(state_counts=0, frames=0)
    mine, theirs = reference["states"], values["states"]
    if set(mine) != set(theirs) or set(reference["paths"]) != set(values["paths"]):
        return dict.fromkeys(out, float("inf"))
    for key, a in mine.items():
        b = theirs[key]
        same = len(a["means"]) == len(b["means"])
        out["state_counts"] += not same
        for name in LIMITS:
            if name in skip or (a[name] is None and b[name] is None):
                continue
            if not same or a[name] is None or b[name] is None:
                out[name] = float("inf")
                continue
            x, y = np.asarray(a[name]), np.asarray(b[name])
            gap = np.abs(x - y)
            if LIMITS[name][0] == "relative":
                gap = np.divide(gap, np.abs(x), out=np.where(gap == 0, 0.0, np.inf), where=x != 0)
            worst = float(np.max(gap))
            out[name] = max(out[name], worst if np.isfinite(worst) else float("inf"))
    for key, text in reference["paths"].items():
        of = key if key in mine else "all"
        same = len(mine[of]["means"]) == len(theirs[of]["means"])
        out["frames"] += _frames_apart(text, values["paths"][key], same)
    return out


def _frames_apart(a: str, b: str, same_count: bool) -> float:
    def frames(text):
        runs = [run.split("*") for run in text.split()]
        return np.repeat([int(s) for s, _ in runs], [int(n) for _, n in runs])

    x, y = frames(a), frames(b)
    if x.size != y.size:
        return float("inf")
    return int((x != y).sum()) if same_count else x.size


def past_limit(found: dict) -> dict:
    """Return the entries of `differences` that are past their limit."""
    return {k: v for k, v in found.items() if not v <= (LIMITS[k][1] if k in LIMITS else 0)}


def _last(likelihood):
    return None if likelihood is None else np.asarray(likelihood)[-1, 0]


def _fit(maven, family: str, seed: int) -> dict:
    """Run one family of tMAVEN and return its outputs from tMAVEN's objects."""
    from tether.idealize._sidecar_runner import seed_random_streams

    method, settings = FAMILIES[family]
    for name, value in settings.items():
        maven.prefs[name] = value
        if maven.prefs[name] != value:
            raise ValueError(f"tMAVEN did not take {name} = {value!r}")
    modeler, data = maven.modeler, maven.data
    pre, post = data.pre_list, data.post_list
    seed_random_streams(seed)
    if method is not None:
        getattr(modeler, method)()
        m = modeler.model
        of_traces = [_last(t.likelihood) for t in m.trace_level.values()]
        ensemble = states(m.mean, m.var, m.frac, m.norm_tmatrix, _last(m.likelihood), of_traces)
        rank = np.argsort(np.argsort(m.mean, kind="stable"))
        return {
            "type": m.type,
            "states": {"all": ensemble},
            "paths": {str(i): run_lengths(rank[m.chain[i, pre[i] : post[i]]]) for i in m.ran},
        }
    from tmaven.controllers.modeler.hmm_vb import tracelevel_vbhmm_modelselection

    ok, keep, y = modeler.get_traces("FRET")
    if not ok:
        raise RuntimeError("tMAVEN returned no traces to fit")
    nstates, specs = settings["modeler.vbhmm.nstates"], modeler.get_model_specs()
    traces, idealized, ran = tracelevel_vbhmm_modelselection(
        y, keep, nstates, modeler.get_priors, specs, data.nmol, data.nt, pre, post, "FRET"
    )
    out = {"type": "trace level", "states": {}, "paths": {}}
    for i in ran:
        t = traces[str(i)]
        out["states"][str(i)] = states(t.mean, t.var, t.frac, t.norm_tmatrix, _last(t.likelihood))
        # tMAVEN stores the level of each frame, which is exactly one of the means.
        level = idealized[i, pre[i] : post[i], None] == np.sort(t.mean)
        if not (level.sum(1) == 1).all():
            raise RuntimeError(f"trace {i}: a frame is not on exactly one level")
        out["paths"][str(i)] = run_lengths(level.argmax(1))
    return out


def _summary(seed: int, values: dict, first: dict) -> dict:
    """Return what one seed gave, and how far it is from the first seed."""
    sets = values["states"]
    apart = differences(first, values)
    both = [k for k in sets if len(sets[k]["means"]) == len(first["states"][k]["means"])]
    gaps = [
        float(np.max(np.abs(np.subtract(sets[k]["means"], first["states"][k]["means"]))))
        for k in both
    ]
    scores = [s["score"] for s in sets.values() if s["score"] is not None]
    counts = np.bincount([len(s["means"]) for s in sets.values()])
    return {
        "seed": seed,
        "sets_by_state_count": {str(k): int(n) for k, n in enumerate(counts) if n},
        "score_sum": sum(scores) if scores else None,
        "means": sets["all"]["means"] if "all" in sets else None,
        "populations": sets["all"]["populations"] if "all" in sets else None,
        "sets_with_another_state_count": int(apart["state_counts"]),
        "largest_mean_difference": max(gaps) if gaps else None,
        "frames_in_another_state": int(apart["frames"]),
    }


def _sha256(path: str) -> str:
    return hashlib.sha256((REPO / path).read_bytes()).hexdigest()


def _commit() -> str | None:
    """Return the commit of the installed tMAVEN, or ``None`` if it is not known.

    pip records it for the pinned install. The weekly upstream job installs a cloned directory, for
    which pip records only the directory, so Git names the commit. A changed clone gets the suffix
    ``-dirty``. The base matrix refuses committed values that do not name the pin.
    """
    record = json.loads(metadata.distribution("tmaven").read_text("direct_url.json"))
    if "vcs_info" in record:
        return record["vcs_info"]["commit_id"]
    clone = url2pathname(urlsplit(record["url"]).path)
    describe = ["git", "-C", clone, "describe", "--always", "--exclude=*", "--abbrev=40", "--dirty"]
    done = subprocess.run(describe, capture_output=True, text=True, check=False)
    return done.stdout.strip() or None


def _dump(value, depth: int = 0) -> str:
    """Return ``value`` as JSON with one line for each trace and each setting."""
    if not isinstance(value, dict) or depth == 5:
        return json.dumps(value)
    pad = " " * (depth + 1)
    items = [f"{pad}{json.dumps(k)}: {_dump(v, depth + 1)}" for k, v in value.items()]
    return "{\n" + ",\n".join(items) + "\n" + pad[1:] + "}"


def main(argv: list[str]) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from tmaven.maven import maven_class

    out, seeds, families = argv[0], [int(s) for s in argv[1].split(",")], argv[2:]
    made = {}
    for family in families:
        fits = []
        for seed in seeds:
            maven = maven_class()
            maven.io.load_smdtmaven_hdf5(str(REPO / SMD), "dataset")
            maven.prefs["modeler.dtype"] = "FRET"
            maven.prefs["ncpu"] = 1
            fits.append(_fit(maven, family, seed))
        method, settings = FAMILIES[family]
        made[family] = {
            "function": method or "controllers.modeler.hmm_vb.tracelevel_vbhmm_modelselection",
            "settings": settings,
            "seed": seeds[0],
            "values": fits[0],
            "seed_spread": [_summary(s, v, fits[0]) for s, v in zip(seeds, fits)],  # noqa: B905
        }
    record = {
        "schema_version": 1,
        "command": " ".join(["python tests/_tmaven_standalone_child.py", *argv]),
        "tmaven_commit": _commit(),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "lock": {"path": LOCK, "sha256": _sha256(LOCK)},
        "input": {"path": SMD, "sha256": _sha256(SMD)},
        "families": made,
    }
    Path(out).write_text(_dump(record) + "\n", encoding="utf-8", newline="\n")
    print("TETHER_STANDALONE_CHILD_OK")


if __name__ == "__main__":
    main(sys.argv[1:])
