# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Source-reading helpers shared by the docs guards (#749).

The docs guards compare what a page prints with what ``src/tether`` holds, and they read
the source with :mod:`ast` rather than by importing ``tether``: no third-party dependency,
no module-import side effects, and the docs are checked against the source beside them.
Two guards used to carry their own copy of the same reader, and the copies drifted apart
-- one returned the *first* binding of a module constant and the other the *last* -- so
the readers live here, once.

It is a plain helper module (not a ``test_*`` file, so pytest never collects it) and,
under pytest's default ``prepend`` import mode with no ``tests/__init__.py``, is importable
as a top-level module on every OS in the CI matrix, like ``tests/_analysis_store.py``.
"""

from __future__ import annotations

import ast
import importlib
import os
import re
from pathlib import Path

import pytest

# --- A page's YAML front matter ------------------------------------------------------

#: MkDocs' own rule (``mkdocs.utils.meta.YAML_RE``, MkDocs 1.6.1): a block that opens with
#: ``---`` on the first line and closes with ``---`` or ``...``. Zensical 0.1.4, which builds the
#: site (ADR-0161), parses front matter in compiled code. A probe on 2026-12-08 found it splits
#: the same pages: a ``---`` or ``...`` close, with or without trailing spaces, and no split for
#: ``--- x``. A copy, not an import, because the 3-OS matrix installs no generator.
_FRONT_MATTER_RE = re.compile(r"\A-{3}[ \t]*\n(.*?\n)(?:\.{3}|-{3})[ \t]*\n", re.DOTALL)


def split_front_matter(text: str) -> tuple[str, str]:
    """A page split into its YAML front matter and the Markdown after it (#599).

    A page without front matter returns ``""`` and the whole text. Blank lines between the
    closing ``---`` and the first line of Markdown are dropped, so a guard that reads "the
    first line of the page" reads the H1 whether or not the page has front matter.
    """
    match = _FRONT_MATTER_RE.match(text)
    if match is None:
        return "", text
    return match.group(1), text[match.end() :].lstrip("\n")


def module_constant(src: Path, dotted: str, name: str) -> object:
    """The module-level value of ``name`` in module ``dotted`` under ``src``.

    The **last** top-level binding is the one returned, because it is the one the runtime
    uses: a module that binds ``X = 5.0`` and then ``X = 8.0`` is read as ``8.0``.
    Returning the first would pin a page to a value the code never uses. An annotation
    with no value (``X: float``) binds nothing at runtime, so the assignment before it
    stays the effective one.
    """
    path = src / Path(*dotted.split(".")).with_suffix(".py")
    bound: ast.expr | None = None
    for stmt in ast.parse(path.read_text(encoding="utf-8"), filename=str(path)).body:
        if isinstance(stmt, ast.AnnAssign):
            if isinstance(stmt.target, ast.Name) and stmt.target.id == name and stmt.value:
                bound = stmt.value
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    bound = stmt.value
    if bound is None:
        raise AssertionError(f"{dotted} has no module-level constant {name!r}")
    return ast.literal_eval(bound)


# --- Calls in a Python code fence, checked against the source signature ------------


def module_tree(src: Path, dotted: str) -> ast.Module:
    """``tether.x.y`` (a module or a package) parsed from under ``src``."""
    path = src / Path(*dotted.split("."))
    path = path / "__init__.py" if path.is_dir() else path.with_suffix(".py")
    return ast.parse(path.read_text(encoding="utf-8"))


def top_level(tree: ast.Module, name: str) -> ast.AST | None:
    """The top-level ``def`` or ``class`` called ``name`` in ``tree``, if there is one."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == name:
            return node
    return None


def check_call(
    call: ast.Call, func: ast.FunctionDef, *, bound: bool, spreads: dict[str, list[str]]
) -> list[str]:
    """Why ``call`` would fail against ``func``'s signature (an empty list when it would not).

    ``bound`` drops the first parameter (``self`` or ``cls``). ``spreads`` maps a name the
    fence binds to ``dict(k=...)`` to its keys, so ``f(**name)`` is checked key by key.
    """
    args = func.args
    positional = [a.arg for a in args.posonlyargs + args.args][1 if bound else 0 :]
    keyword_ok = set(positional[len(args.posonlyargs) :]) | {a.arg for a in args.kwonlyargs}
    problems = []
    if args.vararg is None and len(call.args) > len(positional):
        problems.append(f"{len(call.args)} positional arguments, at most {len(positional)}")
    given = set(positional[: len(call.args)])
    # A positional-only name may also arrive as a ``**kwargs`` key without a clash.
    clashable = given - {a.arg for a in args.posonlyargs}
    names = []
    for kw in call.keywords:
        if kw.arg is not None:
            names.append(kw.arg)
        elif isinstance(kw.value, ast.Name) and kw.value.id in spreads:
            names += spreads[kw.value.id]
        else:
            problems.append("a ** argument whose keys the page does not spell out")
    for arg in names:
        if arg in clashable:
            problems.append(f"{arg!r} given more than once")
        elif arg not in keyword_ok and args.kwarg is None:
            problems.append(f"no parameter {arg!r}")
        given.add(arg)
        clashable.add(arg)
    n_pos_defaults = len(args.defaults)
    required = positional[: len(positional) - n_pos_defaults] + [
        a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is None
    ]
    problems += [f"missing {r!r}" for r in required if r not in given]
    return problems


def dict_literals(tree: ast.Module) -> dict[str, list[str]]:
    """``name = dict(k=...)`` assignments, so ``f(**name)`` can be checked key by key."""
    found = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "dict"
            and not node.value.args
        ):
            found[node.targets[0].id] = [kw.arg for kw in node.value.keywords]
    return found


def tether_imports(*trees: ast.Module) -> dict[str, tuple[str, str]]:
    """``{bound name: (module, original name)}`` for every ``from tether... import`` in ``trees``.

    The bound name matches the page's calls; the original name finds the definition, so
    ``from tether.m import a as b`` checks ``b(...)`` against ``a`` and never against a
    different ``b`` that ``tether.m`` may also define (#853).
    """
    return {
        alias.asname or alias.name: (node.module, alias.name)
        for tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("tether")
        for alias in node.names
    }


def tether_calls(
    src: Path, tree: ast.Module, imported: dict[str, tuple[str, str]] | None = None
) -> list[tuple[str, ast.Call, ast.FunctionDef | None, bool]]:
    """Every call in ``tree`` of a name imported from ``tether``.

    ``imported`` defaults to the imports of ``tree`` itself; a page that imports in one
    fence and calls in a later one passes the whole page's ``tether_imports`` instead.

    Returns ``(label, call, def, bound)``: ``f(...)`` for an imported function and
    ``Cls.meth(...)`` for a method of an imported class. ``def`` is ``None`` when the
    imported name has no such top-level ``def`` -- a class called directly, say -- so the
    caller decides what that means rather than this reader skipping it.
    """
    if imported is None:
        imported = tether_imports(tree)
    found: list[tuple[str, ast.Call, ast.FunctionDef | None, bool]] = []
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        if isinstance(call.func, ast.Name) and call.func.id in imported:
            module, original = imported[call.func.id]
            target = top_level(module_tree(src, module), original)
            label, bound = call.func.id, False
        elif (
            isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id in imported
        ):
            module, original = imported[call.func.value.id]
            owner = top_level(module_tree(src, module), original)
            target = (
                top_level(ast.Module(body=owner.body, type_ignores=[]), call.func.attr)
                if isinstance(owner, ast.ClassDef)
                else None
            )
            label, bound = f"{call.func.value.id}.{call.func.attr}", True
        else:
            continue
        found.append((label, call, target if isinstance(target, ast.FunctionDef) else None, bound))
    return found


# --- Python-Markdown rules the docs guards copy ------------------------------------------


def python_markdown(name: str):
    """Import a Python-Markdown module, skipping where it is absent unless CI requires it.

    The base lock carries no Markdown, so the 3-OS matrix skips the parity tests. The
    required ``docs-build`` job installs the Markdown the docs build resolves and sets
    ``TETHER_REQUIRE_PYTHON_MARKDOWN=1``, which turns that skip into a failure (#517).
    """
    if os.environ.get("TETHER_REQUIRE_PYTHON_MARKDOWN") == "1":
        return importlib.import_module(name)
    return pytest.importorskip(name)


#: The token patterns of Python-Markdown's attribute-list scanner, copied verbatim from
#: ``markdown.extensions.attr_list._scanner`` (Python-Markdown 3.11.4), which
#: ``FencedBlockPreprocessor`` scans an ``{attrs}`` fence opener with.
#: ``tests/test_docs_validation_numbers.py`` pins them to the installed Markdown.
ATTR_LIST_PATTERNS = (
    r'[^ =}]+=".*?"',
    r"[^ =}]+='.*?'",
    r"[^ =}]+=[^ =}]+",
    r"[^ =}]+",
    r" ",
)


def _word(_scanner: object, token: str) -> tuple[str, str | None]:
    if token.startswith("."):
        return ".", token[1:]
    if token.startswith("#"):
        return "id", token[1:]
    return token, None


# The scanner's actions, as ``attr_list``'s handlers: (key, value) for each token.
_ATTR_LIST_SCANNER = re.Scanner(
    [
        (ATTR_LIST_PATTERNS[0], lambda _s, t: (t.split("=", 1)[0], t.split("=", 1)[1].strip('"'))),
        (ATTR_LIST_PATTERNS[1], lambda _s, t: (t.split("=", 1)[0], t.split("=", 1)[1].strip("'"))),
        (ATTR_LIST_PATTERNS[2], lambda _s, t: tuple(t.split("=", 1))),
        (ATTR_LIST_PATTERNS[3], _word),
        (ATTR_LIST_PATTERNS[4], None),
    ]
)


def attr_list(attrs: str) -> tuple[list[tuple[str, str | None]], bool]:
    """``get_attrs_and_remainder``: the (key, value) pairs, and whether the opener is refused.

    The renderer discards unscanned text before the first ``}`` and refuses the opener when
    anything is left, so it is refused when what the scanner could not consume holds a ``}``
    -- ``{.a} {.b}``, say, whose braces do not balance.
    """
    pairs, remainder = _ATTR_LIST_SCANNER.scan(attrs)
    return pairs, "}" in remainder


def attrs_rejected(attrs: str) -> bool:
    """Whether Python-Markdown refuses an ``{attrs}`` fence opener carrying ``attrs``."""
    return attr_list(attrs)[1]


def attrs_language(attrs: str) -> str:
    """The language ``FencedBlockPreprocessor`` takes from an accepted opener: its first class."""
    classes = [value for key, value in attr_list(attrs)[0] if key == "."]
    return classes[0] if classes else ""
