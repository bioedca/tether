# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Throwaway probe for #2089, never merged: what a change of the theme costs in a pytest process.

Loaded with ``-p theme_probe`` from a folder on PYTHONPATH; pytest-xdist passes the option to its
workers. It times each ``tether.gui.theme._apply`` (the palette and the application style sheet)
and each theme, splash and reopen-last test, with the CPU time and the live widgets, and writes
one JSON line for each to ``$TETHER_THEME_PROBE_DIR``.

``$TETHER_THEME_HOLD=N`` first builds and closes N shells and keeps them, which is what a session
did before #2095 was fixed.
"""

import json
import os
import resource
import sys
import time
from pathlib import Path

import pytest

MODULES = ("test_gui_theme.py", "test_gui_splash.py", "test_shell_reopen_last.py")
_state = {"test": None, "in": None, "began": time.monotonic()}
_held = []


def _write(record):
    folder = os.environ.get("TETHER_THEME_PROBE_DIR")
    if folder:
        worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
        with (Path(folder) / f"{worker}-{os.getpid()}.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")


def _widgets():
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets.QApplication.instance() if widgets is not None else None
    return len(app.allWidgets()) if app is not None else 0


def _now():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return time.perf_counter(), time.process_time(), usage.ru_majflt


def _since(was):
    now = _now()
    return {
        "wall": round(now[0] - was[0], 4),
        "cpu": round(now[1] - was[1], 4),
        "majflt": now[2] - was[2],
    }


def _wrap_apply():
    theme = sys.modules.get("tether.gui.theme")
    if theme is None or hasattr(theme._apply, "probed"):
        return
    real = theme._apply

    def _apply(active):
        was = _now()
        try:
            return real(active)
        finally:
            spent = _since(was)
            if _state["in"] is not None:
                _state["in"].append({"theme": active.name, **spent, "widgets": _widgets()})

    _apply.probed = True
    theme._apply = _apply


def _hold(count):
    from PySide6 import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from tether.gui.shell import TetherShell

    was = _now()
    for _ in range(count):
        shell = TetherShell()
        shell.close()
        _held.append(shell)
    _held.append(app)
    _write({"kind": "hold", "shells": count, "widgets": _widgets(), **_since(was)})


@pytest.hookimpl(hookwrapper=True, trylast=True)  # innermost: inside the wrapper of conftest.py
def pytest_runtest_protocol(item, nextitem):
    count = int(os.environ.get("TETHER_THEME_HOLD", "-1"))
    if count >= 0 and not _held:
        _hold(count)
    _wrap_apply()
    if item.path.name not in MODULES:
        yield
        return
    before = _widgets()
    _state["in"] = applied = []
    was = _now()
    yield
    spent = _since(was)
    _state["in"] = None
    _write(
        {
            "kind": "test",
            "t": round(time.monotonic() - _state["began"], 1),
            "test": item.nodeid,
            **spent,
            "widgets_before": before,
            "maxrss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "apply": applied,
        }
    )
