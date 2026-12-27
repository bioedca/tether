# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""When the scores of two fits can be compared (#939, PRD §7.4, diagram G04).

The scores of the model families are different quantities, and the scores of two conditions come
from different molecules. So fits are ranked only inside one [`ScoreContext`][]: the family, the
type of the score, and the data (the version of the analysis set, the part of it that was
fitted, the values themselves, and the clip range that the fit applied to them).
[`rank_fits`][] ranks the fits of one context and refuses a request that mixes two, with what
differs between them.

[`unranked_reason`][] names the fits that have no rank in any context: a family with no score,
such as K-means, and a family whose score is a raw likelihood. A raw likelihood is shown, and it
never proposes a number of states on its own.

The module reads no project. [`tether.services.scan_compare`][] applies it to stored candidates.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from tether.analysis.capabilities import model_family

__all__ = [
    "ContextMismatch",
    "RankedFit",
    "ScoreContext",
    "ScoredFit",
    "rank_fits",
    "require_one_context",
    "unranked_reason",
]

#: The values of [`ModelFamily.score`][tether.analysis.capabilities.ModelFamily] that rank nothing.
_NO_SCORE = "none"
_RAW_LIKELIHOOD = "log-likelihood"


class ContextMismatch(ValueError):  # noqa: N818 - named for what the caller sees
    """Fits of two score contexts were given to be ranked against each other."""


@dataclass(frozen=True)
class ScoreContext:
    """What two fits must have in common before their scores are compared."""

    #: The model type of the family, such as ``vbconhmm``.
    family: str
    score_type: str
    #: The version of the analysis set, as the instance id of the dependency graph.
    version: str
    #: The part of the version that was fitted: ``""`` is all of it, else one condition.
    part: str = ""
    #: The readable name of that part, for messages only: two parts can have one name, and one
    #: part can get another name between two scans.
    part_label: str = field(default="all", compare=False)
    #: The range the fit clipped the FRET values to, or ``None`` for no clipping. tMAVEN replaces
    #: the values outside it, so two ranges are two sets of data.
    clip: tuple[float, float] | None = None
    #: A checksum of the values that were fitted. The data of a molecule can change with no new
    #: version of the set, and a scan after that fits other values.
    data: str = ""

    def differences(self, other: ScoreContext) -> tuple[str, ...]:
        """Return each thing in which the two contexts differ, with both values."""
        # Two conditions can have one label, and then only their keys tell them apart.
        keys = self.part_label == other.part_label
        found = []
        if self.family != other.family:
            found.append(f"two model families: {self.family} and {other.family}")
        if self.score_type != other.score_type:
            found.append(f"two score types: {self.score_type!r} and {other.score_type!r}")
        if self.version != other.version:
            found.append(f"two versions of an analysis set: {self.version} and {other.version}")
        if self.part != other.part:
            mine, theirs = self._part_text(keys), other._part_text(keys)
            found.append(f"two fitted parts: {mine} and {theirs}")
        if self.clip != other.clip:
            found.append(f"two clip ranges: {self._clip_text()} and {other._clip_text()}")
        if self.data != other.data:
            found.append(
                "two states of the data: a trace, a window or a factor changed between the fits"
            )
        return tuple(found)

    def _part_text(self, with_key: bool) -> str:
        if not self.part:
            return "the whole version"
        return f"the condition {self.part_label!r}" + (f" ({self.part})" if with_key else "")

    def _clip_text(self) -> str:
        return "none" if self.clip is None else f"{self.clip[0]:g} to {self.clip[1]:g}"


@dataclass(frozen=True)
class ScoredFit:
    """One fit to compare: its name, its state count, its score and the context of the score."""

    name: str
    nstates: int
    score: float | None
    context: ScoreContext


@dataclass(frozen=True)
class RankedFit:
    """The place of a fit in its context: 1 is the best score, and equal scores share a place."""

    fit: ScoredFit
    rank: int
    #: The score less the best score of the context: 0 for the best fit, else negative.
    delta: float


def unranked_reason(fit: ScoredFit) -> str | None:
    """Return why ``fit`` is never ranked, or ``None`` when it can be."""
    family = model_family(fit.context.family)
    if family is None:
        return f"Tether has no record of the score of the family {fit.context.family!r}"
    if family.score == _NO_SCORE:
        return f"the family {fit.context.family!r} has no score that compares its state counts"
    if family.score == _RAW_LIKELIHOOD:
        return "a raw likelihood on its own does not select a number of states"
    if fit.score is None or not math.isfinite(fit.score):
        return "the fit has no finite score"
    return None


def require_one_context(fits: Sequence[ScoredFit]) -> None:
    """Raise [`ContextMismatch`][] when two of the fits have different contexts."""
    for fit in fits[1:]:
        differences = fits[0].context.differences(fit.context)
        if differences:
            raise ContextMismatch(
                f"{fits[0].name} and {fit.name} cannot be ranked against each other, because "
                f"they have {'; '.join(differences)}"
            )


def rank_fits(fits: Sequence[ScoredFit]) -> tuple[RankedFit, ...]:
    """Rank the fits of one score context, the best first.

    Parameters
    ----------
    fits : sequence of ScoredFit
        The fits to rank, all of one score context.

    Returns
    -------
    tuple of RankedFit
        Each fit with its rank, and with its difference from the best score, in the unit of the
        score. Fits with equal scores have one rank, the fewest states first.

    Raises
    ------
    ContextMismatch
        Two fits have different contexts. The message says what differs.
    ValueError
        A fit is never ranked, for the reason that [`unranked_reason`][] gives.
    """
    if not fits:
        return ()
    require_one_context(fits)
    for fit in fits:
        reason = unranked_reason(fit)
        if reason is not None:
            raise ValueError(f"{fit.name} is not ranked: {reason}")
    scores = [float(fit.score) for fit in fits if fit.score is not None]
    best = max(scores)
    ordered = sorted(
        zip(scores, fits, strict=True), key=lambda pair: (-pair[0], pair[1].nstates, pair[1].name)
    )
    return tuple(
        RankedFit(fit, 1 + sum(other > score for other in scores), score - best)
        for score, fit in ordered
    )
