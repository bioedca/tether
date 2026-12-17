# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The test modules that run on the Linux leg of the ``test`` matrix only (#1905, ADR-0172).

``tests/os_scope.toml`` lists each module with its rule and its reason. A module may be listed
under one of two rules, which the maintainer decided on 2026-12-12:

* ``text-only`` — the module only reads files of the repository and runs no product code: it
  imports nothing from ``tether`` (at any depth, through the test helpers it imports too), starts
  no process, opens no connection and loads no code from a file;
* ``linux-runner`` — the module tests one script, ``script``, that only a Linux runner starts:
  every workflow step that names the script is in a job on ``ubuntu-latest``, no Markdown page
  shows a command that runs it, and neither the module nor the script imports ``tether``.

On macOS and Windows the ``test`` job deselects the listed modules with the options this script
writes (``--github-output``), so they are not skipped and the skip budget counts nothing new. The
Linux leg and every local run still run them. ``check`` gives the reasons an entry breaks its
rule; ``tests/test_os_scope.py`` holds the committed list to it.

The CI step runs under whichever interpreter the job restored, so writing the options needs the
standard library only. ``check`` reads workflows and imports PyYAML when it is called.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_LIST = REPO / "tests" / "os_scope.toml"
RULES = ("text-only", "linux-runner")
LINUX_RUNNER = "ubuntu-latest"

_MODULE_PATH = re.compile(r"tests/test_\w+\.py")
_SCRIPT_PATH = re.compile(r"scripts/\w+\.py")
#: Imports a text-only module may not make: product code, processes, the network, native code.
_FORBIDDEN_IMPORTS = (
    "tether",
    "subprocess",
    "multiprocessing",
    "concurrent.futures",
    "pty",
    "runpy",
    "socket",
    "http",
    "urllib.request",
    "ctypes",
)
#: Calls that start a process (as ``os.<name>``) or run code from a file, whatever they are on.
_PROCESS_CALLS = re.compile(r"system|popen|fork\w*|startfile|spawn\w*|exec[lv]\w*|posix_spawn\w*")
_CODE_LOADERS = {"spec_from_file_location", "exec_module", "load_module", "SourceFileLoader"}
_DYNAMIC_IMPORTS = {"import_module", "__import__", "importorskip"}
#: Where a page that tells a person or an agent to run a script lives, besides the root pages.
_PAGE_DIRS = ("docs", ".agents", ".claude", ".github")


class ScopeError(Exception):
    """The list cannot be read, or an entry is malformed."""


@dataclass(frozen=True)
class Entry:
    path: str
    rule: str
    reason: str
    script: str = ""


def load(path: Path = DEFAULT_LIST) -> list[Entry]:
    """The entries of the list, each checked for its shape (not for its rule)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ScopeError(f"{path}: {exc}") from exc
    if set(data) - {"module"}:
        raise ScopeError(f"{path}: unknown tables {sorted(set(data) - {'module'})}")
    entries = []
    for raw in data.get("module", []):
        keys = {"path", "rule", "reason"} | ({"script"} if raw.get("rule") == RULES[1] else set())
        if set(raw) != keys or not all(isinstance(raw[k], str) and raw[k].strip() for k in keys):
            raise ScopeError(f"{path}: an entry needs exactly the keys {sorted(keys)}: {raw}")
        if raw["rule"] not in RULES or not _MODULE_PATH.fullmatch(raw["path"]):
            raise ScopeError(f"{path}: bad rule or module path: {raw}")
        if "script" in raw and not _SCRIPT_PATH.fullmatch(raw["script"]):
            raise ScopeError(f"{path}: bad script path: {raw}")
        entries.append(Entry(**raw))
    paths = [entry.path for entry in entries]
    if len(set(paths)) != len(paths) or paths != sorted(paths):
        raise ScopeError(f"{path}: the modules must be unique and in sorted order")
    return entries


def options(entries: list[Entry]) -> str:
    """The pytest options that deselect each listed module, and nothing else."""
    return " ".join(f"--deselect {entry.path}::" for entry in entries)


def _imports(tree: ast.AST) -> list[str]:
    """Every module name *tree* imports, statically or through a literal dynamic import."""
    names = []
    aliases = _aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names += [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
        elif (
            isinstance(node, ast.Call) and _called(node, aliases) in _DYNAMIC_IMPORTS and node.args
        ):
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                names.append(first.value)
    return names


def _aliases(tree: ast.AST) -> dict[str, str]:
    """Each name an import binds in *tree*, mapped to the dotted name it stands for."""
    bound = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound |= {a.asname: a.name for a in node.names if a.asname}
        elif isinstance(node, ast.ImportFrom) and node.module:
            bound |= {a.asname or a.name: f"{node.module}.{a.name}" for a in node.names}
    return bound


def _qualified(call: ast.Call, aliases: dict[str, str]) -> str:
    """The dotted name *call* calls, its imported alias resolved (``o.system`` -> ``os.system``)."""
    parts = []
    func = call.func
    while isinstance(func, ast.Attribute):
        parts.insert(0, func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.insert(0, aliases.get(func.id, func.id))
    return ".".join(parts)


def _called(call: ast.Call, aliases: dict[str, str]) -> str:
    """The last part of the name *call* calls, whatever alias it was imported under."""
    return _qualified(call, aliases).rpartition(".")[2]


def _matches(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def _sources(module: Path, root: Path, folder: str = "tests") -> list[Path]:
    """*module* and every module beside it in *folder* that it imports, at any depth."""
    seen: list[Path] = []
    todo = [module]
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        seen.append(path)
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for name in _imports(tree):
            parts = name.split(".")
            parts = parts[1:] if parts[0] == folder and len(parts) > 1 else parts
            helper = root / folder / f"{parts[0]}.py"
            if helper.is_file():
                todo.append(helper)
        if any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree)):
            raise ScopeError(f"{path.relative_to(root)}: a relative import cannot be followed")
    return seen


def text_only_problems(module: Path, root: Path = REPO) -> list[str]:
    """Why *module* breaks rule 1; empty when it holds."""
    problems = []
    for path in _sources(module, root):
        where = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        aliases = _aliases(tree)
        for name in _imports(tree):
            bad = [prefix for prefix in _FORBIDDEN_IMPORTS if _matches(name, prefix)]
            if bad or (name.startswith("os.") and _PROCESS_CALLS.fullmatch(name[3:])):
                problems.append(f"{where}: imports {name}")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            qualified = _qualified(node, aliases)
            called = qualified.rpartition(".")[2]
            on_os = qualified == f"os.{called}"
            if (on_os and _PROCESS_CALLS.fullmatch(called)) or called in _CODE_LOADERS:
                problems.append(f"{where}:{node.lineno}: calls {called}")
            elif called in {"exec", "run_path", "run_module"}:
                problems.append(f"{where}:{node.lineno}: runs code with {called}")
            elif called in _DYNAMIC_IMPORTS and not (
                node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                problems.append(f"{where}:{node.lineno}: imports a module named at run time")
    return problems


def _jobs(root: Path) -> list[tuple[str, str, dict]]:
    import yaml  # noqa: PLC0415  (the CI step that writes the options does not need it)

    found = []
    for path in sorted((root / ".github").rglob("*.y*ml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            continue
        where = path.relative_to(root).as_posix()
        if isinstance(doc.get("runs"), dict):  # a composite action runs on its caller's runner
            found.append((where, "", {"runs-on": None, "steps": doc["runs"].get("steps") or []}))
        for job_id, job in (doc.get("jobs") or {}).items():
            if isinstance(job, dict):
                found.append((where, str(job_id), job))
    return found


def linux_runner_problems(module: Path, script: Path, root: Path = REPO) -> list[str]:
    """Why *module* breaks rule 2 for *script*; empty when it holds."""
    name = script.relative_to(root).as_posix()
    problems = []
    if not script.is_file():
        return [f"{name} does not exist"]
    literals = {
        node.value
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    if script.name not in literals and name not in literals:
        problems.append(f"{module.name} does not name {name}")
    for path in [*_sources(module, root), *_sources(script, root, "scripts")]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for imported in _imports(tree):
            if _matches(imported, "tether"):
                problems.append(f"{path.relative_to(root).as_posix()}: imports {imported}")
    starts = 0
    for where, job_id, job in _jobs(root):
        for step in job.get("steps") or []:
            if isinstance(step, dict) and name in str(step.get("run") or ""):
                starts += 1
                if job.get("runs-on") != LINUX_RUNNER:
                    runner = job.get("runs-on")
                    problems.append(f"{where} job {job_id!r} starts {name} on {runner!r}")
    if not starts:
        problems.append(f"no workflow step starts {name}")
    command = re.compile(r"(?:\b(?:python3?|py)|<py>)\s+(?:-\S+\s+)*" + re.escape(name))
    pages = [*root.glob("*.md"), *(p for d in _PAGE_DIRS for p in (root / d).rglob("*.md"))]
    for page in sorted(pages):
        if command.search(page.read_text(encoding="utf-8")):
            problems.append(f"{page.relative_to(root).as_posix()} shows a command that runs {name}")
    return problems


def check(entry: Entry, root: Path = REPO) -> list[str]:
    """Why *entry* breaks its rule; empty when it holds."""
    module = root / entry.path
    if not module.is_file():
        return [f"{entry.path} does not exist"]
    if entry.rule == "text-only":
        return text_only_problems(module, root)
    return linux_runner_problems(module, root / entry.script, root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", type=Path, default=DEFAULT_LIST)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--github-output", type=Path, help="append options=<pytest options>")
    action.add_argument("--check", action="store_true", help="check each entry against its rule")
    args = parser.parse_args(argv)
    try:
        entries = load(args.list)
    except ScopeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.check:
        problems = [f"{e.path} ({e.rule}): {p}" for e in entries for p in check(e)]
        print("\n".join(problems) or f"{len(entries)} modules hold their rules")
        return 1 if problems else 0
    with args.github_output.open("a", encoding="utf-8") as out:
        out.write(f"options={options(entries)}\n")
    print(f"{len(entries)} modules run on the Linux leg only: {options(entries)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
