# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The opt-in threshold reject by the ranker's score (#643, PRD §7.5).

PRD §7.5 makes a threshold reject "an opt-in, logged, manual action": the ranker never drops a
trace, and a person confirms each threshold reject. The application's **Threshold-reject…**
dialog uses these functions:

* [`threshold_candidates`][] lists the undecided molecules of a movie whose score is below a
  threshold. It reads nothing; an accepted or rejected molecule is never a candidate.
* [`model_identity`][] gives the words that name the model behind the score of a molecule:
  the fit of the project when it opened, or the model of the condition
  ([`condition_model_identity`][]). Each reject stores them in the ``note`` of its
  reject-log row.
* [`threshold_reject_held`][] writes the rejects, under the lock that the caller holds. Each
  one is a human reject (``source = "human"``, weight 1.0) with the reason ``"threshold"``
  and the threshold in ``value`` (ADR-0104), so the reject log tells it apart from a
  manual reject, and the ranker trains on it at the full human weight (PRD §7.5, the
  weight of each label follows its source).
* [`with_threshold_reason`][] gives the state that a redo writes for a molecule whose reject
  was stored without its reason.
* [`rejected_keys`][] reads the rejected molecules that a project fit includes when the
  **Exclude rejected** box is off.

Like [`tether.services.ranking`][], these are plain functions and not registered service
commands (ADR-0100): the command-line route of the threshold reject is a later issue. They
import the core only when they run.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tether.services.base import CommandFailed, RequestRefused

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from tether.ml.persistence import PortableRankerModel
    from tether.services.curation import CurationSnapshot, MoleculeState
    from tether.services.ranking import PresortFit

__all__ = [
    "ThresholdCandidate",
    "ThresholdRejectIncomplete",
    "ThresholdRejectResult",
    "condition_model_identity",
    "model_identity",
    "rejected_counts",
    "rejected_keys",
    "threshold_candidates",
    "threshold_reject_held",
    "with_threshold_reason",
]


@dataclass(frozen=True)
class ThresholdCandidate:
    """One undecided molecule whose score is below the threshold.

    Attributes
    ----------
    row:
        Its ``/molecules`` row (the first row of the molecule that has a score).
    molecule_key:
        Its ``molecule_key``: the threshold reject writes one reject for each key.
    score:
        The ranker's ``P(good)`` score of the molecule.
    """

    row: int
    molecule_key: str
    score: float


def threshold_candidates(
    states: Iterable[MoleculeState],
    score_by_row: Mapping[int, float],
    threshold: float,
) -> tuple[ThresholdCandidate, ...]:
    """Return the undecided molecules of ``states`` whose score is below ``threshold``.

    ``states`` are the rows to look at, for example the rows of one movie, and
    ``score_by_row`` maps a ``/molecules`` row to its score. A row is a candidate when it is
    undecided and its score is finite and strictly below ``threshold``. A row with no score is
    never one. A ``molecule_key`` that two rows share is listed once, with its lowest score.
    The candidates are in score order, the lowest first, then by row.
    """
    from tether.services.curation import UNDECIDED  # noqa: PLC0415

    best: dict[str, ThresholdCandidate] = {}
    for state in states:
        if state.curation != UNDECIDED:
            continue
        score = score_by_row.get(state.row)
        if score is None or not math.isfinite(score) or not score < threshold:
            continue
        seen = best.get(state.molecule_key)
        if seen is None or (score, state.row) < (seen.score, seen.row):
            best[state.molecule_key] = ThresholdCandidate(state.row, state.molecule_key, score)
    return tuple(sorted(best.values(), key=lambda c: (c.score, c.row)))


def condition_model_identity(model: PortableRankerModel) -> str:
    """Name the ``model`` of a condition, for the ``note`` of each reject by its score (#1920).

    The [`model_version`][tether.ml.persistence.model_version] in it is the version that a
    retrain records as its parent, and no two fits share one (ADR-0119).
    """
    import tether  # noqa: PLC0415
    from tether.ml.persistence import model_version  # noqa: PLC0415

    return (
        f"ranker model of condition {model.condition_id}, trained {model.updated_utc} on "
        f"{model.n_train} training rows ({model.n_good} accepts), version {model_version(model)}; "
        f"Tether {tether.__version__}"
    )


def model_identity(fit: PresortFit, row: int) -> str:
    """Name the model behind the score of ``/molecules`` row ``row``, for the reject's ``note``.

    A row that a condition's model scored gives the words of [`condition_model_identity`][],
    as they were when it was scored. Every other row has its score from the pre-sort's own
    model, for example ``"ranker fitted when the project opened, on 40 labels (22 accepts);
    Tether 1.0.0"``: it is fitted on the labels of the project when it opens (#639), so the
    count of labels and the version identify it.
    """
    import tether  # noqa: PLC0415

    named = fit.model_by_row.get(row)
    if named is not None:
        return named
    return (
        f"ranker fitted when the project opened, on {fit.n_train} labels "
        f"({fit.n_good} accepts); Tether {tether.__version__}"
    )


@dataclass(frozen=True)
class ThresholdRejectResult:
    """What [`threshold_reject_held`][] wrote.

    Attributes
    ----------
    project:
        The project written.
    threshold:
        The threshold, stored in ``value`` of each reject-log row.
    models:
        The words that name the model behind each molecule's score, stored in ``note`` of its
        reject-log row, by ``molecule_key``.
    labeler:
        The curator each reject is written for.
    rejected:
        The ``molecule_key`` of each molecule rejected, in the order written. Its length is
        the number of ``/labels`` rows written.
    """

    project: Path
    threshold: float
    models: Mapping[str, str]
    labeler: str
    rejected: tuple[str, ...]


class ThresholdRejectIncomplete(CommandFailed):
    """A write of the threshold reject failed, maybe after it wrote some rejects.

    A reject writes its label first and its reject-log row second (ADR-0104), so the write
    that failed can have stored the first without the second (#1895).

    Attributes
    ----------
    written:
        The ``molecule_key`` of each molecule whose label is now a reject, in the order
        written, so the caller can still take them all back in one step.
    logged:
        Those of ``written`` whose reject-log row, with the reason, is stored too.
    """

    def __init__(self, message: str, written: Sequence[str], logged: Sequence[str]) -> None:
        super().__init__(message)
        self.written = tuple(written)
        self.logged = tuple(logged)


def _stored_part(path: Path, key: str) -> tuple[bool, bool]:
    """Whether ``key``, undecided before a reject that failed, has its label and its log row.

    A store that cannot be read gives ``False`` for what it does not show.
    """
    from tether.project.labels import (  # noqa: PLC0415
        CurationLabel,
        curation_label_of,
        reject_record_of,
    )

    label = False
    try:
        label = curation_label_of(path, key) == CurationLabel.REJECT
        return label, label and reject_record_of(path, key) is not None
    except Exception:  # noqa: BLE001 - the failure of the write is the one to report
        return label, False


def threshold_reject_held(
    project: Any,
    keys: Sequence[str],
    *,
    threshold: float,
    model: str | Mapping[str, str],
    by: str | None = None,
) -> ThresholdRejectResult:
    """Reject each molecule of ``keys`` with the reason ``"threshold"``, under the held lock.

    ``project`` is a [`Project`][tether.project.core.Project] handle that holds the lock of
    the project, as the application's session does. Each reject is a human reject of the
    curator ``by`` (``None``: the default labeler), with the reason ``"threshold"``, the
    ``threshold`` in ``value`` and ``model`` in ``note``: one text for every molecule, or a
    text for each key, when more than one model gave the scores (#1920).

    Refused with [`RequestRefused`][] before any write: no keys, a key given twice, a
    threshold that is not finite, a ``model`` that is blank or cannot be stored, a blank
    curator name, a key the project does not hold, and a molecule that is not undecided
    now. So a molecule that a person already accepted or rejected is never changed, and
    the count that the person confirmed is the count written. A write that fails raises
    [`ThresholdRejectIncomplete`][] with the molecules that are rejected now, also the one
    whose label was stored before its reject-log row failed.
    """
    from tether.project.labels import (  # noqa: PLC0415
        REJECT_REASON_THRESHOLD,
        CurationLabel,
        check_note,
        curation_label_of,
        default_labeler,
    )

    keys = tuple(keys)
    if not keys:
        raise RequestRefused("a threshold reject needs at least one molecule")
    if len(set(keys)) != len(keys):
        raise RequestRefused("a threshold reject names each molecule once")
    value = float(threshold)
    if not math.isfinite(value):
        raise RequestRefused(f"the threshold must be a finite number, got {threshold!r}")
    models = {key: model if isinstance(model, str) else model.get(key, "") for key in keys}
    for text in dict.fromkeys(models.values()):
        try:
            check_note(text)
        except ValueError as exc:
            raise RequestRefused(f"the model identity cannot be stored: {exc}") from None
        if not text.strip():
            raise RequestRefused("a threshold reject must name the model behind its scores")
    labeler = default_labeler() if by is None else by
    if not labeler.strip():
        raise RequestRefused("a threshold reject needs the name of the curator")
    path = Path(project.path)
    for key in keys:
        try:
            label = curation_label_of(path, key)
        except KeyError:
            raise RequestRefused(f"no molecule with molecule_key {key!r} in {path.name}") from None
        except (OSError, ValueError) as exc:
            raise CommandFailed(f"cannot read {path.name}: {exc}") from exc
        if label != CurationLabel.UNCURATED:
            raise RequestRefused(
                f"molecule {key!r} is decided already; a threshold reject changes only "
                "undecided molecules"
            )
    written: list[str] = []
    for key in keys:
        try:
            project.reject(
                key,
                reason=REJECT_REASON_THRESHOLD,
                note=models[key],
                value=value,
                labeler=labeler,
            )
        except Exception as exc:  # noqa: BLE001 - report what was written before the failure
            done = len(written)
            labelled, logged = _stored_part(path, key)
            raise ThresholdRejectIncomplete(
                f"the reject of {key!r} failed after {done} of {len(keys)}: {exc}",
                [*written, key] if labelled else written,
                [*written, key] if logged else written,
            ) from exc
        written.append(key)
    return ThresholdRejectResult(
        project=path,
        threshold=value,
        models=models,
        labeler=labeler,
        rejected=tuple(written),
    )


def with_threshold_reason(
    snapshot: CurationSnapshot, *, threshold: float, model: str
) -> CurationSnapshot:
    """``snapshot`` with the reason a threshold reject gives, where none was stored (#2305).

    A threshold reject that fails part way can leave a molecule rejected with no reason row.
    Its state then reads ``"unspecified"``, a reason that nobody gave. This gives the state
    that the whole reject would have left, for a redo to write: the reason ``"threshold"``,
    the ``threshold`` and the ``model``. A state that names its reason comes back as it is.
    """
    from tether.project.labels import (  # noqa: PLC0415
        REJECT_REASON_THRESHOLD,
        REJECT_REASON_UNSPECIFIED,
    )

    if snapshot.reason != REJECT_REASON_UNSPECIFIED:
        return snapshot
    return replace(snapshot, reason=REJECT_REASON_THRESHOLD, note=model, value=float(threshold))


def rejected_keys(project: Any, condition: str | None = None) -> list[str]:
    """Return the ``molecule_key`` of each rejected row (``curation_label`` < 0), in order.

    Each key appears once. With ``condition``, only the keys of that condition. The project
    fit takes these with its accepted molecules when the **Exclude rejected** box is off
    (#643).
    """
    from tether.imaging.extract import read_molecules  # noqa: PLC0415

    molecules = read_molecules(project.path)
    keys: list[str] = []
    for key, label in zip(molecules["molecule_key"], molecules["curation_label"], strict=True):
        if int(label) < 0:
            keys.append(key.decode() if isinstance(key, bytes) else str(key))
    keys = list(dict.fromkeys(keys))
    if condition is None:
        return keys
    members = set(project.molecules_by_condition().get(condition, ()))
    return [k for k in keys if k in members]


def rejected_counts(project: Any, conditions: Sequence[str] = ()) -> dict[str | None, int]:
    """Count the rejected molecule keys of *project*: ``None`` for all, then each condition.

    The counts beside the accepted ones of
    [`FitFacts`][tether.services.idealize.FitFacts], so **Idealize project…** can start a fit
    of rejected molecules alone when the **Exclude rejected** box is off (#643).
    """
    every = rejected_keys(project)
    counts: dict[str | None, int] = {None: len(every)}
    if conditions:
        by_condition = project.molecules_by_condition()
        for condition in conditions:
            members = set(by_condition.get(condition, ()))
            counts[condition] = sum(1 for k in every if k in members)
    return counts
