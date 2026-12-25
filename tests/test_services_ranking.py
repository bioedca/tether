# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The reads and the fit behind the application's ranker pre-sort (#639, PRD §7.5).

The rules under test:

1. ``score_inputs(read_scoring_inputs(p))`` gives the scores and the sweep of
   ``score_molecules(p)``: the read and the fit can run on two threads with no change.
2. [`fit_presort`][tether.services.ranking.fit_presort] orders each movie's rows as
   ``ranker_ranking`` orders them, and [`presorted_rows`][tether.services.ranking.presorted_rows]
   keeps the movies in file order and drops no row.
3. With no feature cache, with labels of one class, or with no labels, no model is fitted and
   the result says why.
4. The feature values of a row are the values ``compute_features`` returned for it, with the
   name and the unit of each.

The store builder [`ranked_store`][] is shared with ``tests/test_gui_presort.py``.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("h5py")
pytest.importorskip("sklearn")


def _channels(rng: np.random.Generator, good: list[bool], t: int = 40) -> tuple[np.ndarray, ...]:
    """Clean, anticorrelated traces where ``good`` is set; noisy, uncorrelated ones elsewhere."""
    n = len(good)
    donor = np.empty((n, t))
    acceptor = np.empty((n, t))
    for i, is_good in enumerate(good):
        if is_good:
            d = rng.normal(600.0, 8.0, size=t)
            donor[i] = d
            acceptor[i] = 1400.0 - d + rng.normal(0.0, 8.0, size=t)
        else:
            donor[i] = rng.normal(250.0, 130.0, size=t)
            acceptor[i] = rng.normal(250.0, 130.0, size=t)
    return donor, acceptor


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def ranked_store(
    tmp_path: Path,
    *,
    movies: int = 2,
    per_movie: int = 10,
    labeled: int = 6,
    features: bool = True,
    one_class: bool = False,
    name: str = "ranked.tether",
):
    """A ``.tether`` of ``movies`` movies, its feature cache and labels -> ``(project, keys)``.

    In each movie the rows alternate good and bad; the first ``labeled`` rows of each movie
    are accepted (good) or rejected (bad), and the rest are left undecided. ``one_class``
    accepts the labeled rows only. ``keys`` is in ``/molecules`` order.
    """
    from _analysis_store import PARSED, _mols_traces_movie, build_store_with_channels, reg_map
    from tether.imaging.extract import read_molecules, write_extraction
    from tether.project import Project
    from tether.project.features import compute_features

    rng = np.random.default_rng(639)
    goods = [[(i + m) % 2 == 0 for i in range(per_movie)] for m in range(movies)]
    project, _ = build_store_with_channels(tmp_path, *_channels(rng, goods[0]), name=name)
    path = Path(project.path)
    for m in range(1, movies):
        mols, traces, meta = _mols_traces_movie(*_channels(rng, goods[m]))
        write_extraction(
            path,
            # The molecule keys hash the movie's checksum, so each movie needs its own.
            movie=dataclasses.replace(meta, movie_id=f"mov-{m + 1}", sha256=f"{m:x}" * 64),
            molecules=mols,
            traces=traces,
            parsed=PARSED,
            registration_map=reg_map(),
        )
    project = Project.open(path)
    keys = [_text(k) for k in read_molecules(path)["molecule_key"]]
    if features:
        compute_features(project)
    for m in range(movies):
        for i in range(labeled):
            key = keys[m * per_movie + i]
            if one_class or goods[m][i]:
                project.accept(key)
            else:
                project.reject(key)
    return project, keys


def _movie_of_rows(path: Path) -> list[str]:
    from tether.imaging.extract import read_molecules

    return [_text(m) for m in read_molecules(path)["movie_id"]]


def _ids(path: Path) -> list[str]:
    from tether.imaging.extract import read_molecules

    return [_text(m) for m in read_molecules(path)["molecule_id"]]


def test_the_split_read_and_fit_score_as_score_molecules_does(tmp_path) -> None:
    from tether.project.gbranking import read_scoring_inputs, score_inputs, score_molecules

    project, _ = ranked_store(tmp_path)
    whole = score_molecules(project.path)
    split = score_inputs(read_scoring_inputs(project.path))
    assert split.sweep.molecule_ids == whole.sweep.molecule_ids
    np.testing.assert_array_equal(split.scores, whole.scores)
    assert split.dataset.molecule_ids == whole.dataset.molecule_ids


def test_each_movie_follows_ranker_ranking_and_no_row_is_dropped(tmp_path) -> None:
    from tether.project.gbranking import ranker_ranking
    from tether.services.ranking import fit_presort, presorted_rows, read_presort

    project, keys = ranked_store(tmp_path, movies=3)
    read = read_presort(project.path)
    assert read.inputs is not None and read.reason is None
    fit = fit_presort(read)
    assert fit.reason is None
    assert fit.n_train == 18 and fit.n_good == 9
    assert sorted(fit.rank_by_row) == list(range(len(keys)))

    movies = _movie_of_rows(project.path)
    order = presorted_rows(movies, fit.rank_by_row)
    assert sorted(order) == list(range(len(keys)))  # a permutation: nothing dropped
    ranking = ranker_ranking(project.path).molecule_ids
    ids = _ids(project.path)
    for movie in dict.fromkeys(movies):  # the movies stay in file order
        listed = [ids[r] for r in order if movies[r] == movie]
        assert listed == [mid for mid in ranking if movies[ids.index(mid)] == movie]
    assert [movies[r] for r in order] == sorted(movies, key=list(dict.fromkeys(movies)).index)


def test_a_row_with_no_rank_follows_the_ranked_rows_of_its_movie() -> None:
    from tether.services.ranking import presorted_rows

    movies = ["a", "a", "b", "a", "b", None]
    rank = {0: 3, 1: 0, 2: 2, 4: 1}
    assert presorted_rows(movies, rank) == [1, 0, 3, 4, 2, 5]
    # With no rank, each movie keeps its file order and the movies are grouped.
    assert presorted_rows(movies, {}) == [0, 1, 3, 2, 4, 5]


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"features": False}, "no feature values"),
        ({"one_class": True}, "both"),
        ({"labeled": 0}, "no labeled molecules"),
    ],
    ids=["no-features", "one-class", "no-labels"],
)
def test_no_model_is_fitted_and_the_reason_is_given(tmp_path, kwargs, reason) -> None:
    from tether.services.ranking import fit_presort, read_presort

    project, _ = ranked_store(tmp_path, **kwargs)
    read = read_presort(project.path)
    fit = fit_presort(read)
    assert fit.rank_by_row == {} and fit.score_by_row == {}
    assert fit.reason is not None and reason in fit.reason
    # The feature values stay available whenever the cache exists.
    assert bool(read.features_by_row) == kwargs.get("features", True)


def test_the_feature_values_are_those_compute_features_returned(tmp_path) -> None:
    from tether.project.features import compute_features
    from tether.services.ranking import (
        FEATURE_DISPLAY,
        feature_values,
        format_value,
        read_presort,
    )

    project, _ = ranked_store(tmp_path, features=False)
    stored = compute_features(project)
    read = read_presort(project.path)
    assert read.feature_names == stored.feature_names
    ids = _ids(project.path)
    for i, mid in enumerate(stored.molecule_ids):
        row = ids.index(mid)
        np.testing.assert_array_equal(read.features_by_row[row], stored.matrix[i])
    values = feature_values(read.feature_names, read.features_by_row[0])
    assert [v.name for v in values] == list(stored.feature_names)
    assert all((v.label, v.unit) == FEATURE_DISPLAY[v.name] for v in values)
    assert format_value(math.nan, "pixels") == "undefined"
    assert format_value(1.0, "flag") == "yes" and format_value(0.0, "flag") == "no"
    assert format_value(24.0, "frames") == "24"


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan], ids=["inf", "-inf", "nan"])
def test_a_non_finite_value_has_a_text_in_every_unit(value) -> None:
    """#1885: a frame count of infinity raised ``OverflowError``."""
    from tether.services.ranking import FEATURE_DISPLAY, format_value

    units = {unit for _label, unit in FEATURE_DISPLAY.values()} | {""}
    assert "frames" in units and "flag" in units
    assert {unit: format_value(value, unit) for unit in units} == dict.fromkeys(units, "undefined")


def test_a_partial_cache_keeps_the_feature_values_but_fits_no_model(tmp_path) -> None:
    from tether.project.features import compute_features
    from tether.services.ranking import fit_presort, read_presort

    project, keys = ranked_store(tmp_path, features=False)
    # Feature the second half only: the labeled first rows of the first movie have no row.
    compute_features(project, molecule_keys=keys[len(keys) // 2 :])
    read = read_presort(project.path)
    assert read.inputs is None
    assert read.reason is not None and "have no feature values" in read.reason
    assert sorted(read.features_by_row) == list(range(len(keys) // 2, len(keys)))
    fit = fit_presort(read)
    assert fit.rank_by_row == {} and fit.reason == read.reason


def test_a_file_with_no_molecule_table_has_no_rows(tmp_path) -> None:
    import h5py

    from tether.services.ranking import _molecule_rows

    path = tmp_path / "empty.tether"
    with h5py.File(path, "w"):
        pass
    assert _molecule_rows(path) == ({}, {})


def test_a_feature_row_that_matches_no_molecule_gives_no_model(tmp_path, monkeypatch) -> None:
    from tether.project import gbranking
    from tether.services.ranking import fit_presort, read_presort

    project, keys = ranked_store(tmp_path, features=False, labeled=0)

    def mismatch(_project):
        raise ValueError("feature row 'x' does not match an active molecule")

    monkeypatch.setattr(gbranking, "read_scoring_inputs", mismatch)
    read = read_presort(project.path)
    assert read.features_by_row == {} and read.inputs is None
    assert read.reason == "the feature values do not match the molecules of the project"
    assert read.detail == "feature row 'x' does not match an active molecule"
    assert read.needs_values
    assert len(read.row_of_id) == len(keys)
    assert fit_presort(read).reason == read.reason
