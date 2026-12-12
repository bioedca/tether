# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The reads and the fit behind the application's ranker pre-sort (#639, PRD §7.5).

When a project opens, the application sorts the traces of each movie by the quality ranker
and shows, beside the trace, its score and its feature values. These functions do that work
for it, and they write nothing. Like [`tether.services.notices`][], they are plain functions
rather than registered service commands: a pre-sort changes what the list shows and stores
nothing, so it is not an action with a request (ADR-0100). They import the core only when
they run.

The work is in two parts, so that no project file is open while the model fits:

1. [`read_presort`][] reads the project once, on the thread that writes the project: the
   feature values of every molecule, and the training set that
   [`score_molecules`][tether.project.gbranking.score_molecules] fits on.
2. [`fit_presort`][] fits that model and scores every molecule, with no file open, so it can
   run on a background thread while the curator keeps working. Its scores are the scores of
   ``score_molecules`` for the same project.

[`presorted_rows`][] then gives the list order: the movies stay in file order, and the rows
of each movie follow [`ranker_ranking`][tether.project.gbranking.ranker_ranking]. The ranker
only reorders. It never hides, rejects or drops a row (PRD §7.5): a row with no score comes
after the scored rows of its movie, in file order.

[`FEATURE_DISPLAY`][] names each feature and its unit, from the ``/features/table`` reference
(``docs/reference/tether-format.md``).

[`similar_traces`][] is the read behind "Find similar" (#641, PRD §7.5 "find traces like
these"): the molecules nearest one molecule in feature space, inside its movie or its
condition. It writes nothing either.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from tether.project.gbranking import ScoringInputs

__all__ = [
    "BLEACH_DETECTOR_TEXT",
    "FEATURE_DISPLAY",
    "SECOND_MOLECULE_FEATURE",
    "SIMILAR_SCOPES",
    "FeatureValue",
    "PresortFit",
    "PresortRead",
    "SimilarTrace",
    "SimilarTraces",
    "feature_values",
    "fit_presort",
    "format_value",
    "presorted_rows",
    "read_presort",
    "similar_traces",
]

#: ``feature name -> (label, unit)`` for the panel beside the trace, in the order of
#: [`FEATURE_NAMES`][tether.ml.features.FEATURE_NAMES]. A feature that a newer cache records
#: and this map does not name is shown by its own name, with no unit.
FEATURE_DISPLAY: dict[str, tuple[str, str]] = {
    "n_frames": ("Analysis window", "frames"),
    "total_intensity": ("Total intensity, mean(D + A)", "trace intensity"),
    "snr": ("Signal-to-noise, mean(D + A) / std(D + A)", "dimensionless"),
    "fret_mean": ("Mean apparent E", "dimensionless"),
    "fret_var": ("Variance of apparent E", "dimensionless"),
    "anticorr_lag0": ("Donor-acceptor correlation at lag 0", "dimensionless"),
    "anticorr_lag1_magnitude": ("|Cross-correlation| at lag 1", "dimensionless"),
    "neighbor_distance": ("Distance to the nearest spot", "pixels"),
    "aperture_overlap": ("Second molecule in the aperture", "flag"),
}

#: The feature that is the PRD's second-molecule-in-aperture flag (``1.0`` set, ``0.0`` not).
SECOND_MOLECULE_FEATURE = "aperture_overlap"

#: What the panel says of the PRD's single-anticorrelated-acceptor-then-donor-bleach
#: detector. No version of the feature cache computes it yet
#: ([`tether.ml.features`][] lists it as a later unit), so the panel names the flag and says
#: so, and never shows a value that was not computed.
BLEACH_DETECTOR_TEXT = "not computed by this version"


@dataclass(frozen=True)
class FeatureValue:
    """One feature of one molecule, as the panel shows it.

    Attributes
    ----------
    name:
        The column name in ``/features/table``.
    label, unit:
        The words and the unit the panel shows ([`FEATURE_DISPLAY`][]).
    value:
        The stored value; ``NaN`` where the feature is not defined for the molecule.
    """

    name: str
    label: str
    unit: str
    value: float


def format_value(value: float, unit: str) -> str:
    """Return the text of a value: ``"undefined"`` for ``NaN``, ``"yes"``/``"no"`` for a flag."""
    if math.isnan(value):
        return "undefined"
    if unit == "flag":
        return "yes" if value >= 0.5 else "no"
    if unit == "frames":
        return str(int(round(value)))
    return f"{value:.4g}"


@dataclass(frozen=True, eq=False)
class PresortRead:
    """What [`read_presort`][] read from a project, for the panel and for [`fit_presort`][].

    Attributes
    ----------
    feature_names:
        The column order of each entry of ``features_by_row``.
    features_by_row:
        The feature vector of each ``/molecules`` row that has a feature row, by row index.
    inputs:
        What the fit reads, or ``None`` when no model can be fitted.
    reason:
        Why no model can be fitted, or ``None`` when ``inputs`` is set.
    row_of_id:
        The ``/molecules`` row of each ``molecule_id``.
    """

    feature_names: tuple[str, ...] = ()
    features_by_row: dict[int, tuple[float, ...]] = field(default_factory=dict)
    inputs: ScoringInputs | None = None
    reason: str | None = None
    row_of_id: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class PresortFit:
    """The outcome of [`fit_presort`][].

    Attributes
    ----------
    rank_by_row:
        The 0-based place of each scored ``/molecules`` row in the ranking, best first.
    score_by_row:
        The ``P(good)`` score of each scored ``/molecules`` row.
    n_train, n_good:
        How many labeled molecules the model fitted on, and how many of them are accepts.
    reason:
        Why no model was fitted, else ``None``; the two maps are then empty.
    """

    rank_by_row: dict[int, int] = field(default_factory=dict)
    score_by_row: dict[int, float] = field(default_factory=dict)
    n_train: int = 0
    n_good: int = 0
    reason: str | None = None


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _molecule_rows(path: Path) -> dict[str, int]:
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        if "molecules" not in f or TABLE not in f["molecules"]:
            return {}
        ids = f["molecules"][TABLE].fields("molecule_id")[:]
    return {_text(mid): row for row, mid in enumerate(ids)}


def read_presort(project_path: str | Path) -> PresortRead:
    """Read the feature values and the training set of a project. Read-only (#639).

    Each read opens the project and closes it again before this returns. No exception for a
    project that cannot be ranked: the result then has a ``reason`` instead of ``inputs``,
    and it keeps the feature values when there are any.

    - No ``/features/table``: no feature values and no model.
    - A human label with no feature row (a partial cache): the feature values, no model.
    - A feature row that does not match a molecule: no feature values and no model.
    """
    from tether.project.gbranking import (  # noqa: PLC0415
        FeatureCacheIncompleteError,
        read_scoring_inputs,
    )
    from tether.project.ranking import ranking_dataset  # noqa: PLC0415

    path = Path(project_path)
    row_of_id = _molecule_rows(path)
    inputs = None
    reason = None
    try:
        inputs = read_scoring_inputs(path)
        dataset = inputs.dataset
    except KeyError:
        return PresortRead(
            reason="the project has no feature values (run compute_features on it)",
            row_of_id=row_of_id,
        )
    except FeatureCacheIncompleteError as exc:
        reason = (
            f"{len(exc.molecule_ids)} labeled molecule(s) have no feature values "
            "(run compute_features on the project again)"
        )
        dataset = ranking_dataset(path)
    except ValueError as exc:
        return PresortRead(reason=f"the feature values do not match: {exc}", row_of_id=row_of_id)
    features = {
        row_of_id[mid]: tuple(float(v) for v in dataset.X[i])
        for i, mid in enumerate(dataset.molecule_ids)
        if mid in row_of_id
    }
    return PresortRead(
        feature_names=tuple(dataset.feature_names),
        features_by_row=features,
        inputs=inputs,
        reason=reason,
        row_of_id=row_of_id,
    )


def fit_presort(read: PresortRead) -> PresortFit:
    """Fit the ranker on ``read`` and score every featured molecule; opens no file (#639).

    The scores and the order are those of
    [`score_molecules`][tether.project.gbranking.score_molecules] for the project ``read``
    came from. A project with no labels, or with labels of one class only, gives a
    [`PresortFit`][] with the reason and no scores.
    """
    from tether.project.gbranking import score_inputs  # noqa: PLC0415

    if read.inputs is None:
        return PresortFit(reason=read.reason or "no model")
    try:
        scored = score_inputs(read.inputs)
    except ValueError as exc:
        return PresortFit(reason=str(exc))
    rows = read.row_of_id
    ids = scored.dataset.molecule_ids
    score_by_row = {
        rows[mid]: float(score)
        for mid, score in zip(ids, scored.scores, strict=True)
        if mid in rows
    }
    rank_by_row = {
        rows[mid]: place for place, mid in enumerate(scored.sweep.molecule_ids) if mid in rows
    }
    training = read.inputs.training
    return PresortFit(
        rank_by_row=rank_by_row,
        score_by_row=score_by_row,
        n_train=training.n_train,
        n_good=training.n_good,
    )


def presorted_rows(movie_of_row: Sequence[str | None], rank_by_row: Mapping[int, int]) -> list[int]:
    """Return the order of a pre-sort: each movie's rows by rank, the movies in file order.

    ``movie_of_row`` is the ``movie_id`` of each row in file order (``None`` for a row with
    no movie). A movie keeps the place of its first row. Inside it, the rows with a rank come
    first, best first, then the rows with none in file order. The result is a permutation of
    ``range(len(movie_of_row))``: no row is dropped.
    """
    groups: dict[str | None, list[int]] = {}
    for row, movie in enumerate(movie_of_row):
        groups.setdefault(movie, []).append(row)
    order: list[int] = []
    for rows in groups.values():
        ranked = sorted((r for r in rows if r in rank_by_row), key=rank_by_row.__getitem__)
        order += ranked + [r for r in rows if r not in rank_by_row]
    return order


def feature_values(names: Iterable[str], vector: Sequence[float]) -> tuple[FeatureValue, ...]:
    """Pair a feature vector with the label and the unit of each of its ``names``."""
    out = []
    for name, value in zip(names, vector, strict=True):
        label, unit = FEATURE_DISPLAY.get(name, (name, ""))
        out.append(FeatureValue(name=name, label=label, unit=unit, value=float(value)))
    return tuple(out)


# --- "find traces like these" (#641) ------------------------------------------------------

#: The scopes of [`similar_traces`][]: the reference's movie (the default), or every movie of
#: its condition in the project.
SIMILAR_SCOPES = ("movie", "condition")


@dataclass(frozen=True)
class SimilarTrace:
    """One molecule of a [`SimilarTraces`][] result.

    Attributes
    ----------
    row:
        The molecule's ``/molecules`` row.
    molecule_id, molecule_key:
        Its identity.
    distance:
        The standardized feature-space distance to the reference
        ([`tether.ml.similarity`][]).
    rank:
        Its 1-based place in the result, the nearest first.
    """

    row: int
    molecule_id: str
    molecule_key: str
    distance: float
    rank: int


@dataclass(frozen=True)
class SimilarTraces:
    """The outcome of [`similar_traces`][].

    Attributes
    ----------
    row:
        The reference's ``/molecules`` row.
    scope:
        ``"movie"`` or ``"condition"`` ([`SIMILAR_SCOPES`][]).
    scope_id:
        The ``movie_id`` or the ``condition_id`` the result is inside.
    results:
        The molecules of the scope nearest the reference first, the reference left out.
    features:
        The labels of the features that the distance reads: each one varies over the
        searchable molecules, and each counts the same after its standardization.
    constant_features:
        The labels of the features with one value for every searchable molecule. They add
        nothing to any distance.
    n_unsearchable:
        How many molecules of the scope have an undefined feature value, so no distance.
        They are not in ``results`` and stay in the project.
    reason:
        Why there is no result, else ``None``.
    """

    row: int
    scope: str
    scope_id: str = ""
    results: tuple[SimilarTrace, ...] = ()
    features: tuple[str, ...] = ()
    constant_features: tuple[str, ...] = ()
    n_unsearchable: int = 0
    reason: str | None = None


def _scope_columns(path: Path) -> tuple[list[str], list[str], list[str], list[str]]:
    import h5py  # noqa: PLC0415

    from tether.io.schema import TABLE  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        if "molecules" not in f or TABLE not in f["molecules"]:
            return [], [], [], []
        table = f["molecules"][TABLE]
        columns = [
            [_text(v) for v in table.fields(name)[:]]
            for name in ("molecule_id", "molecule_key", "movie_id", "condition_id")
        ]
    return columns[0], columns[1], columns[2], columns[3]


def similar_traces(project_path: str | Path, row: int, *, scope: str = "movie") -> SimilarTraces:
    """Rank the molecules of ``row``'s movie or condition by their similarity to it (#641).

    The ranking is that of [`similar_molecules`][tether.project.features.similar_molecules]
    for the molecule of ``/molecules`` row ``row``, over the project's whole feature cache,
    with only the molecules of the scope kept, in the same order and with the same
    distances. So a molecule's distance does not change with the scope. Read-only: each read
    opens the project and closes it again before this returns.

    Not an exception but a ``reason``, with no results: no ``/molecules`` row ``row``, no
    feature values, a reference with no feature row or an undefined value, and the scope
    ``"condition"`` for a molecule with no condition.

    Raises
    ------
    ValueError
        ``scope`` is not one of [`SIMILAR_SCOPES`][].
    """
    import numpy as np  # noqa: PLC0415

    from tether.ml.similarity import build_similarity_index  # noqa: PLC0415
    from tether.project.features import feature_matrix  # noqa: PLC0415

    if scope not in SIMILAR_SCOPES:
        raise ValueError(f"scope must be one of {SIMILAR_SCOPES}, got {scope!r}")
    path = Path(project_path)
    ids, keys, movies, conditions = _scope_columns(path)
    if not 0 <= row < len(ids):
        return SimilarTraces(row=row, scope=scope, reason="the molecule is not in the project")
    scope_of = movies if scope == "movie" else conditions
    scope_id = scope_of[row]
    if not scope_id:
        what = "movie" if scope == "movie" else "condition"
        return SimilarTraces(row=row, scope=scope, reason=f"the molecule has no {what}")
    try:
        stored = feature_matrix(path)
        index = build_similarity_index(stored)
    except KeyError:
        return SimilarTraces(
            row=row,
            scope=scope,
            scope_id=scope_id,
            reason="the project has no feature values (run compute_features on it)",
        )
    except ValueError as exc:
        return SimilarTraces(
            row=row,
            scope=scope,
            scope_id=scope_id,
            reason=f"the feature values do not match: {exc}",
        )
    try:
        neighbors = index.query(ids[row])
    except KeyError:
        reason = "the molecule has no feature values (run compute_features on the project again)"
        return SimilarTraces(row=row, scope=scope, scope_id=scope_id, reason=reason)
    except ValueError:
        reason = "the molecule has an undefined feature value, so it has no distance"
        return SimilarTraces(row=row, scope=scope, scope_id=scope_id, reason=reason)
    row_of_id = {mid: r for r, mid in enumerate(ids)}
    in_scope = [
        n
        for n in neighbors
        if n.molecule_id in row_of_id and scope_of[row_of_id[n.molecule_id]] == scope_id
    ]
    results = tuple(
        SimilarTrace(
            row=row_of_id[n.molecule_id],
            molecule_id=n.molecule_id,
            molecule_key=keys[row_of_id[n.molecule_id]],
            distance=float(n.distance),
            rank=place,
        )
        for place, n in enumerate(in_scope, start=1)
    )
    # The index scales each feature by its std over the searchable molecules, and a feature
    # whose std is 0 there adds 0 to every distance (build_similarity_index).
    matrix = np.asarray(stored.matrix, dtype=np.float64)
    searchable = matrix[np.isfinite(matrix).all(axis=1)]
    varies = (
        searchable.std(axis=0) > 0.0
        if searchable.shape[0]
        else np.zeros(len(index.feature_names), bool)
    )
    labels = [FEATURE_DISPLAY.get(name, (name, ""))[0] for name in index.feature_names]
    return SimilarTraces(
        row=row,
        scope=scope,
        scope_id=scope_id,
        results=results,
        features=tuple(label for label, v in zip(labels, varies, strict=True) if v),
        constant_features=tuple(label for label, v in zip(labels, varies, strict=True) if not v),
        n_unsearchable=sum(
            1
            for mid in index.unindexed_ids
            if mid in row_of_id and scope_of[row_of_id[mid]] == scope_id
        ),
    )
