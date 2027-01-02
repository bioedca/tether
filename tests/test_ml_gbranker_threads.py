# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The quality ranker's fit runs with one OpenMP thread (#2158, FR-ML; PRD §7.5).

scikit-learn gives a fit one thread for each core, and such a fit takes seconds on a busy
machine. ``train_quality_ranker`` limits the OpenMP pool to one thread for its fit, and only for
its fit.

Each test runs its fits in a child process that starts with three OpenMP threads. The number
comes from the test, so it does not depend on the cores of the machine or on the variables that
the test session gives its pytest-xdist workers (``THREAD_COUNT_ENVS`` in ``tests/conftest.py``).
The child looks at the pool from inside the fit: the estimator draws its seed from the random
state when the fit starts, and ``Probe`` is a random state that runs a function at that draw.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

pytest.importorskip("numpy")
pytest.importorskip("sklearn")

#: The OpenMP threads that the child process starts with.
THREADS = 3

_PRELUDE = """
import json, sys, threading
import numpy as np
from tether.ml.gbranker import RankerHyperparams, train_quality_ranker

def pool():
    # What the fit of scikit-learn would use now, and the size of each loaded OpenMP pool.
    from sklearn.utils._openmp_helpers import _openmp_effective_n_threads
    from threadpoolctl import threadpool_info
    sizes = {i["num_threads"] for i in threadpool_info() if i["user_api"] == "openmp"}
    return sorted(sizes | {_openmp_effective_n_threads()})

class Probe(np.random.RandomState):
    def __init__(self, look):
        super().__init__(0)
        self.look = look
    def randint(self, *args, **kwargs):
        self.look()
        return super().randint(*args, **kwargs)

def data(rows):
    rng = np.random.default_rng(rows)
    X = rng.normal(size=(rows, 3))
    y = X[:, 0] + rng.normal(size=rows) > 0
    y[:2] = [True, False]
    X[rng.random(X.shape) < 0.05] = np.nan
    return X, y

def fit(look=lambda: None, rows=12, **settings):
    X, y = data(rows)
    hyperparams = RankerHyperparams(random_state=Probe(look), **settings)
    return train_quality_ranker(X, y, ("f0", "f1", "f2"), hyperparams=hyperparams)

seen = {}
def note(name):
    return lambda: seen.update({name: pool()})
"""


def _in_a_child(code: str, **variables: str) -> dict:
    """Run ``code`` after the prelude in a new process, and return what it put in ``seen``."""
    env = {**os.environ, "OMP_NUM_THREADS": str(THREADS), **variables}
    env.pop("OMP_THREAD_LIMIT", None)
    done = subprocess.run(
        [sys.executable, "-c", f"{_PRELUDE}\n{code}\nprint(json.dumps(seen))"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def test_a_fit_runs_with_one_thread_and_gives_the_pool_back() -> None:
    # The first fit of a process counts too: scikit-learn, and OpenMP with it, loads in the call.
    seen = _in_a_child(
        """
assert "sklearn" not in sys.modules
fit(note("first fit"))
note("after the first fit")()
fit(note("second fit"))
note("after the second fit")()
"""
    )
    assert seen == {
        "first fit": [1],
        "after the first fit": [THREADS],
        "second fit": [1],
        "after the second fit": [THREADS],
    }


def test_a_fit_that_fails_gives_the_pool_back() -> None:
    seen = _in_a_child(
        """
def fail():
    note("fit")()
    raise OSError("stop")
try:
    fit(fail)
except OSError:
    note("after")()
"""
    )
    assert seen == {"fit": [1], "after": [THREADS]}


def test_the_limit_reaches_no_other_thread() -> None:
    # The ranker's worker fits while other threads of the application compute. Two fits that
    # overlap also end with the pool as it was, whichever ends first.
    seen = _in_a_child(
        """
fit()
inside = {"a": threading.Event(), "b": threading.Event()}
go_on = {"a": threading.Event(), "b": threading.Event()}
def work(name):
    def look():
        note("fit " + name)()
        inside[name].set()
        assert go_on[name].wait(60)
    fit(look)
    note("after " + name)()
workers = {name: threading.Thread(target=work, args=(name,)) for name in "ab"}
for name in "ab":
    workers[name].start()
    assert inside[name].wait(60)
note("main, during both")()
for name in "ab":
    go_on[name].set()
    workers[name].join()
note("main, after both")()
"""
    )
    assert seen == {
        "fit a": [1],
        "fit b": [1],
        "main, during both": [THREADS],
        "after a": [THREADS],
        "after b": [THREADS],
        "main, after both": [THREADS],
    }


def test_the_scores_are_those_of_a_fit_with_more_threads() -> None:
    # The second fit of each size has the limit taken away, which is the fit as it was before
    # #2158. Ten trees and threads that sleep while they wait keep that fit short on a busy
    # machine.
    seen = _in_a_child(
        """
import contextlib
import threadpoolctl
limits = threadpoolctl.threadpool_limits
for rows in (40, 20_000):
    threadpoolctl.threadpool_limits = limits
    one = fit(note(f"{rows}, limited"), rows, max_iter=10)
    threadpoolctl.threadpool_limits = lambda **_: contextlib.nullcontext()
    more = fit(note(f"{rows}, not limited"), rows, max_iter=10)
    X = np.vstack([data(rows)[0], data(500)[0]])
    seen[f"{rows}, equal"] = bool(np.array_equal(one.score(X), more.score(X)))
""",
        OMP_WAIT_POLICY="passive",
    )
    assert seen == {
        "40, limited": [1],
        "40, not limited": [THREADS],
        "40, equal": True,
        "20000, limited": [1],
        "20000, not limited": [THREADS],
        "20000, equal": True,
    }
