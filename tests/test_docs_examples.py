# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Every ``tether`` import printed in a docs code fence names a real module and object.

The docs show readers ``from tether.analysis.histogram import population_apparent_e_histogram``
and the like; nothing else verifies those lines, and the set grows with every new page (#183).
This module walks ``docs/**/*.md`` (minus ``docs/PRD.md``, which ``mkdocs.yml`` excludes from
the site), extracts every ``from tether…`` / ``import tether…`` statement from the Python
fences with :mod:`ast`, and checks that

* each module resolves to a source file or package in this checkout's ``src/tether``, and
* each imported name is bound at runtime at the top level of that module's source — by a
  ``def``/``class``, an assignment, or an import, including inside ``if``/``try``/``with``
  but not in a branch that is statically dead at import time (``if TYPE_CHECKING:``,
  ``if False:``, ``if __name__ == "__main__":``, …; see :func:`_static_truth`) and not by a
  bare ``name: T`` annotation — or is one of its submodules.

The calls after the imports are checked as well (#749): every call of an imported ``tether``
function or method matches its source signature, and every called bare name is bound on the
page or defined under ``src/tether``. See the ``Calls`` section below.

**Nothing is ever imported** — not the module, and not its parent packages. Torch lives only
in the isolated ``deep/`` lock stack, and ``tether.ml.deep.model`` is importable without it
only because it imports torch lazily inside its functions; an import-based check would tie a
required 3-OS job to that discipline holding forever. :func:`importlib.util.find_spec` on a
dotted name imports every parent package to read its ``__path__``, so resolution instead walks
the package tree one level at a time with :meth:`importlib.machinery.PathFinder.find_spec`,
which only searches the given directories. Anchoring the walk at this checkout's ``src/``
also means the docs are checked against the source beside them, never against whatever
``tether`` another environment happens to have installed.

**Scope.** Fences are found as Python-Markdown 3.11.4's ``fenced_code`` finds them, with its
``FENCED_BLOCK_RE`` copied: at the root only, opening and closing at column zero, the
closer repeating the opener. On the site another package decides what a fence is:
pymdown-extensions, which ``requirements-docs.txt`` pins at 14.0.1. Zensical 0.1.8 loads its
``pymdownx.superfences``, which ``mkdocs.yml`` names, and no ``fenced_code``. That rule also
finds a fence in a blockquote, a list item or an admonition, which this module does not read
as a fence. An ``{attrs}`` opener is read with the attribute-list scanner
(``tests/_docs_source.py``, pinned to Python-Markdown by
``tests/test_docs_validation_numbers.py``): its language is the first class, and an opener
whose braces do not balance is no fence (#1013). A fence tagged ``python``, ``py``,
``python3``, ``py3`` or ``pycon`` is read, and in it a call of ``importlib.import_module``
or ``__import__`` with a literal ``"tether…"`` string is checked as an ``import`` of that
module. The coverage guard then reads *every* logical line of every page, inside a fence
or not, a line ending in ``\\`` joined to the next as Python joins it. A line that reads as
a tether import (``from tether…``; ``import`` naming ``tether`` anywhere in its list, alone
or after a ``;``; or one of those calls with a ``"tether…"`` string) and is not checked
fails it. This covers an untagged fence, a statement the parse cannot read, and a
fence-shaped block that the rule above does not read as a fence. Anything else is not
guaranteed: a module named by a computed string, say, or an import in a fence the renderer
does not show as Python.
"""

from __future__ import annotations

import ast
import builtins
import re
import sys
from functools import cache
from importlib.machinery import ModuleSpec, PathFinder
from pathlib import Path

import pytest

from _docs_source import (
    attrs_language,
    attrs_rejected,
    check_call,
    dict_literals,
    python_markdown,
    tether_calls,
    tether_imports,
)

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SRC = ROOT / "src"
_EXCLUDED = {DOCS / "PRD.md"}

# fenced_code.FencedBlockPreprocessor.FENCED_BLOCK_RE (Python-Markdown 3.11), copied: the
# opening and the closing fence both sit at column zero, and the closer repeats the opener
# exactly. An indented or nested fence-shaped line is no fence to this rule. The site's fences
# come from pymdownx.superfences (pymdown-extensions 14.0.1), which reads those too.
_FENCED_BLOCK_RE = re.compile(
    r"""
(?P<fence>^(?:~{3,}|`{3,}))[ ]*                          # opening fence
((\{(?P<attrs>[^\n]*)\})|                                # (optional {attrs} or
(\.?(?P<lang>[\w#.+-]*)[ ]*)?                            # optional (.)lang
(hl_lines=(?P<quot>"|')(?P<hl_lines>.*?)(?P=quot)[ ]*)?) # optional hl_lines)
\n                                                       # newline (end of opening fence)
(?P<code>.*?)(?<=\n)                                     # the code block
(?P=fence)[ ]*$                                          # closing fence
""",
    re.MULTILINE | re.DOTALL | re.VERBOSE,
)
_PYTHON_LANGS = {"python", "py", "python3", "py3", "pycon"}
# Any line that reads as a tether import, whatever fence it sits in: the coverage guard.
# A statement may follow a `;`, and `tether` may be any name of a multi-name `import`.
# So is a call of ``import_module`` or ``__import__`` whose first argument is a string
# naming a ``tether`` module, wherever it sits on the line.
_TETHER_IMPORT_LINE_RE = re.compile(
    r"(?:^|;)\s*(?:>>> |\.\.\. )?"
    r"(?:from\s+tether\b|import\s+(?:[\w.]+(?:\s+as\s+\w+)?\s*,\s*)*tether\b)"
    r"""|\b(?:import_module|__import__)\s*\(\s*[rRuU]?["']tether\b"""
)

#: A literal dynamic import whose string may follow on a later line, past session prompts.
_SPLIT_DYNAMIC_IMPORT_RE = re.compile(
    r"""\b(?:import_module|__import__)\s*\((?:\s|\.\.\. )*[rRuU]?["']tether\b"""
)


def _page_text(path: Path) -> str:
    """The page as ``NormalizeWhitespace`` hands it on: newlines unified, tabs expanded."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    return text.expandtabs(4)


def _fences(path: Path) -> list[tuple[str, int, list[str]]]:
    """``(language, first_body_line_number, body_lines)`` for each fence ``fenced_code`` finds.

    As ``FencedBlockPreprocessor.run`` finds them: leftmost first and non-overlapping. An
    ``{attrs}`` opener is read with the attribute-list scanner (#1013, gap 7): one whose
    braces do not balance is no fence, and the search resumes inside that opener line, so
    its body can still open a later fence; an accepted one takes its first class as the
    language.
    """
    text = _page_text(path)
    out = []
    index = 0
    while (m := _FENCED_BLOCK_RE.search(text, index)) is not None:
        lang = m.group("lang") or ""
        if m.group("attrs"):
            if attrs_rejected(m.group("attrs")):
                index = m.end("attrs")
                continue
            lang = attrs_language(m.group("attrs"))
        index = m.end()
        first = text.count("\n", 0, m.start("code")) + 1
        out.append((lang.lower(), first, m.group("code").split("\n")[:-1]))
    return out


# A line that may hold a dynamic import call, which the fallback parse also reads.
_DYNAMIC_CALL_RE = re.compile(r"\b(?:import_module|__import__)\s*\(")


def _statements(body: list[str]) -> list[tuple[int, ast.stmt]]:
    """Top-level statements of a fence body, with 0-based line offsets into ``body``.

    A whole-fence parse is tried first. A fence that is not valid Python as a whole (an
    elided ``...`` argument list, a ``>>>`` session) falls back to parsing each statement
    that starts on its own line, extending it line by line until it parses, so a
    parenthesised multi-line import is still read as one statement. A line holding an
    ``import_module`` or ``__import__`` call is read the same way, so a ``pycon`` session
    that shows the call's output still has the call checked (#1013).
    """
    body = [re.sub(r"^(?:>>> |\.\.\. )", "", ln) for ln in body]
    try:
        tree = ast.parse("\n".join(body))
        return [(node.lineno - 1, node) for node in tree.body]
    except SyntaxError:
        pass
    out = []
    for start, line in enumerate(body):
        if not re.match(r"(?:from|import)\s", line) and not _DYNAMIC_CALL_RE.search(line):
            continue
        for end in range(start + 1, len(body) + 1):
            try:
                tree = ast.parse("\n".join(body[start:end]))
            except SyntaxError:
                continue
            out.extend((start + node.lineno - 1, node) for node in tree.body)
            break
    return out


def _dynamic_import(node: ast.AST) -> ast.Import | None:
    """``importlib.import_module("tether…")`` or ``__import__("tether…")`` as an ``import``.

    Only a literal string names a module the check can resolve (#1013, gap 6). A call that
    names one any other way is not read here, and the coverage guard reports its line.
    """
    if not (isinstance(node, ast.Call) and node.args):
        return None
    func, name = node.func, node.args[0]
    spelled = (
        isinstance(func, ast.Name)
        and func.id in ("__import__", "import_module")
        or isinstance(func, ast.Attribute)
        and func.attr == "import_module"
        and isinstance(func.value, ast.Name)
        and func.value.id == "importlib"
    )
    if not (spelled and isinstance(name, ast.Constant) and isinstance(name.value, str)):
        return None
    if not _is_tether(name.value):
        return None
    return ast.copy_location(ast.Import(names=[ast.alias(name=name.value)]), node)


def _docs_imports() -> list[tuple[str, int, ast.Import | ast.ImportFrom]]:
    """Every tether import statement in a Python fence: ``(file, line, node)``.

    A literal ``importlib.import_module`` or ``__import__`` call counts as an ``import`` of
    the module it names.
    """
    found = []
    for path in sorted(p for p in DOCS.rglob("*.md") if p not in _EXCLUDED):
        rel = path.relative_to(ROOT).as_posix()
        for lang, first, body in _fences(path):
            if lang not in _PYTHON_LANGS:
                continue
            for offset, node in _statements(body):
                for sub in ast.walk(node):
                    if (dynamic := _dynamic_import(sub)) is not None:
                        sub = dynamic
                    if (
                        isinstance(sub, ast.ImportFrom)
                        and sub.level == 0
                        and _is_tether(sub.module)
                        or isinstance(sub, ast.Import)
                        and any(_is_tether(a.name) for a in sub.names)
                    ):
                        found.append((rel, first + offset + sub.lineno - node.lineno, sub))
    return found


def _is_tether(name: str | None) -> bool:
    return name is not None and (name == "tether" or name.startswith("tether."))


@cache
def _spec(dotted: str) -> ModuleSpec | None:
    """Resolve ``dotted`` under ``src/`` one package at a time, without importing anything."""
    parent, _, _ = dotted.rpartition(".")
    if parent:
        parent_spec = _spec(parent)
        if parent_spec is None or not parent_spec.submodule_search_locations:
            return None
        search = list(parent_spec.submodule_search_locations)
    else:
        search = [str(SRC)]
    return PathFinder.find_spec(dotted, search)


def _is_main_guard(test: ast.Compare) -> bool:
    """``__name__ == "__main__"`` written either way round."""
    if len(test.ops) != 1:
        return False
    sides = [test.left, test.comparators[0]]
    return any(isinstance(s, ast.Name) and s.id == "__name__" for s in sides) and any(
        isinstance(s, ast.Constant) and s.value == "__main__" for s in sides
    )


def _static_truth(test: ast.expr) -> bool | None:
    """What ``test`` evaluates to while the module is being *imported*, or None if unknown.

    The one place that decides which conditional bodies can bind a name a reader is able to
    import: a literal (``if False:``, ``if 0:``), ``TYPE_CHECKING`` or ``<anything>.TYPE_CHECKING``
    (false at runtime), and ``__name__ == "__main__"`` (false on import, since ``__name__`` is
    then the dotted module name), plus ``not``/``and``/``or`` over those. Anything else —
    ``sys.version_info`` checks, feature flags — is unknown, and both arms are read.
    """
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    ):
        return False
    if isinstance(test, ast.Compare) and _is_main_guard(test):
        if isinstance(test.ops[0], ast.Eq):
            return False
        if isinstance(test.ops[0], ast.NotEq):
            return True
        return None
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        inner = _static_truth(test.operand)
        return None if inner is None else not inner
    if isinstance(test, ast.BoolOp):
        values = [_static_truth(v) for v in test.values]
        decisive = isinstance(test.op, ast.Or)  # `or` is decided by a True, `and` by a False
        if decisive in values:
            return decisive
        return None if None in values else not decisive
    return None


def _bound_names(stmts: list[ast.stmt]) -> set[str]:
    """Names a module binds at top level, descending into if/try/with but not defs.

    An ``if`` whose test :func:`_static_truth` decides contributes only the arm that runs on
    import: the body of ``if TYPE_CHECKING:`` or ``if __name__ == "__main__":`` never does,
    so a reader's ``from module import name`` of a name bound only there fails at runtime
    and must not pass here.
    """
    names: set[str] = set()
    for node in stmts:
        if isinstance(node, ast.If) and (truth := _static_truth(node.test)) is not None:
            names |= _bound_names(node.body if truth else node.orelse)
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            # A bare annotation (`name: T`, no value) only declares a type: the module has
            # no attribute `name`, so `from module import name` raises ImportError.
            if isinstance(node, ast.AnnAssign) and node.value is None:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                names.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in node.names if a.name != "*")
        elif isinstance(node, (ast.If, ast.Try, ast.With)):
            for field in ("body", "orelse", "finalbody"):
                names |= _bound_names(getattr(node, field, []))
            for handler in getattr(node, "handlers", []):
                names |= _bound_names(handler.body)
    return names


@cache
def _module_names(dotted: str) -> frozenset[str]:
    spec = _spec(dotted)
    assert spec is not None and spec.origin
    tree = ast.parse(Path(spec.origin).read_text(encoding="utf-8"))
    return frozenset(_bound_names(tree.body))


def _problems(rel: str, line: int, node: ast.Import | ast.ImportFrom) -> list[str]:
    where = f"{rel}:{line}"
    if isinstance(node, ast.Import):
        return [
            f"{where}: 'import {a.name}' — no module {a.name} under src/"
            for a in node.names
            if _is_tether(a.name) and _spec(a.name) is None
        ]
    module = node.module or ""
    if _spec(module) is None:
        return [f"{where}: 'from {module} import …' — no module {module} under src/"]
    out = []
    for alias in node.names:
        if alias.name == "*":
            continue
        if alias.name in _module_names(module) or _spec(f"{module}.{alias.name}") is not None:
            continue
        out.append(
            f"{where}: 'from {module} import {alias.name}' — {module} defines no {alias.name}"
        )
    return out


def test_docs_import_examples_resolve() -> None:
    """Every tether import shown in a docs Python fence names a real module and object."""
    imports = _docs_imports()
    assert len(imports) >= 10, f"expected the docs' tether imports; found only {len(imports)}"
    problems = [p for rel, line, node in imports for p in _problems(rel, line, node)]
    assert not problems, "\n".join(problems)


def _logical_lines(text: str) -> list[tuple[int, int, str]]:
    """``(first, last, line)``: the page's lines, each one ending in ``\\`` joined to the next.

    That is how Python reads a statement continued with a backslash, so ``import os, \\``
    followed by ``tether.no_such_module`` is one import line (#1013, gap 6). A session's
    ``... `` prompt on a continuation line is dropped.
    """
    out: list[tuple[int, int, str]] = []
    joined, first = "", 0
    for number, line in enumerate(text.split("\n"), start=1):
        if not joined:
            first = number
        else:
            line = re.sub(r"^\s*\.\.\. ", "", line)
        if line.endswith("\\"):
            joined += line[:-1]
            continue
        out.append((first, number, joined + line))
        joined = ""
    if joined:
        out.append((first, number, joined))
    return out


def _unchecked_import_lines() -> list[str]:
    """Every logical line of every page that reads as a tether import but is not checked."""
    checked = {
        (rel, line + k)
        for rel, line, node in _docs_imports()
        for k in range((node.end_lineno or node.lineno) - node.lineno + 1)
    }
    missed = []
    for path in sorted(p for p in DOCS.rglob("*.md") if p not in _EXCLUDED):
        rel = path.relative_to(ROOT).as_posix()
        page = _page_text(path)
        reported: set[int] = set()
        for first, last, text in _logical_lines(page):
            if _TETHER_IMPORT_LINE_RE.search(text) and not any(
                (rel, number) in checked for number in range(first, last + 1)
            ):
                missed.append(f"{rel}:{first}: {text.strip()}")
                reported.update(range(first, last + 1))
        # Each physical line is read on its own too: a backslash that ends a comment, as in
        # ``# C:\``, continues nothing, so the import on the next line must not hide in it.
        for number, line in enumerate(page.split("\n"), start=1):
            if (
                number not in reported
                and (rel, number) not in checked
                and _TETHER_IMPORT_LINE_RE.search(line)
            ):
                missed.append(f"{rel}:{number}: {line.strip()}")
                reported.add(number)
        # A dynamic import's call and its string may sit on separate lines inside the
        # parentheses, which no backslash joins, so the page is searched whole for it as well.
        lines = page.split("\n")
        for m in _SPLIT_DYNAMIC_IMPORT_RE.finditer(page):
            number = page.count("\n", 0, m.start()) + 1
            if number not in reported and (rel, number) not in checked:
                missed.append(f"{rel}:{number}: {lines[number - 1].strip()}")
                reported.add(number)
    return missed


def test_every_tether_import_line_is_checked() -> None:
    """Coverage guard: no line of any page that reads as a tether import escapes the check.

    It reads every line, not only fence bodies, so it catches a fence whose language tag is
    not Python (or is missing), a statement the fallback parse could not read, and an import
    in a block that ``fenced_code`` reads as no fence at all — an indented or nested
    fence-shaped block, say. Any of those would otherwise drop out silently.
    """
    missed = _unchecked_import_lines()
    assert not missed, (
        "these tether import lines are not read by the example check — put each in a "
        "```python fence that opens and closes at column zero, and make it parse:\n"
        + "\n".join(missed)
    )


# --- Calls (#749) ----------------------------------------------------------------
# The import check above proves a fence's ``from tether… import name`` lines resolve, and
# nothing after them: ``population_apparent_e_histogram("x.tether", nbins=151)`` raises
# ``TypeError`` for a keyword the function never had, and ``render_histogram_1d(hist)`` a
# ``NameError`` for a name the fence never bound, while both pages kept every import right.
# ``tests/test_docs_how_to.py`` had the call check, for its six pages only. The same check
# (:func:`_docs_source.check_call`) runs here on every page this module walks:
#
# * every call of a name the fence imports from ``tether`` -- ``f(...)`` or ``Cls.meth(...)``
#   -- passes only arguments the source signature accepts, and every one it requires;
# * every call of a bare name the page's Python fences never bind and that is no builtin
#   names a top-level ``def`` or ``class`` under ``src/tether`` (a source excerpt such
#   as ``round_half_away(...)`` in ``docs/reference/tether-format.md``), and, where that is
#   exactly one function, matches its signature too.
#
# Names are bound per *page*, across all its Python fences, because a page builds one
# program in steps. A call of an attribute of a returned object (``hist.to_csv(...)``) is
# not followed: nothing here knows what type a call returns.


def _python_programs() -> list[tuple[str, int, ast.Module | SyntaxError]]:
    """``(file, first body line, tree or the parse error)`` for every Python fence."""
    found: list[tuple[str, int, ast.Module | SyntaxError]] = []
    for path in sorted(p for p in DOCS.rglob("*.md") if p not in _EXCLUDED):
        rel = path.relative_to(ROOT).as_posix()
        for lang, first, body in _fences(path):
            if lang not in _PYTHON_LANGS:
                continue
            code = "\n".join(re.sub(r"^(?:>>> |\.\.\. )", "", ln) for ln in body)
            try:
                found.append((rel, first, ast.parse(code)))
            except SyntaxError as exc:
                found.append((rel, first, exc))
    return found


def _page_bindings(trees: list[ast.Module]) -> set[str]:
    """Every name the fences of one page bind, anywhere and in any scope, plus builtins."""
    names = set(dir(builtins))
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                names.add(node.id)
            elif isinstance(node, ast.alias):
                names.add((node.asname or node.name).split(".")[0])
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.arg):
                names.add(node.arg)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                names.add(node.name)
    return names


@cache
def _source_definitions() -> dict[str, tuple[ast.FunctionDef | ast.ClassDef, ...]]:
    """Every top-level ``def``/``class`` under ``src/tether``, by name.

    Private *modules* count, because a source excerpt calls what the source calls
    (``round_half_away`` lives in ``tether.imaging._rounding``); a private *name* does not.
    """
    out: dict[str, tuple[ast.FunctionDef | ast.ClassDef, ...]] = {}
    for path in sorted((SRC / "tether").rglob("*.py")):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
                out[node.name] = (*out.get(node.name, ()), node)
    return out


def _call_problems(rel: str, programs: list[tuple[int, ast.Module]]) -> list[str]:
    """What would fail at run time in the calls of one page's Python fences."""
    problems = []
    trees = [tree for _, tree in programs]
    bound = _page_bindings(trees)
    # A page builds one program in steps, so an import in one fence serves a call in a
    # later one, and that call is signature-checked like any other (#749 review).
    imported = tether_imports(*trees)
    spreads = {k: v for tree in trees for k, v in dict_literals(tree).items()}
    for first, tree in programs:
        checked: set[int] = set()
        for label, call, func, is_bound in tether_calls(SRC, tree, imported):
            checked.add(id(call))
            where = f"{rel}:{first + call.lineno - 1}"
            if func is None:
                problems.append(f"{where}: {label}(...) names no def in the source")
                continue
            problems += [
                f"{where}: {label}(...) — {p}"
                for p in check_call(call, func, bound=is_bound, spreads=spreads)
            ]
        for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
            if id(call) in checked or not isinstance(call.func, ast.Name):
                continue
            name, where = call.func.id, f"{rel}:{first + call.lineno - 1}"
            if name in bound:
                continue
            defs = _source_definitions().get(name, ())
            if not defs:
                problems.append(
                    f"{where}: {name}(...) — the page never binds {name!r}, and nothing "
                    "under src/tether defines it: a NameError for a reader who runs it"
                )
            elif len(defs) == 1 and isinstance(defs[0], ast.FunctionDef):
                problems += [
                    f"{where}: {name}(...) — {p}"
                    for p in check_call(call, defs[0], bound=False, spreads=spreads)
                ]
    return problems


def test_every_python_fence_parses() -> None:
    """A fence that is not Python cannot have its calls checked, so it may not hide there."""
    broken = [
        f"{rel}:{first}: {result.msg}"
        for rel, first, result in _python_programs()
        if isinstance(result, SyntaxError)
    ]
    assert not broken, "these Python fences do not parse:\n" + "\n".join(broken)


def test_every_call_in_a_docs_python_fence_can_run() -> None:
    """Every call a docs example makes passes arguments its signature accepts, to a real name.

    The import check stops at the import line; this is the half after it (#749).
    """
    pages: dict[str, list[tuple[int, ast.Module]]] = {}
    for rel, first, result in _python_programs():
        if isinstance(result, ast.Module):
            pages.setdefault(rel, []).append((first, result))
    calls = sum(
        len(tether_calls(SRC, tree, tether_imports(*(t for _, t in programs))))
        for programs in pages.values()
        for _, tree in programs
    )
    assert calls >= 40, f"expected the docs' calls of tether; found only {calls}"
    problems = [p for rel, programs in pages.items() for p in _call_problems(rel, programs)]
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        # The import line is right and the keyword is not: a TypeError at run time.
        (
            "from tether.analysis.histogram import population_apparent_e_histogram\n"
            'hist = population_apparent_e_histogram("x.tether", nbins=151)\n',
            "no parameter 'nbins'",
        ),
        # The import line is right and the call names something else: a NameError.
        (
            "from tether.analysis.plot_export import render_histogram1d\n"
            "figure = render_histogram_1d(hist)\n",
            "nothing under src/tether defines it",
        ),
        # A method of an imported class, called with a keyword it does not take.
        (
            "from tether.project.core import Project\nProject.open(path, mode=1)\n",
            "no parameter 'mode'",
        ),
        # A keyword that repeats a positional argument: a TypeError at run time.
        (
            "from tether.analysis.histogram import population_apparent_e_histogram\n"
            'hist = population_apparent_e_histogram("x.tether", project="y.tether")\n',
            "'project' given more than once",
        ),
        # Two ** spreads that both carry one key: a TypeError at run time.
        (
            "from tether.analysis.histogram import population_apparent_e_histogram\n"
            "a = dict(project='x.tether')\nb = dict(project='y.tether')\n"
            "hist = population_apparent_e_histogram(**a, **b)\n",
            "'project' given more than once",
        ),
    ],
    ids=[
        "bad-keyword",
        "unbound-name",
        "bad-method-keyword",
        "keyword-repeats-positional",
        "key-in-two-spreads",
    ],
)
def test_a_call_that_cannot_run_is_reported(code: str, expected: str) -> None:
    problems = _call_problems("docs/x.md", [(1, ast.parse(code))])
    assert any(expected in p for p in problems), problems


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "from tether.analysis.histogram import population_apparent_e_histogram as hist_e\n"
            'hist = hist_e("x.tether")\n',
            [],
        ),
        (
            "from tether.analysis.histogram import population_apparent_e_histogram as hist_e\n"
            'hist = hist_e("x.tether", nbins=1)\n',
            ["hist_e(...) — no parameter 'nbins'"],
        ),
        ("from tether.project.core import Project as P\nP.open(path)\n", []),
        (
            "from tether.project.core import Project as P\nP.open(path, mode=1)\n",
            ["P.open(...) — no parameter 'mode'"],
        ),
        # The alias is also another top-level def of the module, which takes ``weights``:
        # the call is still checked against the original, which does not (#853).
        (
            "from tether.analysis.histogram import (\n"
            "    population_apparent_e_histogram as apparent_e_histogram,\n"
            ")\n"
            'hist = apparent_e_histogram("x.tether", weights=None)\n',
            ["apparent_e_histogram(...) — no parameter 'weights'"],
        ),
    ],
    ids=["alias-ok", "alias-bad-keyword", "class-alias-ok", "class-alias-bad", "alias-shadows-def"],
)
def test_an_aliased_import_is_checked_against_its_original(code: str, expected: list[str]) -> None:
    """``import a as b`` keys the call by ``b`` and finds the signature by ``a`` (#853)."""
    problems = _call_problems("docs/x.md", [(1, ast.parse(code))])
    assert [p.split(": ", 1)[1] for p in problems] == expected, problems


def test_a_name_bound_in_an_earlier_fence_of_the_page_is_not_reported() -> None:
    first = ast.parse("from tether.analysis.plot_export import render_histogram1d\n")
    second = ast.parse("figure = render_histogram1d(hist)\nhist = None\n")
    assert _call_problems("docs/x.md", [(1, first), (5, second)]) == []


def test_a_call_in_a_later_fence_is_checked_against_an_earlier_import() -> None:
    """The import in one fence does not exempt a bad call in the next from the check."""
    first = ast.parse("from tether.analysis.histogram import population_apparent_e_histogram\n")
    second = ast.parse('hist = population_apparent_e_histogram("x.tether", nbins=151)\n')
    problems = _call_problems("docs/x.md", [(1, first), (5, second)])
    assert any("docs/x.md:5" in p and "no parameter 'nbins'" in p for p in problems), problems


def test_resolution_never_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    """The deep-stack example resolves without torch, because nothing is imported."""
    import sys

    _spec.cache_clear()
    _module_names.cache_clear()
    monkeypatch.setitem(sys.modules, "torch", None)  # any `import torch` now raises
    before = {m for m in sys.modules if m == "tether" or m.startswith("tether.")}
    assert "train_classifier" in _module_names("tether.ml.deep.model")
    after = {m for m in sys.modules if m == "tether" or m.startswith("tether.")}
    assert after == before


def test_flags_a_renamed_or_missing_object() -> None:
    """A wrong name or module is reported with file and line; a submodule import is fine."""
    node = ast.parse("from tether.analysis.histogram import no_such_function").body[0]
    assert _problems("docs/x.md", 7, node) == [
        "docs/x.md:7: 'from tether.analysis.histogram import no_such_function' — "
        "tether.analysis.histogram defines no no_such_function"
    ]
    node = ast.parse("from tether.analysis.no_such_module import x").body[0]
    assert _problems("docs/x.md", 8, node)[0].startswith("docs/x.md:8: ")
    node = ast.parse("import tether.no_such_package.sub").body[0]
    assert _problems("docs/x.md", 9, node)
    node = ast.parse("from tether.analysis import histogram").body[0]
    assert _problems("docs/x.md", 10, node) == []
    # A name bound only under `if TYPE_CHECKING:` does not exist at runtime.
    node = ast.parse("from tether.ml.active import Sequence").body[0]
    assert _problems("docs/x.md", 11, node) == [
        "docs/x.md:11: 'from tether.ml.active import Sequence' — "
        "tether.ml.active defines no Sequence"
    ]


def test_type_checking_bodies_are_skipped_but_their_else_is_not() -> None:
    tree = ast.parse(
        "import typing\n"
        "if TYPE_CHECKING:\n    from a import A\n"
        "if typing.TYPE_CHECKING:\n    from b import B\nelse:\n    B2 = 1\n"
        "if sys.version_info >= (3, 11):\n    C = 1\n"
    )
    assert _bound_names(tree.body) == {"typing", "B2", "C"}


@pytest.mark.parametrize(
    ("source", "bound"),
    [
        ("if False:\n    ghost = 1\n", set()),
        ("if 0:\n    ghost = 1\nelse:\n    live = 1\n", {"live"}),
        ("if True:\n    live = 1\nelse:\n    ghost = 1\n", {"live"}),
        ('if __name__ == "__main__":\n    def helper(): pass\n', set()),
        ('if "__main__" == __name__:\n    ghost = 1\nelse:\n    live = 1\n', {"live"}),
        ('if __name__ != "__main__":\n    live = 1\nelse:\n    ghost = 1\n', {"live"}),
        ("if not TYPE_CHECKING:\n    live = 1\nelse:\n    ghost = 1\n", {"live"}),
        ("if TYPE_CHECKING or False:\n    ghost = 1\n", set()),
        ("if flag and False:\n    ghost = 1\n", set()),
        ("if flag or True:\n    live = 1\nelse:\n    ghost = 1\n", {"live"}),
        ("if flag and True:\n    a = 1\nelse:\n    b = 1\n", {"a", "b"}),
        (
            "if False:\n    ghost = 1\nelif TYPE_CHECKING:\n    ghost2 = 1\nelse:\n    live = 1\n",
            {"live"},
        ),
    ],
)
def test_statically_dead_branches_bind_nothing(source: str, bound: set[str]) -> None:
    """Only the arm that runs on import binds a name; an unknown test reads both arms."""
    assert _bound_names(ast.parse(source).body) == bound


@pytest.mark.parametrize(
    "line",
    [
        "import os, tether.no_such_module",
        "import os as o,tether",
        ">>> import numpy as np, tether.analysis",
        "x = 1; import tether.no_such_module",
        "import os; from tether import nope",
        'm = importlib.import_module("tether.no_such_module")',
        "__import__('tether')",
    ],
)
def test_the_coverage_guard_sees_tether_anywhere_in_an_import(line: str) -> None:
    """A tether name later in a multi-name import, or after a ``;``, is still an import line."""
    assert _TETHER_IMPORT_LINE_RE.search(line)


def test_the_coverage_guard_ignores_lookalikes() -> None:
    for line in (
        "import tetherx",
        "from tether_tools import x",
        "# see tether docs",
        "pip install tether",
        'import_module("tetherx")',
        "import_module(name)",
    ):
        assert not _TETHER_IMPORT_LINE_RE.search(line), line


def test_a_bare_annotation_binds_nothing() -> None:
    """``name: T`` with no value declares a type only; importing ``name`` raises."""
    tree = ast.parse("x: int\ny: int = 1\nz: int\nz = 2\n")
    assert _bound_names(tree.body) == {"y", "z"}


def _page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    """Make ``body`` the whole docs corpus, as ``docs/a.md`` under ``tmp_path``."""
    module = sys.modules[__name__]
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text(body, encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "DOCS", tmp_path / "docs")
    monkeypatch.setattr(module, "_EXCLUDED", set())


def test_a_fence_closes_only_at_column_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``FENCED_BLOCK_RE``: an indented delimiter line is fence content, not its end."""
    body = "# A\n\n```python\nx = 1\n  ```\nfrom tether.analysis import no_such_name\n```\n"
    _page(tmp_path, monkeypatch, body)
    imports = _docs_imports()
    assert [(rel, line) for rel, line, _ in imports] == [("docs/a.md", 6)]
    assert "defines no no_such_name" in _problems(*imports[0])[0]


def test_the_guard_reads_lines_outside_any_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``fenced_code`` reads no fence inside a list item, so the guard reports its import."""
    body = (
        "# A\n\n```python\nfrom tether.analysis import histogram\n```\n\n"
        "- step\n\n    ```python\n    from tether.analysis import histogram\n    ```\n"
    )
    _page(tmp_path, monkeypatch, body)
    assert [(rel, line) for rel, line, _ in _docs_imports()] == [("docs/a.md", 4)]
    assert _unchecked_import_lines() == ["docs/a.md:10: from tether.analysis import histogram"]


# --- {attrs} fences and other import spellings (#1013, gaps 6 and 7) -------------------

#: ``(page, [(language, first body line), ...])``. Each expected list is what
#: Python-Markdown 3.11.4's ``fenced_code`` renders for the page (checked by
#: :func:`test_the_attrs_fence_rows_render_as_python_markdown_does`): the language is the
#: first class the attribute-list scanner returns, so a ``.x`` inside a quoted value is no
#: class; and an opener whose braces do not balance is no fence, the search resuming
#: inside it, so the bare line below it opens one.
_ATTRS_FENCE_ROWS = [
    ("``` {.python}\nx\n```\n", [("python", 2)]),
    ("``` { .py #i }\nx\n```\n", [("py", 2)]),
    ("``` {#i .Python .x}\nx\n```\n", [("python", 2)]),
    ("``` {k='a .x' .pycon}\nx\n```\n", [("pycon", 2)]),
    ("``` {lang=python}\nx\n```\n", [("", 2)]),
    ("``` {.text} {.python}\nfrom tether import a\n```\nfoo\n```python\ny\n```\n", [("", 4)]),
    ("``` {.a} {.b}\n``` {.python}\nz\n```\n", [("python", 3)]),
]


@pytest.mark.parametrize(("body", "expected"), _ATTRS_FENCE_ROWS)
def test_an_attrs_fence_is_read_with_the_attribute_list_scanner(
    tmp_path: Path, body: str, expected: list[tuple[str, int]]
) -> None:
    page = tmp_path / "a.md"
    page.write_text(body, encoding="utf-8")
    assert [(lang, first) for lang, first, _ in _fences(page)] == expected


def test_the_attrs_fence_rows_render_as_python_markdown_does() -> None:
    """Each row's fences are the ``<pre><code>`` blocks the real renderer makes, in order."""
    markdown = python_markdown("markdown")
    assert markdown.__version__ == "3.11.4"
    for body, expected in _ATTRS_FENCE_ROWS:
        html = markdown.markdown(body, extensions=["fenced_code"])
        blocks = re.findall(r'<pre[^>]*><code(?: class="language-([^"]*)")?>', html)
        assert [lang.lower() for lang in blocks] == [lang for lang, _ in expected], body


def test_a_literal_dynamic_import_is_resolved_like_an_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = (
        "# A\n\n```python\nimport importlib\n"
        'm = importlib.import_module("tether.analysis.histogram")\n'
        'n = __import__("tether.no_such_module")\n```\n'
    )
    _page(tmp_path, monkeypatch, body)
    imports = _docs_imports()
    assert [(rel, line) for rel, line, _ in imports] == [("docs/a.md", 5), ("docs/a.md", 6)]
    assert [p for i in imports for p in _problems(*i)] == [
        "docs/a.md:6: 'import tether.no_such_module' — no module tether.no_such_module under src/"
    ]
    assert _unchecked_import_lines() == []


def test_a_dynamic_import_outside_a_python_fence_fails_the_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = '# A\n\n```\nm = importlib.import_module("tether.no_such_module")\n```\n'
    _page(tmp_path, monkeypatch, body)
    assert _unchecked_import_lines() == [
        'docs/a.md:4: m = importlib.import_module("tether.no_such_module")'
    ]


def test_an_import_continued_with_a_backslash_is_one_line_to_the_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex 4241251529 on PR #511: neither physical line reads as a tether import."""
    untagged = "# A\n\n```\nimport os, \\\n    tether.no_such_module\n```\n"
    _page(tmp_path, monkeypatch, untagged)
    assert _unchecked_import_lines() == ["docs/a.md:4: import os,     tether.no_such_module"]


def test_a_backslash_that_ends_a_comment_hides_no_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A comment is not continued by a backslash, so the import on the next line is read."""
    untagged = "# A\n\n```\n# Example path: C:\\\nimport tether.no_such_module\n```\n"
    _page(tmp_path, monkeypatch, untagged)
    assert _unchecked_import_lines() == ["docs/a.md:5: import tether.no_such_module"]


def test_a_dynamic_import_split_across_lines_is_seen_by_the_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Greptile on PR #1391: no backslash joins the call to its string inside parentheses."""
    untagged = '# A\n\n```\nm = importlib.import_module(\n    "tether.no_such_module"\n)\n```\n'
    _page(tmp_path, monkeypatch, untagged)
    assert _unchecked_import_lines() == ["docs/a.md:4: m = importlib.import_module("]


def test_a_split_dynamic_import_in_a_python_fence_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = (
        "# A\n\n```python\nimport importlib\n"
        'm = importlib.import_module(\n    "tether.no_such_module"\n)\n```\n'
    )
    _page(tmp_path, monkeypatch, body)
    imports = _docs_imports()
    assert [(rel, line) for rel, line, _ in imports] == [("docs/a.md", 5)]
    assert _unchecked_import_lines() == []


def test_a_continued_import_in_a_python_fence_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = "# A\n\n```python\nimport os, \\\n    tether.no_such_module\n```\n"
    _page(tmp_path, monkeypatch, body)
    imports = _docs_imports()
    assert [(rel, line) for rel, line, _ in imports] == [("docs/a.md", 4)]
    assert "no module tether.no_such_module" in _problems(*imports[0])[0]
    assert _unchecked_import_lines() == []


def test_a_dynamic_import_in_a_session_with_output_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The output line makes the whole-fence parse fail; the fallback still reads the call."""
    body = (
        "# A\n\n```pycon\n>>> import importlib\n"
        '>>> importlib.import_module("tether.analysis.histogram")\n'
        "<module 'tether.analysis.histogram' from '...'>\n```\n"
    )
    _page(tmp_path, monkeypatch, body)
    imports = _docs_imports()
    assert [(rel, line) for rel, line, _ in imports] == [("docs/a.md", 5)]
    assert [p for i in imports for p in _problems(*i)] == []
    assert _unchecked_import_lines() == []
