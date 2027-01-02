# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The simulated set of the hierarchical HMM, and a second calculation of its likelihood (#2722).

The model of ``tether.idealize._hierarchical_hmm`` is an ordinary HMM with four states. This
module treats it as one. It works with logarithms and SciPy, it imports nothing of Tether, and it
shares no function with the loop, so that the two can check each other.

* `simulate` draws traces from `TRUTH`. With `SEED` and `LENGTHS` they are the simulated set of
  #2722. The values have six decimals, so that a difference in the last bit between two machines
  changes nothing.
* `log_likelihood` is the log of the sum over all paths.
* `sums_over_all_paths` writes out every path of one short trace.
"""

from __future__ import annotations

import itertools

import numpy as np
from scipy.special import logsumexp
from scipy.stats import norm

SEED = 20270102
LENGTHS = [250] * 79 + [60]
DECIMALS = 6

#: The table of #2722. The modes are slow, fast; the levels are low, high.
TRUTH = {
    "means": [0.20, 0.80],
    "widths": [0.08, 0.12],
    "switch": [[0.02, 0.03], [0.25, 0.20]],
    "leave": [0.005, 0.01],
    "enter": [[0.6, 0.4], [0.4, 0.6]],
    "start": [0.5, 0.5],
}


def four_state(switch, leave, enter, start):
    """The ordinary HMM of the same model: the first-state shares and the 4 x 4 matrix."""
    matrix = np.zeros((4, 4))
    for mode in range(2):
        for level in range(2):
            row = matrix[2 * mode + level]
            row[2 * mode + 1 - level] = switch[mode][level]
            row[2 * mode + level] = 1.0 - switch[mode][level] - leave[mode]
            for other in range(2):
                row[2 * (1 - mode) + other] = leave[mode] * enter[1 - mode][other]
    return np.array([start[s // 2] * enter[s // 2][s % 2] for s in range(4)]), matrix


def simulate(truth=TRUTH, lengths=LENGTHS, seed=SEED) -> list[np.ndarray]:
    first, matrix = four_state(*(truth[key] for key in ("switch", "leave", "enter", "start")))
    rng = np.random.default_rng(seed)
    traces = []
    for length in lengths:
        states = [int(np.searchsorted(np.cumsum(first)[:-1], rng.random(), side="right"))]
        for u in rng.random(length - 1):
            edges = np.cumsum(matrix[states[-1]])[:-1]
            states.append(int(np.searchsorted(edges, u, side="right")))
        level = np.array(states) % 2
        noise = rng.standard_normal(length) * np.array(truth["widths"])[level]
        traces.append(np.round(np.array(truth["means"])[level] + noise, DECIMALS))
    return traces


def log_likelihood(traces, means, widths, log_first, log_matrix) -> np.ndarray:
    """The log likelihood of *traces* for each of P sets of parameters, each array (P, ...)."""
    order = sorted(range(len(traces)), key=lambda n: -len(traces[n]))
    data = np.zeros((len(traces), len(traces[order[0]])))
    lengths = np.array([len(traces[n]) for n in order])
    for row, n in enumerate(order):
        data[row, : lengths[row]] = traces[n]
    total = np.zeros(len(means))
    forward = np.zeros((len(means), len(traces), 4))
    for t in range(data.shape[1]):
        live = int(np.sum(lengths > t))  # the traces are sorted, the longest first
        logs = norm.logpdf(data[None, :live, t, None], means[:, None, :], widths[:, None, :])
        if t == 0:
            reach = log_first[:, None, :]
        else:
            reach = logsumexp(forward[:, :live, :, None] + log_matrix[:, None], axis=2)
        forward[:, :live] = reach + logs[:, :, [0, 1, 0, 1]]
        for row in np.flatnonzero(lengths[:live] == t + 1):
            total += logsumexp(forward[:, row], axis=1)
    return total


def sums_over_all_paths(log_density, log_first, log_matrix):
    """Write out every path of one short trace: 4 ** 8 = 65,536 of them for 8 frames.

    *log_density* has one row for each frame and one column for each level.

    Returns the log of the summed weight, the expected level of each frame, the expected number of
    each step from state to state, the chance of each first state, and the best path.
    """
    paths = np.array(list(itertools.product(range(4), repeat=len(log_density))))
    frame = np.arange(len(log_density))
    logs = log_density[:, [0, 1, 0, 1]]
    weight = log_first[paths[:, 0]] + logs[frame, paths].sum(axis=1)
    weight += log_matrix[paths[:, :-1], paths[:, 1:]].sum(axis=1)
    total = logsumexp(weight)
    share = np.exp(weight - total)
    levels = np.array([[share[paths[:, t] % 2 == level].sum() for level in (0, 1)] for t in frame])
    steps = np.zeros((4, 4))
    np.add.at(steps, (paths[:, :-1], paths[:, 1:]), share[:, None])
    first = np.bincount(paths[:, 0], weights=share, minlength=4)
    return total, levels, steps, first, paths[np.argmax(weight)]
