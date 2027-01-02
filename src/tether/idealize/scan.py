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

#: Each family of a scan: the sidecar key and the tMAVEN model whose settings it uses. The
#: families that start with a VB-HMM of each trace use those of tMAVEN's ``vbhmm``. For the two
#: that end in a threshold, K is the number of states of the HMM before it (#936, ADR-0185).
SCAN_FAMILIES: dict[str, str] = {
    "vbconhmm": "vbconhmm",
    "ebhmm": "ebhmm",
    "vbgmm": "vbgmm",
    "kmeans_vbhmm": "vbhmm",
    "vbfret": "vbhmm",
    "kmeans": "kmeans",
    "mlgmm": "mlgmm",
    "kmeans_mlhmm": "mlhmm",
    "threshold_vbhmm": "vbhmm",
    "threshold_vbconhmm": "vbconhmm",
    "mlhmm": "mlhmm",
}

#: The settings that the families share, each with the default of the pinned tMAVEN
#: (``controllers/modeler/modeler.py``; ``tests/test_scan_sidecar.py`` compares them).
_COMMON: dict[str, float | int | bool] = {
    "nrestarts": 5,
    "maxiters": 100,
    "converge": 1e-8,
    "clip": True,
    "clip_min": -1.0,
    "clip_max": 2.0,
}
#: The shared settings that do nothing in a tMAVEN model: it never reads them. Its K-means has
#: limits of its own, and its maximum-likelihood models make one start.
_NOT_READ: dict[str, tuple[str, ...]] = {
    "kmeans": ("nrestarts", "maxiters", "converge"),
    "mlgmm": ("nrestarts",),
    "mlhmm": ("nrestarts",),
}
#: The level that divides the two states of the families that end in a threshold.
_THRESHOLD: dict[str, float] = {"threshold": 0.5}
#: The settings that can be any finite number. Each other number must be more than 0.
_ANY_SIGN = ("clip_min", "clip_max", "threshold")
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
_ELBO_CONSENSUS = "ELBO of vbConsensus stage"
_LIKELIHOOD = "log-likelihood (ML, includes tMAVEN outlier class)"
_LIKELIHOOD_SUM = "log-likelihood (sum of per-molecule mlHMM fits)"
_NO_SCORE = "none (K-means has no likelihood)"
#: The type of the score of each tMAVEN model type, in the words of the script.
_SCORE_TYPES = {
    "vb Consensus HMM": _ELBO,
    "vb GMM": _ELBO,
    "eb HMM": _ELBO_EB,
    "kmeans + vb HMM": _ELBO_SUM,
    "vb HMM_model selection": _ELBO_SUM,
    "kmeans": _NO_SCORE,
    "ml GMM": _LIKELIHOOD,
    "kmeans + ml HMM": _LIKELIHOOD_SUM,
    "threshold + vb HMM": _ELBO_SUM,
    "threshold + vbConsensus": _ELBO_CONSENSUS,
    "ml HMM": _LIKELIHOOD_SUM,
}
#: The tMAVEN model types whose last stage is fitted to the idealized levels of an HMM, so that
#: their variances are those of the levels and not of the data.
_FITTED_TO_LEVELS = (
    "kmeans + vb HMM",
    "kmeans + ml HMM",
    "threshold + vb HMM",
    "threshold + vbConsensus",
)


def _defaults(family: str) -> dict[str, float | int | bool]:
    model = SCAN_FAMILIES[family]
    common = {k: v for k, v in _COMMON.items() if k not in _NOT_READ.get(model, ())}
    threshold = _THRESHOLD if family.startswith("threshold") else {}
    priors = {f"{model}.prior.{k}": value for k, value in _PRIORS.get(model, {}).items()}
    return {**common, **threshold, **priors}


def scan_settings(
    family: str, changes: Mapping[str, float | int | bool] | None = None
) -> dict[str, float | int | bool]:
    """Return every setting that acts on ``family``, with the ``changes`` that name one of them."""
    settings = _defaults(family)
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
    known = {k: v for f in families for k, v in _defaults(f).items()}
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
    if not math.isfinite(value) or (value <= 0 and name not in _ANY_SIGN):
        limit = "finite" if name in _ANY_SIGN else "more than 0"
        raise ValueError(f"{name} must be {limit}, got {text!r}")
    return value


def score_of(model: StateModel) -> tuple[float | None, str]:
    """Return the score of a fit and the type of that score.

    The ELBO of a consensus VB-HMM or a VB-GMM; for ebFRET its ELBO, which is summed over the
    molecules; for a family that fits each trace, the sum of the ELBO of each trace. A
    maximum-likelihood family has a log-likelihood in the place of the ELBO, K-means has no
    score, and a threshold on a consensus VB-HMM has the ELBO of that VB-HMM. A score that is not
    finite is ``None``, and so is a sum with a trace that has none. What a score can rank is the
    rule of [`unranked_reason`][tether.analysis.score_context.unranked_reason].
    """
    kind = _SCORE_TYPES.get(model.model_type)
    if kind is None:
        raise ValueError(f"a scan has no score for the model type {model.model_type!r}")
    if kind in (_ELBO_SUM, _LIKELIHOOD_SUM):
        traces = (model.trace_level or {}).values()
        parts = [t.elbo if kind == _ELBO_SUM else t.log_likelihood for t in traces]
        # A sum without the traces that failed is the score of other data.
        score = float(np.sum(parts)) if parts and None not in parts else None
    elif kind == _ELBO_CONSENSUS:
        score = None if model.consensus is None else model.consensus.elbo
    else:
        score = model.log_likelihood if kind == _LIKELIHOOD else model.elbo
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
    model: StateModel, raw: np.ndarray, windows: np.ndarray, *, clip: tuple[float, float] | None
) -> StateTable:
    """Return the state means, standard deviations and populations of a fit.

    ``raw`` is the ``(n_molecules, n_frames, 2)`` donor and acceptor array of the fit and
    ``windows`` its ``(n_molecules, 2)`` analyzed frames. A model that tMAVEN fits to the
    idealized levels of an HMM (such as ``kmeans + vb HMM``) has the variance of those levels,
    not of the data. There each frame belongs to the state that the fit gave it, and the
    standard deviation is ``1.4826 * MAD`` of the data of each state inside ``clip``, or of all its
    data when ``clip`` is ``None`` (a fit with no clipping). A family with no shared states has
    empty tuples.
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
    if model.model_type in _FITTED_TO_LEVELS and model.idealized is not None:
        levels = [model.idealized[i, f] for i, f in zip(ran, frames, strict=True)]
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
    data: np.ndarray, levels: np.ndarray, means: np.ndarray, clip: tuple[float, float] | None
) -> np.ndarray:
    low, high = (-np.inf, np.inf) if clip is None else clip
    good = np.isfinite(data) & np.isfinite(levels) & (data >= low) & (data <= high)
    x = data[good]
    state = np.abs(levels[good, None] - means[None, :]).argmin(axis=1)
    out = np.full(means.size, np.nan)
    for k in range(means.size):
        mine = x[state == k]
        if mine.size > 1:
            out[k] = 1.4826 * np.median(np.abs(mine - np.median(mine)))
    return out
