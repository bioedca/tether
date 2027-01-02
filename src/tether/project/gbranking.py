# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Store-integrated gradient-boosting quality ranker (PRD §7.5; FR-ML).

Wires the trained scorer ([`tether.ml.gbranker`][]) to a ``.tether``: it trains on the project's
human accept/reject labels **plus** the down-weighted provisional ``/labels`` priors (the §7.5
cold-start seeding seam), and ranks **every** molecule (labeled and uncurated alike) by predicted
quality. It reuses the read-only human-only supervised view
([`tether.project.ranking.ranking_dataset`][]) for ranking + evaluation and adds the weighted
training view ([`weighted_training_set`][]) for the fit. Read-only over the M0-frozen
``/features`` + ``/molecules`` + ``/labels``: no group, dataset, dtype or field change, so the
``schema-guard`` freeze holds.

Scope. Train + rank + **apparent** precision@k. The ranker trains on the project's human
accept/reject labels **plus** any provisional ``/labels`` priors (Deep-LASI / cross-condition seeds)
folded in at their §7.5 cold-start-decayed ``sample_weight`` — ``w = w₀/(1 + n_human)``,
[`tether.ml.weighting`][] — with a human label superseding a provisional prior on the same
molecule; the **apparent** precision@k [`ranker_precision_at_k`][] reports is still measured over
the **human** labels only (the seeds train the model but are never scored as ground truth) — an
in-sample diagnostic, deliberately **not** the ship gate. The honest held-out **prequential**
median-across-videos uplift (PRD §7.5; oracle (d)) and the model's persistence as a portable
warm-start artifact are each their own PR. Read-only: nothing here persists a model or mutates the
project.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from tether.ml.weighting import DEFAULT_SEED_WEIGHT, seed_weight
from tether.project.labels import HUMAN_WEIGHT, PROVISIONAL_LABEL_SOURCES, CurationLabel
from tether.project.ranking import _training_snapshot
from tether.project.weighting import human_counts_by_condition, training_curation_codes

if TYPE_CHECKING:
    from os import PathLike

    from tether.ml.gbranker import QualityRanker
    from tether.ml.ranking import RankedTraces
    from tether.project.core import Project
    from tether.project.ranking import RankingDataset

    ProjectRef = Project | str | PathLike[str]

__all__ = [
    "FeatureCacheIncompleteError",
    "ScoredMolecules",
    "ScoringInputs",
    "WeightedTrainingSet",
    "ranker_precision_at_k",
    "ranker_ranking",
    "read_scoring_inputs",
    "score_inputs",
    "score_molecules",
    "train_ranker",
    "training_refusal",
    "weighted_training_set",
]

_ACCEPT = int(CurationLabel.ACCEPT)
_UNCURATED = int(CurationLabel.UNCURATED)


def _project_path(project: ProjectRef) -> Path:
    from tether.project.core import Project as _Project  # noqa: PLC0415

    return project.path if isinstance(project, _Project) else Path(project)


def _project_name(project: ProjectRef) -> str:
    return _project_path(project).name


def _to_str(value: object) -> str:
    """Decode an h5py variable-length string field (``bytes`` or ``str``)."""
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


class FeatureCacheIncompleteError(ValueError):
    """A human-labelled molecule has no row in the project's ``/features`` cache (#880).

    A fit trains on the feature rows only, while the cold-start decay counts ``n_human`` from
    ``/molecules``. Such a label would leave the fit with no message and still lower the seed
    weight, so every fit path stops instead. A ``compute_features`` call with ``molecule_keys=``
    or ``include_rejected=False`` leaves such a partial cache; the default arguments do not.

    Attributes
    ----------
    path:
        The project file whose cache is incomplete.
    molecule_ids:
        The ``molecule_id`` of each human-labelled molecule with no feature row, in
        ``/molecules`` order.
    """

    _SHOWN = 5

    def __init__(self, path: Path, molecule_ids: tuple[str, ...]) -> None:
        self.path = Path(path)
        self.molecule_ids = tuple(molecule_ids)
        shown = ", ".join(self.molecule_ids[: self._SHOWN])
        more = len(self.molecule_ids) - self._SHOWN
        if more > 0:
            shown += f" and {more} more"
        super().__init__(
            f"{self.path}: {len(self.molecule_ids)} human-labelled molecule(s) have no feature "
            f"row ({shown}), so a fit would leave their labels out; the fit did not run. "
            "Run compute_features on this project again with its default arguments, then retry."
        )


def _require_featured_human_labels(
    path: Path,
    molecules: np.ndarray,
    featured_ids: list[str],
    condition_id: str | None = None,
    *,
    pending: frozenset[str],
) -> None:
    """Stop when a human label (of ``condition_id``, or of any condition) has no feature row."""
    featured = set(featured_ids)
    missing = tuple(
        _to_str(mid)
        for mid, cond, code in zip(
            molecules["molecule_id"],
            molecules["condition_id"],
            molecules["curation_label"],
            strict=True,
        )
        if int(code) != _UNCURATED
        and _to_str(mid) not in pending
        and (condition_id is None or _to_str(cond) == condition_id)
        and _to_str(mid) not in featured
    )
    if missing:
        raise FeatureCacheIncompleteError(path, missing)


def _latest_provisional_labels(labels_rows: np.ndarray) -> dict[str, int]:
    """``molecule_key -> latest provisional accept/reject`` over the ``/labels`` log (PRD §7.5).

    Scans the append-only ``/labels`` history in order and, **only** for the two provisional seed
    sources ([`tether.project.labels.PROVISIONAL_LABEL_SOURCES`][] — ``deeplasi-provisional`` /
    ``cross-condition-seed``), keeps each ``molecule_key``'s *most recent* ``label_value`` — a later
    provisional event supersedes an earlier one (a re-seed, or a provisional clear to
    ``UNCURATED``). Keys whose latest provisional state is ``UNCURATED`` are dropped, so the result
    is exactly the keys currently carrying a provisional accept/reject prior. A ``human`` row (its
    decision lives on ``/molecules.curation_label`` and takes priority in
    [`weighted_training_set`][]) — and any future non-seed source — is ignored, so only the two
    seed sources ever enter training.
    """
    state: dict[str, int] = {}
    for row in labels_rows:
        if _to_str(row["source"]) not in PROVISIONAL_LABEL_SOURCES:
            continue
        state[_to_str(row["molecule_key"])] = int(row["label_value"])
    return {key: value for key, value in state.items() if value != _UNCURATED}


# ``eq=False`` -> identity equality/hash (the RankingDataset / QualityRanker precedent): this value
# object holds numpy arrays a dataclass-generated ``__eq__``/``__hash__`` could not compare/hash.
@dataclass(frozen=True, eq=False)
class WeightedTrainingSet:
    """The ranker's **training** view: human + down-weighted provisional labels (PRD §7.5).

    The supervised set the gradient-boosting ranker fits on — a superset of the human labels that
    also folds in the two provisional ``/labels`` priors (Deep-LASI / cross-condition seeds), each
    at its cold-start-decayed weight ([`tether.ml.weighting`][]). Distinct from the human-only
    [`tether.project.ranking.RankingDataset`][], which stays the **evaluation** ground truth:
    apparent/prequential precision@k score against the human labels alone, never the provisional
    priors (the seeds train the model but are never counted as truth).

    Attributes
    ----------
    molecule_ids:
        The ``molecule_id`` of each training row (a labeled molecule). An uncurated molecule with no
        prior is not a training row, though it is still *ranked* (never dropped, PRD §7.5).
    feature_names:
        The feature-column order ([`tether.ml.features.FEATURE_NAMES`][]).
    X:
        ``(n_train, n_features)`` ``float64`` feature matrix of the training rows (``NaN`` allowed).
    y:
        ``(n_train,)`` boolean accept (``True`` = good) / reject label.
    sample_weight:
        ``(n_train,)`` ``float64`` per-row training weight — ``1.0`` for a human label, the decayed
        ``w₀/(1 + n_human)`` for a provisional prior ([`tether.ml.weighting`][]).
    n_waiting:
        The number of labels, human or provisional, that an extraction again carried to a new
        trace generation and that no human has confirmed. They are not training rows (#2651).
    """

    molecule_ids: list[str]
    feature_names: tuple[str, ...]
    X: np.ndarray
    y: np.ndarray
    sample_weight: np.ndarray
    n_waiting: int = 0

    @property
    def n_train(self) -> int:
        """Number of training rows — the labeled molecules, human plus provisional."""
        return len(self.molecule_ids)

    @property
    def n_good(self) -> int:
        """Number of training rows labeled accept (good)."""
        return int(np.count_nonzero(self.y))


# ``eq=False`` -> identity equality/hash (the WeightedTrainingSet / RankingDataset precedent):
# this value object holds numpy arrays a dataclass-generated ``__eq__``/``__hash__`` could not
# compare/hash.
@dataclass(frozen=True, eq=False)
class ScoredMolecules:
    """A trained ranker's ``P(good)`` scores over **every** molecule + the fixed quality sweep.

    The shared output of one train+score pass ([`score_molecules`][]): the substrate both the
    quality ranking ([`ranker_ranking`][]) and the active-learning "recommended next" badge
    ([`tether.project.active.next_recommendation`][]) read.

    Attributes
    ----------
    dataset:
        The human-only supervised view ([`RankingDataset`][tether.project.ranking.RankingDataset]) —
        the
        molecule ids/keys, the feature matrix, and each molecule's ``curation_label`` (so a
        caller can tell which molecules are still uncurated, via ``labeled_mask``).
    scores:
        ``(n_molecules,)`` ``float64`` ``P(good)`` quality score of each molecule, aligned to
        ``dataset.molecule_ids``.
    sweep:
        The fixed, never-auto-drop quality ranking
        ([`RankedTraces`][tether.ml.ranking.RankedTraces]) —
        every molecule ordered highest ``P(good)`` first. Identical to [`ranker_ranking`][].
    """

    dataset: RankingDataset
    scores: np.ndarray
    sweep: RankedTraces


def _prepare(project: ProjectRef, w0: float) -> tuple[WeightedTrainingSet, RankingDataset]:
    """Build the weighted training set + the human-only ranking dataset from one project read.

    Returns both so a caller that also ranks/evaluates (`_train_and_rank`) reuses the single
    ``/features`` read rather than assembling it twice. Read-only.
    """
    data, molecules, label_rows = _training_snapshot(project)
    path = _project_path(project)
    pending = data.pending_label_ids
    _require_featured_human_labels(path, molecules, data.molecule_ids, pending=pending)
    eligible = training_curation_codes(
        molecules["molecule_id"], molecules["curation_label"], pending
    )
    n_human_by_condition = human_counts_by_condition(molecules["condition_id"], eligible)
    condition_by_key = {
        _to_str(key): _to_str(cond)
        for key, cond in zip(molecules["molecule_key"], molecules["condition_id"], strict=True)
    }
    provisional_by_key = _latest_provisional_labels(label_rows)

    idx: list[int] = []
    labels: list[bool] = []
    weights: list[float] = []
    for i, key in enumerate(data.molecule_keys):
        if data.molecule_ids[i] in pending:
            continue
        human = int(data.curation_label[i])
        if human != _UNCURATED:
            # A human accept/reject is authoritative and supersedes any provisional prior on the
            # same molecule (a seed is only a cold-start guess): full weight, never double-counted.
            labels.append(human == _ACCEPT)
            weights.append(HUMAN_WEIGHT)
        elif key in provisional_by_key:
            labels.append(provisional_by_key[key] == _ACCEPT)
            n_human = n_human_by_condition.get(condition_by_key.get(key, ""), 0)
            weights.append(seed_weight(n_human, w0=w0))
        else:
            continue  # uncurated candidate, no prior -> ranked but not a training row
        idx.append(i)

    training = WeightedTrainingSet(
        molecule_ids=[data.molecule_ids[i] for i in idx],
        feature_names=data.feature_names,
        X=data.X[idx],
        y=np.asarray(labels, dtype=bool),
        sample_weight=np.asarray(weights, dtype=np.float64),
        n_waiting=sum(
            int(code) != _UNCURATED or _to_str(key) in provisional_by_key
            for mid, key, code in zip(
                molecules["molecule_id"],
                molecules["molecule_key"],
                molecules["curation_label"],
                strict=True,
            )
            if _to_str(mid) in pending
        ),
    )
    return training, data


def weighted_training_set(
    project: ProjectRef, *, w0: float = DEFAULT_SEED_WEIGHT
) -> WeightedTrainingSet:
    """Assemble the ranker's weighted training set from a project's ``/features`` + ``/labels``.

    Every molecule carrying a human accept/reject (full weight) **or** a provisional ``/labels``
    prior (Deep-LASI / cross-condition seed, at its ``w₀/(1 + n_human)`` decayed weight) becomes a
    training row; a human label supersedes a provisional prior on the same molecule. Uncurated
    molecules with no prior are omitted from *training* (they are still ranked, never dropped —
    PRD §7.5). Carried labels enter training after a human accepts or rejects the
    current extraction. Read-only.

    Parameters
    ----------
    project:
        A [`Project`][tether.project.core.Project] or a path to a ``.tether`` store.
    w0:
        The cold-start seed weight ``w₀`` (default [`tether.ml.weighting.DEFAULT_SEED_WEIGHT`][],
        the PRD §11.2 tunable) provisional priors decay from.

    Raises
    ------
    KeyError
        No ``/features/table`` has been written (run ``compute_features`` first).
    FeatureCacheIncompleteError
        A human-labelled molecule has no feature row (a partial cache).
    """
    return _prepare(project, w0)[0]


#: Where the user confirms a carried label, by the names of the application's menu.
_CONFIRM_IN = "Curation → Reconcile trace generations"


def _refusal(training: WeightedTrainingSet, name: str) -> str | None:
    """Return why ``training`` cannot fit a ranker, else ``None``.

    It names the carried labels that wait: the user sees them in the list, and they do not train
    (#2651).
    """
    n = training.n_waiting
    some = "1 carried label" if n == 1 else f"{n} carried labels"
    wait = "waits" if n == 1 else "wait"
    if training.n_train == 0:
        if n == 0:
            return (
                f"{name} has no labeled molecules (human or provisional seed); cannot train a "
                "quality ranker"
            )
        return (
            f"{name} has {some} that {wait} for confirmation, and no other label can train the "
            f"ranker. Confirm {'it' if n == 1 else 'them'} in {_CONFIRM_IN}"
        )
    if 0 < training.n_good < training.n_train:
        return None
    # The words of train_quality_ranker, which refuses a single class too.
    only = "accepted" if training.n_good else "rejected"
    text = (
        "quality ranker needs both accepted and rejected examples to learn a ranking; "
        f"got only {only} labels"
    )
    return f"{text}. {some} {wait} for confirmation in {_CONFIRM_IN}" if n else text


def training_refusal(inputs: ScoringInputs) -> str | None:
    """Return why [`score_inputs`][] would refuse the labels of ``inputs``, else ``None``.

    It fits nothing, so a caller can ask it on the thread of the application's window (#2651).
    """
    return _refusal(inputs.training, inputs.project_name)


def _fit(training: WeightedTrainingSet, name: str) -> QualityRanker:
    """Fit the ranker on a weighted training set (accept = good), refusing an empty set loudly."""
    from tether.ml.gbranker import train_quality_ranker  # noqa: PLC0415

    refusal = _refusal(training, name)
    if refusal is not None:
        raise ValueError(refusal)
    # An all-unit-weight set (the common human-only project with no priors) fits identically to the
    # unweighted model — pass sample_weight=None so behaviour is unchanged when nothing is seeded.
    weights = (
        None if bool(np.all(training.sample_weight == HUMAN_WEIGHT)) else training.sample_weight
    )
    return train_quality_ranker(
        training.X, training.y, training.feature_names, sample_weight=weights
    )


# ``eq=False`` -> identity equality/hash, the precedent of the value objects above: it holds them.
@dataclass(frozen=True, eq=False)
class ScoringInputs:
    """Everything [`score_molecules`][] reads from a project, read once and held in memory (#639).

    [`read_scoring_inputs`][] makes it and [`score_inputs`][] fits and scores it, so a caller
    can read on one thread and fit on another: the fit then holds no project file open, and
    a write to the project is never refused while it runs. ``score_molecules(p)`` is exactly
    ``score_inputs(read_scoring_inputs(p))``: both use the default seed weight ``w₀``.

    Attributes
    ----------
    project_name:
        The file name of the project, for the messages of a refused fit.
    training:
        The weighted training set ([`WeightedTrainingSet`][]).
    dataset:
        The human-only view of every featured molecule
        ([`RankingDataset`][tether.project.ranking.RankingDataset]).
    """

    project_name: str
    training: WeightedTrainingSet
    dataset: RankingDataset


def _scoring_inputs(project: ProjectRef, w0: float) -> ScoringInputs:
    training, data = _prepare(project, w0)
    return ScoringInputs(project_name=_project_name(project), training=training, dataset=data)


def read_scoring_inputs(project: ProjectRef) -> ScoringInputs:
    """Read what [`score_molecules`][] fits on, and fit nothing (#639). Read-only.

    The provisional priors take the default seed weight
    [`DEFAULT_SEED_WEIGHT`][tether.ml.weighting.DEFAULT_SEED_WEIGHT].

    Raises
    ------
    KeyError
        No ``/features/table`` exists.
    FeatureCacheIncompleteError
        A human-labelled molecule has no feature row (a partial cache).
    """
    return _scoring_inputs(project, DEFAULT_SEED_WEIGHT)


def score_inputs(inputs: ScoringInputs) -> ScoredMolecules:
    """Fit the ranker on ``inputs`` and score every molecule; no file is opened (#639).

    The fit and the scores of [`score_molecules`][] for the project ``inputs`` was read from.

    Raises
    ------
    ValueError
        No labeled molecules (human or provisional), or only one class is labeled.
    """
    from tether.ml.ranking import rank_by_score  # noqa: PLC0415

    data = inputs.dataset
    ranker = _fit(inputs.training, inputs.project_name)
    scores = ranker.score(data.X)
    return ScoredMolecules(
        dataset=data, scores=scores, sweep=rank_by_score(data.molecule_ids, scores)
    )


def score_molecules(project: ProjectRef, *, w0: float = DEFAULT_SEED_WEIGHT) -> ScoredMolecules:
    """Train the ranker and score **every** molecule — one project read, one fit (PRD §7.5).

    Builds the weighted training set (human + decayed provisional priors), fits the model
    **once**, and scores every molecule (labeled *and* uncurated), returning the per-molecule
    ``P(good)`` scores, the fixed never-auto-drop quality **sweep** (highest quality first), and
    the human-only [`RankingDataset`][tether.project.ranking.RankingDataset] (its ``curation_label``
    marks
    which molecules are still uncurated). The shared train+score seam behind
    [`ranker_ranking`][] and the active-learning badge
    ([`tether.project.active.next_recommendation`][]), so neither re-reads or re-fits. Because
    ``QualityRanker.rank`` is exactly ``rank_by_score(ids, score(X))``, the ``sweep`` here is
    identical to [`ranker_ranking`][] while scoring only once. Read-only.

    Raises
    ------
    KeyError
        No ``/features/table`` exists.
    ValueError
        No labeled molecules (human or provisional), or only one class is labeled.
    """
    return score_inputs(_scoring_inputs(project, w0))


def _train_and_rank(
    project: ProjectRef, w0: float = DEFAULT_SEED_WEIGHT
) -> tuple[RankedTraces, RankingDataset]:
    """Train the ranker once and rank every molecule — shared by the ranking entry points.

    Delegates to [`score_molecules`][] (one project read, one fit), returning its fixed quality
    sweep and the human-only dataset so a caller that also needs the evaluation labels
    ([`ranker_precision_at_k`][]) reuses this single fit.
    """
    scored = score_molecules(project, w0=w0)
    return scored.sweep, scored.dataset


def train_ranker(project: ProjectRef, *, w0: float = DEFAULT_SEED_WEIGHT) -> QualityRanker:
    """Train the gradient-boosting quality ranker on a project's ``/features`` + ``/labels``.

    Fits [`tether.ml.gbranker.train_quality_ranker`][] on the molecules a human has
    accepted/rejected (full weight, accept = good) **plus** any provisional ``/labels`` priors
    (Deep-LASI / cross-condition seeds) folded in at their §7.5 cold-start-decayed weight
    (``w = w₀/(1 + n_human)``); a human label supersedes a provisional prior on the same molecule.
    Read-only.

    Parameters
    ----------
    project:
        A [`Project`][tether.project.core.Project] or a path to a ``.tether`` store.
    w0:
        The seed weight ``w₀`` provisional priors decay from (PRD §11.2).

    Raises
    ------
    KeyError
        No ``/features/table`` has been written (run ``compute_features`` first).
    FeatureCacheIncompleteError
        A human-labelled molecule has no feature row (a partial cache). The ranking and
        precision@k entry points stop the same way.
    ValueError
        The project has no labeled molecules (human or provisional), or only one class is labeled
        (needs both accepted and rejected examples — propagated from the model).
    """
    return _fit(weighted_training_set(project, w0=w0), _project_name(project))


def ranker_ranking(project: ProjectRef, *, w0: float = DEFAULT_SEED_WEIGHT) -> RankedTraces:
    """Rank **all** the project's molecules by predicted quality — never auto-drop (PRD §7.5).

    Trains on the labeled molecules (human + decayed provisional priors), then scores and ranks
    every molecule (labeled *and* uncurated), so the result is a permutation of the full candidate
    set — no molecule is dropped, including uncurated ones and any with undefined (``NaN``) features
    (scored natively). Read-only.

    Raises
    ------
    KeyError
        No ``/features/table`` exists.
    ValueError
        No labeled molecules (human or provisional), or only one class is labeled.
    """
    ranking, _ = _train_and_rank(project, w0)
    return ranking


def ranker_precision_at_k(project: ProjectRef, k: int, *, w0: float = DEFAULT_SEED_WEIGHT) -> float:
    """**Apparent** precision@k of the ranker over the project's **human**-labeled molecules.

    An **in-sample** fit diagnostic (PRD §7.5): the ranker is trained on the project's labels (human
    **plus** decayed provisional priors) and precision@k is measured over the ranking of the
    **human**-labeled molecules only — the provisional seeds train the model but are never scored as
    ground truth. Optimistically biased, so **not** the M5 ship gate — the honest held-out
    **prequential** median-across-videos uplift lands in its own later PR (oracle (d)). Compare it
    against [`tether.project.ranking.baseline_precision_at_k`][] for a same-project, same-``k``
    before/after read. Read-only.

    Raises
    ------
    KeyError
        No ``/features/table`` exists.
    ValueError
        No human-labeled molecules (precision@k is undefined), no labeled molecules to train on,
        only one class is labeled, or ``k`` is not a positive integer (propagated from
        [`tether.ml.ranking.precision_at_k`][]).
    """
    from tether.ml.ranking import precision_at_k  # noqa: PLC0415

    training, data = _prepare(project, w0)
    # Apparent precision@k is measured against human ground truth: it is undefined when a project
    # has no human labels — even if provisional seeds could train a model — so surface that loudly
    # *before* any fit (a provisional-only, single-class project would otherwise raise the model's
    # "both classes" error instead of this more precise one). Never a fabricated 0.
    if not data.is_good:
        raise ValueError(
            f"{_project_name(project)} has no human-labeled molecules; apparent precision@k "
            "is undefined"
        )
    ranker = _fit(training, _project_name(project))
    ranking = ranker.rank(data.molecule_ids, data.X)
    return precision_at_k(ranking.ranked_relevance(data.is_good), k)
