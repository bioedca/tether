# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run one pytest command as several pytest processes, one after another (ADR-0176).

A closed application window is never freed (#2095), so a pytest process keeps every window that
its GUI tests built. Late in a long session the process holds millions of objects: each full pass
of the garbage collector takes seconds on Linux and 20 to 40 s on the macOS runner (#1886), and a
change of the theme restyles every widget that is still alive (#2089). The time of a session
therefore grows faster than its tests, and the macOS leg of the ``test`` job reached its time
limit with no failed test (#2094).

With ``$TETHER_PYTEST_PROCESSES`` set to a whole number above 1, the ``pytest`` command becomes a
parent that runs no test. It starts that many pytest processes in turn, each with the same
arguments and one more, ``--process-part I/N``, and each process ends before the next starts, so
no process holds what an earlier one built. A process that carries ``--process-part I/N`` leaves
out the test modules of the other parts: the modules of each folder, sorted by name, go to the
parts in turn. Every file is in exactly one part, so the parts together run each test once.
Nothing else about a test changes: the marker expression, the options, the worker options of
pytest-xdist and the deselected modules reach each process as they were given.

The parent joins the JUnit reports of its processes into the one report the command asked for,
so the skip budget (``scripts/check_skips.py``) and the test times (``scripts/test_times.py``)
read one report as before. A test that two processes report, and a process that ended normally
and wrote no report, are errors. The exit status is that of a single run: ``0`` when every
process passed, ``1`` when a test failed, and the status of the first process that ended any
other way. After a failure the later processes still run, as the later tests of one process
would; ``-x`` stops them, and so does an error in the command itself.

``tests/conftest.py`` names this module in ``pytest_plugins``, so every pytest run loads it, the
isolated sidecar and deep environments included: it imports only the standard library and pytest.
Without the variable and the option a run is the ordinary single process.
"""

from __future__ import annotations

import functools
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zlib
from fnmatch import fnmatch
from pathlib import Path

import pytest

#: The number of pytest processes one command becomes; unset, empty or ``1`` is an ordinary run.
PROCESSES_ENV = "TETHER_PYTEST_PROCESSES"
PART_OPTION = "--process-part"
_PART = re.compile(r"([1-9][0-9]*)/([1-9][0-9]*)")
_SPLIT = pytest.StashKey[tuple[int, int] | None]()
#: Options that make pytest print something and run no test: such a command is never split.
_NO_RUN = ("help", "version", "showfixtures", "show_fixtures_per_test")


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


@functools.cache
def _places(folder: Path, patterns: tuple[str, ...]) -> dict[str, int]:
    """Return the place of each test module of ``folder``, in the order of the sorted names."""
    names = sorted(entry.name for entry in os.scandir(folder) if entry.is_file())
    modules = (name for name in names if is_test_module(name, patterns))
    return {name: place for place, name in enumerate(modules)}


def in_part(path: Path, part: tuple[int, int], patterns: tuple[str, ...]) -> bool:
    """Return whether the tests of the file ``path`` belong to ``part``, which is ``(I, N)``.

    A test module has the place of its name among the test modules of its folder. Any other
    file that holds tests (a text file of doctests, say) has a place made from its name alone.
    Both are the same in every process, so each file belongs to exactly one part.
    """
    index, count = part
    place = _places(path.parent, patterns).get(path.name)
    if place is None:
        place = zlib.crc32(path.name.encode())
    return place % count == index - 1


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
    return None if in_part(collection_path, part, _patterns(config)) else True


@pytest.hookimpl(trylast=True)  # after the hooks that read every collected test
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect each test of a file of another part that was collected all the same.

    pytest does not ask ``pytest_ignore_collect`` about a file that the command names, and that
    hook decides test modules only. Without this, each process would run such a file.
    """
    part = part_of(config)
    if part is None:
        return
    patterns = _patterns(config)
    others = [item for item in items if not in_part(item.path, part, patterns)]
    if others:
        config.hook.pytest_deselected(items=others)
        left_out = set(others)
        items[:] = [item for item in items if item not in left_out]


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


def merge_reports(parts: list[Path], codes: list[int], report: Path) -> int:
    """Join the JUnit reports ``parts`` into ``report`` and return the number of its test cases.

    ``codes`` holds the exit status of the process of each part. A process that ended in another
    way than a finished run may have written no report: its status already fails the run. A
    finished run with no report, and a test that two processes report, are errors, because the
    one report would then not hold each test once.
    """
    root = ET.Element("testsuites", {"name": "pytest tests"})
    seen: dict[tuple[str, str], Path] = {}
    for part, code in zip(parts, codes, strict=True):
        if not part.is_file():
            if code in _ENDED_NORMALLY:
                raise pytest.UsageError(f"a pytest process ended with status {code}, no report")
            continue
        suites = list(ET.parse(part).getroot().iter("testsuite"))
        for case in (case for suite in suites for case in suite.iter("testcase")):
            key = (case.get("classname", ""), case.get("name", ""))
            if seen.setdefault(key, part) != part:
                raise pytest.UsageError(f"two pytest processes ran {key[0]}::{key[1]}")
        root.extend(suites)
    report.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(report, encoding="utf-8", xml_declaration=True)
    return len(seen)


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


def _say(line: str) -> None:
    print(f"[{PROCESSES_ENV}] {line}", flush=True)


def run_parts(config: pytest.Config, count: int) -> int:
    """Run the command of ``config`` as ``count`` pytest processes in turn; return its status."""
    arguments = [str(argument) for argument in config.invocation_params.args]
    report = getattr(config.option, "xmlpath", None)
    environ = {key: value for key, value in os.environ.items() if key != PROCESSES_ENV}
    # `-x` and `--maxfail 1` stop a run at its first failure. A larger `--maxfail` reaches each
    # process as it is, so the run stops no earlier than one process would.
    stop_at_failure = getattr(config.option, "maxfail", 0) == 1
    codes: list[int] = []
    parts: list[Path] = []
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="pytest-processes-") as folder:
        for index in range(1, count + 1):
            command = [*child_command(), *arguments, f"{PART_OPTION}={index}/{count}"]
            if report:
                parts.append(Path(folder) / f"part-{index}.xml")
                command.append(f"--junitxml={parts[-1]}")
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
            _say(f"process {index} of {count} ended with status {code} after {took:.0f} s")
            if interrupted or code == pytest.ExitCode.USAGE_ERROR:
                break  # the person stopped the run, or every process would end the same way
            if stop_at_failure and code not in (0, pytest.ExitCode.NO_TESTS_COLLECTED):
                break
        cases = merge_reports(parts, codes, Path(report)) if report else None
    status = exit_status(codes)
    counted = "" if cases is None else f", {cases} test cases in {report}"
    took = time.monotonic() - began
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
