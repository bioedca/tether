#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 The Tether Authors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fail when two open sprint charters overlap (#1682).

Two sprints run at once only when their fences do not overlap (ADR-0163). A charter is an open
issue `bioedca` opened whose body holds the line `<!-- tether-sprint-charter -->`, the rule
`review_dashboard.py` reads charters by; every `#N` in its body is one of its issues, and the globs
in backticks under its `Fence` heading are its fence (`docs/agents/projects/charter-template.md`).
Two charters overlap when:

- one path could match a glob of each fence, whether or not that path exists yet;
- they list the same issue; or
- a pull request closing one charter's issue touches a file inside the other charter's fence.

    <py> .agents/bin/fence_check.py            # the open charters against each other
    <py> .agents/bin/fence_check.py --pr N     # and pull request N's files, if it is a charter PR

Exit 0: no overlap, or `--pr` names a pull request that closes no charter's issue. Exit 1: an
overlap, each one printed. Exit 2: something could not be read, or a charter has no readable
fence; an unread fence is never taken as an empty one. `fence-check.yml` runs it in CI. Stdlib
only; GitHub is read through `gh api`.
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import subprocess
import sys
from functools import cache, lru_cache

REPO = "bioedca/tether"
MAINTAINER = "bioedca"
CHARTER_MARKER = "<!-- tether-sprint-charter -->"
CHARTER_LINE = re.compile(rf"^[ \t]*{re.escape(CHARTER_MARKER)}[ \t]*\r?$", re.M)
FENCE_HEADING = re.compile(r"^#{1,6}[ \t]+Fence\b.*$", re.M | re.I)
NEXT_HEADING = re.compile(r"^#{1,6}[ \t]", re.M)
GLOB_ITEM = re.compile(r"^[ \t]*[-*][ \t]+`([^`\s]+)`", re.M)
ISSUE_REF = re.compile(r"(?<![\w/])#(\d+)\b")
#: A closing keyword before `#N` or `bioedca/tether#N`; another repository's issue never matches.
CLOSES = re.compile(
    rf"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+(?:{re.escape(REPO)})?#(\d+)\b", re.I
)


class Unreadable(RuntimeError):
    """A source or a fence could not be read: exit 2, never a pass."""


def gh(*args: str) -> object:
    try:
        done = subprocess.run(  # noqa: S603 - fixed executable
            ["gh", "api", *args], capture_output=True, text=True, timeout=120
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unreadable(f"cannot run gh ({type(exc).__name__})") from exc
    if done.returncode != 0:
        raise Unreadable((done.stderr.strip().splitlines() or ["gh failed"])[-1])
    try:
        return json.loads(done.stdout or "null")
    except json.JSONDecodeError as exc:
        raise Unreadable("gh returned output that is not JSON") from exc


def fence_of(body: str) -> list[str]:
    """The globs listed under the body's `Fence` heading, each a bullet holding one code span."""
    heading = FENCE_HEADING.search(body)
    if not heading:
        raise Unreadable("no Fence heading")
    rest = body[heading.end() :]
    following = NEXT_HEADING.search(rest)
    section = rest[: following.start() if following else None]
    globs = [normalize(g) for g in GLOB_ITEM.findall(section)]
    if not globs:
        raise Unreadable("the Fence section lists no glob")
    return globs


def normalize(glob: str) -> str:
    """A fence entry as a path glob, `./` dropped and a trailing `/` read as all under it."""
    glob = glob.removeprefix("./")
    return glob.rstrip("/") + "/**" if glob.endswith("/") else glob


def issues_of(charter: dict) -> set[int]:
    return {int(n) for n in ISSUE_REF.findall(charter["body"])} - {charter["number"]}


@lru_cache(maxsize=4096)
def _segments_meet(a: str, b: str) -> bool:
    """Whether some file or directory name matches both single-segment patterns. `*` is any run of
    characters and `?` one; a `[...]` class is read as `?`, which can only report more overlap."""
    a, b = re.sub(r"\[[^]]*\]", "?", a), re.sub(r"\[[^]]*\]", "?", b)

    @cache
    def meet(i: int, j: int) -> bool:
        if i == len(a) and j == len(b):
            return True
        if i < len(a) and a[i] == "*" and (meet(i + 1, j) or (j < len(b) and meet(i, j + 1))):
            return True
        if j < len(b) and b[j] == "*" and (meet(i, j + 1) or (i < len(a) and meet(i + 1, j))):
            return True
        return (
            i < len(a) and j < len(b) and "*" not in (a[i], b[j])
            and (a[i] == b[j] or "?" in (a[i], b[j])) and meet(i + 1, j + 1)
        )  # fmt: skip

    return meet(0, 0)


def globs_meet(a: str, b: str) -> bool:
    """Whether one path could match both globs; `**` is any number of whole segments."""
    x, y = a.split("/"), b.split("/")

    @cache
    def meet(i: int, j: int) -> bool:
        if i == len(x) and j == len(y):
            return True
        if i < len(x) and x[i] == "**" and (meet(i + 1, j) or (j < len(y) and meet(i, j + 1))):
            return True
        if j < len(y) and y[j] == "**" and (meet(i, j + 1) or (i < len(x) and meet(i + 1, j))):
            return True
        return i < len(x) and j < len(y) and _segments_meet(x[i], y[j]) and meet(i + 1, j + 1)

    return meet(0, 0)


def in_fence(path: str, fence: list[str]) -> bool:
    return any(globs_meet(path.replace("*", "?"), glob) for glob in fence)


def overlaps(charters: list[dict], pr: dict | None = None) -> list[str]:
    """Each overlap between the charters, and between the pull request and the charters."""
    found = []
    for one, two in itertools.combinations(charters, 2):
        pair = f"#{one['number']} and #{two['number']}"
        found += [
            f"{pair}: fence globs `{a}` and `{b}` can match the same path"
            for a in one["fence"]
            for b in two["fence"]
            if globs_meet(a, b)
        ]
        found += [f"{pair}: both list #{n}" for n in sorted(issues_of(one) & issues_of(two))]
    if pr is not None:
        for own in (c for c in charters if pr["closes"] & issues_of(c)):
            for other in (c for c in charters if c is not own):
                found += [
                    f"PR #{pr['number']} (charter #{own['number']}) touches `{path}`, inside "
                    f"charter #{other['number']}'s fence"
                    for path in pr["files"]
                    if in_fence(path, other["fence"])
                ]
    return found


def read_charters() -> list[dict]:
    """The open charter issues, oldest first, each with its fence read."""
    found = []
    for page in range(1, 11):
        items = gh(
            "-X", "GET", f"repos/{REPO}/issues", "-f", "state=open", "-f",
            f"creator={MAINTAINER}", "-f", "per_page=100", "-f", f"page={page}",
        )  # fmt: skip
        if not isinstance(items, list):
            raise Unreadable("the issue list is not a list")
        for it in items:
            body = it.get("body") or ""
            if "pull_request" in it or not CHARTER_LINE.search(body):
                continue
            try:
                fence = fence_of(body)
            except Unreadable as exc:
                raise Unreadable(f"charter #{it['number']}: {exc}") from exc
            found.append({"number": it["number"], "body": body, "fence": fence})
        if len(items) < 100:
            return sorted(found, key=lambda c: c["number"])
    raise Unreadable("more than 1000 open issues")


def read_pr(number: int) -> dict:
    pull = gh(f"repos/{REPO}/pulls/{number}")
    if not isinstance(pull, dict):
        raise Unreadable(f"pull request #{number} is not an object")
    files: list[str] = []
    listed = 0
    for page in range(1, 31):
        batch = gh(f"repos/{REPO}/pulls/{number}/files?per_page=100&page={page}")
        if not isinstance(batch, list):
            raise Unreadable(f"the files of #{number} are not a list")
        # A rename touches both paths: moving a file out of a fence removes it from that fence.
        files += [p for f in batch for p in (f.get("previous_filename"), f["filename"]) if p]
        listed += len(batch)
        if len(batch) < 100:
            break
    if listed < pull.get("changed_files", 0):
        # GitHub lists at most 3000 files; a partial list is unread, never a clean one.
        raise Unreadable(f"#{number} changes {pull['changed_files']} files; {listed} were listed")
    closes = {int(n) for n in CLOSES.findall(pull.get("body") or "")}
    return {"number": number, "closes": closes, "files": files}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--pr", type=int, help="also check this pull request's files")
    args = parser.parse_args(argv)
    try:
        charters = read_charters()
        pr = read_pr(args.pr) if args.pr else None
    except (Unreadable, KeyError, TypeError) as exc:
        print(f"unreadable: {exc}")
        return 2
    numbers = ", ".join(f"#{c['number']}" for c in charters)
    print(f"charters  {numbers or 'none open'}")
    if pr is not None and not any(pr["closes"] & issues_of(c) for c in charters):
        print(f"pr        #{pr['number']} closes no open charter's issue; nothing to check")
        return 0
    found = overlaps(charters, pr)
    for line in found:
        print(f"overlap   {line}")
    if not found:
        print("ok        no overlap")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
