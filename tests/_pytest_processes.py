# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run one pytest command as several pytest processes, one after another (ADR-0176).

Until #2095 a closed application window was never freed, so a pytest process kept every window that
its GUI tests built. Late in a long session the process held millions of objects: each full pass
of the garbage collector took seconds on Linux and 20 to 40 s on the macOS runner (#1886), and a
change of the theme restyled every widget that was still alive (#2089). The time of a session
therefore grew faster than its tests, and the macOS leg of the ``test`` job reached its time
limit with no failed test (#2094).

With ``$TETHER_PYTEST_PROCESSES`` set to a whole number above 1, the ``pytest`` command becomes a
parent that runs no test. It starts that many pytest processes in turn, each with the same
arguments and one more, ``--process-part I/N``, and each process ends before the next starts, so
no process holds what an earlier one built. A process that carries ``--process-part I/N`` leaves
out the test modules of the other parts. The part of a file comes from its name alone
(``in_part``), so every file is in exactly one part and the parts together run each test once.
A new, renamed or removed module changes the part of no other module: the modules that share a
process stay the same from one pull request to the next. Nothing else about a test changes: the
marker expression, the options, the worker options of pytest-xdist and the deselected modules
reach each process as they were given.

The parent joins the JUnit reports of its processes into the one report the command asked for,
so the skip budget (``scripts/check_skips.py``) and the test times (``scripts/test_times.py``)
read one report as before. A test that two processes report, and a process that ended normally
and wrote no report that can be read, are errors. The exit status is that of a single run:
``0`` when every process passed and ``1`` when a test failed. A process that collected no test
is passed over. The first process that ended any other way decides the status: its own status
where pytest defines it, and ``3`` where it does not (a signal ended the process, say). After a
failure the later processes still run, as the later tests of one process would; ``-x`` stops
them, and so does an error in the command itself.

Some tests assert that a registry of the application is empty, or holds their own entry alone
(``tests/_gui_harness.py``, ``tests/test_lock.py``, ``tests/test_gui_splash.py``). In one
process for a whole leg, such a test also failed for what a test of an earlier module had left
open. A process of a split run holds one part of the modules, so it reads those registries at
its end (``left_open``): a process that ends with an entry in one of them fails the run. A
pytest-xdist worker runs a part of the tests too, so it reads them at its end as well, and the
controller fails the run (#2075).

Where ``$TETHER_RUNNER_REPORT`` names a folder, each pytest process also reports its peak
resident memory at its end (#2096): each process of a split run, and each pytest-xdist worker.
It prints a line and writes a small file there, which ``scripts/test_times.py`` reads. It
compares the value with nothing, and no error in it changes the result of the run.

The variable is for a run of the whole suite. The options that read the record of the last
run (``--lf``, ``--ff``, ``--sw``, ``--cache-clear``) reach each process and act there on its
part alone, so they do not select what they select in one process. A person who stops the run
stops the process that is running a quarter of a second later, before its teardown has ended.

``tests/conftest.py`` names this module in ``pytest_plugins`` where the file is beside it, so
every pytest run of this repository loads it, the isolated sidecar and deep environments
included: it imports only the standard library and pytest. Without the variable and the option
a run is the ordinary single process.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Mapping
from fnmatch import fnmatch
from pathlib import Path

import pytest

#: The number of pytest processes one command becomes; unset, empty or ``1`` is an ordinary run.
PROCESSES_ENV = "TETHER_PYTEST_PROCESSES"
PART_OPTION = "--process-part"
#: The folder of the runner report (#2096); unset or empty, no process reports its memory.
REPORT_ENV = "TETHER_RUNNER_REPORT"
_PART = re.compile(r"([1-9][0-9]*)/([1-9][0-9]*)")
_SPLIT = pytest.StashKey[tuple[int, int] | None]()
_REPORT_FOLDER = pytest.StashKey[str]()
#: What the pytest-xdist workers of this run left open, one line for each registry of a worker.
_LEFT_BY_WORKERS = pytest.StashKey[list[str]]()
#: The key under which a worker sends that to its controller.
_LEFT_OPEN = "tether_left_open"
#: Options that make pytest print something and run no test: such a command is never split.
_NO_RUN = ("help", "version", "showfixtures", "show_fixtures_per_test")
#: The part of a file comes from this text and the name of the file (``in_part``). It is one of
#: 1,000 numbers, the one that spread the GUI tests of 2026-12-22 most evenly over six parts: the
#: largest part held a fifth of them. A change of it moves every file, so it stays as it is.
_SEED = "408"
#: The registries of the application that are empty when no test left anything open: the
#: projects that a shell owns, the guard descriptors of the project locks, and the splash screens.
_REGISTRIES = (
    ("tether.gui.shell", "_GUI_PROJECT_OWNERS"),
    ("tether.project.lock", "_ACTIVE_GUARD_FDS"),
    ("tether.gui.splash", "_LIVE"),
)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.getgroup("tether").addoption(
        PART_OPTION,
        default=None,
        metavar="I/N",
        help=(
            "Run part I of the N parts of the test modules and leave out the others. The run "
            f"that ${PROCESSES_ENV} splits passes it to each of its processes."
        ),
    )


def part_of(config: pytest.Config) -> tuple[int, int] | None:
    """Return ``(I, N)`` of ``--process-part I/N``, or ``None`` for a run of every module."""
    if _SPLIT not in config.stash:
        text = config.getoption("process_part", None)
        found = _PART.fullmatch(text) if text is not None else None
        if text is not None and (found is None or int(found[1]) > int(found[2])):
            raise pytest.UsageError(f"{PART_OPTION} takes I/N with 1 <= I <= N, not {text!r}")
        config.stash[_SPLIT] = (int(found[1]), int(found[2])) if found else None
    return config.stash[_SPLIT]


def is_test_module(name: str, patterns: tuple[str, ...]) -> bool:
    """Return whether pytest collects a file of this name as a test module (``python_files``)."""
    return any(fnmatch(name, pattern) for pattern in patterns)


def in_part(path: Path, part: tuple[int, int]) -> bool:
    """Return whether the tests of the file ``path`` belong to ``part``, which is ``(I, N)``.

    The part comes from the name of the file and ``_SEED``, and from nothing else. So it is the
    same in every process of a run, and no other file changes it: not the listing of a folder,
    and not a module that another pull request adds. Two files of one name in two folders are in
    one part, as they are in one process of an ordinary run.
    """
    index, count = part
    return zlib.crc32(f"{_SEED}:{path.name}".encode()) % count == index - 1


def _patterns(config: pytest.Config) -> tuple[str, ...]:
    return tuple(config.getini("python_files"))


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Leave out a test module of another part. Any other path is not decided here.

    A module that is left out here is never imported, so a process pays only for its own part.
    """
    part = part_of(config)
    if part is None or not collection_path.is_file():
        return None
    if not is_test_module(collection_path.name, _patterns(config)):
        return None
    return None if in_part(collection_path, part) else True


@pytest.hookimpl(trylast=True)  # after the hooks that read every collected test
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect each test of a file of another part that was collected all the same.

    pytest does not ask ``pytest_ignore_collect`` about a file that the command names, and that
    hook decides test modules only. Without this, each process would run such a file.
    """
    part = part_of(config)
    if part is None:
        return
    others = [item for item in items if not in_part(item.path, part)]
    if others:
        config.hook.pytest_deselected(items=others)
        left_out = set(others)
        items[:] = [item for item in items if item not in left_out]


def left_open(modules: Mapping[str, object] | None = None) -> list[str]:
    """Name each registry of the application that still holds an entry in this process.

    ``modules`` is ``sys.modules`` by default. A module that the process never imported is not
    imported here, and it has left nothing open.
    """
    loaded = sys.modules if modules is None else modules
    found = []
    for module, name in _REGISTRIES:
        registry = getattr(loaded.get(module), name, None)
        if registry:
            found.append(f"{module}.{name} holds {registry!r}")
    return found


def _peak_working_set() -> int | None:
    """Return the peak working set of this process, which Windows keeps, in bytes."""
    import ctypes
    from ctypes import wintypes

    sizes = ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage")
    sizes += ("QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage")
    sizes += ("PagefileUsage", "PeakPagefileUsage")

    class Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS of psapi.h
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)]
        _fields_ += [(name, ctypes.c_size_t) for name in sizes]

    counters = Counters(cb=ctypes.sizeof(Counters))
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    read = kernel32.K32GetProcessMemoryInfo
    read.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    done = read(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return counters.PeakWorkingSetSize if done else None


def peak_memory() -> int | None:
    """Return the peak resident memory of this process in bytes; ``None`` where it is not known."""
    try:
        import resource
    except ImportError:  # Windows
        return _peak_working_set() if sys.platform == "win32" else None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024  # bytes on macOS, KiB on Linux


def _name_of_process(config: pytest.Config) -> str:
    """Name this pytest process in the runner report."""
    part = part_of(config)
    names = [f"process {part[0]} of {part[1]}"] if part else []
    if hasattr(config, "workerinput"):
        names.append(f"worker {config.workerinput['workerid']}")
    elif config.getoption("dist", "no") != "no":
        names.append("controller of the workers")
    return ", ".join(names) or "the one process"


@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session: pytest.Session) -> None:
    """Take ``$TETHER_RUNNER_REPORT`` out of the environment before the first test.

    So a pytest process that a test starts reports nothing. The pytest-xdist workers of this
    process have started by now, and each has its own copy of the variable.
    """
    session.config.stash[_REPORT_FOLDER] = os.environ.pop(REPORT_ENV, "")


def _report_peak_memory(config: pytest.Config) -> None:
    """Print the peak resident memory of this process and write it to the runner report."""
    folder = config.stash.get(_REPORT_FOLDER, "")
    if not folder:
        return
    try:
        name, peak = _name_of_process(config), peak_memory()
        size = "not known" if peak is None else f"{peak / 2**30:.2f} GiB"
        # pytest may still be on the line of its last test.
        print(f"\n[{REPORT_ENV}] {name}: peak resident memory {size}", flush=True)
        Path(folder).mkdir(parents=True, exist_ok=True)
        text = json.dumps({"process": name, "peak_bytes": peak})
        (Path(folder) / f"peak-{os.getpid()}.json").write_text(text, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - a report never changes the result of the tests
        print(f"[{REPORT_ENV}] no peak memory: {exc!r}", file=sys.stderr, flush=True)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    """Report the peak memory, and fail a run of which a process or worker left something open.

    A pytest-xdist worker cannot fail the run with its own status, so it sends what it found to
    the controller, which ends after its workers (``pytest_testnodedown``). Only a run that would
    have passed changes its status: a failed test already fails it. A run of every module in one
    process is not checked here, and it needs no check: there the tests that read a registry see
    what each earlier module left.
    """
    config = session.config
    _report_peak_memory(config)
    if hasattr(config, "workerinput"):
        config.workeroutput[_LEFT_OPEN] = left_open()
        return
    found = config.stash.get(_LEFT_BY_WORKERS, [])
    for line in found:
        print(f"\n[pytest-xdist] {line}", flush=True)  # as in `_report_peak_memory`
    if part_of(config) is not None:
        here = left_open()
        for line in here:
            _say(f"a test of this process left something open: {line}")
        found = [*found, *here]
    if found and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.hookimpl(optionalhook=True)  # a hook of pytest-xdist, where it is installed
def pytest_testnodedown(node: object, error: object) -> None:
    """Keep what a worker that ended says its tests left open. One that died says nothing."""
    found = (getattr(node, "workeroutput", None) or {}).get(_LEFT_OPEN, [])
    lines = [f"a test of worker {node.gateway.id} left something open: {line}" for line in found]
    node.config.stash.setdefault(_LEFT_BY_WORKERS, []).extend(lines)


def processes(config: pytest.Config, environ: dict[str, str] | None = None) -> int:
    """Return the number of pytest processes this command becomes; ``1`` is an ordinary run."""
    text = (os.environ if environ is None else environ).get(PROCESSES_ENV, "").strip()
    if not text:
        return 1
    if not re.fullmatch(r"[1-9][0-9]*", text):
        raise pytest.UsageError(f"${PROCESSES_ENV} must be a whole number above 0, not {text!r}")
    # A process of a split run has its part and no variable; a pytest-xdist worker has neither.
    if part_of(config) is not None or hasattr(config, "workerinput"):
        return 1
    if any(getattr(config.option, name, None) for name in _NO_RUN):
        return 1
    return int(text)


def child_command() -> list[str]:
    """Return the command that starts pytest as this process was started.

    ``python -m pytest`` and ``coverage run -m pytest`` put the working directory on ``sys.path``,
    and the ``pytest`` script does not. ``-P`` keeps it off, so a process imports what its parent
    would.
    """
    as_module = getattr(sys.modules.get("__main__"), "__spec__", None) is not None
    return [sys.executable, *([] if as_module else ["-P"]), "-m", "pytest"]


#: The statuses of a pytest process that ran to its end and so wrote its report.
_ENDED_NORMALLY = (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED)


def _suites(part: Path) -> list[ET.Element] | None:
    """Return the test suites of the report ``part``, or ``None`` where no whole report is there."""
    try:
        return list(ET.parse(part).getroot().iter("testsuite"))
    except (OSError, ET.ParseError):  # absent, or cut short when its process was killed
        return None


def merge_reports(parts: list[Path], codes: list[int], report: Path) -> tuple[int, list[str]]:
    """Join the JUnit reports ``parts`` into ``report``; return its tests and the failed ones.

    ``codes`` holds the exit status of the process of each part. A process that ended in another
    way than a finished run may have written no whole report: its status already fails the run.
    A finished run with no report, and a test that two processes report, are errors, because the
    one report would then not hold each test once. An entry with no class name is not a test: it
    is an error or a skip of a whole file or folder, which each process that reads the file
    reports, as does the one entry of an internal error.
    """
    root = ET.Element("testsuites", {"name": "pytest tests"})
    seen: dict[tuple[str, str], Path] = {}
    failed: list[str] = []
    for part, code in zip(parts, codes, strict=True):
        suites = _suites(part)
        if suites is None:
            if code in _ENDED_NORMALLY:
                raise pytest.UsageError(f"a pytest process ended with status {code}, no report")
            continue
        for case in (case for suite in suites for case in suite.iter("testcase")):
            key = (case.get("classname", ""), case.get("name", ""))
            if any(child.tag in ("failure", "error") for child in case):
                failed.append("::".join(text for text in key if text))
            if not key[0] or key == ("pytest", "internal"):
                continue
            if seen.setdefault(key, part) != part:
                raise pytest.UsageError(f"two pytest processes ran {key[0]}::{key[1]}")
        root.extend(suites)
    report.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(report, encoding="utf-8", xml_declaration=True)
    return len(seen), failed


def exit_status(codes: list[int]) -> int:
    """Return the exit status of the whole run from the statuses of its processes, in order."""
    ran = [code for code in codes if code != pytest.ExitCode.NO_TESTS_COLLECTED]
    if not ran:
        return int(pytest.ExitCode.NO_TESTS_COLLECTED)
    other = [code for code in ran if code not in _ENDED_NORMALLY]
    if other:  # interrupted, an internal or usage error, or a process that a signal ended
        known = other[0] in tuple(pytest.ExitCode)
        return int(other[0]) if known else int(pytest.ExitCode.INTERNAL_ERROR)
    return int(max(ran))


def _largest_process() -> str:
    """Say the largest resident size of a finished process so far, where the system reports it."""
    try:
        import resource
    except ImportError:  # Windows
        return ""
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    gib = peak / (2**30 if sys.platform == "darwin" else 2**20)  # bytes on macOS, KiB on Linux
    return f"; the largest process so far held {gib:.1f} GiB"


def _child_arguments(arguments: list[str], added: list[str]) -> list[str]:
    """Return the arguments of one process: those of the command and the ``added`` options.

    The added options come last, so the report of the part wins over the report of the command.
    Past a ``--`` pytest reads every argument as a path, so there they go before it.
    """
    if "--" not in arguments:
        return [*arguments, *added]
    place = arguments.index("--")
    return [*arguments[:place], *added, *arguments[place:]]


def _say(line: str) -> None:
    print(f"[{PROCESSES_ENV}] {line}", flush=True)


def run_parts(config: pytest.Config, count: int) -> int:
    """Run the command of ``config`` as ``count`` pytest processes in turn; return its status."""
    arguments = [str(argument) for argument in config.invocation_params.args]
    report = getattr(config.option, "xmlpath", None)
    if report:  # pytest expands `~` and variables in the path of its report; so does this one
        report = os.path.expanduser(os.path.expandvars(report))
        Path(report).unlink(missing_ok=True)  # an error below must not leave an older report
    environ = {key: value for key, value in os.environ.items() if key != PROCESSES_ENV}
    # `-x` and `--maxfail 1` stop a run at its first failure. A larger `--maxfail` reaches each
    # process as it is, so the run stops no earlier than one process would.
    stop_at_failure = getattr(config.option, "maxfail", 0) == 1
    codes: list[int] = []
    parts: list[Path] = []
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="pytest-processes-") as folder:
        for index in range(1, count + 1):
            added = [f"{PART_OPTION}={index}/{count}"]
            if report:
                parts.append(Path(folder) / f"part-{index}.xml")
                added.append(f"--junitxml={parts[-1]}")
            command = [*child_command(), *_child_arguments(arguments, added)]
            _say(f"process {index} of {count} starts")
            started = time.monotonic()
            try:
                code = subprocess.run(command, env=environ, check=False).returncode  # noqa: S603
            except KeyboardInterrupt:
                code = int(pytest.ExitCode.INTERRUPTED)
                interrupted = True
            else:
                interrupted = False
            codes.append(code)
            took = time.monotonic() - started
            _say(
                f"process {index} of {count} ended with status {code} after {took:.0f} s"
                f"{_largest_process()}"
            )
            if interrupted or code == pytest.ExitCode.USAGE_ERROR:
                break  # the person stopped the run, or every process would end the same way
            if stop_at_failure and code not in (0, pytest.ExitCode.NO_TESTS_COLLECTED):
                break
        cases, failed = merge_reports(parts, codes, Path(report)) if report else (None, [])
    status = exit_status(codes)
    counted = "" if cases is None else f", {cases} test cases in {report}"
    took = time.monotonic() - began
    for name in failed:  # the summary of each process is far up in a long log
        _say(f"failed: {name}")
    _say(
        f"{len(codes)} of {count} processes ran in {took:.0f} s with statuses {codes}{counted}"
        f"{_largest_process()}; the status of the run is {status}"
    )
    return status


def pytest_cmdline_main(config: pytest.Config) -> int | None:
    """Split the run where ``$TETHER_PYTEST_PROCESSES`` asks for it; otherwise decide nothing."""
    part_of(config)  # a wrong part is a usage error here, before any test module is read
    count = processes(config)
    return run_parts(config, count) if count > 1 else None
