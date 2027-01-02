# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the step list of a demo video (#1581).

``docs/maintainers/demo-videos.md`` describes the format. Standard library only.
"""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FPS = 30
#: The windows of other programs that a step list can name (ADR-0184).
OTHER_WINDOWS = ("terminal", "installer", "tmaven")
STATES = ("shown", "gone", "enabled", "disabled", "checked", "unchecked")
#: The keys that each action needs, besides ``do``. Only a click can also have ``at``.
ACTIONS = {
    "click": {"control"},
    "menu": {"control"},
    "choose": {"control", "value"},
    "type": {"control", "value"},
    "key": {"value"},
}
#: The time from the end of the sound of a step to the next step, in seconds.
PAUSE = 0.5


class StepListError(ValueError):
    """The step list does not follow the format."""


@dataclass(frozen=True)
class Step:
    """One step of a video."""

    id: str
    title: str
    expect: list[dict[str, str]]
    actions: list[dict[str, Any]]
    window: str = "tether"
    seconds: float = 4.0
    zoom: str | None = None
    terms: tuple[str, ...] = ()

    def length(self, sound: float = 0.0) -> float:
        """The length of the step in a video: whole frames, the same in each color scheme."""
        return math.ceil(round(max(self.seconds, sound + PAUSE) * FPS, 6)) / FPS


@dataclass(frozen=True)
class StepList:
    """The step list of one video."""

    steps: tuple[Step, ...]
    project: str | None = None


def _need(ok: bool, message: str) -> None:
    if not ok:
        raise StepListError(message)


def _table(value: Any, where: str, required: set[str], optional: set[str] = frozenset()) -> dict:
    _need(isinstance(value, dict), f"{where} must be a table")
    _need(required <= value.keys(), f"{where} needs {sorted(required - value.keys())}")
    unknown = value.keys() - required - optional
    _need(not unknown, f"{where} has unknown keys {sorted(unknown)}")
    return value


def _text(value: Any, where: str) -> str:
    ok = isinstance(value, str) and value.strip() == value != "" and value.isprintable()
    _need(ok, f"{where} must be one line of text")
    return value


def _list(value: Any, where: str) -> list:
    _need(isinstance(value, list), f"{where} must be a list")
    return value


def _action(value: Any, where: str) -> dict[str, Any]:
    _need(isinstance(value, dict) and value.get("do") in ACTIONS, f"{where}: unknown `do`")
    do = value["do"]
    _table(value, where, {"do"} | ACTIONS[do], {"at"} if do == "click" else set())
    for key in ACTIONS[do]:
        _text(value[key], f"{where}, {key}")
    at = value.get("at", [0.5, 0.5])
    ok = isinstance(at, list) and len(at) == 2
    ok = ok and all(type(n) in (int, float) and 0 <= n <= 1 for n in at)
    _need(ok, f"{where}: `at` must be two numbers from 0 to 1")
    return value


def _expectation(value: Any, where: str) -> dict[str, str]:
    if isinstance(value, dict) and "text" in value:
        _table(value, where, {"text"})
        _text(value["text"], where)
    else:
        _table(value, where, {"control", "state"})
        _text(value["control"], where)
        _need(value["state"] in STATES, f"{where}: the state must be one of {STATES}")
    return value


def _step(value: Any, number: int, windows: list[str]) -> Step:
    where = f"step {number}"
    optional = {"window", "seconds", "zoom", "terms"}
    _table(value, where, {"id", "title", "actions", "expect"}, optional)
    name = value["id"]
    _need(isinstance(name, str) and re.fullmatch("[a-z0-9-]+", name) is not None, f"{where}: `id`")
    title = _text(value["title"], f"{where}, title")
    _need(len(title) <= 60, f"{where}: the title has more than 60 characters")
    window = value.get("window", "tether")
    _need(window in ("tether", *windows), f"{where}: `windows` does not name {window!r}")
    seconds = value.get("seconds", 4)
    _need(type(seconds) in (int, float) and 2 <= seconds <= 120, f"{where}: seconds from 2 to 120")
    expect = _list(value["expect"], f"{where}, expect")
    _need(bool(expect), f"{where}: `expect` is empty")
    zoom = value.get("zoom")
    if zoom is not None:
        zoom = _text(_table(zoom, f"{where}, zoom", {"control"})["control"], f"{where}, zoom")
    return Step(
        id=name,
        title=title,
        actions=[
            _action(a, f"{where}, action {n}")
            for n, a in enumerate(_list(value["actions"], f"{where}, actions"), 1)
        ],
        expect=[_expectation(e, f"{where}, expect") for e in expect],
        window=window,
        seconds=float(seconds),
        zoom=zoom,
        terms=tuple(
            _text(t, f"{where}, terms") for t in _list(value.get("terms", []), f"{where}, terms")
        ),
    )


def load(path: Path) -> StepList:
    """Read and check one step list."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise StepListError(f"not TOML: {error}") from error
    _table(data, "the step list", {"version", "step"}, {"project", "windows"})
    _need(type(data["version"]) is int and data["version"] == 1, "version must be 1")
    windows = _list(data.get("windows", []), "windows")
    _need(all(w in OTHER_WINDOWS for w in windows), f"windows can only name {OTHER_WINDOWS}")
    project = data.get("project")
    if project is not None:
        plain = _text(project, "project") == re.split(r"[/\\]", project)[-1]
        _need(plain, "project must be a file name")
    steps = tuple(_step(s, n, windows) for n, s in enumerate(_list(data["step"], "step"), 1))
    _need(bool(steps), "there is no step")
    _need(len({s.id for s in steps}) == len(steps), "two steps have the same id")
    return StepList(steps=steps, project=project)
