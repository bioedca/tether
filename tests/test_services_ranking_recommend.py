# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The "recommended next" badges of one movie (#642, PRD §7.5).

[`recommended_rows`][tether.services.ranking.recommended_rows] reads only what the pre-sort
holds. The rules under test:

1. Its rows are the molecules that ``recommend_next`` names in turn over the same store and
   model (``score_molecules``), inside the one movie, most informative first.
2. A decided row and a row with no score are never badged; a movie with no candidate, or no
   row at all, gets none.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")

from test_services_ranking import ranked_store  # noqa: E402


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _library_picks(path, movie: str, decided: set[str], count: int) -> list[str]:
    """``recommend_next`` over ``score_molecules`` for one movie, taken in turn."""
    from tether.imaging.extract import read_molecules
    from tether.ml.active import recommend_next
    from tether.project.gbranking import score_molecules

    movies = {
        _text(m): _text(v)
        for m, v in zip(
            read_molecules(path)["molecule_id"], read_molecules(path)["movie_id"], strict=True
        )
    }
    scored = score_molecules(path)
    pairs = [
        (mid, float(s))
        for mid, s in zip(scored.dataset.molecule_ids, scored.scores, strict=True)
        if movies[mid] == movie
    ]
    ids = [mid for mid, _ in pairs]
    mask = np.array([mid in decided for mid in ids])
    out: list[str] = []
    while len(out) < count:
        badge = recommend_next(ids, [s for _, s in pairs], curated=mask)
        if badge is None:
            break
        out.append(badge.molecule_id)
        mask[ids.index(badge.molecule_id)] = True
    return out


def _movie_rows(path, movie: str) -> list[int]:
    from tether.imaging.extract import read_molecules

    return [i for i, m in enumerate(read_molecules(path)["movie_id"]) if _text(m) == movie]


def test_the_badges_are_recommend_next_in_turn_for_the_same_store_and_model(tmp_path) -> None:
    from tether.services.ranking import fit_presort, read_presort, recommended_rows

    project, _ = ranked_store(tmp_path, movies=2, per_movie=12, labeled=4)
    path = project.path
    read = read_presort(path)
    fit = fit_presort(read)
    id_of_row = {row: mid for mid, row in read.row_of_id.items()}
    for movie in ("mov-1", "mov-2"):
        rows = _movie_rows(path, movie)
        decided = rows[:4]  # ranked_store labels the first rows of each movie
        for count in (1, 3, 5):
            badged = recommended_rows(read, fit.score_by_row, rows, decided, count=count)
            expected = _library_picks(path, movie, {id_of_row[r] for r in decided}, count)
            assert [id_of_row[r] for r in badged] == expected
            assert len(badged) == count
            assert not set(badged) & set(decided)
            assert set(badged) <= set(rows)


def test_no_badge_for_a_decided_or_unscored_row(tmp_path) -> None:
    from tether.ml.active import DEFAULT_RECOMMEND_COUNT
    from tether.services.ranking import fit_presort, read_presort, recommended_rows

    project, _ = ranked_store(tmp_path, movies=1, per_movie=10, labeled=6)
    read = read_presort(project.path)
    fit = fit_presort(read)
    rows = list(range(10))
    # Four undecided rows, fewer than the default count: each is badged once.
    badged = recommended_rows(read, fit.score_by_row, rows, rows[:6])
    assert sorted(badged) == [6, 7, 8, 9] and DEFAULT_RECOMMEND_COUNT > 4
    scores = dict(fit.score_by_row)
    scores[7] = math.nan
    del scores[8]
    assert sorted(recommended_rows(read, scores, rows, rows[:6])) == [6, 9]
    assert recommended_rows(read, fit.score_by_row, rows, rows) == ()
    assert recommended_rows(read, fit.score_by_row, [], []) == ()
