# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Throwaway probe for #1911, never merged: where the time of each GUI and shell test goes.

Loaded with ``-p time_probe`` from a folder on PYTHONPATH, so ``tests/`` stays as it is on main.
Each named part is timed on the main thread with a stack: a part that runs inside another one is
taken out of it, so the parts of a test and its ``rest`` add up to its time. A waiting part also
records the CPU time of the main thread, which tells work done in the event loop from idle time.
A sampler thread (not a ``threading`` thread, so no test sees it) reads the main thread's stack
through ``faulthandler``.
One JSON file for each process goes to ``$TETHER_TIME_PROBE_DIR``.
"""

import _thread
import collections
import faulthandler
import functools
import gc
import importlib
import importlib._bootstrap_external
import json
import os
import re
import struct
import sys
import tempfile
import time
from pathlib import Path

import pytest

SAMPLE_S = 0.02
DEPTH = 14  # frames kept of a sampled stack
MAIN = _thread.get_ident()
clock, cpu = time.perf_counter, time.thread_time

_stack = []  # [part, time of the parts inside it, CPU of the parts inside it]
_now = {"node": None, "parts": None, "samples": None}
_tests = []
_between = {"gc": 0.0, "passes": 0}
_functions = collections.defaultdict(float)  # inclusive seconds of each function, GUI tests
_began = time.time()


def _add(part, wall, used, calls=1):
    parts = _now["parts"]
    if parts is None:
        return
    row = parts.setdefault(part, [0, 0.0, 0.0])
    row[0] += calls
    row[1] += wall
    row[2] += used


class _Timed:
    def __init__(self, part):
        self.part = part

    def __enter__(self):
        self.row = [self.part, 0.0, 0.0]
        _stack.append(self.row)
        self.at, self.used = clock(), cpu()

    def __exit__(self, *_exc):
        wall, used = clock() - self.at, cpu() - self.used
        _stack.pop()
        nested = any(row[0] == self.part for row in _stack)
        _add(self.part, wall - self.row[1], used - self.row[2], 0 if nested else 1)
        if _stack:
            _stack[-1][1] += wall
            _stack[-1][2] += used


def _wrap(owner, name, part):
    real = getattr(owner, name, None)
    if real is None or getattr(real, "_time_probe", False):
        return

    @functools.wraps(real)
    def timed(*args, **kwargs):
        if _thread.get_ident() != MAIN:
            return real(*args, **kwargs)
        with _Timed(part):
            return real(*args, **kwargs)

    timed._time_probe = True
    setattr(owner, name, timed)


def _shell(module):
    _wrap(module.TetherShell, "__init__", "shell")
    _wrap(module.TetherShell, "_close", "shell close")
    _wrap(module.TetherShell, "close", "shell close")
    _wrap(module.TetherShell, "load_project", "load project")


def _theme(module):
    _wrap(module, "_apply", "theme")
    _wrap(module, "_notify", "theme")
    _wrap(module, "load_fonts", "theme")


def _viewer(module):
    _wrap(module.Viewer, "__init__", "viewer")
    _wrap(module.Viewer, "close", "viewer close")


def _movie(module):
    _wrap(module.NapariMoviePanel, "__init__", "viewer")
    _wrap(module.NapariMoviePanel, "close", "viewer close")


def _figure(module):
    _wrap(module.Figure, "draw", "figure drawing")


_AFTER_IMPORT = {
    "matplotlib.figure": _figure,
    "tether.gui.shell": _shell,
    "tether.gui.theme": _theme,
    "napari.viewer": _viewer,
    "tether.gui.movie_panel": _movie,
}


def _time_imports():
    """Time each first import of a module, and wrap the parts of the modules named above."""
    basics = importlib._bootstrap_external._LoaderBasics
    real = basics.exec_module

    def exec_module(self, module):
        if _thread.get_ident() == MAIN and _now["parts"] is not None:
            with _Timed("import"):
                real(self, module)
        else:
            real(self, module)
        after = _AFTER_IMPORT.get(module.__name__)
        if after:
            after(module)

    basics.exec_module = exec_module


_open = {}


def _collector(phase, info):
    me = _thread.get_ident()
    if phase == "start":
        _open[me] = (clock(), cpu())
        return
    at = _open.pop(me, None)
    if at is None:
        return
    wall, used = clock() - at[0], cpu() - at[1]
    if _now["parts"] is None:
        _between["gc"] += wall
        _between["passes"] += 1
        return
    _add("collector", wall, used)
    if me == MAIN and _stack:
        _stack[-1][1] += wall
        _stack[-1][2] += used


_LINE = re.compile(r'  File "(.*)", line (\d+) in (.*)')


@functools.cache
def _short(name, function):
    name = name.replace("\\", "/")
    for mark in ("/tests/", "/src/", "/site-packages/", "/lib/python3.12/", "/Lib/"):
        if mark in name:
            name = name.split(mark)[-1]
            break
    return f"{name}:{function}"


def _sampler():
    """Read the main thread's stack from C, which takes no reference to a frame.

    A sampler that holds a frame can be the last to let it go. Its locals, Qt objects among
    them, are then destroyed on this thread, and that stopped a run for good (a deadlock).
    """
    last = clock()
    head = f"0x{MAIN:0{2 * struct.calcsize('l')}x}"
    wide = f"0x{MAIN:016x}"
    with tempfile.TemporaryFile("w+b", buffering=0) as out:
        while True:
            time.sleep(SAMPLE_S)
            now = clock()
            spent, last = now - last, now
            samples = _now["samples"]
            if samples is None:
                continue
            try:
                part = _stack[-1][0]
            except IndexError:
                part = "rest"
            out.seek(0)
            out.truncate()
            faulthandler.dump_traceback(out, all_threads=True)
            out.seek(0)
            text = out.read().decode("utf-8", "replace")
            stack = []
            for block in text.split("\n\n"):
                first, _, rest = block.partition("\n")
                if head not in first and wide not in first:
                    continue
                for line in rest.splitlines():
                    found = _LINE.match(line)
                    if not found:
                        continue
                    name = _short(found[1], found[3])
                    if name.startswith(("_pytest/", "pluggy/")) and stack:
                        break
                    if "time_probe" not in name:
                        stack.append((name, int(found[2])))
            samples.append((spent, part, stack))


def pytest_configure(config):
    if not os.environ.get("TETHER_TIME_PROBE_DIR"):
        return
    from pytestqt import plugin, qtbot, wait_signal

    for name in ("wait", "waitUntil", "waitCallback", "stop"):
        _wrap(qtbot.QtBot, name, "wait")
    _wrap(wait_signal._AbstractSignalBlocker, "wait", "wait")
    _wrap(qtbot._WaitWidgetContextManager, "__exit__", "wait")
    _wrap(plugin, "_process_events", "events after a phase")
    _wrap(plugin, "_close_widgets", "closing widgets")
    _time_imports()
    for name, after in _AFTER_IMPORT.items():
        if name in sys.modules:
            after(sys.modules[name])
    gc.callbacks.append(_collector)
    config.pluginmanager.register(_Outside(), "time-probe-outside")
    _thread.start_new_thread(_sampler, ())


# trylast on a wrapper makes it the innermost: the passes of tests/conftest.py are outside.
@pytest.hookimpl(hookwrapper=True, trylast=True)
def pytest_runtest_protocol(item, nextitem):
    if not os.environ.get("TETHER_TIME_PROBE_DIR"):
        yield
        return
    qt = "qtbot" in getattr(item, "fixturenames", ()) or "qapp" in getattr(item, "fixturenames", ())
    _now.update(node=item.nodeid, parts={}, samples=[])
    del _stack[:]
    at, used = clock(), cpu()
    yield
    wall, main = clock() - at, cpu() - used
    parts, samples = _now["parts"], _now["samples"]
    _now.update(parts=None, samples=None)
    row = {"test": item.nodeid, "qt": qt, "wall": round(wall, 4), "cpu": round(main, 4)}
    row["parts"] = {k: [n, round(w, 4), round(c, 4)] for k, (n, w, c) in parts.items()}
    if qt or "gui" in item.nodeid or "shell" in item.nodeid:
        for spent, part, stack in samples:
            for name in {name for name, _line in stack}:
                _functions[part, name] += spent
    if wall >= 2.0:
        stacks = collections.defaultdict(float)
        for spent, _part, stack in samples:
            own = [f"{n}:{line}" for n, line in stack if not n.startswith(("_pytest", "pluggy"))]
            stacks[" < ".join(own[:DEPTH])] += spent
        top = sorted(stacks.items(), key=lambda kv: -kv[1])[:25]
        row["stacks"] = [[round(s, 3), k] for k, s in top]
    _tests.append(row)


class _Outside:
    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item, nextitem):
        before, passes, at = _between["gc"], _between["passes"], clock()
        yield
        row = _tests[-1]
        row["between"] = round(clock() - at - row["wall"], 4)
        row["between_gc"] = [_between["passes"] - passes, round(_between["gc"] - before, 4)]


def _peak():
    if os.name == "nt":
        import psutil

        return psutil.Process().memory_info().peak_wset
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


@pytest.hookimpl(tryfirst=True)
def pytest_unconfigure(config):
    folder = os.environ.get("TETHER_TIME_PROBE_DIR")
    if not folder or not _tests:
        return
    part = (config.getoption("process_part", None) or "").split("/")[0]
    worker = os.environ.get("PYTEST_XDIST_WORKER", "")
    out = {
        "process": part or worker or "1",
        "began": _began,
        "ended": time.time(),
        "peak": _peak(),
        "tests": _tests[:],
        "functions": sorted(((round(s, 2), *k) for k, s in _functions.items()), reverse=True)[:1500],
    }
    path = Path(folder) / f"probe-{part or worker or 1}-{os.getpid()}.json"
    path.write_text(json.dumps(out), encoding="utf-8")
    del _tests[:]
