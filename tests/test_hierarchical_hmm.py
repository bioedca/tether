# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrected hierarchical HMM, checked without tMAVEN (#2722).

``_hierarchical_hmm_reference`` holds the simulated set of record and a second calculation of the
likelihood, which shares no function with the loop.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.stats import norm

import _hierarchical_hmm_reference as reference
from tether.idealize import _hierarchical_hmm as hhmm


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
        reference.sums_over_all_paths(trace, means, widths, *logs)[0] for trace in traces
    )
    assert reference.log_likelihood(traces, *sets)[0] == pytest.approx(expected, rel=1e-12)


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
        every = [reference.sums_over_all_paths(t, means, widths, *logs) for t in traces]
        levels, steps, starts, log_z = sums(_density(x, means, widths), offsets, first, matrix)
        total, each_level, each_step, each_first, path = zip(*every, strict=True)
        assert log_z == pytest.approx(sum(total), rel=1e-9)
        np.testing.assert_allclose(levels, np.concatenate(each_level), rtol=0, atol=1e-9)
        np.testing.assert_allclose(steps, sum(each_step), rtol=0, atol=1e-9)
        np.testing.assert_allclose(starts, sum(each_first), rtol=0, atol=1e-9)
        found = best(_density(x, means, widths), offsets, *logs)
        np.testing.assert_array_equal(found, np.concatenate(path))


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
