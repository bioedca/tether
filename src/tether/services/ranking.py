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
    "FeatureValue",
    "PresortFit",
    "PresortRead",
    "feature_values",
    "fit_presort",
    "format_value",
    "presorted_rows",
    "read_presort",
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
