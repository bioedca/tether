# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print where the time of one pytest run goes, from its JUnit report (#1901).

Each leg of the required ``test`` matrix writes ``--junitxml`` for the skip budget. This script
reads that same report and writes the total test time, the slowest tests and the slowest modules,
each with its share of the total, to stdout and to ``$GITHUB_STEP_SUMMARY`` when it is set. A
test's time is the ``time`` pytest records for its ``testcase`` (setup, call and teardown); a
module's time is the sum over its tests; the total is the sum over every test, beside the wall
time pytest records for the whole session.

Where ``$TETHER_RUNNER_REPORT`` names a folder, the script also states the machine the tests ran
on (#2096). ``--machine``, before the tests, writes the processor, the logical cores, the physical
memory, the operating system and the runner image, and on macOS the swap and memory-pressure
figures, which it keeps in that folder; it starts a new report there, without the peaks of an
earlier run. ``--report``, after the tests, writes the same with the figures of both moments and
the peak resident memory that each pytest process left there (``tests/_pytest_processes.py``).
A value that cannot be read is "not known", never an error.

Exit status: ``0`` written, ``2`` the report cannot be read. The CI step does not gate on it.
The interpreter is whichever environment the job restored, so this module imports the standard
library only.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

#: How many tests and modules each table lists.
TOP = 25
#: The folder of the runner report; unset or empty, the script writes the test times alone.
REPORT_ENV = "TETHER_RUNNER_REPORT"
UNKNOWN = "not known"


@dataclass(frozen=True)
class Times:
    tests: dict[str, float]
    wall: float | None


def _is_module(part: str) -> bool:
    return part.startswith("test_") or part.endswith("_test")


def node_id(classname: str, name: str) -> str:
    """The pytest node id of one JUnit ``testcase``: the rule of ``check_skips.node_id``."""
    if not classname:
        return name.replace(".", "/") + ".py"
    parts = classname.split(".")
    modules = [i for i, part in enumerate(parts) if _is_module(part)]
    if not modules:
        return f"{classname}::{name}"
    cut = modules[-1] + 1
    return "::".join(["/".join(parts[:cut]) + ".py", *parts[cut:], name])


def _seconds(value: str | None) -> float:
    try:
        seconds = float(value or 0)
    except ValueError:
        return 0.0
    return seconds if seconds > 0 else 0.0


def read_times(path: Path) -> Times:
    """Each test's time, summed over repeated ``testcase`` elements, and the session's wall time."""
    root = ET.parse(path).getroot()
    tests: dict[str, float] = defaultdict(float)
    for case in root.iter("testcase"):
        test = node_id(case.get("classname", ""), case.get("name", ""))
        tests[test] += _seconds(case.get("time"))
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    walls = [_seconds(suite.get("time")) for suite in suites if suite.get("time") is not None]
    return Times(dict(tests), sum(walls) if walls else None)


def by_module(tests: dict[str, float]) -> dict[str, float]:
    """The summed time of each test file."""
    modules: dict[str, float] = defaultdict(float)
    for test, seconds in tests.items():
        modules[test.split("::", 1)[0]] += seconds
    return dict(modules)


def _code(text: str) -> str:
    """A Markdown table cell that shows ``text`` verbatim: a code span, its pipes escaped."""
    fence = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    return f"{fence} {text.replace('|', chr(92) + '|')} {fence}"


def _table(heading: str, rows: dict[str, float], total: float, top: int) -> list[str]:
    slowest = sorted(rows.items(), key=lambda item: (-item[1], item[0]))[:top]
    share = sum(seconds for _, seconds in slowest) / total * 100 if total else 0.0
    lines = [
        f"### The {len(slowest)} slowest {heading} of {len(rows)} ({share:.1f} % of the total)",
        "",
        f"| | {heading[:-1].capitalize()} | Seconds | Share |",
        "|--:|---|--:|--:|",
    ]
    for rank, (name, seconds) in enumerate(slowest, 1):
        part = seconds / total * 100 if total else 0.0
        lines.append(f"| {rank} | {_code(name)} | {seconds:.2f} | {part:.1f} % |")
    return lines + [""]


def render(times: Times, label: str, top: int = TOP) -> str:
    """The Markdown summary: the totals, then the two tables."""
    total = sum(times.tests.values())
    wall = f"{times.wall / 60:.1f} min" if times.wall is not None else "not recorded"
    lines = [
        f"## Test times ({label})" if label else "## Test times",
        "",
        f"{len(times.tests)} tests took {total / 60:.1f} min ({total:.0f} s) in total; "
        f"the pytest session took {wall}.",
        "",
    ]
    lines += _table("tests", times.tests, total, top)
    lines += _table("modules", by_module(times.tests), total, top)
    return "\n".join(lines)


def _output(*command: str) -> str:
    done = subprocess.run(command, capture_output=True, text=True, check=True, timeout=30)  # noqa: S603
    return done.stdout.strip()


def _known(read: Callable[[], str]) -> str:
    """What ``read`` returns; ``UNKNOWN`` where it fails, because this only reports."""
    try:
        return read() or UNKNOWN
    except Exception:  # noqa: BLE001
        return UNKNOWN


def _gib(size: float) -> str:
    return f"{size / 2**30:.2f} GiB"


def _processor() -> str:
    if sys.platform == "darwin":
        return _output("sysctl", "-n", "machdep.cpu.brand_string")
    if sys.platform == "win32":
        import winreg

        key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as opened:
            return str(winreg.QueryValueEx(opened, "ProcessorNameString")[0]).strip()
    text = Path("/proc/cpuinfo").read_text(encoding="utf-8")
    found = re.search(r"^model name\s*:\s*(.+)$", text, re.MULTILINE)
    return found[1] if found else platform.machine()


def _physical_memory() -> str:
    if sys.platform == "darwin":
        return _gib(int(_output("sysctl", "-n", "hw.memsize")))
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):  # MEMORYSTATUSEX of sysinfoapi.h
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)]
            _fields_ += [("ullTotalPhys", ctypes.c_ulonglong), ("rest", ctypes.c_ulonglong * 6)]

        status = Status(dwLength=ctypes.sizeof(Status))
        done = ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status))
        return _gib(status.ullTotalPhys) if done else UNKNOWN
    return _gib(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))


def _system() -> str:
    if sys.platform == "linux":
        return f"{platform.freedesktop_os_release()['PRETTY_NAME']}, Linux {platform.release()}"
    return platform.platform()


def machine() -> dict[str, str]:
    """The machine this runs on. GitHub's runners name their image in the two variables."""
    return {
        "Processor": _known(_processor),
        "Logical cores": _known(lambda: str(os.cpu_count() or "")),
        "Physical memory": _known(_physical_memory),
        "Operating system": _known(_system),
        "Runner image": " ".join(filter(None, map(os.environ.get, ("ImageOS", "ImageVersion"))))
        or UNKNOWN,
    }


def pressure() -> dict[str, str]:
    """The swap use and the memory-pressure figures of macOS now; nothing on another system."""
    if sys.platform != "darwin":
        return {}
    counts = _known(lambda: _output("vm_stat"))
    page = re.search(r"page size of (\d+) bytes", counts)

    def pages(name: str) -> str:
        found = re.search(rf"^{name}:\s+(\d+)\.", counts, re.MULTILINE)
        return _gib(int(found[1]) * int(page[1])) if found and page else UNKNOWN

    free = re.search(r"free percentage: (\d+%)", _known(lambda: _output("memory_pressure")))
    return {
        "Swap (`vm.swapusage`)": _known(lambda: _output("sysctl", "-n", "vm.swapusage")),
        "Free memory (`memory_pressure`)": free[1] if free else UNKNOWN,
        "Held by the compressor": pages("Pages occupied by compressor"),
        "Read back from the compressor since the start": pages("Decompressions"),
        "Written to swap since the start": pages("Swapouts"),
        "Read from swap since the start": pages("Swapins"),
    }


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _peaks(folder: Path) -> list[tuple[str, str]]:
    """Each pytest process that left its peak memory in ``folder``, in the order of its number."""
    found = []
    for path in folder.glob("peak-*.json"):
        entry = _read(path)
        size = entry.get("peak_bytes")
        name = str(entry.get("process", path.stem))
        found.append((name, _gib(size) if isinstance(size, int) else UNKNOWN))
    return sorted(found, key=lambda item: [int(n) for n in re.findall(r"\d+", item[0])])


def _state_the_machine(folder: Path | None, label: str, after: bool) -> None:
    """Write the section on the machine: before the tests, or ``after`` them with the peaks."""
    now = pressure()
    kept = folder / "before.json" if folder else None
    lines = [f"## Runner ({label})" if label else "## Runner", "", "| | |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in machine().items()]
    if now and after:
        before = _read(kept) if kept else {}
        lines += ["", "| Memory | Before the tests | After the tests |", "|---|---|---|"]
        lines += [f"| {name} | {before.get(name, UNKNOWN)} | {now[name]} |" for name in now]
    elif now:
        lines += ["", "| Memory | Before the tests |", "|---|---|"]
        lines += [f"| {name} | {value} |" for name, value in now.items()]
    if after:
        lines += ["", "| Pytest process | Peak resident memory |", "|---|--:|"]
        peaks = _peaks(folder) if folder else []
        lines += [f"| {name} | {size} |" for name, size in peaks or [("none reported", UNKNOWN)]]
    _write("\n".join([*lines, ""]))
    if kept and not after:
        kept.parent.mkdir(parents=True, exist_ok=True)
        for path in kept.parent.glob("peak-*.json"):  # an earlier run in the same folder
            path.unlink()
        kept.write_text(json.dumps(now), encoding="utf-8")


def _write(text: str) -> None:
    print(text)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--report", type=Path, help="pytest --junitxml file")
    mode.add_argument("--machine", action="store_true", help="state the machine, before the tests")
    parser.add_argument("--label", default="", help="the leg, shown in the heading")
    parser.add_argument("--top", type=int, default=TOP, help="rows in each table")
    args = parser.parse_args(argv)
    folder = os.environ.get(REPORT_ENV)
    if folder or args.machine:
        try:
            _state_the_machine(Path(folder) if folder else None, args.label, not args.machine)
        except Exception as exc:  # noqa: BLE001 - the test times below are written all the same
            print(f"test times: the runner report is not whole: {exc!r}", file=sys.stderr)
    if args.machine:
        return 0
    try:
        times = read_times(args.report)
    except (OSError, ET.ParseError) as exc:
        print(f"test times: cannot read {args.report}: {exc}", file=sys.stderr)
        return 2
    _write(render(times, args.label, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
