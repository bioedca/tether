# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Throwaway probe for #1886, never merged: every pass of the garbage collector in a test leg.

Loaded with ``-p gc_probe`` from a folder on PYTHONPATH, so ``tests/conftest.py`` stays as it is
on main and the pytest runs that a test starts do not load it. A pass is *inside* a test when it
starts between the innermost start and end of ``pytest_runtest_protocol``: the passes that
``tests/conftest.py`` asks for run outside that. One JSON line for each record goes to a file for
each process under ``$TETHER_GC_PROBE_DIR``.
"""

import collections
import gc
import json
import os
import resource
import sys
import time
from pathlib import Path

import pytest

DETAIL_S = 0.25  # a shorter pass is only counted
CENSUS_EVERY_S = 60.0  # at most one count of the heap in this time

_state = {"test": None, "frozen": False, "asked": False, "census": 0.0, "began": time.monotonic()}
_open = {}
_records = []
_totals = collections.defaultdict(lambda: [0, 0.0, 0.0, 0.0, ""])
_real = {name: getattr(gc, name) for name in ("collect", "freeze", "unfreeze")}


def _collect(*args, **kwargs):
    before, _state["asked"] = _state["asked"], True
    try:
        return _real["collect"](*args, **kwargs)
    finally:
        _state["asked"] = before


def _freeze():
    _real["freeze"]()
    _state["frozen"] = True


def _unfreeze():
    _real["unfreeze"]()
    _state["frozen"] = False


def _now():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return time.perf_counter(), time.process_time(), usage.ru_majflt


def _callback(phase, info):
    now = _now()
    if phase == "start":
        _open["at"] = now
        return
    if "at" not in _open:
        return
    was = _open.pop("at")
    wall, cpu = now[0] - was[0], now[1] - was[1]
    where = "inside" if _state["test"] else "between"
    how = "asked" if _state["asked"] else "automatic"
    test = os.environ.get("PYTEST_CURRENT_TEST") or _state["test"] or ""
    total = _totals[f"{where} {how} gen{info['generation']}"]
    total[0] += 1
    total[1] += wall
    total[2] += cpu
    if wall > total[3]:
        total[3], total[4] = wall, test
    if wall >= DETAIL_S:
        _records.append(
            {
                "kind": "pass",
                "t": round(time.monotonic() - _state["began"], 1),
                "where": where,
                "how": how,
                "gen": info["generation"],
                "frozen": _state["frozen"],
                "wall": round(wall, 3),
                "cpu": round(cpu, 3),
                "majflt": now[2] - was[2],
                "collected": info["collected"],
                "test": test,
            }
        )


def _census(label):
    objects = gc.get_objects()
    kinds = collections.Counter(map(type, objects))
    named = collections.Counter()
    for kind, count in kinds.items():
        named[f"{kind.__module__}.{kind.__qualname__}"] += count
    record = {
        "kind": "census",
        "label": label,
        "t": round(time.monotonic() - _state["began"], 1),
        "objects": len(objects),
        "shells": named.get("tether.gui.shell.TetherShell", 0),
        "maxrss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    if label == "end":
        record["types"] = named.most_common(30)
        record["windows"] = [
            (name, count)
            for name, count in named.most_common()
            if name.startswith("tether.gui.") or "QtViewer" in name or "ViewerModel" in name
        ][:40]
        record["reach"] = _reach(objects)
    _records.append(record)


def _reach(objects):
    """Return how many objects of the heap can be reached from the shells that are alive."""
    modules = {id(vars(m)) for m in list(sys.modules.values()) if hasattr(m, "__dict__")}
    skip = (type, type(sys))
    todo = [o for o in objects if type(o).__name__ == "TetherShell"]
    seen = {id(o) for o in todo}
    while todo:
        batch, todo = todo[:2000], todo[2000:]
        for found in gc.get_referents(*batch):
            if id(found) in seen or not gc.is_tracked(found):
                continue
            if isinstance(found, skip) or id(found) in modules:
                continue
            seen.add(id(found))
            todo.append(found)
    return len(seen)


def _flush(config):
    folder = os.environ.get("TETHER_GC_PROBE_DIR")
    if not folder or not _records:
        return
    part = (config.getoption("process_part", None) or "1/1").replace("/", "of")
    with (Path(folder) / f"part-{part}-{os.getpid()}.jsonl").open("a", encoding="utf-8") as out:
        for record in _records:
            out.write(json.dumps(record) + "\n")
    _records.clear()


def pytest_configure(config):
    gc.collect, gc.freeze, gc.unfreeze = _collect, _freeze, _unfreeze
    gc.callbacks.append(_callback)
    config.pluginmanager.register(_Outside(), "gc-probe-outside")


# trylast on a wrapper makes it the innermost one: the passes of tests/conftest.py are outside.
@pytest.hookimpl(hookwrapper=True, trylast=True)
def pytest_runtest_protocol(item, nextitem):
    _state["test"] = item.nodeid
    yield
    _state["test"] = None


class _Outside:
    """The outermost wrapper: it acts after the pass of ``tests/conftest.py`` for that test."""

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item, nextitem):
        yield
        _state["last"] = item.nodeid
        if time.monotonic() - _state["census"] >= CENSUS_EVERY_S:
            _census("between")
            _state["census"] = time.monotonic()
        _flush(item.config)


@pytest.hookimpl(tryfirst=True)
def pytest_unconfigure(config):
    if _state.get("done") or not _state.get("last"):
        return  # the parent of the six processes runs no test
    _state["done"] = True
    ended = time.monotonic() - _state["began"]
    totals = {
        key: {"passes": n, "wall": round(w, 2), "cpu": round(c, 2), "longest": round(m, 3), "test": t}
        for key, (n, w, c, m, t) in sorted(_totals.items())
    }
    _records.append({"kind": "totals", "session": round(ended, 1), "totals": totals})
    _flush(config)
    try:
        _real["collect"]()
        _census("end")
    except Exception as error:  # the totals above are written already
        _records.append({"kind": "error", "error": repr(error)})
    _flush(config)
