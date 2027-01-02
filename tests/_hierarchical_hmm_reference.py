# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The simulated set of the hierarchical HMM, and a second calculation of its likelihood (#2722).

The model of ``tether.idealize._hierarchical_hmm`` is an ordinary HMM with four states. This
module treats it as one. It works with logarithms and SciPy, it imports nothing of Tether, and it
shares no function with the loop, so that the two can check each other.

* `simulate` draws the set of 80 traces from `TRUTH` with `SEED`.
  ``python tests/_hierarchical_hmm_reference.py write`` writes it to ``SIMULATED``, and ``check``
  compares a fresh draw with the committed file. The values have six decimals, so that a
  difference in the last bit between two machines changes nothing.
* `log_likelihood` is the log of the sum over all paths.
* `standard_errors` gives the standard error of each of the 24 known answers: the curvature of
  `log_likelihood` at the true values (the observed information, Louis 1982,
  doi:10.1111/j.2517-6161.1982.tb01203.x), carried to the 24 numbers by their derivatives.
"""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import numpy as np
from scipy.linalg import null_space
from scipy.special import expit, log_softmax, logit, logsumexp
from scipy.stats import norm

SIMULATED = Path(__file__).resolve().parent / "reference_data" / "hierarchical_hmm_simulated.json"
SEED = 20270102
LENGTHS = [250] * 79 + [60]
DECIMALS = 6

#: The table of #2722. The modes are slow, fast; the levels are low, high.
TRUTH = {
    "means": [0.20, 0.80],
    "widths": [0.08, 0.12],
    "switch": [[0.02, 0.03], [0.25, 0.20]],
    "leave": [[0.005, 0.005], [0.01, 0.01]],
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
            row[2 * mode + level] = 1.0 - switch[mode][level] - leave[mode][level]
            for other in range(2):
                row[2 * (1 - mode) + other] = leave[mode][level] * enter[1 - mode][other]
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


def sums_over_all_paths(trace, means, widths, log_first, log_matrix):
    """Write out every path of one short trace: 4 ** 8 = 65,536 of them for 8 frames.

    Returns the log of the summed weight, the expected level of each frame, the expected number of
    each step from state to state, the chance of each first state, and the best path.
    """
    paths = np.array(list(itertools.product(range(4), repeat=len(trace))))
    frame = np.arange(len(trace))
    logs = norm.logpdf(np.asarray(trace)[:, None], means, widths)[:, [0, 1, 0, 1]]
    weight = log_first[paths[:, 0]] + logs[frame, paths].sum(axis=1)
    weight += log_matrix[paths[:, :-1], paths[:, 1:]].sum(axis=1)
    total = logsumexp(weight)
    share = np.exp(weight - total)
    levels = np.array([[share[paths[:, t] % 2 == level].sum() for level in (0, 1)] for t in frame])
    steps = np.zeros((4, 4))
    np.add.at(steps, (paths[:, :-1], paths[:, 1:]), share[:, None])
    first = np.bincount(paths[:, 0], weights=share, minlength=4)
    return total, levels, steps, first, paths[np.argmax(weight)]


# --- The standard errors of the known answers --------------------------------------------------


def _coordinates(truth) -> np.ndarray:
    """The 15 free numbers of the model, each without a limit."""
    rows = []
    for mode in range(2):
        for level in range(2):
            switch, leave = truth["switch"][mode][level], truth["leave"][mode][level]
            rows += [np.log(switch / (1 - switch - leave)), np.log(leave / (1 - switch - leave))]
    entries = logit([truth["enter"][0][0], truth["enter"][1][0], truth["start"][0]])
    return np.array([*truth["means"], *np.log(truth["widths"]), *rows, *entries])


def _parameters(theta):
    """Means, widths and the log first-state shares and matrix, from `_coordinates`."""
    rows = log_softmax([[0.0, *pair] for pair in theta[4:12].reshape(4, 2)], axis=1)
    enter = np.array([[expit(v), expit(-v)] for v in theta[12:14]])
    start = [expit(theta[14]), expit(-theta[14])]
    switch, leave = np.exp(rows[:, 1]).reshape(2, 2), np.exp(rows[:, 2]).reshape(2, 2)
    first, matrix = four_state(switch, leave, enter, start)
    return theta[:2], np.exp(theta[2:4]), np.log(first), np.log(matrix)


def answers(means, widths, matrix) -> np.ndarray:
    """The 24 numbers: levels, widths, the matrix row by row, and the long-run populations."""
    shares = null_space(np.transpose(matrix) - np.eye(4), rcond=1e-10)[:, 0]
    return np.concatenate([means, widths, np.ravel(matrix), shares / shares.sum()])


def true_answers(truth=TRUTH) -> np.ndarray:
    means, widths, _, log_matrix = _parameters(_coordinates(truth))
    return answers(means, widths, np.exp(log_matrix))


def standard_errors(traces, truth=TRUTH, step=1e-3) -> np.ndarray:
    """One standard error for each of `true_answers`, from central differences of *step*."""
    theta = _coordinates(truth)
    size = theta.size
    moves = step * np.eye(size)
    pairs = [(i, j) for i in range(size) for j in range(i)]
    points = [theta, *(theta + moves), *(theta - moves)]
    points += [theta + sign * (moves[i] + moves[j]) for sign in (1, -1) for i, j in pairs]
    f = log_likelihood(traces, *(np.array(p) for p in zip(*map(_parameters, points), strict=True)))
    up, down = f[1 : size + 1], f[size + 1 : 2 * size + 1]
    both_up, both_down = np.split(f[2 * size + 1 :], 2)
    hessian = np.diag(up + down - 2 * f[0])
    for k, (i, j) in enumerate(pairs):
        cross = both_up[k] - up[i] - up[j] + 2 * f[0] - down[i] - down[j] + both_down[k]
        hessian[i, j] = hessian[j, i] = cross / 2
    covariance = np.linalg.inv(-hessian / step**2)

    def value(point):
        means, widths, _, log_matrix = _parameters(point)
        return answers(means, widths, np.exp(log_matrix))

    slope = np.array([(value(theta + m) - value(theta - m)) / (2 * step) for m in moves])
    return np.sqrt(np.einsum("ik,ij,jk->k", slope, covariance, slope))


# --- The committed file --------------------------------------------------------------------------


def as_json(traces) -> str:
    record = {
        "schema_version": 1,
        "issue": 2722,
        "description": "Traces drawn once from a hierarchical HMM with known parameters. Written "
        "by `python tests/_hierarchical_hmm_reference.py write`; never fitted before #2722 was "
        "approved. Used by tests/test_hierarchical_hmm.py.",
        "truth": TRUTH,
        "generator": "numpy.random.default_rng (PCG64)",
        "seed": SEED,
        "numpy": np.__version__,
        "decimals": DECIMALS,
        "traces": "\0",
    }
    values = json.dumps([trace.tolist() for trace in traces], separators=(",", ":"))
    return json.dumps(record, indent=1).replace('"\\u0000"', values) + "\n"


def load_simulated() -> list[np.ndarray]:
    return [np.array(t) for t in json.loads(SIMULATED.read_text(encoding="utf-8"))["traces"]]


def main(argv: list[str]) -> int:
    if argv == ["write"]:
        SIMULATED.write_text(as_json(simulate()), encoding="utf-8", newline="\n")
        return 0
    if argv == ["check"]:
        same = all(np.array_equal(a, b) for a, b in zip(simulate(), load_simulated(), strict=True))
        print("equal" if same else "different")
        return 0 if same else 1
    print("usage: python tests/_hierarchical_hmm_reference.py write|check", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
