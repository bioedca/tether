# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrected hierarchical HMM, checked without tMAVEN (#2722).

``_hierarchical_hmm_reference`` holds the simulated set of record and a second calculation of the
likelihood, which shares no function with the loop. The faults are numbered as in #2722. They are
checked on a small set of another seed, which is fast.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.special import digamma
from scipy.stats import dirichlet, gamma, norm

import _hierarchical_hmm_reference as reference
from tether.idealize import _hierarchical_hmm as hhmm

PRIOR = {"prior_beta": 0.25, "prior_a": 2.5, "prior_b": 0.01, "prior_count": 1.0}
SETTINGS = PRIOR | {"restarts": 5, "tolerance": 1e-8, "max_iterations": 1000}
# Found with a least-squares search for a matrix of the same form; the test checks what it gives.
MIX = (0.003962578853015215, -0.004492101935503156, 0.025527893623050642, -0.02293836548122065)
DIRICHLET = ("inside", "leave", "change", "enter", "start")


def _draw(rng):
    """One set of parameters: two levels, two widths, four first-state shares and a matrix."""
    means = np.sort(rng.uniform(0.0, 1.0, 2))
    return means, rng.uniform(0.05, 0.2, 2), rng.dirichlet(np.ones(4)), _matrix(rng)


def _matrix(rng):
    return rng.dirichlet(np.ones(4), size=4)


def _density(x, means, widths):
    return norm.logpdf(x[:, None], means, widths)


def test_the_committed_set_is_the_draw_of_its_seed():
    record = json.loads(reference.SIMULATED.read_text(encoding="utf-8"))
    assert record["truth"] == reference.TRUTH and record["seed"] == reference.SEED
    committed = reference.load_simulated()
    assert [trace.size for trace in committed] == reference.LENGTHS
    for drawn, stored in zip(reference.simulate(), committed, strict=True):
        np.testing.assert_array_equal(drawn, stored)


def test_the_second_calculation_is_the_sum_over_all_paths():
    rng = np.random.default_rng(1)
    means, widths, first, matrix = _draw(rng)
    traces = [rng.uniform(0.0, 1.0, size) for size in (8, 1, 5)]
    logs = np.log(first), np.log(matrix)
    sets = (np.array([part]) for part in (means, widths, *logs))
    expected = sum(
        reference.sums_over_all_paths(_density(trace, means, widths), *logs)[0] for trace in traces
    )
    assert reference.log_likelihood(traces, *sets)[0] == pytest.approx(expected, rel=1e-12)


def test_traces_cannot_fix_a_chance_of_leaving_for_each_level():
    """Why the model has one chance for each mode: another matrix gives the same likelihood."""
    chances = (reference.TRUTH[name] for name in ("switch", "leave", "enter", "start"))
    matrix = reference.four_state(*chances)[1]

    # A change of basis inside each level (Kienker 1989): states 0 and 2 are low, 1 and 3 high.
    mix = np.eye(4)
    for state, number in enumerate(MIX):
        mix[state, state] -= number
        mix[state, (state + 2) % 4] += number
    basis = np.linalg.inv(mix)
    found = mix @ matrix @ basis
    assert np.all(found > 0)
    # Both blocks between the modes still have rank 1, as the model asks.
    dets = [np.linalg.det(found[:2, 2:]), np.linalg.det(found[2:, :2])]
    np.testing.assert_allclose(dets, 0.0, atol=1e-14)
    leaves = found[2:, :2].sum(axis=1)
    assert leaves[0] > 100 * leaves[1]  # the true chances are equal
    shares = hhmm.long_run_shares(matrix)
    first, matrices = np.array([shares, shares @ basis]), np.array([matrix, found])
    traces = reference.simulate(lengths=[2000], seed=99)
    means, widths = (np.array([reference.TRUTH[name]] * 2) for name in ("means", "widths"))
    same = reference.log_likelihood(traces, means, widths, np.log(first), np.log(matrices))
    assert same[0] == pytest.approx(same[1], rel=1e-9)


def test_the_likelihood_of_the_loop_agrees_with_the_second_calculation():
    traces = reference.load_simulated()
    x, offsets = hhmm.join_traces(traces)
    rng = np.random.default_rng(2701)
    sets = [_draw(rng) for _ in range(10)]
    means, widths, first, matrix = (np.array(part) for part in zip(*sets, strict=True))
    second = reference.log_likelihood(traces, means, widths, np.log(first), np.log(matrix))
    for k in range(10):
        density = _density(x, means[k], widths[k])
        inside = hhmm._forward_backward(density, offsets, first[k], matrix[k])[-1]
        assert inside == pytest.approx(second[k], rel=1e-9)


@pytest.mark.parametrize("compiled", [True, False])
def test_the_sums_and_the_path_are_those_over_all_paths(compiled):
    # The plain Python form runs too, because coverage does not see compiled lines.
    sums, best = hhmm._forward_backward, hhmm._most_probable_path
    if not compiled:
        sums, best = sums.py_func, best.py_func
    rng = np.random.default_rng(3)
    for _ in range(3):
        means, widths, first, matrix = _draw(rng)
        traces = [rng.uniform(0.0, 1.0, size) for size in (8, 1, 8)]
        x, offsets = hhmm.join_traces(traces)
        logs = np.log(first), np.log(matrix)
        every = [reference.sums_over_all_paths(_density(t, means, widths), *logs) for t in traces]
        levels, steps, starts, log_z = sums(_density(x, means, widths), offsets, first, matrix)
        total, each_level, each_step, each_first, path = zip(*every, strict=True)
        assert log_z == pytest.approx(sum(total), rel=1e-9)
        np.testing.assert_allclose(levels, np.concatenate(each_level), rtol=0, atol=1e-9)
        np.testing.assert_allclose(steps, sum(each_step), rtol=0, atol=1e-9)
        np.testing.assert_allclose(starts, sum(each_first), rtol=0, atol=1e-9)
        found = best(_density(x, means, widths), offsets, *logs)
        np.testing.assert_array_equal(found, np.concatenate(path))


def _some_distribution(rng, low, high):
    """Draw the numbers of a prior or posterior of the right shape; any will do."""
    shapes = {"inside": (2, 2, 2), "leave": (2, 2), "change": (2, 2), "enter": (2, 2), "start": 2}
    return hhmm.Distribution(
        mean=rng.uniform(0.0, 1.0, 2),
        beta=rng.uniform(low, high, 2),
        a=rng.uniform(low + 2.0, high + 2.0, 2),
        b=rng.uniform(0.3, 0.6, 2),
        **{name: rng.uniform(low, high, shape) for name, shape in shapes.items()},
    )


def _every_event(q):
    """The weights of the path step, written out one event at a time: stays and leaves."""
    weight = {n: np.exp(digamma(v) - digamma(v.sum(-1))[..., None]) for n, v in _rows(q)}
    stay, leave = np.zeros((4, 4)), np.zeros((4, 4))
    for s, t in np.ndindex(4, 4):
        mode, level, next_mode, next_level = s // 2, s % 2, t // 2, t % 2
        if mode == next_mode:
            stay[s, t] = weight["leave"][mode, 0] * weight["inside"][mode, level, next_level]
        leave[s, t] = weight["leave"][mode, 1] * weight["change"][mode, next_mode]
        leave[s, t] *= weight["enter"][next_mode, next_level]
    first = [weight["start"][s // 2] * weight["enter"][s // 2, s % 2] for s in range(4)]
    return np.array(first), stay, leave


def _rows(q):
    return [(name, getattr(q, name)) for name in DIRICHLET]


def _short_traces(rng):
    return hhmm.join_traces([rng.uniform(0.0, 1.0, size) for size in (8, 1, 8)])


def _sums(x, offsets, q):
    """Return the summed results over every path of each trace, and the weights behind them."""
    first, stay, leave = _every_event(q)
    density = np.split(hhmm._path_weights(x, q)[0], offsets[1:-1])
    logs = np.log(first), np.log(stay + leave)
    total, levels, steps, starts, _ = zip(
        *(reference.sums_over_all_paths(part, *logs) for part in density), strict=True
    )
    return sum(total), np.concatenate(levels), sum(steps), sum(starts), stay / (stay + leave), logs


def test_the_expected_counts_are_those_over_all_paths():
    rng = np.random.default_rng(4)
    q = _some_distribution(rng, 1.0, 5.0)
    x, offsets = _short_traces(rng)
    got = hhmm.expect(x, offsets, q)
    total, levels, steps, starts, stayed, _ = _sums(x, offsets, q)
    assert got.log_z == pytest.approx(total, rel=1e-9)
    want = {name: np.zeros_like(value) for name, value in _rows(q)}
    for s in range(4):
        want["start"][s // 2] += starts[s]
        want["enter"][s // 2, s % 2] += starts[s]
        for t in range(4):
            if s // 2 == t // 2:
                want["inside"][s // 2, s % 2, t % 2] += steps[s, t] * stayed[s, t]
            want["leave"][s // 2] += steps[s, t] * np.array([stayed[s, t], 1.0 - stayed[s, t]])
            want["change"][s // 2, t // 2] += steps[s, t] * (1.0 - stayed[s, t])
            want["enter"][t // 2, t % 2] += steps[s, t] * (1.0 - stayed[s, t])
    np.testing.assert_allclose(got.frames, levels, rtol=0, atol=1e-9)
    for name, value in _rows(got):
        np.testing.assert_allclose(value, want[name], rtol=0, atol=1e-9, err_msg=name)


def test_each_term_of_the_bound_is_the_expectation_it_claims_to_be():
    """Faults 6 and 7: compare with a Monte Carlo estimate from ``scipy.stats`` densities."""
    rng = np.random.default_rng(2722)
    prior, q = _some_distribution(rng, 1.0, 2.0), _some_distribution(rng, 2.0, 6.0)
    x, offsets = _short_traces(rng)
    counts = hhmm.expect(x, offsets, q)
    bound = hhmm.lower_bound(prior, q, counts.log_z)

    samples = 100_000
    precision = rng.gamma(q.a, 1.0 / q.b, (samples, 2))
    mean = rng.normal(q.mean, 1.0 / np.sqrt(q.beta * precision))

    def normal_gamma(part):
        center = norm.logpdf(mean, part.mean, 1.0 / np.sqrt(part.beta * precision))
        return np.sum(center + gamma.logpdf(precision, part.a, scale=1.0 / part.b), axis=1)

    sampled = {"levels": normal_gamma(prior) - normal_gamma(q)}
    density = norm.logpdf(x[:, None, None], mean, 1.0 / np.sqrt(precision))
    paths = np.einsum("tsl,tl->s", density, counts.frames)
    for name, alpha in _rows(q):
        rows = np.atleast_2d(alpha).reshape(-1, 2)
        before = np.atleast_2d(getattr(prior, name)).reshape(-1, 2)
        sampled[name] = np.zeros(samples)
        for k, row in enumerate(rows):
            chance = rng.dirichlet(row, samples)
            sampled[name] += dirichlet(before[k]).logpdf(chance.T) - dirichlet(row).logpdf(chance.T)
            paths += np.log(chance) @ np.atleast_2d(getattr(counts, name)).reshape(-1, 2)[k]
    # The entropy of the paths, exactly: of the states, and of stay or leave within one step.
    total, levels, steps, starts, stayed, logs = _sums(x, offsets, q)
    entropy = total - np.sum(levels * hhmm._path_weights(x, q)[0])
    entropy -= starts @ logs[0] + np.sum(steps * logs[1])
    split = stayed[stayed > 0]
    entropy -= np.sum(steps[stayed > 0] * (split * np.log(split) + (1 - split) * np.log1p(-split)))
    sampled["paths"] = paths + entropy

    for name, value in bound._asdict().items():
        error = sampled[name].std(ddof=1) / np.sqrt(samples)
        assert error < 0.05, name
        assert abs(value - sampled[name].mean()) < 5.0 * error, name
    assert bound.total == pytest.approx(sum(bound), rel=1e-12)


@pytest.fixture(scope="module")
def small():
    """31 traces, more than the last one has frames (fault 4), and one trace of one frame."""
    return reference.simulate(lengths=[100] * 29 + [1, 20], seed=11)


@pytest.fixture(scope="module")
def small_fit(small):
    return hhmm.fit_hierarchical_hmm(small, seed=1, **SETTINGS)


def _check_counts(run, frames, traces):
    """Fault 1: each frame counts once, whatever the number of iterations."""
    added = {name: getattr(run.posterior, name) - getattr(run.prior, name) for name in DIRICHLET}
    levels = run.posterior.beta - run.prior.beta
    assert levels.sum() == pytest.approx(frames, rel=1e-9)
    assert 2.0 * np.sum(run.posterior.a - run.prior.a) == pytest.approx(frames, rel=1e-9)
    assert added["start"].sum() == pytest.approx(traces, rel=1e-9)
    assert added["leave"].sum() == pytest.approx(frames - traces, rel=1e-9)
    left = added["leave"][:, 1].sum()
    assert added["inside"].sum() == pytest.approx(frames - traces - left, rel=1e-9)
    assert added["change"].sum() == pytest.approx(left, rel=1e-9)
    assert added["enter"].sum() == pytest.approx(left + traces, rel=1e-9)


def _check_fit(fit, traces):
    """Check what holds for every fit: faults 1 to 6 and 9 of #2722."""
    x = np.concatenate(traces)
    weak = hhmm.weak_prior(x, beta=0.25, a=2.5, b=0.01, count=1.0)
    np.testing.assert_array_equal(weak.mean, np.percentile(x, [100 / 3, 200 / 3]))
    for run in fit.restarts:
        for name, value in weak._asdict().items():
            np.testing.assert_array_equal(getattr(run.prior, name), value, err_msg=name)
        _check_counts(run, x.size, len(traces))
        steps = np.diff(run.bounds)
        assert np.all(steps >= -1e-9 * np.abs(run.bounds[1:])), steps.min()
    assert fit.best == np.argmax([run.bounds[-1] for run in fit.restarts])
    np.testing.assert_allclose(fit.transition.sum(axis=1), 1.0, rtol=0, atol=1e-12)
    moved = fit.populations @ fit.transition
    np.testing.assert_allclose(moved, fit.populations, rtol=0, atol=1e-12)
    assert fit.populations.sum() == pytest.approx(1.0, abs=1e-12)
    assert [path.size for path in fit.paths] == [trace.size for trace in traces]
    assert fit.means[0] < fit.means[1]
    slow, fast = (fit.transition[s, s + 1] + fit.transition[s + 1, s] for s in (0, 2))
    assert slow < fast


def test_a_fit_counts_each_frame_once_and_keeps_one_prior(small, small_fit):
    _check_fit(small_fit, small)
    assert small_fit.converged


@pytest.fixture(scope="module")
def record():
    """The fit of the set of record, and a row for each number: true, fit, error, distance."""
    traces = reference.load_simulated()
    fit = hhmm.fit_hierarchical_hmm(traces, seed=1, **SETTINGS)
    _check_fit(fit, traces)
    found, true = reference.answers(fit.means, fit.widths, fit.transition), reference.true_answers()
    errors = reference.standard_errors(traces)
    return fit, np.column_stack([true, found, errors, (found - true) / errors])


def test_the_fit_of_the_simulated_set_gives_the_known_answers(record):
    """The set of record: 24 numbers, each within 4 standard errors. Both limits are of #2722."""
    fit, rows = record
    assert fit.converged
    np.testing.assert_allclose(fit.populations, rows[-4:, 1], rtol=0, atol=1e-9)
    assert rows.shape == (24, 4) and np.all(np.abs(rows[:, 3]) < 4.0), rows[:, 3].round(2)


def test_the_validation_page_has_the_numbers_of_the_fit(record):
    page = (Path(__file__).resolve().parents[1] / "docs/validation.md").read_text(encoding="utf-8")
    section = page.split("### Hierarchical HMM: simulated data")[1]
    table = section.split("|---|\n")[1].split("\n\n")[0]
    shown = np.array([[float(v) for v in line.split("|")[2:8]] for line in table.splitlines()])
    fit, rows = record
    assert np.all(np.abs(shown[:, :4] - rows) < [0.51e-4, 0.51e-4, 0.51e-4, 0.0051])

    # The width of the fit's posterior: 5,000 draws give it to about 1 percent.
    q, rng = fit.posterior, np.random.default_rng(0)

    def draw(counts):
        gamma = rng.gamma(counts)
        return gamma / gamma.sum(axis=-1, keepdims=True)

    draws = []
    for _ in range(5000):
        precision = rng.gamma(q.a) / q.b
        means = rng.normal(q.mean, (q.beta * precision) ** -0.5)
        matrix = hhmm._flatten(*map(draw, q[4:]))[1]
        draws.append([*means, *precision**-0.5, *matrix.ravel(), *hhmm.long_run_shares(matrix)])
    np.testing.assert_allclose(shown[:, 4], np.std(draws, axis=0) / rows[:, 2], rtol=0.06)


def test_one_seed_gives_one_fit(small, small_fit):
    again = hhmm.fit_hierarchical_hmm(small, seed=1, **SETTINGS)
    for name in ("means", "widths", "transition", "populations"):
        np.testing.assert_array_equal(getattr(again, name), getattr(small_fit, name))
    for a, b in zip(again.restarts, small_fit.restarts, strict=True):
        np.testing.assert_array_equal(a.bounds, b.bounds)


def test_the_restart_with_the_highest_bound_is_returned(small, small_fit):
    """Fault 2: a start whose modes are the two levels ends in a worse fit, and it comes last."""
    x, offsets = hhmm.join_traces(small)
    prior = hhmm.weak_prior(x, beta=0.25, a=2.5, b=0.01, count=1.0)
    good = hhmm.draw_start(x, offsets, prior, np.random.default_rng(1))
    low, high = [0.999, 0.001], [0.001, 0.999]
    bad = good._replace(
        inside=prior.inside + x.size / 4 * np.array([[low, low], [high, high]]),
        leave=prior.leave + x.size / 2 * np.array([0.95, 0.05]),
        enter=prior.enter + 50.0 * np.eye(2),
    )
    runs = [
        hhmm.run_restart(x, offsets, prior, start, tolerance=1e-8, max_iterations=1000)
        for start in (good, bad)
    ]
    assert all(run.converged for run in runs)
    assert runs[1].bounds[-1] < runs[0].bounds[-1] - 1.0
    fit = hhmm.choose(x, offsets, runs)
    assert fit.best == 0
    np.testing.assert_allclose(fit.transition, small_fit.transition, atol=1e-2)


def test_the_order_of_the_result_does_not_depend_on_the_labels(small, small_fit):
    x, offsets = hhmm.join_traces(small)
    run = small_fit.restarts[small_fit.best]
    swapped = [hhmm._relabel(part, [1, 0], [1, 0]) for part in (run.prior, run.posterior)]
    other = hhmm.choose(x, offsets, [hhmm.Restart(*swapped, run.bounds, run.converged)])
    for name in ("means", "widths", "transition", "populations"):
        np.testing.assert_allclose(getattr(other, name), getattr(small_fit, name), rtol=1e-12)
    np.testing.assert_array_equal(np.concatenate(other.paths), np.concatenate(small_fit.paths))
    np.testing.assert_array_equal(other.prior.mean, small_fit.prior.mean)


def test_a_fit_that_ends_at_the_cap_says_so(small):
    fit = hhmm.fit_hierarchical_hmm(small, seed=1, **SETTINGS | {"max_iterations": 3})
    assert not fit.converged
    assert all(run.bounds.size == 4 for run in fit.restarts)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")  # the overflow of the last case
@pytest.mark.parametrize(
    ("changed", "message"),
    [
        *(({name: 0}, "at least 1") for name in ("restarts", "max_iterations")),
        *(({n: v}, "finite and above 0") for n in PRIOR for v in (0.0, -1.0, np.nan, np.inf)),
        *(({"prior_count": 0.0068, "restarts": n}, "prior_count is too small") for n in (1, 5)),
        ({"prior_a": 1e306, "prior_b": 1e306}, "bound is not finite"),
    ],
)
def test_a_setting_outside_its_limits_is_refused(small, changed, message):
    with pytest.raises(ValueError, match=message):
        hhmm.fit_hierarchical_hmm(small, seed=1, **SETTINGS | changed)


def test_the_loop_imports_nothing_of_tether_or_tmaven():
    tree = ast.parse(Path(hhmm.__file__).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    allowed = set(sys.stdlib_module_names) | {"numpy", "scipy", "numba"}
    assert {name.split(".")[0] for name in names} <= allowed


@pytest.mark.parametrize("traces", [[], [np.array([])], [np.zeros((2, 2))], [np.array([np.nan])]])
def test_a_trace_that_cannot_be_fitted_is_refused(traces):
    with pytest.raises(ValueError, match="trace"):
        hhmm.join_traces(traces)
