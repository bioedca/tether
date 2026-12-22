# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""SCRATCH, never merged: where the time of a stalled test goes in a pytest-xdist worker."""

from __future__ import annotations

import gc
import json
import os
import sys
import time
from pathlib import Path

import psutil
import pytest


class Probe:
    def __init__(self) -> None:
        self.dir = Path(os.environ["TETHER_STALL_PROBE"])
        self.dir.mkdir(parents=True, exist_ok=True)
        self.worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
        self.out = (self.dir / f"{self.worker}-{os.getpid()}.jsonl").open("a", buffering=1)
        self.proc = psutil.Process()
        self.fix = os.environ.get("TETHER_STALL_FIX", "")
        self.current: str | None = None
        self.started = 0.0
        self.n = 0
        self.gc0 = (0.0, 0.0)
        self.gc_in_test = 0.0
        self.gc_total = [0.0, 0.0, 0.0]
        self.gc_count = [0, 0, 0]
        self.gc_max = 0.0
        self.fix_cost = 0.0
        gc.callbacks.append(self._gc)
        self._wrap_waits()

    def _wrap_waits(self) -> None:
        """Time each ``qtbot.waitUntil`` and its slowest ``qtbot.wait`` slice."""
        try:
            from pytestqt.qtbot import QtBot
        except ImportError:
            return
        probe = self
        wait, wait_until = QtBot.wait, QtBot.waitUntil
        slices: list[tuple[float, float, float]] = []

        def timed_wait(bot, ms):
            w0, c0, g0 = time.perf_counter(), time.process_time(), probe.gc_in_test
            try:
                return wait(bot, ms)
            finally:
                slices.append(
                    (time.perf_counter() - w0, time.process_time() - c0, probe.gc_in_test - g0)
                )

        def timed_wait_until(bot, callback, *, timeout=5000):
            del slices[:]
            w0, c0, g0 = time.perf_counter(), time.process_time(), probe.gc_in_test
            outcome = "ok"
            try:
                return wait_until(bot, callback, timeout=timeout)
            except BaseException:
                outcome = "raised"
                raise
            finally:
                wall = time.perf_counter() - w0
                worst = max(slices, default=(0.0, 0.0, 0.0))
                if wall > 2 or outcome != "ok":
                    probe.log(
                        k="wait",
                        test=probe.current,
                        limit=timeout / 1000,
                        outcome=outcome,
                        wall=round(wall, 2),
                        cpu=round(time.process_time() - c0, 2),
                        gc=round(probe.gc_in_test - g0, 2),
                        slices=len(slices),
                        worst=[round(x, 2) for x in worst],
                        **probe.memory(),
                    )

        QtBot.wait, QtBot.waitUntil = timed_wait, timed_wait_until

    def log(self, **record) -> None:
        record["t"] = round(time.time(), 2)
        self.out.write(json.dumps(record) + "\n")

    def memory(self) -> dict:
        info = self.proc.memory_info()
        system = psutil.virtual_memory()
        swap = psutil.swap_memory()
        g = 2**30
        return {
            "rss": round(info.rss / g, 2),
            "private": round(getattr(info, "private", info.vms) / g, 2),
            "faults": getattr(info, "num_page_faults", 0),
            "avail": round(system.available / g, 2),
            "swap": round(swap.used / g, 2),
            "frozen": gc.get_freeze_count(),
        }

    def _gc(self, phase: str, info: dict) -> None:
        if phase == "start":
            self.gc0 = (time.perf_counter(), time.process_time())
            return
        wall = time.perf_counter() - self.gc0[0]
        gen = info["generation"]
        self.gc_in_test += wall
        self.gc_total[gen] += wall
        self.gc_count[gen] += 1
        self.gc_max = max(self.gc_max, wall)
        if wall > 0.5:
            frames = []
            frame = sys._getframe(1)
            while frame is not None and len(frames) < 10:
                code = frame.f_code
                frames.append(f"{Path(code.co_filename).name}:{frame.f_lineno}:{code.co_name}")
                frame = frame.f_back
            self.log(
                k="gc",
                frames=frames,
                gen=gen,
                wall=round(wall, 2),
                cpu=round(time.process_time() - self.gc0[1], 2),
                collected=info.get("collected"),
                test=self.current,
                **self.memory(),
            )

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item, nextitem):
        self.gc_in_test = 0.0
        wall0, cpu0 = time.perf_counter(), time.process_time()
        faults0 = getattr(self.proc.memory_info(), "num_page_faults", 0)
        self.started = wall0
        self.current = item.nodeid
        yield
        self.current = None
        wall = time.perf_counter() - wall0
        self.n += 1
        if wall > 3 or self.n % 50 == 0:
            memory = self.memory()
            self.log(
                k="test",
                id=item.nodeid,
                n=self.n,
                wall=round(wall, 2),
                cpu=round(time.process_time() - cpu0, 2),
                gc=round(self.gc_in_test, 2),
                dfaults=memory["faults"] - faults0,
                **memory,
            )

    def pytest_sessionfinish(self, session) -> None:
        info = self.proc.memory_info()
        self.log(
            k="end",
            n=self.n,
            gc_total=[round(x, 1) for x in self.gc_total],
            gc_count=self.gc_count,
            gc_max=round(self.gc_max, 2),
            peak=round(getattr(info, "peak_wset", info.rss) / 2**30, 2),
            **self.memory(),
        )
