# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""What each fit can be used for: one record per model family, and the routing rule (#938).

A fit does not support every output only because it finished. A mixture model gives the
population of each state, but it assigns each frame on its own, so it has no ordered state
path, and a dwell time or a transition read from it is an artifact of that assignment
(PRD §7.4, diagram G04). This module holds:

* [`FAMILIES`][]: one [`ModelFamily`][] record for each family that the sidecar runs;
* [`missing_requirement`][]: the routing rule. For a fit and an output it returns ``None``
  (available) or the requirement that is missing, in the words a refusal shows;
* [`missing_frame_interval`][]: the rule for the unit of a rate. A rate in s⁻¹ needs a
  verified frame interval, whatever the fit (#941);
* [`parity_mark`][]: the one source of the mark [`NO_PARITY_EVIDENCE`][];
* [`capability_table`][]: the table of the reference pages.

A fit is named by its stored model type: the sidecar key for a fit made in Tether (such as
``vbconhmm``), or the type name that tMAVEN writes for a hand-off import (such as
``vb Consensus HMM``). A type that has no record is **not** refused an output, because Tether
does not know what it lacks; it has the mark, because Tether has no check of it either.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

__all__ = [
    "FAMILIES",
    "NO_PARITY_EVIDENCE",
    "OUTPUTS",
    "ModelFamily",
    "capability_table",
    "missing_frame_interval",
    "missing_requirement",
    "model_family",
    "parity_mark",
    "parity_statement",
    "require_output",
]

#: The mark of a family that no committed check compares with a reference.
NO_PARITY_EVIDENCE = "no parity evidence"

#: The outputs that the rule routes, with the words a refusal uses for each. The first two
#: need no fit at all.
OUTPUTS: dict[str, str] = {
    "population": "a population plot",
    "signal": "a signal plot",
    "dwell": "a dwell-time analysis",
    "transition_density": "a transition plot",
    "rates": "a rate",
}

_STATE_PATH = "an ordered state path"
_TRANSITIONS = "a supported transition output"
# What each output needs of its fit. An output that is not here needs no fit.
_NEEDS: dict[str, str] = {
    "dwell": _STATE_PATH,
    "transition_density": _STATE_PATH,
    "rates": _TRANSITIONS,
}


@dataclass(frozen=True)
class ModelFamily:
    """What the fits of one model family supply.

    Attributes
    ----------
    title
        The name of the family.
    keys
        The sidecar keys that run it.
    tmaven_type
        The type name that tMAVEN writes in the model file.
    state_path
        Whether each molecule has an ordered state path. A mixture, K-means and a threshold on
        the data assign each frame on its own, so their assignments are not one.
    transition_output
        Whether the fit has a matrix of transitions between states that all its molecules
        share.
    score
        The score of the fit, or ``"none"``.
    direct_variances
        Whether the state variances come from a direct fit to the data.
    parity_evidence
        The committed check that compares the family with a reference, or ``None``.
    covers_import
        Whether that check also covers an imported fit, which tMAVEN itself made. It does
        not when the sidecar key runs code of Tether in place of tMAVEN's.
    """

    title: str
    keys: tuple[str, ...]
    tmaven_type: str
    state_path: bool
    transition_output: bool
    score: str
    direct_variances: bool
    parity_evidence: str | None
    covers_import: bool = True


#: The record of each model family: the one table that every rule and page reads.
FAMILIES: tuple[ModelFamily, ...] = (
    ModelFamily(
        title="Consensus VB-HMM",
        keys=("vbconhmm", "vbconhmm_modelselection"),
        tmaven_type="vb Consensus HMM",
        state_path=True,
        transition_output=True,
        score="ELBO",
        direct_variances=True,
        parity_evidence="schema/parity_tolerance.json $.tolerance (ADR-0009, ADR-0110)",
    ),
    ModelFamily(
        title="ebFRET",
        keys=("ebhmm", "ebhmm_modelselection"),
        tmaven_type="eb HMM",
        state_path=True,
        transition_output=True,
        score="ELBO",
        direct_variances=True,
        parity_evidence="schema/parity_tolerance.json $.tolerance_by_method.ebhmm (ADR-0043)",
    ),
    ModelFamily(
        title="VB-HMM of each trace, then a VB Gaussian mixture of the idealized levels",
        keys=("vbgmm_vbhmm",),
        tmaven_type="vb GMM + vb HMM",
        state_path=True,
        transition_output=True,
        score="ELBO of the mixture of the idealized levels",
        direct_variances=False,
        parity_evidence=None,
    ),
    ModelFamily(
        title="VB-HMM of each trace, then k-means of the idealized levels",
        keys=("kmeans_vbhmm",),
        tmaven_type="kmeans + vb HMM",
        state_path=True,
        transition_output=True,
        score="none",
        direct_variances=False,
        parity_evidence=None,
    ),
    ModelFamily(
        title="vbFRET (VB-HMM of each trace)",
        keys=("vbfret",),
        tmaven_type="vb HMM_model selection",
        state_path=True,
        # Each trace has its own states, so no matrix is shared by the molecules.
        transition_output=False,
        score="ELBO of each trace",
        direct_variances=True,
        parity_evidence=None,
    ),
    ModelFamily(
        title="VB Gaussian mixture",
        keys=("vbgmm",),
        tmaven_type="vb GMM",
        state_path=False,
        transition_output=False,
        score="ELBO",
        direct_variances=True,
        parity_evidence="independent scikit-learn fit (ADR-0138, ADR-0139)",
        # The key runs the corrected loop of Tether. tMAVEN's own loop fails the check.
        covers_import=False,
    ),
    ModelFamily(
        title="Maximum-likelihood Gaussian mixture",
        keys=("mlgmm",),
        tmaven_type="ml GMM",
        state_path=False,
        transition_output=False,
        score="log-likelihood",
        direct_variances=True,
        parity_evidence=None,
    ),
    ModelFamily(
        title="K-means",
        keys=("kmeans",),
        tmaven_type="kmeans",
        state_path=False,
        transition_output=False,
        score="none",
        direct_variances=True,
        parity_evidence=None,
    ),
    ModelFamily(
        title="Threshold",
        keys=("threshold",),
        tmaven_type="threshold",
        state_path=False,
        transition_output=False,
        score="none",
        direct_variances=True,
        parity_evidence=None,
    ),
    ModelFamily(
        title="Maximum-likelihood HMM of each trace, then k-means of the idealized levels",
        keys=("kmeans_mlhmm",),
        tmaven_type="kmeans + ml HMM",
        state_path=True,
        transition_output=True,
        score="none",
        direct_variances=False,
        parity_evidence=None,
    ),
    ModelFamily(
        title="VB-HMM of each trace, then a threshold on the idealized levels",
        keys=("threshold_vbhmm",),
        tmaven_type="threshold + vb HMM",
        state_path=True,
        # tMAVEN counts no transitions between the two states of a threshold.
        transition_output=False,
        score="none",
        direct_variances=False,
        parity_evidence=None,
    ),
    ModelFamily(
        title="Consensus VB-HMM, then a threshold on the idealized levels",
        keys=("threshold_vbconhmm",),
        tmaven_type="threshold + vbConsensus",
        state_path=True,
        transition_output=False,
        score="ELBO of the consensus VB-HMM",
        direct_variances=False,
        parity_evidence=None,
    ),
    ModelFamily(
        title="Maximum-likelihood HMM of each trace",
        keys=("mlhmm",),
        tmaven_type="ml HMM",
        state_path=True,
        transition_output=False,
        score="log-likelihood",
        direct_variances=True,
        parity_evidence=None,
    ),
)

_BY_TYPE: dict[str, ModelFamily] = {
    name: family for family in FAMILIES for name in (*family.keys, family.tmaven_type)
}


def model_family(model_type: str) -> ModelFamily | None:
    """Return the record of a stored model type, or ``None`` when it has none.

    ``model_type`` is a sidecar key or the type name that tMAVEN writes.
    """
    return _BY_TYPE.get(model_type)


def missing_requirement(model_type: str | None, output: str) -> str | None:
    """Return what a fit lacks for an output, or ``None`` when the output is available.

    Parameters
    ----------
    model_type
        The stored type of the fit, or ``None`` for no fit.
    output
        One of [`OUTPUTS`][].

    Returns
    -------
    str or None
        ``None`` when the output is available. Otherwise one clause that names the missing
        requirement, for a disabled control or a refusal.

    Raises
    ------
    KeyError
        ``output`` is not one of [`OUTPUTS`][].

    Examples
    --------
    >>> from tether.analysis.capabilities import missing_requirement
    >>> missing_requirement(None, "population") is None
    True
    >>> missing_requirement("vbgmm", "dwell")
    "a dwell-time analysis needs an ordered state path, and a fit of type 'vbgmm' has none"
    """
    words = OUTPUTS[output]
    need = _NEEDS.get(output)
    if need is None:
        return None
    if model_type is None:
        return f"{words} needs a fit with {need}, and there is no fit"
    family = model_family(model_type)
    if family is None:
        return None
    if family.state_path if need == _STATE_PATH else family.transition_output:
        return None
    return f"{words} needs {need}, and a fit of type {model_type!r} has none"


def require_output(model_type: str, model_name: str, output: str) -> None:
    """Raise `ValueError` when the model ``model_name`` cannot supply ``output``.

    The message is that of [`missing_requirement`][], after the name of the model.
    """
    missing = missing_requirement(model_type, output)
    if missing is not None:
        raise ValueError(f"model {model_name!r}: {missing}")


def missing_frame_interval(intervals: Mapping[str, float | None]) -> str | None:
    """Return why a rate in s⁻¹ is not available, or ``None`` when it is (#941).

    A rate from a wrong frame time is a wrong number that looks correct, so only a verified
    frame interval turns a rate per frame into one in s⁻¹. The mix of different intervals
    is not this rule's: a plot refuses it (#376).

    Parameters
    ----------
    intervals
        The verified frame interval of each series, in seconds, by the name of the series;
        ``None`` for a series with none.

    Returns
    -------
    str or None
        ``None`` when each series has a verified interval. Otherwise one clause that names
        the series with none, for a disabled control or a refusal.

    Examples
    --------
    >>> from tether.analysis.capabilities import missing_frame_interval
    >>> missing_frame_interval({"WT": 0.1}) is None
    True
    >>> missing_frame_interval({"WT": None})
    "a rate in s⁻¹ needs a verified frame interval, and 'WT' has none"
    """
    without = [repr(name) for name, interval in intervals.items() if interval is None]
    if intervals and not without:
        return None
    named = f"{', '.join(without)} {'has' if len(without) == 1 else 'have'}"
    return (
        "a rate in s⁻¹ needs a verified frame interval, and "
        f"{named if without else 'there is'} none"
    )


def parity_mark(model_type: str) -> str | None:
    """Return [`NO_PARITY_EVIDENCE`][] for a fit that no parity check covers, else ``None``.

    A type that has no record has the mark. So does an imported fit when the check of its
    family covers only the fits that Tether makes.
    """
    family = model_family(model_type)
    if family is None or family.parity_evidence is None:
        return NO_PARITY_EVIDENCE
    imported = model_type == family.tmaven_type
    return NO_PARITY_EVIDENCE if imported and not family.covers_import else None


def parity_statement(model_type: str) -> str:
    """Return the mark of a fit, or the check that its family cites when it has no mark."""
    family = model_family(model_type)
    evidence = None if family is None else family.parity_evidence
    return parity_mark(model_type) or str(evidence)


def capability_table() -> str:
    """Return [`FAMILIES`][] as the Markdown table of the reference pages."""

    def yes(value: bool) -> str:
        return "Yes" if value else "No"

    lines = [
        "| Family | Model type | Ordered state path | Transition output | Score "
        "| Variances from a direct fit | Parity evidence |",
        "|---|---|---|---|---|---|---|",
    ]
    for family in FAMILIES:
        # K-means and the threshold have one name for the key and for tMAVEN's type.
        names = dict.fromkeys((*family.keys, family.tmaven_type))
        types = ", ".join(f"`{name}`" for name in names)
        evidence = family.parity_evidence or f"**{NO_PARITY_EVIDENCE}**"
        if not family.covers_import:
            evidence += f"; `{family.tmaven_type}`: **{NO_PARITY_EVIDENCE}**"
        cells = (
            family.title,
            types,
            yes(family.state_path),
            yes(family.transition_output),
            family.score,
            yes(family.direct_variances),
            evidence,
        )
        lines.append(f"| {' | '.join(cells)} |")
    return "\n".join(lines)
