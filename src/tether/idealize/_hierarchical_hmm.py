# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrected hierarchical HMM: two kinetic modes that share two signal levels (#2722).

The model is the one of tMAVEN's ``hhmm_vmp.py`` (Hon and Gonzalez 2019,
doi:10.1016/j.bpj.2019.02.031), with one restriction. A molecule is in one of two hidden modes
and at one of two levels. At each frame it goes to a level inside its mode, or it leaves the mode,
picks the next mode (the same one included) and enters it at a level. Both modes have the same
levels and noise widths; each has its own transitions, its own chance of leaving and its own entry
levels. The restriction: the chance of leaving a mode is the same from both levels. tMAVEN has one
for each level, and traces with two levels cannot fix both (Kienker 1989,
doi:10.1098/rspb.1989.0024).

Written out, it is an HMM with four states (Fine, Singer and Tishby 1998,
doi:10.1023/A:1007469218079) whose matrix has a special form, so the exact sums of an ordinary
HMM apply. The fit is variational Bayes, with a lower bound that is true for each iteration. The
loop is Tether's own because tMAVEN's has nine faults; #2722 lists them.

The module imports only the standard library, NumPy, SciPy and Numba, so that the sidecar
interpreter can run it. Its settings are arguments with no defaults.

A state number is ``2 * mode + level``. In a result the lower level and the slower mode come
first, so the states are slow-low, slow-high, fast-low, fast-high.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numba
import numpy as np
from scipy.special import digamma, gammaln

#: The smallest path weight that the scaled sums take. Far below it a sum could underflow to zero
#: or overflow. Only a ``prior_count`` below about 0.01 gets there: its weights fall like
#: ``exp(-1 / count)``, and three of them are multiplied.
SMALLEST_WEIGHT = 1e-150


class Distribution(NamedTuple):
    """The parameters of one prior or posterior: Normal-Gamma for a level, Dirichlet for a row."""

    mean: np.ndarray  #: (level,) the center of each level
    beta: np.ndarray  #: (level,) how many frames the center is worth
    a: np.ndarray  #: (level,) the shape of the Gamma distribution of the precision
    b: np.ndarray  #: (level,) its rate
    inside: np.ndarray  #: (mode, level, level) the next level when the molecule stays in its mode
    leave: np.ndarray  #: (mode, 2) stay in the mode, leave it
    change: np.ndarray  #: (mode, mode) the next mode after a mode is left
    enter: np.ndarray  #: (mode, level) the level at which a mode is entered
    start: np.ndarray  #: (mode,) the mode at the first frame


class Expected(NamedTuple):
    """The expected counts of the hidden paths, and the log of their summed weight."""

    frames: np.ndarray  #: (frame, level) the probability of each level at each frame
    inside: np.ndarray
    leave: np.ndarray
    change: np.ndarray
    enter: np.ndarray
    start: np.ndarray
    log_z: float


class Bound(NamedTuple):
    """The lower bound of the log evidence: the path term minus one divergence for each part."""

    paths: float
    levels: float
    inside: float
    leave: float
    change: float
    enter: float
    start: float

    @property
    def total(self) -> float:
        """The lower bound of the log evidence, in nats: the sum of the terms."""
        return float(sum(self))


@dataclass(frozen=True)
class Restart:
    """One run of the loop from one start."""

    prior: Distribution
    posterior: Distribution
    bounds: np.ndarray  #: the bound at the start and after each iteration
    converged: bool  #: False when the run ended at the cap of iterations


@dataclass(frozen=True)
class HierarchicalFit:
    """The restart with the highest bound, in the order of the module text."""

    means: np.ndarray  #: (2,) the levels
    widths: np.ndarray  #: (2,) the noise width (standard deviation) of each level
    transition: np.ndarray  #: (4, 4) the chance of each state at the next frame, rows sum to 1
    populations: np.ndarray  #: (4,) the long-run share of each state under `transition`
    paths: list[np.ndarray]  #: the most probable state of each frame, one array for each trace
    prior: Distribution
    posterior: Distribution
    restarts: tuple[Restart, ...]
    best: int  #: the index of the returned restart

    @property
    def converged(self) -> bool:
        """Whether the returned restart ended by its convergence test and not at the cap."""
        return self.restarts[self.best].converged


@numba.njit(cache=False)
def _forward_backward(log_density, offsets, start, transition):
    """Exact sums over all paths of a four-state HMM whose weights need not sum to 1.

    Returns the probability of each level at each frame, the summed probability of each pair of
    successive states, the summed probability of each first state, and the log of the total weight.
    """
    frames, states = log_density.shape[0], start.size
    alpha = np.zeros((frames, states))
    gamma = np.zeros((frames, 2))
    density = np.zeros((frames, 2))
    scale = np.zeros(frames)
    beta = np.zeros(states)
    ahead = np.zeros(states)
    pairs = np.zeros((states, states))
    first = np.zeros(states)
    log_z = 0.0
    for n in range(offsets.size - 1):
        begin, end = offsets[n], offsets[n + 1]
        for t in range(begin, end):
            # The largest density of a frame is taken out, so that no frame can underflow.
            top = max(log_density[t, 0], log_density[t, 1])
            for level in range(2):
                density[t, level] = np.exp(log_density[t, level] - top)
            for s in range(states):
                reach = 0.0
                if t == begin:
                    reach = start[s]
                else:
                    for r in range(states):
                        reach += alpha[t - 1, r] * transition[r, s]
                alpha[t, s] = reach * density[t, s % 2]
                scale[t] += alpha[t, s]
            for s in range(states):
                alpha[t, s] /= scale[t]
            log_z += np.log(scale[t]) + top
        beta[:] = 1.0
        for t in range(end - 1, begin - 1, -1):
            for s in range(states):
                here = alpha[t, s] * beta[s]
                gamma[t, s % 2] += here
                if t == begin:
                    first[s] += here
                ahead[s] = density[t, s % 2] * beta[s] / scale[t]
            if t > begin:
                for r in range(states):
                    beta[r] = 0.0
                    for s in range(states):
                        step = transition[r, s] * ahead[s]
                        beta[r] += step
                        pairs[r, s] += alpha[t - 1, r] * step
    return gamma, pairs, first, log_z


@numba.njit(cache=False)
def _most_probable_path(log_density, offsets, log_start, log_transition):
    """Find the most probable path of each trace (Viterbi), as one array of states."""
    states = log_start.size
    path = np.zeros(log_density.shape[0], dtype=np.int64)
    origin = np.zeros((log_density.shape[0], states), dtype=np.int64)
    for n in range(offsets.size - 1):
        begin, end = offsets[n], offsets[n + 1]
        score = np.zeros(states)
        for s in range(states):
            score[s] = log_start[s] + log_density[begin, s % 2]
        for t in range(begin + 1, end):
            previous = score.copy()
            for s in range(states):
                reach = previous + log_transition[:, s]
                origin[t, s] = np.argmax(reach)
                score[s] = reach[origin[t, s]] + log_density[t, s % 2]
        path[end - 1] = np.argmax(score)
        for t in range(end - 1, begin, -1):
            path[t - 1] = origin[t, path[t]]
    return path


def _flatten(inside, leave, change, enter, start):
    """Write out the four-state start and matrix, and the part that stays inside a mode."""
    first = (start[:, None] * enter).reshape(4)
    stayed = np.zeros((2, 2, 2, 2))
    for mode in range(2):
        stayed[mode, :, mode, :] = leave[mode, 0] * inside[mode]
    through = np.einsum("m,mn,nk->mnk", leave[:, 1], change, enter)[:, None]
    return first, (stayed + through).reshape(4, 4), stayed.reshape(4, 4)


def _geometric_mean(alpha):
    # exp(E[ln p]) of a Dirichlet distribution: the weights of the variational path step.
    return np.exp(digamma(alpha) - digamma(alpha.sum(axis=-1, keepdims=True)))


def _path_weights(x, q: Distribution):
    """Return the expected log density of each frame at each level, and the path weights."""
    # Bishop (2006), equations 10.64 and 10.65 in one dimension.
    log_density = 0.5 * (
        digamma(q.a)
        - np.log(q.b)
        - np.log(2.0 * np.pi)
        - 1.0 / q.beta
        - q.a / q.b * (x[:, None] - q.mean) ** 2
    )
    return log_density, *_flatten(*map(_geometric_mean, q[4:]))


def expect(x, offsets, q: Distribution) -> Expected:
    """Do the path step: the expected counts under the best path distribution for *q*."""
    log_density, first, transition, stayed = _path_weights(x, q)
    levels, pairs, starts, log_z = _forward_backward(log_density, offsets, first, transition)
    # A step to the same mode either stayed inside it or left and came back: two hidden events
    # with the same two states, shared out by their weights.
    stays = (pairs * stayed / transition).reshape(2, 2, 2, 2)
    leaves = pairs.reshape(2, 2, 2, 2) - stays
    starts = starts.reshape(2, 2)
    return Expected(
        frames=levels,
        inside=np.array([stays[mode, :, mode, :] for mode in range(2)]),
        leave=np.stack([stays.sum(axis=(1, 2, 3)), leaves.sum(axis=(1, 2, 3))], axis=1),
        change=leaves.sum(axis=(1, 3)),
        enter=leaves.sum(axis=(0, 1)) + starts,
        start=starts.sum(axis=1),
        log_z=log_z,
    )


def update(x, prior: Distribution, counts: Expected) -> Distribution:
    """Do the parameter step: the prior plus the expected counts, each frame once."""
    n = counts.frames.sum(axis=0)
    center = counts.frames.T @ x / np.maximum(n, np.finfo(float).tiny)
    spread = np.sum(counts.frames * (x[:, None] - center) ** 2, axis=0)
    beta = prior.beta + n
    return Distribution(
        mean=(prior.beta * prior.mean + n * center) / beta,
        beta=beta,
        a=prior.a + n / 2.0,
        b=prior.b + 0.5 * (spread + prior.beta * n / beta * (center - prior.mean) ** 2),
        inside=prior.inside + counts.inside,
        leave=prior.leave + counts.leave,
        change=prior.change + counts.change,
        enter=prior.enter + counts.enter,
        start=prior.start + counts.start,
    )


def _dirichlet_divergence(q, p) -> float:
    total_q, total_p = q.sum(axis=-1), p.sum(axis=-1)
    each = gammaln(total_q) - gammaln(total_p) - np.sum(gammaln(q) - gammaln(p), axis=-1)
    each += np.sum((q - p) * (digamma(q) - digamma(total_q)[..., None]), axis=-1)
    return float(np.sum(each))


def lower_bound(prior: Distribution, q: Distribution, log_z: float) -> Bound:
    """Return the bound for *q* and the path distribution that `expect` made from it."""
    levels = 0.5 * (np.log(q.beta / prior.beta) + prior.beta / q.beta - 1.0)
    levels += 0.5 * prior.beta * q.a / q.b * (q.mean - prior.mean) ** 2
    levels += (q.a - prior.a) * digamma(q.a) - gammaln(q.a) + gammaln(prior.a)
    levels += prior.a * np.log(q.b / prior.b) + q.a * (prior.b - q.b) / q.b
    parts = (-_dirichlet_divergence(*pair) for pair in zip(q[4:], prior[4:], strict=True))
    return Bound(log_z, -float(np.sum(levels)), *parts)


def weak_prior(x, *, beta: float, a: float, b: float, count: float) -> Distribution:
    """Make the prior of the consensus VB-HMM: the level centers are percentiles of *x*."""
    return Distribution(
        mean=np.percentile(x, np.linspace(0.0, 100.0, 4))[1:-1],
        beta=np.full(2, float(beta)),
        a=np.full(2, float(a)),
        b=np.full(2, float(b)),
        inside=np.full((2, 2, 2), float(count)),
        leave=np.full((2, 2), float(count)),
        change=np.full((2, 2), float(count)),
        enter=np.full((2, 2), float(count)),
        start=np.full(2, float(count)),
    )


def draw_start(x, offsets, prior: Distribution, rng: np.random.Generator) -> Distribution:
    """Draw a start: one level from each half of the data, and a time scale for each mode.

    The chance of switching and the chance of leaving are log-uniform between one event in the
    longest trace and one in two frames, which is the range that the data can show. Each leave
    goes to the other mode, because a quick return looks the same as staying.
    """
    share = x.size / 4.0
    slowest = np.log(1.0 / max(2, int(np.diff(offsets).max())))
    switch, leave = np.exp(rng.uniform(slowest, np.log(0.5), size=(2, 2)))
    other = np.array([[0.0, 1.0], [1.0, 0.0]])
    chance = switch[:, None, None]
    return prior._replace(
        mean=np.quantile(x, np.array([0.0, 0.5]) + rng.uniform(0.0, 0.5, size=2)),
        beta=prior.beta + 2.0 * share,
        a=prior.a + share,
        b=prior.b + share * np.var(x) / 2.0,
        inside=prior.inside + share * (chance * other + (1.0 - chance) * np.eye(2)),
        leave=prior.leave + 2.0 * share * np.stack([1.0 - leave, leave], axis=1),
        change=prior.change + 2.0 * share * leave[:, None] * other,
    )


def run_restart(
    x, offsets, prior: Distribution, start: Distribution, *, tolerance: float, max_iterations: int
) -> Restart:
    """Repeat the two steps until the bound rises by less than *tolerance*, relative.

    Raises
    ------
    ValueError
        When the bound is not finite, because a value of the prior or of a trace is extreme.
    """
    q = start
    counts = expect(x, offsets, q)
    bounds = [lower_bound(prior, q, counts.log_z).total]
    converged = False
    while not converged and len(bounds) <= max_iterations:
        q = update(x, prior, counts)
        counts = expect(x, offsets, q)
        bounds.append(lower_bound(prior, q, counts.log_z).total)
        converged = abs(bounds[-1] - bounds[-2]) < tolerance * abs(bounds[-2])
    if not np.all(np.isfinite(bounds)):
        raise ValueError("the bound is not finite: a value of the prior or of a trace is extreme")
    return Restart(prior, q, np.array(bounds), converged)


def _relabel(q: Distribution, modes, levels) -> Distribution:
    return Distribution(
        *(part[levels] for part in q[:4]),
        inside=q.inside[modes][:, levels][:, :, levels],
        leave=q.leave[modes],
        change=q.change[modes][:, modes],
        enter=q.enter[modes][:, levels],
        start=q.start[modes],
    )


def mean_transition(q: Distribution) -> np.ndarray:
    """Return the four-state matrix at the mean of each Dirichlet distribution of *q*."""
    return _flatten(*(part / part.sum(axis=-1, keepdims=True) for part in q[4:]))[1]


def long_run_shares(transition) -> np.ndarray:
    """Solve for the populations that *transition* leaves unchanged."""
    system = np.vstack([(transition.T - np.eye(4))[:-1], np.ones(4)])
    return np.linalg.solve(system, np.array([0.0, 0.0, 0.0, 1.0]))


def choose(x, offsets, restarts: Sequence[Restart]) -> HierarchicalFit:
    """Return the restart with the highest bound, with its levels and modes in order."""
    best = int(np.argmax([run.bounds[-1] for run in restarts]))
    levels = np.argsort(restarts[best].posterior.mean, kind="stable")
    q = _relabel(restarts[best].posterior, [0, 1], levels)
    transition = mean_transition(q)
    # The slower mode has the smaller sum of its two switching probabilities.
    switching = [transition[0, 1] + transition[1, 0], transition[2, 3] + transition[3, 2]]
    modes = np.argsort(switching, kind="stable")
    q = _relabel(q, modes, [0, 1])
    transition = mean_transition(q)
    log_density, first, weights, _ = _path_weights(x, q)
    path = _most_probable_path(log_density, offsets, np.log(first), np.log(weights))
    return HierarchicalFit(
        means=q.mean,
        widths=np.sqrt(q.b / q.a),
        transition=transition,
        populations=long_run_shares(transition),
        paths=np.split(path, offsets[1:-1]),
        prior=_relabel(restarts[best].prior, modes, levels),
        posterior=q,
        restarts=tuple(restarts),
        best=best,
    )


def join_traces(traces: Sequence[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Return all frames in one array, and the index at which each trace begins (and the end).

    Raises
    ------
    ValueError
        When there is no trace, or one is not 1-D, has no frame or holds a value that is not finite.
    """
    arrays = [np.asarray(trace, dtype=np.float64) for trace in traces]
    if not arrays or any(trace.ndim != 1 or trace.size == 0 for trace in arrays):
        raise ValueError("the fit needs at least one trace, each 1-D with at least one frame")
    x = np.concatenate(arrays)
    if not np.all(np.isfinite(x)):
        raise ValueError("a trace holds a value that is not finite")
    return x, np.cumsum([0, *(trace.size for trace in arrays)])


def fit_hierarchical_hmm(
    traces: Sequence[np.ndarray],
    *,
    prior_beta: float,
    prior_a: float,
    prior_b: float,
    prior_count: float,
    restarts: int,
    tolerance: float,
    max_iterations: int,
    seed: int,
) -> HierarchicalFit:
    """Fit two modes with two shared levels to a set of traces.

    Parameters
    ----------
    traces : sequence of numpy.ndarray
        One 1-D array of finite values for each trace: one value for each frame, unitless for FRET.
    prior_beta, prior_a, prior_b : float
        The prior of each level, the same for all restarts. Each is above 0.
    prior_count : float
        The prior count of each transition, entry and start, above about 0.01.
    restarts, max_iterations : int
        The number of starts, and the cap of iterations for each. Each is at least 1.
    tolerance : float
        A restart ends when its lower bound changes by less than this, relative.
    seed : int
        One seed gives one fit.

    Returns
    -------
    HierarchicalFit
        The restart with the highest bound. Its `converged` says whether it ended before the cap.

    Raises
    ------
    ValueError
        When an argument or a trace is outside these limits, or a bound is not finite.
    """
    if restarts < 1 or max_iterations < 1:
        raise ValueError("restarts and max_iterations must be at least 1")
    if not all(0.0 < value < np.inf for value in (prior_beta, prior_a, prior_b, prior_count)):
        raise ValueError("each value of the prior must be finite and above 0")
    x, offsets = join_traces(traces)
    # No posterior has a smaller weight: a count is at least the prior's, a row at most this sum.
    smallest = 3.0 * (digamma(prior_count) - digamma(2.0 * prior_count + x.size))
    if smallest < np.log(SMALLEST_WEIGHT):
        raise ValueError("prior_count is too small: the weight of a path step is almost zero")
    prior = weak_prior(x, beta=prior_beta, a=prior_a, b=prior_b, count=prior_count)
    rng = np.random.default_rng(seed)
    runs = [
        run_restart(
            x,
            offsets,
            prior,
            draw_start(x, offsets, prior, rng),
            tolerance=tolerance,
            max_iterations=max_iterations,
        )
        for _ in range(restarts)
    ]
    return choose(x, offsets, runs)
