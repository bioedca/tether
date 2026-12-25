# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The families, the settings and the table values of a model scan (#937, ADR-0181).

A model scan fits one set of traces with several model families and several state counts K.
This module holds what one fit of a scan needs and gives, without a project:

* [`SCAN_FAMILIES`][]: the families of the sidecar runner that fit a given K;
* [`scan_settings`][]: every tMAVEN preference that acts on a family, with the value a scan
  uses, and [`tmaven_prefs`][], the same as the sidecar runner takes them;
* [`score_of`][] and [`state_table`][]: the score and the state values of one fit, by the
  rules of the maintainer's script ``tmaven_state_scan.py``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from tether.idealize.driver import StateModel

__all__ = [
    "SCAN_FAMILIES",
    "StateTable",
    "parse_scan_settings",
    "scan_settings",
    "score_of",
    "state_table",
    "tmaven_prefs",
]

#: Each family of a scan: the sidecar key and the tMAVEN model whose priors it uses. The two
#: families that fit each trace on its own use the priors of tMAVEN's ``vbhmm``.
SCAN_FAMILIES: dict[str, str] = {
    "vbconhmm": "vbconhmm",
    "ebhmm": "ebhmm",
    "vbgmm": "vbgmm",
    "kmeans_vbhmm": "vbhmm",
    "vbfret": "vbhmm",
}

#: The settings that act on every family, each with the default of the pinned tMAVEN
#: (``controllers/modeler/modeler.py``; ``tests/test_scan_sidecar.py`` compares them).
_COMMON: dict[str, float | int | bool] = {
    "nrestarts": 5,
    "maxiters": 100,
    "converge": 1e-8,
    "clip": True,
    "clip_min": -1.0,
    "clip_max": 2.0,
}
_HMM_PRIORS: dict[str, float | int] = {"beta": 0.25, "a": 2.5, "b": 0.01, "alpha": 1.0, "pi": 1.0}
#: The priors of each tMAVEN model. tMAVEN takes only whole numbers for the two ``pi`` that
#: are ``1`` here, because it keeps the type of its own default.
_PRIORS: dict[str, dict[str, float | int]] = {
    "vbconhmm": _HMM_PRIORS,
    "ebhmm": _HMM_PRIORS,
    "vbhmm": {**_HMM_PRIORS, "pi": 1},
    "vbgmm": {"beta": 0.25, "a": 0.1, "b": 0.01, "pi": 1},
}

_ELBO = "ELBO"
_ELBO_EB = "ELBO (ebHMM evidence lower bound, summed over molecules)"
_ELBO_SUM = "sum of per-molecule vbHMM ELBOs (each molecule: best of 1..K states)"
#: The type of the score of each tMAVEN model type, in the words of the script.
_SCORE_TYPES = {
    "vb Consensus HMM": _ELBO,
    "vb GMM": _ELBO,
    "eb HMM": _ELBO_EB,
    "kmeans + vb HMM": _ELBO_SUM,
    "vb HMM_model selection": _ELBO_SUM,
}


def _defaults(model: str) -> dict[str, float | int | bool]:
    priors = {f"{model}.prior.{name}": value for name, value in _PRIORS[model].items()}
    return {**_COMMON, **priors}


def scan_settings(
    family: str, changes: Mapping[str, float | int | bool] | None = None
) -> dict[str, float | int | bool]:
    """Return every setting that acts on ``family``, with the ``changes`` that name one of them."""
    settings = _defaults(SCAN_FAMILIES[family])
    return {name: (changes or {}).get(name, value) for name, value in settings.items()}


def tmaven_prefs(settings: Mapping[str, float | int | bool]) -> dict[str, float | int | bool]:
    """Return ``settings`` as the ``prefs`` of [`run_vbfret`][tether.idealize.driver.run_vbfret]."""
    return {f"modeler.{name}": value for name, value in settings.items()}


def parse_scan_settings(
    texts: Iterable[str], families: Sequence[str]
) -> dict[str, float | int | bool]:
    """Read ``name=value`` texts as setting changes for a scan of ``families``.

    Raises ``ValueError`` for a name that is not a setting of one of the families, a name
    given twice, and a value that is not a number of the right kind or is out of range.
    """
    known = {k: v for f in families for k, v in _defaults(SCAN_FAMILIES[f]).items()}
    changes: dict[str, float | int | bool] = {}
    for text in texts:
        name, eq, given = (part.strip() for part in text.partition("="))
        if not eq or name not in known:
            raise ValueError(
                f"{text!r} is not a setting of this scan; give name=value with one of: "
                + ", ".join(known)
            )
        if name in changes:
            raise ValueError(f"the setting {name} is given twice")
        changes[name] = _value(name, given, known[name])
    merged = {**known, **changes}
    if merged["clip_min"] >= merged["clip_max"]:
        raise ValueError("clip_min must be less than clip_max")
    return changes


def _value(name: str, text: str, default: float | int | bool) -> float | int | bool:
    if isinstance(default, bool):
        if text.lower() not in ("true", "false"):
            raise ValueError(f"{name} must be true or false, got {text!r}")
        return text.lower() == "true"
    kind = "a whole number" if isinstance(default, int) else "a number"
    try:
        value = type(default)(text)
    except ValueError:
        raise ValueError(f"{name} must be {kind}, got {text!r}") from None
    if not math.isfinite(value) or (value <= 0 and not name.startswith("clip_")):
        limit = "finite" if name.startswith("clip_") else "more than 0"
        raise ValueError(f"{name} must be {limit}, got {text!r}")
    return value


def score_of(model: StateModel) -> tuple[float | None, str]:
    """Return the score of a fit and the type of that score.

    The ELBO of a consensus VB-HMM or a VB-GMM; for ebFRET its ELBO, which is summed over the
    molecules; for a family that fits each trace, the sum of the ELBO of each trace. A score
    that is not finite is ``None``.
    """
    kind = _SCORE_TYPES.get(model.model_type)
    if kind is None:
        raise ValueError(f"a scan has no score for the model type {model.model_type!r}")
    if kind == _ELBO_SUM:
        parts = [t.elbo for t in (model.trace_level or {}).values()]
        score = float(np.nansum([p for p in parts if p is not None])) if parts else None
    else:
        score = model.elbo
    return (score if score is not None and math.isfinite(score) else None), kind


@dataclass(frozen=True)
class StateTable:
    """The state values of one fit, in the order of the state means."""

    means: tuple[float, ...]
    sds: tuple[float, ...]
    populations: tuple[float, ...]
    #: ``model``, or the words for a standard deviation that was read from the data.
    sd_source: str
    n_molecules: int
    n_frames: int


def state_table(
    model: StateModel, raw: np.ndarray, windows: np.ndarray, *, clip: tuple[float, float]
) -> StateTable:
    """Return the state means, standard deviations and populations of a fit.

    ``raw`` is the ``(n_molecules, n_frames, 2)`` donor and acceptor array of the fit and
    ``windows`` its ``(n_molecules, 2)`` analyzed frames. A model that tMAVEN fits to the
    idealized levels (``kmeans + vb HMM``) has the variance of those levels, not of the data.
    There each frame belongs to the state nearest to its idealized level, and the standard
    deviation is ``1.4826 * MAD`` of the data of each state inside ``clip``. A family with no
    shared states has empty tuples.
    """
    with np.errstate(divide="ignore", invalid="ignore"):
        fret = raw[:, :, 1] / raw.sum(axis=2)
    ran = [int(i) for i in model.ran]
    frames = [slice(int(windows[i][0]), int(windows[i][1])) for i in ran]
    data = np.concatenate([fret[i, f] for i, f in zip(ran, frames, strict=True)] or [np.empty(0)])
    n_frames = int(np.isfinite(data).sum())
    mean = np.asarray(model.means, dtype="float64").reshape(-1)[: model.nstates]
    if not np.isfinite(mean).any():
        return StateTable((), (), (), "each molecule has its own states", len(ran), n_frames)
    if model.variances is None or model.frac is None:
        raise ValueError("the fit has no state variances or populations")
    frac = np.asarray(model.frac, dtype="float64").reshape(-1)[: model.nstates]
    frac = frac / frac.sum() if frac.sum() > 0 else frac
    variances = np.asarray(model.variances, dtype="float64").reshape(-1)[: model.nstates]
    sd, source = np.sqrt(np.clip(variances, 0, None)), "model"
    if _SCORE_TYPES.get(model.model_type) == _ELBO_SUM and model.trace_level:
        levels = [
            np.full(f.stop - f.start, np.nan)
            if i not in model.trace_level or model.trace_level[i].idealized is None
            else model.trace_level[i].idealized[f]
            for i, f in zip(ran, frames, strict=True)
        ]
        sd = _sd_of_data(data, np.concatenate(levels), mean, clip)
        source = "data of each state (robust SD)"
    order = np.argsort(mean)
    return StateTable(
        tuple(mean[order].tolist()),
        tuple(sd[order].tolist()),
        tuple(frac[order].tolist()),
        source,
        len(ran),
        n_frames,
    )


def _sd_of_data(
    data: np.ndarray, levels: np.ndarray, means: np.ndarray, clip: tuple[float, float]
) -> np.ndarray:
    good = np.isfinite(data) & np.isfinite(levels) & (data >= clip[0]) & (data <= clip[1])
    x = data[good]
    state = np.abs(levels[good, None] - means[None, :]).argmin(axis=1)
    out = np.full(means.size, np.nan)
    for k in range(means.size):
        mine = x[state == k]
        if mine.size > 1:
            out[k] = 1.4826 * np.median(np.abs(mine - np.median(mine)))
    return out
