# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""SCRATCH, never merged: where the time of a stalled test goes in a pytest-xdist worker."""

from __future__ import annotations

import gc
import json
import os
import sys
import threading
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
        self.main = threading.main_thread().ident
        gc.callbacks.append(self._gc)
        threading.Thread(target=self._sample, name="stall-probe", daemon=True).start()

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
            self.log(
                k="gc",
                gen=gen,
                wall=round(wall, 2),
                cpu=round(time.process_time() - self.gc0[1], 2),
                collected=info.get("collected"),
                test=self.current,
                **self.memory(),
            )

    def _sample(self) -> None:
        last = time.perf_counter()
        last_stack = 0.0
        while True:
            time.sleep(0.5)
            now = time.perf_counter()
            if now - last > 2.5:  # this thread could not run: the GIL was held, or the process stood still
                self.log(k="gap", dur=round(now - last, 2), test=self.current)
            last = now
            current, started = self.current, self.started
            if current is None or now - started < 4 or now - last_stack < 2:
                continue
            last_stack = now
            frame = sys._current_frames().get(self.main)
            frames = []
            while frame is not None and len(frames) < 14:
                code = frame.f_code
                frames.append(f"{Path(code.co_filename).name}:{frame.f_lineno}:{code.co_name}")
                frame = frame.f_back
            self.log(k="stack", test=current, at=round(now - started, 1), frames=frames)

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
        if self.fix == "freeze":
            t0 = time.perf_counter()
            gc.collect()
            gc.freeze()
            self.fix_cost += time.perf_counter() - t0

    def pytest_sessionfinish(self, session) -> None:
        info = self.proc.memory_info()
        self.log(
            k="end",
            n=self.n,
            gc_total=[round(x, 1) for x in self.gc_total],
            gc_count=self.gc_count,
            gc_max=round(self.gc_max, 2),
            fix_cost=round(self.fix_cost, 1),
            peak=round(getattr(info, "peak_wset", info.rss) / 2**30, 2),
            **self.memory(),
        )
