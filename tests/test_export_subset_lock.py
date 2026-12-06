# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``export_subset_tether`` publishes under a writer guard, and its callers hold the lock (#1667).

The subset export is a writer that publishes a complete project with one ``os.replace``
(ADR-0112, amendment of 2026-12-06). The function keeps the path without a guard that
``tests/test_export_subset_tether.py::test_overwrite_replaces_an_existing_subset`` and the
application's route rely on: the route writes into a placeholder it made itself and then
publishes that file under the destination's lock. So the rule is held at the callers:

* ``publish_guard``, when given, runs once, after the subset is complete and immediately
  before the replace, and a guard that raises leaves the destination unchanged;
* the check and the replace run inside the lock's lifecycle guard, so a steal by another
  process waits for the replace instead of landing between them;
* under ``publish_lock`` the function replaces a destination nobody holds, and a destination
  that another writer holds is refused before anything is written;
* every caller of the function in ``src/`` is pinned here, with the test that proves it
  holds the destination's lock, so a new caller cannot appear without one.

Headless (no Qt); gated on ``h5py`` like the subset tests it sits beside.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("numpy")
h5py = pytest.importorskip("h5py")

import numpy as np  # noqa: E402

from _analysis_store import MEANS, build_store_with_model  # noqa: E402
from tether.imaging.extract import read_molecules  # noqa: E402
from tether.io.schema import TABLE  # noqa: E402
from tether.project.export import export_subset_tether  # noqa: E402
from tether.project.lock import (  # noqa: E402
    LockedError,
    LockError,
    LockInfo,
    lock_path,
    publish_lock,
    read_lock,
)

ROOT = Path(__file__).resolve().parents[1]

#: Each caller of ``export_subset_tether`` in ``src/`` (path, enclosing function), with the
#: test that proves it holds the destination's writer lock when it replaces a project.
CALLERS: dict[tuple[str, str], str] = {
    # ``tether export subset --overwrite`` holds ``publish_lock`` across the call and
    # passes its check as ``publish_guard``.
    ("src/tether/cli_export.py", "_export_one"): (
        "tests/test_cli_export_lock.py::test_overwrite_refuses_a_project_another_writer_holds"
    ),
    # The application writes into its own staged placeholder, then ``run_export`` moves it
    # onto the destination under ``publish_lock``.
    ("src/tether/services/exports.py", "_call"): (
        "tests/test_shell_export.py::test_a_subset_is_refused_onto_a_project_another_writer_holds"
    ),
}

#: Another process that steals the lock on a line from stdin and prints its new nonce.
_THIEF_SCRIPT = """
import sys
from tether.project import lock

print("ready", flush=True)
sys.stdin.readline()
new, _ = lock.steal_lock(sys.argv[1])
print(new.nonce, flush=True)
"""


def _states() -> np.ndarray:
    """Four molecules over twelve frames (three states), as the other subset tests."""
    return np.array(
        [
            [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1],
            [1, 1, 1, 2, 2, 2, 2, 1, 1, 1, 0, 0],
            [2, 2, 1, 1, 0, 0, 0, 1, 1, 2, 2, 2],
        ],
        dtype="int64",
    )


@pytest.fixture
def source(tmp_path):
    """A source project with four molecules and its ``molecule_key`` values."""
    project, keys = build_store_with_model(tmp_path, _states(), MEANS)
    return project.path, keys


def _digest(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _staged(out: Path) -> list[Path]:
    return sorted(out.parent.glob(f"{out.name}.*.tmp"))


def _molecule_count(path: Path) -> int:
    with h5py.File(path, "r") as f:
        return int(f["molecules"][TABLE].shape[0])


# --------------------------------------------------------------------------- #
# The guard runs just before the replace
# --------------------------------------------------------------------------- #


def test_the_guard_runs_once_on_the_complete_subset_just_before_the_replace(source, tmp_path):
    path, keys = source
    out = tmp_path / "subset.tether"
    export_subset_tether(path, out, molecule_keys=[keys[0]])
    before = _digest(out)
    calls: list[tuple[list[Path], int, str]] = []

    with publish_lock(out) as check:

        def guard() -> None:
            check()
            staged = _staged(out)
            # The staged subset is complete and closed; the destination is still the old one.
            calls.append((staged, _molecule_count(staged[0]), _digest(out)))

        export_subset_tether(path, out, overwrite=True, publish_guard=guard)

    assert len(calls) == 1
    staged, n_staged, destination = calls[0]
    assert len(staged) == 1
    assert n_staged == 4
    assert destination == before
    assert read_molecules(out).shape[0] == 4
    assert _staged(out) == []


def test_a_guard_that_raises_leaves_the_destination_unchanged(source, tmp_path):
    path, keys = source
    out = tmp_path / "subset.tether"
    export_subset_tether(path, out, molecule_keys=[keys[0]])
    before = (_digest(out), _digest(out.with_name(out.name + ".provenance.json")))

    def guard() -> None:
        raise LockError("the guard refused the publish")

    with (
        pytest.raises(LockError, match="the guard refused the publish"),
        publish_lock(out),
    ):
        export_subset_tether(path, out, overwrite=True, publish_guard=guard)

    assert (_digest(out), _digest(out.with_name(out.name + ".provenance.json"))) == before
    assert _staged(out) == []


def test_a_guard_without_a_lock_record_is_refused(source, tmp_path):
    """A guard is a lock's check: with no lock on the destination nothing is replaced."""
    path, keys = source
    out = tmp_path / "subset.tether"
    export_subset_tether(path, out, molecule_keys=[keys[0]])
    before = _digest(out)

    def guard() -> None:  # pragma: no cover - the missing record is refused first
        raise AssertionError("no lock record, so the guard is never asked")

    with pytest.raises(LockError, match="lock ownership changed before publish"):
        export_subset_tether(path, out, overwrite=True, publish_guard=guard)

    assert _digest(out) == before
    assert _staged(out) == []


def test_a_steal_by_another_process_waits_for_the_replace(source, tmp_path, monkeypatch):
    """A steal started after the last check waits until the replace has ended (CodeRabbit on #1712).

    The thief is watched just after the replace itself, while the export still holds the
    lock's lifecycle guard: a version that ran the replace after that guard, or the check
    outside it, lets the steal finish during the pause and fails here.
    """
    path, keys = source
    out = tmp_path / "subset.tether"
    export_subset_tether(path, out, molecule_keys=[keys[0]])
    before = _digest(out)
    thief = subprocess.Popen(  # noqa: S603 - the test's own interpreter and script
        [sys.executable, "-c", _THIEF_SCRIPT, str(out)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    real_replace = os.replace
    blocked: list[bool] = []

    def replace(src, dst, *args, **kwargs):
        real_replace(src, dst, *args, **kwargs)
        if Path(dst) == out:
            # The subset is in place; give a steal that could run now the time to finish.
            time.sleep(1.0)
            blocked.append(thief.poll() is None)

    try:
        assert thief.stdin is not None
        assert thief.stdout is not None
        assert thief.stdout.readline().strip() == "ready", (
            thief.stderr.read() if thief.stderr else ""
        )

        with publish_lock(out) as check:

            def guard() -> None:
                check()
                # The other process steals the lock now, after the check passed.
                thief.stdin.write("\n")
                thief.stdin.flush()

            monkeypatch.setattr(os, "replace", replace)
            export_subset_tether(path, out, overwrite=True, publish_guard=guard)
            monkeypatch.setattr(os, "replace", real_replace)
        stolen, errors = thief.communicate(timeout=30)
    finally:
        if thief.poll() is None:
            thief.kill()
            thief.wait()

    assert blocked == [True], (
        f"the steal did not wait for the replace (thief exit {thief.returncode}): {errors}"
    )
    assert thief.returncode == 0, errors
    # The subset was published while the lock was this export's; the steal came after.
    assert _digest(out) != before
    assert _molecule_count(out) == 4
    held = read_lock(out)
    assert held is not None
    assert held.nonce == stolen.strip()


def test_without_overwrite_a_guard_does_not_permit_replacing(source, tmp_path):
    path, _ = source
    out = tmp_path / "subset.tether"
    out.write_bytes(b"kept")

    def guard() -> None:  # pragma: no cover - the refusal comes first
        raise AssertionError("the existing file is refused before any guard runs")

    with pytest.raises(FileExistsError, match="pass overwrite=True"):
        export_subset_tether(path, out, publish_guard=guard)
    assert out.read_bytes() == b"kept"


# --------------------------------------------------------------------------- #
# Under publish_lock
# --------------------------------------------------------------------------- #


def test_under_publish_lock_a_subset_nobody_holds_is_replaced(source, tmp_path):
    path, keys = source
    out = tmp_path / "subset.tether"
    export_subset_tether(path, out, molecule_keys=[keys[0]])

    with publish_lock(out) as guard:
        result = export_subset_tether(path, out, overwrite=True, publish_guard=guard)

    assert result.n_molecules == 4
    assert read_molecules(out).shape[0] == 4
    assert read_lock(out) is None


def test_publish_lock_refuses_a_subset_another_writer_holds(source, tmp_path):
    path, keys = source
    out = tmp_path / "subset.tether"
    export_subset_tether(path, out, molecule_keys=[keys[0]])
    before = _digest(out)
    holder = LockInfo(
        host="another-host",
        user="another-user",
        pid=4242,
        timestamp=datetime.now(UTC).isoformat(),
        nonce="held-by-another-writer",
    )
    lock_path(out).write_text(json.dumps(holder.to_dict()), encoding="utf-8")

    with (
        pytest.raises(LockedError, match="held by another-user@another-host"),
        publish_lock(out) as guard,
    ):
        export_subset_tether(path, out, overwrite=True, publish_guard=guard)

    assert _digest(out) == before
    assert read_lock(out) == holder
    assert _staged(out) == []


# --------------------------------------------------------------------------- #
# Every caller in src/ holds the lock
# --------------------------------------------------------------------------- #


def _called_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


class _CallFinder(ast.NodeVisitor):
    """Collect each call of ``export_subset_tether`` under its innermost enclosing function."""

    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.stack: list[str] = []
        self.found: dict[tuple[str, str], list[ast.Call]] = {}

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            # Another name would hide a caller from this search.
            assert alias.name != "export_subset_tether" or alias.asname is None, (
                f"{self.rel} imports export_subset_tether as {alias.asname}"
            )

    def visit_Call(self, node: ast.Call) -> None:
        if _called_name(node) == "export_subset_tether":
            # A call outside any function runs at import, and is never a pinned caller.
            where = self.stack[-1] if self.stack else "<module>"
            self.found.setdefault((self.rel, where), []).append(node)
        self.generic_visit(node)


def _callers() -> dict[tuple[str, str], list[ast.Call]]:
    """Each call of ``export_subset_tether`` in ``src/``, by file and enclosing function."""
    found: dict[tuple[str, str], list[ast.Call]] = {}
    for file in sorted((ROOT / "src").rglob("*.py")):
        finder = _CallFinder(file.relative_to(ROOT).as_posix())
        finder.visit(ast.parse(file.read_text(encoding="utf-8"), filename=str(file)))
        found.update(finder.found)
    return found


def test_every_caller_in_src_is_pinned_with_its_lock_test():
    """A new caller of the function in ``src/`` must join ``CALLERS`` with its lock test."""
    found = _callers()
    assert set(found) == set(CALLERS), (
        "a caller of export_subset_tether in src/ is not pinned: hold publish_lock on the "
        "destination, pass its check as publish_guard, and add the caller and its test here"
    )
    for file, function in found:
        assert len(found[(file, function)]) == 1, f"{file}:{function} calls it more than once"


@pytest.mark.parametrize(("caller", "proof"), sorted(CALLERS.items()))
def test_each_pinned_lock_test_exists(caller, proof):
    test_file, _, test_name = proof.partition("::")
    tree = ast.parse((ROOT / test_file).read_text(encoding="utf-8"))
    names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert test_name in names, f"{caller}: its lock test {proof} is missing"


def test_the_command_passes_the_lock_check_as_the_guard():
    """``tether export subset`` hands the ``publish_lock`` check to the function."""
    (call,) = _callers()[("src/tether/cli_export.py", "_export_one")]
    keywords = {k.arg: k.value for k in call.keywords}
    assert isinstance(keywords.get("publish_guard"), ast.Name)
    tree = ast.parse((ROOT / "src/tether/cli_export.py").read_text(encoding="utf-8"))
    (function,) = (
        n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_export_one"
    )
    guard_name = keywords["publish_guard"].id
    bound = [
        item
        for node in ast.walk(function)
        if isinstance(node, ast.With)
        for item in node.items
        if isinstance(item.optional_vars, ast.Name) and item.optional_vars.id == guard_name
    ]
    assert len(bound) == 1, "the guard must be the one a with statement binds"
    assert "publish_lock" in ast.unparse(bound[0].context_expr)
