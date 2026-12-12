# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-core active-learning "recommended next" non-reordering badge (M5, FR-ML; PRD §7.5).

Locks :mod:`tether.ml.active`: the uncertainty-sampling informativeness peaks at the ``p=0.5``
decision boundary and is symmetric about it; :func:`recommend_next` names the single
**uncurated** molecule of maximal uncertainty, breaks ties deterministically on ``molecule_id``,
never picks a curated molecule or an unscored (``NaN``) one, and returns ``None`` rather than a
fabricated pick when nothing remains — all as a pure read that never mutates its inputs (the
non-reordering guarantee). :func:`recommend_batch` (#642) gives the picks of
:func:`recommend_next` in turn, ``DEFAULT_RECOMMEND_COUNT`` of them unless told otherwise.
Pure NumPy -> the base CI matrix.
"""

from __future__ import annotations

import pytest

pytest.importorskip("numpy")

import numpy as np  # noqa: E402

from tether.ml.active import (  # noqa: E402
    BOUNDARY,
    DEFAULT_RECOMMEND_COUNT,
    NextBadge,
    informativeness,
    recommend_batch,
    recommend_next,
)

# --- informativeness (uncertainty sampling: 1 - |2p - 1|) ---------------------


def test_informativeness_peaks_at_the_decision_boundary() -> None:
    assert BOUNDARY == 0.5
    # Maximal (1.0) at p=0.5, zero at a confident p in {0, 1}.
    assert informativeness([0.5])[0] == pytest.approx(1.0)
    assert informativeness([0.0])[0] == pytest.approx(0.0)
    assert informativeness([1.0])[0] == pytest.approx(0.0)


def test_informativeness_is_symmetric_and_monotone_in_distance_to_boundary() -> None:
    u = informativeness([0.5, 0.7, 0.9, 0.3, 0.1])
    # symmetric about 0.5: p and 1-p are equally informative.
    assert u[1] == pytest.approx(u[3])  # 0.7 vs 0.3
    assert u[2] == pytest.approx(u[4])  # 0.9 vs 0.1
    # monotone decreasing as the score moves away from the boundary.
    assert u[0] > u[1] > u[2]
    assert u.tolist() == pytest.approx([1.0, 0.6, 0.2, 0.6, 0.2])


def test_informativeness_nan_propagates_not_fabricated() -> None:
    # An unscored molecule (NaN, never a fabricated 0) yields NaN informativeness, so it is not
    # comparable and can never be selected — but is never coerced to a finite value.
    u = informativeness([0.5, np.nan, 0.9])
    assert u[0] == pytest.approx(1.0)
    assert np.isnan(u[1])
    assert u[2] == pytest.approx(0.2)


def test_informativeness_rejects_out_of_range_and_infinite_and_non_1d() -> None:
    with pytest.raises(ValueError, match="probabilities in .0, 1."):
        informativeness([0.5, 1.5])
    with pytest.raises(ValueError, match="probabilities in .0, 1."):
        informativeness([-0.1, 0.5])
    with pytest.raises(ValueError, match="finite"):
        informativeness([0.5, np.inf])
    with pytest.raises(ValueError, match="1-D"):
        informativeness([[0.5, 0.5], [0.5, 0.5]])


# --- recommend_next: the uncurated, most-uncertain pick -----------------------


def test_recommend_next_picks_the_most_uncertain_uncurated() -> None:
    ids = ["a", "b", "c", "d"]
    scores = [0.95, 0.55, 0.05, 0.60]  # b (0.55) is nearest the 0.5 boundary
    curated = np.zeros(4, dtype=bool)
    badge = recommend_next(ids, scores, curated=curated)
    assert isinstance(badge, NextBadge)
    assert badge.molecule_id == "b"
    assert badge.score == pytest.approx(0.55)
    assert badge.informativeness == pytest.approx(0.9)


def test_recommend_next_breaks_ties_on_ascending_molecule_id() -> None:
    # Two equally-uncertain candidates (both at 0.5) -> the ascending molecule_id wins,
    # deterministic across platforms (the rank_by_score precedent).
    badge = recommend_next(["m2", "m1"], [0.5, 0.5], curated=np.zeros(2, dtype=bool))
    assert badge is not None
    assert badge.molecule_id == "m1"


def test_recommend_next_never_picks_a_curated_molecule() -> None:
    # "a" is nearest the boundary but already curated -> the still-uncurated "b" is returned.
    curated = np.array([True, False])
    badge = recommend_next(["a", "b"], [0.5, 0.9], curated=curated)
    assert badge is not None
    assert badge.molecule_id == "b"


def test_recommend_next_returns_none_when_all_curated() -> None:
    badge = recommend_next(["a", "b"], [0.5, 0.9], curated=np.array([True, True]))
    assert badge is None


def test_recommend_next_excludes_unscored_and_returns_none_if_no_finite_candidate() -> None:
    # A NaN (unscored) uncurated molecule is not a candidate (can't claim it's most informative),
    # but is never dropped from the set; with no finite-scored uncurated molecule -> None.
    assert recommend_next(["a"], [np.nan], curated=np.array([False])) is None
    # Mixed: the finite-scored uncurated molecule is chosen, the NaN one skipped.
    badge = recommend_next(["a", "b"], [np.nan, 0.6], curated=np.array([False, False]))
    assert badge is not None
    assert badge.molecule_id == "b"


def test_recommend_next_is_a_pure_read_that_does_not_mutate_inputs() -> None:
    # The non-reordering guarantee at the pure layer: recommend_next returns an annotation and
    # touches no ordering — the inputs it was handed come back unchanged.
    ids = ["a", "b", "c"]
    scores = np.array([0.9, 0.5, 0.1])
    curated = np.array([False, False, True])
    scores_before = scores.copy()
    curated_before = curated.copy()
    badge = recommend_next(ids, scores, curated=curated)
    assert badge is not None and badge.molecule_id == "b"
    assert ids == ["a", "b", "c"]
    assert np.array_equal(scores, scores_before)
    assert np.array_equal(curated, curated_before)


def test_recommend_next_validates_alignment_uniqueness_and_mask() -> None:
    curated2 = np.zeros(2, dtype=bool)
    with pytest.raises(ValueError, match="align"):
        recommend_next(["a", "b", "c"], [0.5, 0.5], curated=curated2)
    with pytest.raises(ValueError, match="unique"):
        recommend_next(["a", "a"], [0.5, 0.5], curated=curated2)
    with pytest.raises(ValueError, match="boolean mask"):
        recommend_next(["a", "b"], [0.5, 0.5], curated=np.array([0, 1]))
    with pytest.raises(ValueError, match="boolean mask"):
        recommend_next(["a", "b"], [0.5, 0.5], curated=np.zeros((2, 1), dtype=bool))
    with pytest.raises(ValueError, match="probabilities in .0, 1."):
        recommend_next(["a", "b"], [0.5, 1.7], curated=curated2)


# --- recommend_batch: the badges of one movie's pass (#642) -------------------


def _iterated(ids: list[str], scores: list[float], curated: list[bool], n: int) -> list[str]:
    """The picks of recommend_next in turn, each pick counted as curated after it is made."""
    mask = np.asarray(curated, dtype=bool)
    out: list[str] = []
    while len(out) < n:
        badge = recommend_next(ids, scores, curated=mask)
        if badge is None:
            break
        out.append(badge.molecule_id)
        mask[ids.index(badge.molecule_id)] = True
    return out


def test_recommend_batch_is_recommend_next_taken_in_turn() -> None:
    rng = np.random.default_rng(642)
    ids = [f"m{i:02d}" for i in range(30)]
    scores = rng.uniform(0.0, 1.0, size=30).round(2).tolist()  # rounding makes ties
    scores[4] = float("nan")
    curated = (rng.uniform(size=30) < 0.3).tolist()
    for n in (1, 3, DEFAULT_RECOMMEND_COUNT, 40):
        batch = recommend_batch(ids, scores, curated=curated, count=n)
        assert [b.molecule_id for b in batch] == _iterated(ids, scores, curated, n)
    first = recommend_batch(ids, scores, curated=curated, count=1)[0]
    assert first == recommend_next(ids, scores, curated=np.asarray(curated))


def test_recommend_batch_default_count_and_fewer_candidates() -> None:
    assert DEFAULT_RECOMMEND_COUNT == 5
    ids = [f"m{i}" for i in range(8)]
    scores = [0.1, 0.45, 0.5, 0.52, 0.6, 0.9, 0.3, 0.7]
    batch = recommend_batch(ids, scores, curated=np.zeros(8, dtype=bool))
    assert len(batch) == DEFAULT_RECOMMEND_COUNT
    assert batch[0].molecule_id == "m2"  # nearest the boundary first
    informative = [b.informativeness for b in batch]
    assert informative == sorted(informative, reverse=True)
    two_left = np.array([True] * 6 + [False] * 2)
    assert [b.molecule_id for b in recommend_batch(ids, scores, curated=two_left)] == ["m7", "m6"]
    assert recommend_batch(ids, scores, curated=np.ones(8, dtype=bool)) == ()


def test_recommend_batch_does_not_mutate_its_inputs_and_refuses_a_bad_count() -> None:
    ids = ["a", "b", "c"]
    scores = np.array([0.4, 0.5, 0.6])
    curated = np.array([False, False, True])
    recommend_batch(ids, scores, curated=curated, count=2)
    assert curated.tolist() == [False, False, True]
    assert scores.tolist() == [0.4, 0.5, 0.6]
    for bad in (0, -1, 1.5, True):
        with pytest.raises(ValueError, match="count must be an integer"):
            recommend_batch(ids, scores, curated=curated, count=bad)  # type: ignore[arg-type]
