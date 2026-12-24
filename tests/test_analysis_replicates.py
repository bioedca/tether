# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Intervals over technical and biological replicates (#947, ADR-0180).

The coverage test uses the tolerance that ADR-0180 gives. The other tests check the unit of
replication, the reasons for no interval, and that an interval belongs to the plotted value.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from tether.analysis.replicates import (
    INTERVAL_METHOD,
    ReplicateAssignment,
    ReplicateLevel,
    population_intervals,
    replicate_interval,
)

pytest.importorskip("h5py")

MODEL = "vbconhmm"


def _mean(sums: np.ndarray) -> np.ndarray:
    return sums[:, :1] / sums[:, 1:]


def _rows(values: np.ndarray) -> np.ndarray:
    """What each molecule adds to a mean: its value, and one."""
    return np.stack([np.ravel(values), np.ones(np.size(values))], axis=1)


def _names(g: int, m: int, n: int) -> tuple[list[str], ReplicateAssignment]:
    """The movie of each of ``n`` molecules in ``m`` movies of ``g`` biological replicates."""
    movies = [f"{i}.{j}" for i in range(g) for j in range(m)]
    assignment = ReplicateAssignment({movie: f"day {movie.split('.')[0]}" for movie in movies})
    return [movie for movie in movies for _ in range(n)], assignment


# --- the method -------------------------------------------------------------------


@pytest.mark.parametrize("g", [3, 5, 8])
def test_the_nested_interval_covers_the_true_value_at_the_stated_rate(g: int) -> None:
    """ADR-0180: 0.93 to 0.97 of 2000 data sets, and the molecule bootstrap below 0.5."""
    rng = np.random.default_rng(947)
    m, n, repeats, checked = 3, 40, 2000, 200
    names, assignment = _names(g, m, 1)  # one row for each movie: the sums are the same
    hits = molecule_hits = 0
    for i in range(repeats):
        movie = rng.normal(0, 1.0, (g, 1)) + rng.normal(0, 0.5, (g, m))
        values = movie[..., None] + rng.normal(0, 2.0, (g, m, n))
        rows = np.stack([values.sum(-1).ravel(), np.full(g * m, float(n))], axis=1)
        found = replicate_interval(
            rows, _mean, movies=names, assignment=assignment, n_resamples=400, seed=i
        )
        assert found.level is ReplicateLevel.NESTED
        hits += found.low[0] <= 0.0 <= found.high[0]
        if i < checked:
            pool = values.ravel()
            means = rng.choice(pool, (400, pool.size)).mean(axis=1)
            low, high = np.percentile(means, [2.5, 97.5])
            molecule_hits += low <= 0.0 <= high
    assert 0.93 <= hits / repeats <= 0.97
    assert molecule_hits / checked < 0.5


def test_replicates_of_one_size_give_the_t_interval_of_their_means() -> None:
    """With equal sizes the method is the textbook interval, apart from the resampling noise."""
    from scipy.stats import t

    means = np.array([0.1, 0.4, 0.35, 0.7])
    names, assignment = _names(4, 1, 5)
    found = replicate_interval(
        _rows(np.repeat(means, 5)), _mean, movies=names, assignment=assignment, n_resamples=200_000
    )
    half = t.ppf(0.975, 3) * means.std(ddof=1) / 2.0
    assert found.estimate[0] == pytest.approx(means.mean())
    assert found.high[0] - found.estimate[0] == pytest.approx(half, rel=0.01)
    assert found.estimate[0] - found.low[0] == pytest.approx(half, rel=0.01)
    assert found.replicate_values[:, 0] == pytest.approx(means)


def test_more_molecules_in_a_replicate_do_not_make_the_nested_interval_smaller() -> None:
    """No interval treats the molecules of different replicates as one independent sample."""
    values = np.random.default_rng(1).normal(size=(4, 2, 6))
    names, assignment = _names(4, 2, 6)
    once = replicate_interval(_rows(values), _mean, movies=names, assignment=assignment)
    tenfold = replicate_interval(
        _rows(np.repeat(values, 10, axis=2)),
        _mean,
        movies=[name for name in names for _ in range(10)],
        assignment=assignment,
    )
    assert tenfold.n_molecules == 10 * once.n_molecules
    assert (once.n_replicates, once.n_movies) == (4, 8)
    np.testing.assert_allclose(tenfold.low, once.low)
    np.testing.assert_allclose(tenfold.high, once.high)


def test_an_interval_is_stamped_and_repeats_from_its_seed() -> None:
    names, _ = _names(3, 1, 4)
    rows = _rows(np.random.default_rng(2).normal(size=12))
    found = replicate_interval(rows, _mean, name="mean", movies=names, seed=11, n_resamples=300)
    assert found.record() == {
        "statistic": "mean",
        "level": "technical",
        "method": INTERVAL_METHOD,
        "ci_level": 0.95,
        "n_resamples": 300,
        "seed": 11,
        "min_replicates": 3,
        "n_replicates": 3,
        "n_movies": 3,
        "n_molecules": 12,
        "replicates": ["0.0", "1.0", "2.0"],
        "pointwise": True,
        "is_share": False,
        "n_not_observed": 0,
        "drawn": True,
        "reason": None,
    }
    again = replicate_interval(rows, _mean, movies=names, seed=11, n_resamples=300)
    np.testing.assert_array_equal(again.low, found.low)
    other = replicate_interval(rows, _mean, movies=names, seed=12, n_resamples=300)
    assert not np.array_equal(other.low, found.low)


def test_an_interval_stays_in_the_range_of_its_statistic() -> None:
    names, _ = _names(3, 1, 1)
    found = replicate_interval(
        _rows([0.0, 0.1, 0.9]), _mean, movies=names, limits=(0.0, 1.0), seed=3
    )
    assert (found.low[0], found.high[0]) == (0.0, 1.0)


def test_a_value_that_one_replicate_does_not_define_has_no_interval() -> None:
    rows = np.array([[1.0, 1.0, 1.0, 1.0], [2.0, 1.0, 2.0, 1.0], [0.0, 0.0, 3.0, 1.0]])
    found = replicate_interval(
        rows, lambda s: s[:, [0, 2]] / s[:, [1, 3]], movies=["a", "b", "c"], n_resamples=500
    )
    assert found.estimate == pytest.approx([1.5, 2.0])
    assert np.isnan(found.low[0]) and np.isfinite(found.low[1])


# --- the level, and the reasons for no interval -------------------------------------


@pytest.mark.parametrize(
    ("movies", "assignment", "level", "reason"),
    [
        (["a", "b"], None, "technical", "2 movies, and 3 are needed"),
        (["a"], None, "technical", "1 movie, and 3 are needed"),
        (["a", "b", "c", ""], None, "technical", "some molecules have no movie"),
        (
            ["a", "b", "c", "d"],
            ReplicateAssignment({"a": "1", "b": "1", "c": "2", "d": "2"}),
            "nested",
            "2 biological replicates, and 3 are needed",
        ),
        (
            ["a", "b", "c", "d"],
            ReplicateAssignment({"a": "1", "b": "2", "c": "3"}),
            "nested",
            "1 movie with no biological replicate",
        ),
        (
            ["a", "b", "c"],  # b is a copy of a
            ReplicateAssignment(technical={"a": "sha", "b": "sha", "c": "other"}),
            "technical",
            "2 movies, and 3 are needed",
        ),
    ],
)
def test_no_interval_is_given_without_enough_replicates(movies, assignment, level, reason) -> None:
    found = replicate_interval(
        _rows(np.arange(1.0, len(movies) + 1)), _mean, movies=movies, assignment=assignment
    )
    assert (found.drawn, found.low, found.high, found.std) == (False, None, None, None)
    assert (found.level, found.reason) == (level, reason)
    assert found.label == f"No error bars: {reason}"
    assert np.isfinite(found.estimate).all()


def test_a_replicate_with_no_data_is_not_counted() -> None:
    rows = np.vstack([_rows([1.0, 2.0]), np.zeros((1, 2))])
    found = replicate_interval(rows, _mean, movies=["a", "b", "c"])
    assert found.reason == "2 movies, and 3 are needed"


def test_a_movie_with_no_data_still_decides_the_level() -> None:
    """Else its series would be technical in this plot, and nested in the next one (ADR-0180)."""
    rows = np.vstack([np.zeros((1, 2)), _rows([1.0, 2.0, 3.0])])
    movies = ["a", "b", "c", "d"]
    mixed = replicate_interval(rows, _mean, movies=movies, assignment={"a": "day 1"})
    assert (mixed.level, mixed.reason) == ("nested", "3 movies with no biological replicate")
    # The reverse: the empty movie is the one with no replicate.
    days = {"b": "day 1", "c": "day 2", "d": "day 3"}
    bare = replicate_interval(rows, _mean, movies=movies, assignment=days)
    assert (bare.level, bare.reason) == ("nested", "1 movie with no biological replicate")
    # With a replicate on each movie, the empty one is only not counted.
    full = replicate_interval(rows, _mean, movies=movies, assignment={"a": "day 0", **days})
    assert full.drawn and (full.n_replicates, full.n_movies) == (3, 3)
    assert full.replicates == ("day 1", "day 2", "day 3")


def test_the_label_says_which_level_it_is() -> None:
    names, assignment = _names(3, 2, 2)
    rows = _rows(np.random.default_rng(4).normal(size=12))
    technical = replicate_interval(rows, _mean, movies=names)
    by_name = replicate_interval(rows, _mean, movies=names, assignment=assignment.biological)
    nested = replicate_interval(rows, _mean, movies=names, assignment=assignment)
    assert technical.label == "Pointwise 95% CI, 6 movies (technical variation only)"
    assert nested.label == by_name.label == "Pointwise 95% CI, 3 biological replicates (nested)"


def test_only_a_share_of_zero_or_no_value_at_all_is_not_observed() -> None:
    counts = np.array([[3.0, 0.0], [2.0, 0.0], [4.0, 0.0]])
    movies = ["a", "b", "c"]

    def share(sums: np.ndarray) -> np.ndarray:
        return sums / sums.sum(axis=1, keepdims=True)

    found = replicate_interval(counts, share, movies=movies, limits=(0.0, 1.0))
    assert found.is_share and found.not_observed.tolist() == [False, True]
    mean = replicate_interval(_rows([-1.0, 0.0, 1.0]), _mean, movies=movies)
    assert mean.estimate.tolist() == [0.0]
    assert not mean.is_share and mean.not_observed.tolist() == [False]


@pytest.mark.parametrize(
    ("setting", "match"),
    [
        ({"ci_level": 1.0}, "ci_level"),
        ({"n_resamples": 1}, "n_resamples"),
        ({"min_replicates": 1}, "min_replicates"),
        ({"movies": ["a"]}, "movies"),
    ],
)
def test_a_setting_out_of_range_is_refused(setting, match) -> None:
    given = {"movies": ["a", "b", "c"], **setting}
    with pytest.raises(ValueError, match=match):
        replicate_interval(_rows([1.0, 2.0, 3.0]), _mean, **given)


def test_the_assignment_is_read_from_the_movies_of_a_version() -> None:
    from tether.project.analysis_sets import FrozenMovie

    movie = FrozenMovie("owner", "a", "gen", 0.1, True, "sha-a", "day 1")
    bare = replace(movie, movie_id="b", technical_replicate=None, biological_replicate=None)
    assert ReplicateAssignment.from_movies([movie, bare]) == ReplicateAssignment(
        {"a": "day 1"}, {"a": "sha-a"}
    )


# --- the plotted statistics ---------------------------------------------------------


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    """Six movies of six molecules, and an assignment of them to three days."""
    from _analysis_store import build_replicate_store

    project, movies = build_replicate_store(tmp_path_factory.mktemp("replicates"))
    days = ReplicateAssignment({m: f"day {i // 2}" for i, m in enumerate(movies)})
    return project, days


def _results(project) -> dict[str, tuple[object, dict[str, str]]]:
    import tether.analysis as analysis

    model = {"model_name": MODEL}
    return {
        "density": (analysis.population_apparent_e_histogram(project), {}),
        "counts": (analysis.population_apparent_e_histogram(project, density=False), {}),
        "band": (analysis.population_apparent_e_histogram_ci(project, n_resamples=10), {}),
        "dwell": (analysis.population_dwell_times(project, MODEL, state=0)[0], model),
        "bars": (analysis.population_state_number(project, MODEL), model),
        "transition": (analysis.population_transition_prob_histogram(project, MODEL, 0, 1), model),
        "states": (analysis.population_model_gaussian_overlay(project, MODEL), model),
    }


def test_each_plotted_statistic_has_an_interval_around_its_value(store) -> None:
    project, days = store
    found = {
        name: population_intervals(project, result, assignment=days, **options)
        for name, (result, options) in _results(project).items()
    }
    assert {name: [i.statistic for i in given] for name, given in found.items()} == {
        "density": ["histogram"],
        "counts": ["histogram"],
        "band": ["histogram"],
        "dwell": ["survival", "rate"],
        "bars": ["state number"],
        "transition": ["transition probability"],
        "states": ["state share", "state mean E"],
    }
    for given in found.values():
        for i in given:
            assert (i.level, i.n_replicates, i.n_movies) == ("nested", 3, 6)
            assert i.n_molecules == 36
            assert (i.low <= i.estimate).all() and (i.estimate <= i.high).all()
            assert (i.low >= 0).all()
            assert i.replicate_values.shape == (3, i.estimate.size)
    assert found["states"][1].estimate == pytest.approx([0.2, 0.8])
    assert found["states"][0].estimate.sum() == pytest.approx(1.0)
    assert found["counts"][0].estimate.sum() == pytest.approx(36 * 120)


def test_a_corrected_histogram_is_read_again_as_it_was_made(tmp_path) -> None:
    import h5py

    from _analysis_store import build_replicate_store
    from tether.analysis import population_apparent_e_histogram
    from tether.project.correct import METHOD_CORRECTED

    project, _movies = build_replicate_store(tmp_path, n_movies=4, per_movie=3)
    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["alpha"], table["gamma"] = 0.1, 1.3
        table["correction_method"][1:] = METHOD_CORRECTED
        f["molecules"]["table"][:] = table
    hist = population_apparent_e_histogram(
        project, efficiency="corrected", per_molecule_equal_weight=True
    )
    (found,) = population_intervals(project, hist)
    assert (found.n_molecules, hist.n_uncorrected) == (11, 1)
    assert found.n_replicates == 4

    with h5py.File(project.path, "r+") as f:
        table = f["molecules"]["table"][:]
        table["correction_method"][:3] = b""  # no molecule of movie m0 has a corrected E
        f["molecules"]["table"][:] = table
    hist = population_apparent_e_histogram(project, efficiency="corrected")
    (technical,) = population_intervals(project, hist)
    assert technical.drawn and technical.n_replicates == 3
    (mixed,) = population_intervals(project, hist, assignment={"m0": "day 1"})
    assert (mixed.level, mixed.reason) == ("nested", "3 movies with no biological replicate")


def test_an_interval_of_other_molecules_than_the_plot_is_refused(store) -> None:
    import tether.analysis as analysis

    project, _days = store
    keys = [str(k) for k in analysis.query_molecules(project).molecule_keys][:9]
    hist = analysis.population_apparent_e_histogram(project, molecule_keys=keys)
    with pytest.raises(ValueError, match="histogram was made from other molecules"):
        population_intervals(project, hist)
    dwell = analysis.population_dwell_times(project, MODEL, state=0)[0]
    with pytest.raises(ValueError, match="survival was made from other"):
        population_intervals(project, dwell, model_name=MODEL, include_first=True)
    with pytest.raises(ValueError, match="needs the model_name"):
        population_intervals(project, dwell)
    with pytest.raises(TypeError, match="no replicate interval is defined for a CrossCorrelation"):
        population_intervals(project, analysis.population_cross_correlation(project))
