#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 The Tether Authors
# SPDX-License-Identifier: GPL-3.0-or-later
"""How many Greptile credits the seat has spent this cycle, across every repository it uses.

Greptile publishes **no usage API** - the dashboard (Settings -> Usage) is the only official
surface. But its billing rule is precise enough to count from the GitHub side:

    "Billing counts completed reviews, not PRs. Each finished review consumes one credit,
     charged to the PR author."   and   "Skipped reviews don't count."

So one completed ``greptile-apps[bot]`` review, on a pull request authored by the seat holder, is
one credit. A review that finds something leaves a submitted review object; a **clean** one leaves
only a summary comment ("Last reviewed commit: ..."), so both are read. Credits are billed **per
seat**, not per repository, which is why this counts across ``REPOS`` rather than the repository
it happens to live in: a Tether-only number cannot say what is left when two other repositories
draw on the same 50. ``--repo`` narrows the count for a session that can read only some of them (a
cloud session reads only Tether); it then prints Tether's share and no seat balance.

The count runs by **cycle**, not calendar month: a cycle starts on the 17th of a month at 00:00
UTC and ends when the 17th of the next month starts (ADR-0099). ``--cycle 2026-11`` is the cycle
that starts on 2026-11-17; the default is the cycle running now.

Tether's limit in a cycle is its share plus what is left of a one-time grant of 50 (ADR-0142).
Tether has priority on the whole seat (ADR-0163), so from the cycle ``2026-12`` on its share is all
50 included credits; the cycles before it keep ADR-0142's share of 45, so the grant they drew is not
recomputed. Each cycle from the grant on draws on it what Tether used above that cycle's share, so a
run counts the earlier cycles of the grant too. ``--fail-over-share`` exits 1 at that limit, and a
worker then takes the CodeRabbit fallback. ``--kind PR`` prints whether a pull request is ``code``,
which takes a Greptile review, or ``docs/test-only``, which a clean Codex review closes alone.

**The maintainer's budget governs once it is set** (#1800). His Greptile budget allows different
numbers at different times, so the limit above is only the default. He sets two repository
variables (Settings -> Secrets and variables -> Actions -> Variables): ``GREPTILE_BUDGET``, credits,
and ``GREPTILE_BUDGET_SINCE``, the start (``2026-12-07T23:07Z``, or a date for 00:00 UTC). Then
``--fail-over-share`` exits 1 once the Greptile credits on Tether since the start reach the budget,
and the share, grant and cycle do not decide it. Setting them again starts a new count. A cloud
session cannot read repository variables, so it reads the copy ``review_dashboard.py`` writes into
the ``Review dashboard`` issue. ``TETHER_GREPTILE_BUDGET`` and ``TETHER_GREPTILE_BUDGET_SINCE``,
once either is in the environment, win over both, and empty is no budget. What cannot be read or
parsed is UNKNOWN (exit 2), never "no budget".

**This is a proxy, not an invoice**, and it is written to fail toward over-counting rather than
under-counting, because the expensive mistake is believing there is budget left when there is not:

- A **TREX** run costs 3 credits on top of its review. A run asked on demand leaves the request
  comment that asks Greptile for one, and each such request in the cycle is counted at 3 (CodeRabbit
  `Major` on #1038), whether or not the run was billed - the safe direction. A run that an
  account-level rule starts leaves no request, so it is not seen, and the dashboard must settle it.
- Whether re-triggering on the same PR bills twice is **undocumented**. Every submission is counted,
  which assumes it does. If it does not, that assumption reads *high* - the only way this number
  errs on the safe side, and the reason the two cannot be netted into a single direction.
- A review on a PR the seat did not author is invisible here, and correctly so: that credit is
  charged to whoever authored it.

Reconcile against Settings -> Usage before treating the number as authoritative.

**From `TIERED_SINCE` on a review is billed by its tier** (ADR-0175). The seat is on Greptile's
Core plan: a `lite` review, the default, is unlimited and costs nothing, and only a review asked at
`base` (1 credit), `plus` (3) or `apex` (10) draws on credits, less the sign-in discount
(`DISCOUNT_PERCENT`). A paid tier is asked in the comment that starts the review, so the count of
the budget from then on is the count of those comments. ``--tier PR`` prints the tier a pull
request's gate review is asked at: the one its changed files call for (`review_tier`), stepped down
to what the maintainer's budget still covers, and `lite` when no budget is set. It never prints
`apex`, which only the maintainer asks. The count of a cycle (no budget set, or ``--cycle``) still
reads every review as one credit, as the plan before it billed them.

Stdlib only, and shells out to ``gh`` for auth - the same soft dependency ``claim.py`` already has.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from typing import NamedTuple

#: The account whose seat the credits are billed to.
SEAT = "bioedca"

#: Every repository that seat opens pull requests in. Credits are per seat, so this list - not the
#: repository this file sits in - is the unit the 50 applies to. A fourth repository that starts
#: receiving reviews and is not listed here makes the remaining count read high, which is the
#: dangerous direction; add it.
REPOS = ("bioedca/tether", "bioedca/Yeliztli", "bioedca/tbox-finder")

#: The repository whose share `REPO_SHARE` is.
TETHER = "bioedca/tether"

BOT = "greptile-apps"

#: Greptile Pro, per seat, per billing cycle.
INCLUDED_CREDITS = 50

#: The day of the month a cycle starts on, at 00:00 UTC (the maintainer, 2026-11-14: "rolling
#: every month on the 17th"; ADR-0099).
CYCLE_DAY = 17

#: Tether's share of the seat in one cycle from `WHOLE_SEAT_CYCLE` on: the whole seat, since Tether
#: has priority on all of it (ADR-0163, which replaced the share ADR-0099 and ADR-0142 set). Every
#: Greptile review on Tether draws on it. `--fail-over-share` exits 1 once it and what is left of
#: `GRANT_CREDITS` are used; a worker `AGENTS.md` §Review sends here does not ask Greptile then, and
#: takes the CodeRabbit fallback (ADR-0142). Where the whole seat is read, the seat's own balance
#: still stops it first when the other repositories have spent some of the 50.
REPO_SHARE = INCLUDED_CREDITS

#: The first cycle with `REPO_SHARE`: the one that starts on 2026-12-17 (ADR-0163).
WHOLE_SEAT_CYCLE = "2026-12"

#: Tether's share in the cycles before `WHOLE_SEAT_CYCLE` (ADR-0099, ADR-0142). Kept so the grant
#: those cycles drew, and so the grant left, is not recomputed for cycles already spent.
EARLIER_SHARE = 45

#: The one-time grant of Greptile reviews for Tether, outside its share (the maintainer, 2026-11-19
#: 00:33Z: "We now have 50 new Greptile reviews, they all can be used on tether, separate from the
#: usual 45 monthly quota"; one-time, #1316 decision 2). In each cycle from `GRANT_CYCLE` on,
#: Tether's credits above that cycle's `share` draw on it; once it is used, the limit is the share
#: alone again.
GRANT_CREDITS = 50

#: The cycle the grant was made in: the one that starts on 2026-11-17 (ADR-0142).
GRANT_CYCLE = "2026-11"

EXIT_OVER_BUDGET = 1

#: Distinct from over-budget: over-budget is a known answer, this is no answer at all. A caller
#: that treats them alike is fine; one that retries on 2 and stops on 1 is doing the right thing.
EXIT_UNKNOWN = 2


class Unreadable(RuntimeError):
    """A repository on the seat could not be counted, so the seat total is unknown.

    Raised rather than absorbed. A transient API, authorization or rate-limit error used to record
    zero usage for that repository, which reads as *unused* and overstates the remaining balance -
    on the one number the review lane tells a worker to consult before spending a credit. An
    unknown total must look unknown.
    """


#: `gh` rejecting a flag it does not have. The message is stable across the versions in play and is
#: the only part of the failure that names the cause; everything after it is usage text.
_UNKNOWN_FLAG = re.compile(r"unknown flag:\s*(\S+)")

#: The floor ADR-0060 already pins for this repository, for `gh attestation verify` (CVE-2025-25204
#: made it fail open in 2.49.0-2.66.x). Stated here so a version failure names the requirement that
#: already exists rather than inventing a new one.
MINIMUM_GH = "2.67.0"


def _gh_version() -> str:
    """The `gh` build actually on PATH, for an error message. Never raises - this is diagnostics."""
    try:
        out = subprocess.run(  # noqa: S603
            ["gh", "--version"], capture_output=True, check=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    first = out.stdout.decode("utf-8", "replace").strip().splitlines()
    return first[0] if first else "unknown"


def _why(exc: subprocess.CalledProcessError) -> str:
    """Why `gh` failed, naming a rejected flag as one rather than echoing usage text (#417).

    The last stderr line is the right default for an API or authorization failure, and the wrong one
    for a missing flag: `gh` answers `unknown flag: --x` and then prints its whole usage block, so
    the last line is a fragment of syntax help and the actual cause has scrolled past. That is how
    `--slurp` on gh 2.45.0 presented, and it read as an unexplained failure of the seat count rather
    than as a version mismatch anyone could act on.
    """
    stderr = exc.stderr.decode("utf-8", "replace") if exc.stderr else ""
    rejected = _UNKNOWN_FLAG.search(stderr)
    if rejected:
        return (
            f"the gh on PATH does not support {rejected.group(1)} - found {_gh_version()}, "
            f"need >= {MINIMUM_GH}. In WSL this is usually the apt package, which pins an older "
            f"build than the native install"
        )
    lines = stderr.strip().splitlines()
    return lines[-1] if lines else "unreadable"


def _gh(*args: str) -> object:
    try:
        out = subprocess.run(["gh", *args], capture_output=True, check=True)  # noqa: S603
    except OSError as exc:
        # `gh` missing from PATH, or not executable. This is NOT `CalledProcessError` - it never
        # ran - so without this arm it escaped every handler and exited 1, which is the code
        # reserved for the definite answer "the seat is over budget". A caller that stops on 1 and
        # retries on 2 would have read a missing dependency as an exhausted budget. WSL is the
        # ordinary way to hit it: `gh` is on PATH natively and in WSL here, but nothing guarantees
        # both, and the documented invocation is `python3`, which is the WSL interpreter.
        raise Unreadable(f"cannot run gh ({exc.strerror or exc})") from exc
    try:
        return json.loads(out.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        # A zero exit with output that is not the JSON asked for - a proxy login page, a truncated
        # response. Unparseable is unknown, never zero.
        raise Unreadable(f"gh returned output that is not JSON ({exc})") from exc


#: GitHub's search API answers at most this many results for one query, however it is paged. A
#: cycle with more pull requests than this cannot be counted from the search, so it is UNKNOWN.
SEARCH_CAP = 1000

PER_PAGE = 100

#: Greptile's summary comment. A **clean** review posts this comment and no review object (#996,
#: 2026-11-14: "No actionable issues were found", no entry under `pulls/996/reviews`), so a counter
#: that reads review objects alone misses every clean credit - and reads the balance HIGH.
SUMMARY = re.compile(r"Last reviewed commit", re.IGNORECASE)

#: The counter Greptile keeps in that comment: "Reviews (1)", edited in place on each re-review.
REVIEWS_SO_FAR = re.compile(r"Reviews \((\d+)\)")

#: A comment that asks Greptile for a TREX run on demand. Greptile documents the command as its
#: handle followed by `trex` (docs/trex/overview, read 2026-11-14 through Context7).
TREX_ASK = re.compile(r"@greptileai\s+trex\b", re.IGNORECASE)

#: What a TREX run costs on top of its review (Greptile, docs/account/billing-seats).
TREX_CREDITS = 3

#: What a review costs at each paid tier, in credits (Greptile, docs/code-review/review-tiers and
#: /pricing, read 2026-12-22). `lite` is not here: on the Core plan it is unlimited and free.
TIER_CREDITS = {"base": 1, "plus": 3, "apex": 10}

#: The tiers `--tier` may print, lowest first. Never `apex`: only the maintainer asks it (ADR-0175).
ROUTED_TIERS = ("lite", "base", "plus")

#: Greptile takes this much off a review's credits on a seat signed in with ChatGPT (/pricing, read
#: 2026-12-22: "80% off eligible credit costs"; the maintainer, 2026-12-22, said to count it). Set
#: it to 0 if the seat is not signed in that way: the count then reads five times too LOW otherwise.
#: A TREX run is counted without it, as the page does not say a run is eligible.
DISCOUNT_PERCENT = 80

#: From this instant a review is billed by the tier it was asked at, and one asked at no tier is a
#: free `lite` review (ADR-0175). A review before it reads as one credit, as it was counted then:
#: where the seat was on Core earlier, that reads high, the safe direction.
TIERED_SINCE = "2026-12-23T00:00:00Z"

#: This share of the maintainer's budget is kept for `plus`: a `base` review is asked only while
#: more than it would be left afterwards, so the pull requests least able to take a wrong merge
#: (`PLUS_PATHS`) are not starved by the many that take `base` (ADR-0175).
PLUS_RESERVE_PERCENT = 20

#: A comment that starts a Greptile review: its handle, then the rest of that line.
REVIEW_ASK = re.compile(r"@greptile(?:ai)?\b([^\r\n]*)", re.IGNORECASE)

#: A paid tier named in that line. Greptile documents "review this at plus", "plus review" and
#: "tier: plus" (docs/code-review/review-tiers); any whole word is read, which can only over-count.
TIER_WORD = re.compile(r"\b(apex|plus|base)\b", re.IGNORECASE)

#: `plus`, whatever the size of the change: the frozen oracles, tolerances and schema manifest, the
#: module that declares the HDF5 skeleton, and the single-writer lock. A wrong merge here is what
#: this repository is least able to recover from (`.greptile/config.json`'s instructions).
PLUS_PATHS = (
    "schema/",
    "src/tether/io/schema.py",
    "src/tether/project/lock.py",
    "src/tether/project/lock_takeovers.py",
    "src/tether/project/_guarded_publish.py",
)

#: The packages that compute a scientific number. Any change takes `base`; one of
#: `PLUS_SCIENCE_LINES` changed lines or more in them takes `plus`.
SCIENCE_PATHS = (
    "src/tether/analysis/",
    "src/tether/fret/",
    "src/tether/idealize/",
    "src/tether/imaging/",
    "src/tether/ml/",
)
PLUS_SCIENCE_LINES = 150

#: The project store and the file readers: `base` from `BASE_STORE_LINES` changed lines in them.
STORE_PATHS = ("src/tether/project/", "src/tether/io/")
BASE_STORE_LINES = 80

#: `base`, whatever the size: the agent layer and its skill, the review configuration, the three
#: dependency stacks, and the workflows that release and merge. `AGENTS.md` at any depth and
#: `CLAUDE.md` are read by name in `review_tier`.
BASE_PATHS = (
    ".agents/",
    ".claude/",
    ".greptile/",
    "conda-lock.yml",
    "environment.yml",
    "pyproject.toml",
    "sidecar/",
    "deep/",
    ".github/workflows/release.yml",
    ".github/workflows/merge-queue.yml",
    "scripts/merge_queue.py",
    "scripts/dump_schema.py",
)

#: The maintainer's budget (#1800): credits, then the start. Environment variables first, then the
#: repository variables, then the copy `review_dashboard.py` writes into the dashboard issue.
BUDGET_ENV = ("TETHER_GREPTILE_BUDGET", "TETHER_GREPTILE_BUDGET_SINCE")
BUDGET_VARS = ("GREPTILE_BUDGET", "GREPTILE_BUDGET_SINCE")
DASHBOARD = ("Review dashboard", "github-actions[bot]", "<!-- tether-review-dashboard -->")
DASHBOARD_REWRITTEN = re.compile(r"<!-- rewritten (\S+) -->")
BUDGET_COPY = re.compile(r"^<!-- greptile-budget (.*?) -->[ \t]*\r?$", re.M)
BUDGET_COPY_VALUE = re.compile(r"(\d+) since (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)")
#: Later than any timestamp GitHub writes: the open end of a budget's count.
END_OF_TIME = "9999-12-31T23:59:59Z"


class Budget(NamedTuple):
    credits: int
    since: str  # YYYY-MM-DDTHH:MM:SSZ, the form GitHub writes, as every comparison here is on text
    source: str


def parse_budget(credits: str | None, since: str | None, source: str) -> Budget | None:
    """The budget two raw values give, ``None`` when both are empty, or :class:`ValueError`.

    The start needs its zone (a date means 00:00 UTC): read as local time it would move by hours.
    """
    credits, since = (credits or "").strip(), (since or "").strip()
    if not credits and not since:
        return None
    if not re.fullmatch(r"\d{1,6}", credits) or not since:
        raise ValueError(f"set {BUDGET_VARS[0]} to a whole number and {BUDGET_VARS[1]}, or neither")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
        since += "T00:00:00Z"
    shape = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})"
    if not re.fullmatch(shape, since):
        raise ValueError(f"{since!r} is not a time like 2026-12-07T23:07Z, with its zone")
    when = datetime.fromisoformat(since.replace("Z", "+00:00"))  # raises on a day that is not one
    return Budget(int(credits), when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), source)


def budget_copy_line(budget: Budget | None | str) -> str:
    """The line `review_dashboard.py` writes: the budget, ``None`` for none, else invalid."""
    value = "none" if budget is None else "invalid"
    if isinstance(budget, Budget):
        value = f"{budget.credits} since {budget.since}"
    return f"<!-- greptile-budget {value} -->"


def _variable(name: str) -> str | None:
    """A repository variable, ``None`` when unset (404); ``PermissionError`` on 403, as a cloud
    session's proxy answers every ``actions/variables`` path."""
    try:
        found = _gh("api", f"repos/{TETHER}/actions/variables/{name}")
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode("utf-8", "replace") if exc.stderr else ""
        if "(HTTP 404)" in stderr:
            return None
        if "(HTTP 403)" in stderr:
            raise PermissionError(name) from exc
        raise Unreadable(f"the repository variable {name}: {_why(exc)}") from exc
    if not isinstance(found, dict) or not isinstance(found.get("value"), str):
        raise Unreadable(f"the repository variable {name} did not answer a value")
    return found["value"]


def _budget_from_dashboard() -> Budget | None:
    """The budget as the dashboard last copied it, from the issue `review_dashboard.py` writes."""
    title, bot, marker = DASHBOARD
    query = f'repo:{TETHER} is:issue is:open in:title "{title}" author:app/github-actions'
    try:
        found = _gh("api", "-X", "GET", "search/issues", "-f", f"q={query}", "-f", "per_page=100")
        items = found.get("items") if isinstance(found, dict) else None
        numbers = [
            item["number"]
            for item in items or []
            if isinstance(item, dict)
            and item.get("title") == title
            and (item.get("user") or {}).get("login") == bot
            and isinstance(item.get("number"), int)
        ]
        if not numbers:
            raise Unreadable("no open Review dashboard issue was found")
        issue = _gh("api", f"repos/{TETHER}/issues/{min(numbers)}")  # a search body can lag
    except subprocess.CalledProcessError as exc:
        raise Unreadable(f"the Review dashboard: {_why(exc)}") from exc
    body = issue.get("body") if isinstance(issue, dict) else None
    copy = BUDGET_COPY.search(body) if isinstance(body, str) and body.startswith(marker) else None
    if not copy:
        raise Unreadable(f"the Review dashboard #{min(numbers)} holds no copy of the budget yet")
    rewritten = DASHBOARD_REWRITTEN.search(body)
    source = f"the Review dashboard's copy (#{min(numbers)}, written "
    source += f"{rewritten.group(1) if rewritten else 'at an unknown time'})"
    value = BUDGET_COPY_VALUE.fullmatch(copy.group(1).strip())
    if copy.group(1).strip() == "none":
        return None
    if not value:
        raise ValueError(f"the repository variables do not parse, as {source} read them")
    return Budget(int(value.group(1)), value.group(2), source)


def read_budget(environ: os._Environ[str] | dict[str, str]) -> Budget | None:
    """The maintainer's budget, ``None`` for none, or :class:`Unreadable` / :class:`ValueError`."""
    if any(name in environ for name in BUDGET_ENV):
        return parse_budget(*(environ.get(name) for name in BUDGET_ENV), "the environment")
    try:
        values = [_variable(name) for name in BUDGET_VARS]
    except PermissionError:
        return _budget_from_dashboard()
    return parse_budget(*values, "the repository variables")


def _cycle(start_month: str) -> tuple[str, str]:
    """The first day of the cycle that starts in ``start_month`` and of the next one, ISO dates.

    Every comparison below is on ISO-8601 text, and ``"2026-12-17T00:00:00Z" < "2026-12-17"`` is
    false, so a timestamp ``t`` is in the cycle exactly when ``start <= t < end``.
    """
    year, month = (int(part) for part in start_month.split("-"))
    nyear, nmonth = (year + 1, 1) if month == 12 else (year, month + 1)
    return f"{year:04d}-{month:02d}-{CYCLE_DAY}", f"{nyear:04d}-{nmonth:02d}-{CYCLE_DAY}"


def _next_month(month: str) -> str:
    year, number = (int(part) for part in month.split("-"))
    return f"{year + 1:04d}-01" if number == 12 else f"{year:04d}-{number + 1:02d}"


def share(month: str) -> int:
    """Tether's share of the seat in the cycle that starts in ``month`` (ADR-0163).

    The whole seat from `WHOLE_SEAT_CYCLE` on, and `EARLIER_SHARE` before it, so a cycle already
    spent keeps the arithmetic it was counted under.
    """
    return REPO_SHARE if month >= WHOLE_SEAT_CYCLE else EARLIER_SHARE


def grant_draws(used_by_cycle: list[int], base: int | list[int]) -> list[int]:
    """What was drawn on the one-time grant in each cycle, from `GRANT_CYCLE` on, in order.

    A cycle draws its credits above its ``base``, and never more than the grant has left, so the
    draws add up to `GRANT_CREDITS` at most and every cycle after that has its share alone. With the
    whole seat read, ``base`` is the seat's `INCLUDED_CREDITS` and the counts are the seat's: on
    Greptile's usage page the grant is credit on the seat, drawn once the included 50 are used,
    whichever repository spends it. With Tether alone, ``base`` lists each cycle's `share`, which
    assumes the other repositories keep within what the share leaves them: 5 before
    `WHOLE_SEAT_CYCLE`, and nothing from it on.
    """
    bases = base if isinstance(base, list) else [base] * len(used_by_cycle)
    if len(bases) != len(used_by_cycle):
        raise ValueError("grant_draws needs one base for each cycle")
    left, draws = GRANT_CREDITS, []
    for used, floor in zip(used_by_cycle, bases, strict=True):
        draw = min(left, max(0, used - floor))
        draws.append(draw)
        left -= draw
    return draws


#: The files a change to which makes a pull request "code" whatever else it changes (#1316
#: decision 5): `AGENTS.md` at any depth, and these two at the root.
RULE_FILES = ("CLAUDE.md", "docs/PRD.md")


def pull_request_kind(paths: list[str]) -> str:
    """``"code"`` or ``"docs/test-only"`` for a pull request's changed files (ADR-0142).

    ``paths`` is GitHub's list of changed files, a renamed file by both names. A rule file makes it
    code. Otherwise it is docs/test-only when every file is Markdown, under ``docs/`` or under
    ``tests/``, and code when any one is not. No files at all is code, the side that reviews more.
    """
    if not paths:
        return "code"
    for path in paths:
        if path in RULE_FILES or path.rsplit("/", 1)[-1] == "AGENTS.md":
            return "code"
    if all(p.endswith(".md") or p.startswith(("docs/", "tests/")) for p in paths):
        return "docs/test-only"
    return "code"


#: One changed file of a pull request: its name, with the earlier name of a renamed file, and its
#: added and deleted lines together.
Changed = tuple[tuple[str, ...], int]


def review_tier(changed: list[Changed]) -> tuple[str, str]:
    """The tier a pull request's changed files call for, and the reason (ADR-0175).

    A docs/test-only pull request (`pull_request_kind`) is `lite` whatever its paths: it takes no
    metered provider (ADR-0142), so a Markdown file in a directory named below asks for nothing
    paid (Greptile P1 on #2120). For any other, the first test that holds decides, most scrutiny
    first: a file in `PLUS_PATHS`; `PLUS_SCIENCE_LINES` changed lines or more in `SCIENCE_PATHS`;
    any file there; `AGENTS.md` at any depth or `CLAUDE.md`; a file in `BASE_PATHS`;
    `BASE_STORE_LINES` changed lines or more in `STORE_PATHS`. Everything else is `lite`. A
    renamed file is read by both names and its lines are counted once.
    """

    def named(prefixes: tuple[str, ...]) -> str | None:
        return next((n for names, _ in changed for n in names if n.startswith(prefixes)), None)

    def lines(prefixes: tuple[str, ...]) -> int:
        return sum(n for names, n in changed if any(name.startswith(prefixes) for name in names))

    paths = [name for names, _ in changed for name in names]
    if paths and pull_request_kind(paths) == "docs/test-only":
        return "lite", "docs/test-only: a Codex review is its gate"
    if frozen := named(PLUS_PATHS):
        return "plus", f"{frozen} is a frozen reference, the HDF5 skeleton or the writer lock"
    science = lines(SCIENCE_PATHS)
    if science >= PLUS_SCIENCE_LINES:
        return "plus", f"{science} changed lines in the scientific packages"
    if computed := named(SCIENCE_PATHS):
        return "base", f"{computed} computes a scientific number"
    for path in paths:
        if path == "CLAUDE.md" or path.rsplit("/", 1)[-1] == "AGENTS.md":
            return "base", f"{path} is the agent contract"
    if operated := named(BASE_PATHS):
        return "base", f"{operated} is agent, dependency, release or merge machinery"
    store = lines(STORE_PATHS)
    if store >= BASE_STORE_LINES:
        return "base", f"{store} changed lines in the project store and the file readers"
    return "lite", "no file that calls for a paid tier"


def tier_price(tier: str) -> int:
    """What one review at a paid ``tier`` draws on the budget, in hundredths of a credit."""
    return TIER_CREDITS[tier] * (100 - DISCOUNT_PERCENT)


def affordable_tier(wanted: str, left: int, budget: int) -> str:
    """``wanted``, stepped down to what ``left`` of ``budget`` covers (hundredths of a credit).

    `plus` falls to `base` and then to `lite`. `base` is asked only while more than
    `PLUS_RESERVE_PERCENT` of the budget would be left after it; a pull request that called for
    `plus` and cannot have it takes `base` out of that reserve, which is what the reserve is for.
    """
    if wanted == "plus":
        if left >= tier_price("plus"):
            return "plus"
        return "base" if left >= tier_price("base") else "lite"
    reserve = budget * PLUS_RESERVE_PERCENT // 100
    if wanted == "base" and left - tier_price("base") >= reserve:
        return "base"
    return "lite"


def asked_tier(body: str) -> str | None:
    """The paid tier a comment asks Greptile for, the highest it names, or ``None`` for none."""
    named = [word.lower() for rest in REVIEW_ASK.findall(body) for word in TIER_WORD.findall(rest)]
    return max(named, key=TIER_CREDITS.__getitem__) if named else None


def _show(hundredths: int) -> str:
    """Credits as text: a whole number where it is one, else two decimals."""
    whole, part = divmod(hundredths, 100)
    return str(whole) if not part else f"{whole}.{part:02d}"


def _current_cycle(now: datetime) -> str:
    """The ``YYYY-MM`` the cycle running at ``now`` started in."""
    if now.day >= CYCLE_DAY:
        return now.strftime("%Y-%m")
    year, month = (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)
    return f"{year:04d}-{month:02d}"


def _pull_requests(repo: str, start: str) -> list[dict]:
    """The seat's pull requests in ``repo`` updated on or after ``start``, through the REST search.

    REST, not ``gh pr list``: that command reads GraphQL, which the proxy of a cloud session refuses
    (#1035), so the one number a worker must read before spending a credit could not be read there.

    Filtered SERVER-side, not by taking the newest N and hoping: an omitted PR reads as unspent
    credits. Lower bound only. An upper bound looks tempting and is wrong: a pull request reviewed
    in the requested cycle but commented on, synchronised or merged later has an ``updated`` date
    after the cycle, and bounding the range above drops it. A review always moves ``updated``, so
    ``>= start`` cannot miss one. A search that GitHub marks incomplete, or that holds more
    than ``SEARCH_CAP`` results, is UNKNOWN rather than a short list.
    """
    query = f"repo:{repo} is:pr author:{SEAT} updated:>={start}"
    found: list[dict] = []
    page = 1
    while True:
        try:
            result = _gh(
                "api",
                "-X",
                "GET",
                "search/issues",
                "-f",
                f"q={query}",
                "-f",
                "sort=updated",
                "-f",
                "order=asc",
                "-f",
                f"per_page={PER_PAGE}",
                "-f",
                f"page={page}",
            )
        except subprocess.CalledProcessError as exc:
            raise Unreadable(f"{repo}: {_why(exc)}") from exc
        if not isinstance(result, dict) or not isinstance(result.get("items"), list):
            raise Unreadable(f"{repo}: the pull-request search did not answer a result page")
        if result.get("incomplete_results"):
            raise Unreadable(f"{repo}: GitHub marked the pull-request search incomplete")
        if not isinstance(result.get("total_count"), int) or result["total_count"] > SEARCH_CAP:
            raise Unreadable(
                f"{repo}: the search holds {result.get('total_count')!r} pull requests, "
                f"more than the {SEARCH_CAP} it can list"
            )
        for item in result["items"]:
            if not isinstance(item, dict) or not isinstance(item.get("updated_at"), str):
                raise Unreadable(f"{repo}: a search result is not a pull request")
            found.append(
                {
                    "number": item.get("number"),
                    "author": item.get("user") or {},
                    "updatedAt": item["updated_at"],
                }
            )
        if len(result["items"]) < PER_PAGE:
            return found
        page += 1


def _listed(repo: str, path: str, what: str) -> list[dict]:
    """A list endpoint read whole, or :class:`Unreadable` - never an empty list for "unknown"."""
    try:
        # `--paginate`: a PR with more than one REST page would otherwise return only the first,
        # and a billed review after it reads as unspent credit.
        #
        # Deliberately WITHOUT `--slurp` (#417). On an endpoint that answers with a JSON array,
        # `--paginate` already concatenates the pages into one array. **Measured**: on gh 2.45.0 in
        # WSL, `--paginate` over `pulls/408/reviews?per_page=1` returned 88 pages as ONE array of
        # 88 elements, parsed by a single `json.loads`. If that ever stopped being true this fails
        # CLOSED rather than short: `test_pages_that_arrive_unmerged_are_unknown_rather_than_a_
        # short_count` drives the concatenated shape and asserts UNKNOWN. `--slurp` arrived after
        # gh 2.45.0, which is what the Ubuntu package pins, so it cost the whole read in that lane.
        listed = _gh("api", "--paginate", path)
    except subprocess.CalledProcessError as exc:
        # A PR whose reviews could not be read is not a PR with zero reviews.
        raise Unreadable(f"{repo} {what}: {_why(exc)}") from exc
    if not isinstance(listed, list):
        # A dict here is GitHub's error envelope, not a page. Treating it as empty would subtract
        # from the spend in the one direction that matters.
        raise Unreadable(f"{repo} {what}: not a list")
    if not all(isinstance(entry, dict) for entry in listed):
        # The ENTRIES are checked as well as the container (CodeRabbit `Major` on #422): a `null`
        # reached `.get(...)` below and exited on a traceback instead of reporting UNKNOWN.
        raise Unreadable(f"{repo} {what}: an entry is not an object")
    return listed


def _by_bot(entry: dict) -> bool:
    return BOT in (entry.get("user") or {}).get("login", "").lower()


def _credits(
    repo: str, start: str, end: str, *, budget: bool = False
) -> tuple[int, int, list[tuple[int, int, str]]]:
    """Credits, PRs and per-PR detail for one repository in the cycle ``[start, end)``.

    A pull request's review credits are the larger of two readings, never their sum, because one
    review can leave both: the review objects Greptile submitted in the cycle, and the "Reviews (N)"
    counter of its summary comment when that comment was written in the cycle. The summary is the
    only trace a clean review leaves. Its counter covers the pull request's whole life, so a pull
    request reviewed in two cycles reads its earlier reviews into the later one - an over-count, the
    safe direction. Each TREX run asked on demand in the cycle adds ``TREX_CREDITS`` on top.

    With ``budget``, ``[start, end)`` is the maintainer's budget, and a summary comment created
    before ``start`` reads its counter less the review objects submitted before ``start``, and at
    least one: a clean review leaves no object, before or after, so it reads high, the safe way
    (Codex P1 on #1802: reading one there under-counted). A summary comment written before ``end``
    and edited at or after it reads the same way: its counter then holds the reviews after ``end``
    too, which reads high by that many (ADR-0175).

    Raises :class:`Unreadable` if anything cannot be read. Never returns zero to mean "could not
    tell".
    """
    credits = prs_seen = 0
    detail: list[tuple[int, int, str]] = []
    for pull in _pull_requests(repo, start):
        if (pull.get("author") or {}).get("login") != SEAT:
            continue  # the credit is charged to the author, not to the repository
        if pull["updatedAt"] < start:
            continue  # untouched this cycle, so it cannot carry a review inside it
        number = pull["number"]
        reviews = _listed(repo, f"repos/{repo}/pulls/{number}/reviews", f"#{number} reviews")
        hits = [
            review
            for review in reviews
            if _by_bot(review) and start <= (review.get("submitted_at") or "") < end
        ]
        comments = _listed(repo, f"repos/{repo}/issues/{number}/comments", f"#{number} comments")
        before = sum(1 for r in reviews if _by_bot(r) and (r.get("submitted_at") or "") < start)
        summary, summary_at = 0, ""
        for comment in comments:
            body = comment.get("body") or ""
            when = comment.get("updated_at") or ""
            created = comment.get("created_at") or ""
            if not (_by_bot(comment) and SUMMARY.search(body)):
                continue
            # Written before the count's end and edited at or after it, by a later review. Its
            # counter is the only trace of the clean reviews before the end, so it is read whole
            # (Codex P1 on #2120: read as one, a free review after `TIERED_SINCE` erased them).
            edited_later = budget and created < end <= when
            if start <= when < end or edited_later:
                counter = REVIEWS_SO_FAR.search(body)
                reading = int(counter.group(1)) if counter else 1
                if budget and created < start:
                    reading = max(1, reading - before)
                summary = max(summary, reading)
                summary_at = max(summary_at, max(created, start) if edited_later else when)
        asked_trex = sum(
            1
            for comment in comments
            if TREX_ASK.search(comment.get("body") or "")
            and start <= (comment.get("created_at") or "") < end
        )
        spent = max(len(hits), summary) + TREX_CREDITS * asked_trex
        if spent:
            credits += spent
            prs_seen += 1
            when = hits[0]["submitted_at"] if hits else summary_at
            detail.append((number, spent, when[:10]))
    return credits, prs_seen, detail


def _paid_asks(comments: list[dict], start: str, end: str) -> list[str]:
    """The paid tiers asked of Greptile in ``comments`` created in ``[start, end)``."""
    return [
        tier
        for comment in comments
        if not _by_bot(comment) and start <= (comment.get("created_at") or "") < end
        for tier in [asked_tier(comment.get("body") or "")]
        if tier
    ]


def _paid(repo: str, start: str, end: str) -> tuple[int, list[tuple[int, int, str]]]:
    """Hundredths of a credit asked for in ``[start, end)``, and the detail per pull request.

    Each comment that asks Greptile for a paid tier is counted at that tier's price, whether or not
    its review completed, and each TREX run asked on demand at ``TREX_CREDITS`` without the
    discount: both read high, the safe way. A review asked at no tier is `lite` and free.
    """
    total = 0
    detail: list[tuple[int, int, str]] = []
    for pull in _pull_requests(repo, start):
        if (pull.get("author") or {}).get("login") != SEAT or pull["updatedAt"] < start:
            continue
        number = pull["number"]
        comments = _listed(repo, f"repos/{repo}/issues/{number}/comments", f"#{number} comments")
        asked_trex = sum(
            1
            for comment in comments
            if TREX_ASK.search(comment.get("body") or "")
            and start <= (comment.get("created_at") or "") < end
        )
        spent = sum(tier_price(tier) for tier in _paid_asks(comments, start, end))
        spent += 100 * TREX_CREDITS * asked_trex
        if spent:
            total += spent
            asked = [c.get("created_at") or "" for c in comments if asked_tier(c.get("body") or "")]
            detail.append((number, spent, max(asked, default=pull["updatedAt"])[:10]))
    return total, detail


def _budget_used(budget: Budget) -> tuple[int, int, list[tuple[int, int, str]]]:
    """Hundredths of a credit used on Tether since the budget's start, PRs and detail (ADR-0175).

    Up to `TIERED_SINCE` every review is one credit, as `_credits` counts; from it on only the paid
    tiers asked for are, as `_paid` counts. Raises :class:`Unreadable` like both.
    """
    used, rows = 0, []
    if budget.since < TIERED_SINCE:
        credits, _, before = _credits(TETHER, budget.since, TIERED_SINCE, budget=True)
        used, rows = 100 * credits, [(number, 100 * count, when) for number, count, when in before]
    paid, after = _paid(TETHER, max(budget.since, TIERED_SINCE), END_OF_TIME)
    rows += after
    return used + paid, len({number for number, _, _ in rows}), rows


#: The comment that asks Greptile for a review at each tier `--tier` prints.
ASK = {
    "lite": "@greptileai review  (on a draft: @greptileai review this draft)",
    "base": "@greptileai review this at base",
    "plus": "@greptileai review this at plus",
}


def report_tier(number: int) -> int:
    """Print the tier pull request ``number``'s gate review is asked at; the exit code of `main`.

    The first line is the tier alone. `lite` is free; a paid tier is printed only where the changed
    files call for it, this pull request has asked for none yet (one paid review, ADR-0069) and the
    maintainer's budget covers it. Anything unread is UNKNOWN (exit 2), never `lite` by default.
    """
    try:
        files = _listed(TETHER, f"repos/{TETHER}/pulls/{number}/files", f"#{number} files")
        wanted, why = review_tier(
            [
                (
                    tuple(
                        name
                        for name in (entry.get("filename"), entry.get("previous_filename"))
                        if isinstance(name, str)
                    ),
                    int(entry.get("changes") or 0),
                )
                for entry in files
            ]
        )
        tier, note = wanted, ""
        if wanted != "lite":
            path = f"repos/{TETHER}/issues/{number}/comments"
            if _paid_asks(_listed(TETHER, path, f"#{number} comments"), "", END_OF_TIME):
                tier, note = "lite", "this pull request has asked for its one paid review"
            elif (budget := read_budget(os.environ)) is None:
                tier, note = "lite", f"no budget is set ({BUDGET_VARS[0]}): no paid tier is asked"
            else:
                used, _, _ = _budget_used(budget)
                left = max(100 * budget.credits - used, 0)
                tier = affordable_tier(wanted, left, 100 * budget.credits)
                note = (
                    f"budget: {_show(left)} of {budget.credits} credit(s) left since "
                    f"{budget.since}; {wanted} costs {_show(tier_price(wanted))}"
                )
    except (Unreadable, ValueError) as exc:
        print(f"error: cannot decide the tier - {exc}", file=sys.stderr)
        print("It is UNKNOWN, not lite. Re-run before asking for a review.", file=sys.stderr)
        return EXIT_UNKNOWN
    print(tier)
    print(f"  the changed files call for {wanted}: {why}")
    if note:
        print(f"  {note}")
    print(f"  ask: {ASK[tier]}")
    return 0


def report_budget(budget: Budget, fail_over_share: bool) -> int:
    """Tether's credits since the budget's start, against it; the exit code `main` returns."""
    try:
        used, seen, rows = _budget_used(budget)
    except Unreadable as exc:
        print(f"error: cannot count the budget - {exc}", file=sys.stderr)
        print("What is left of it is UNKNOWN. Re-run before spending a credit.", file=sys.stderr)
        return EXIT_UNKNOWN
    print(f"Greptile credits — {TETHER}, under the maintainer's budget")
    print(f"  budget: {budget.credits} credit(s) since {budget.since}, read from {budget.source}")
    left = max(100 * budget.credits - used, 0)
    print(f"  used {_show(used)} over {seen} PR(s) since then; {_show(left)} left")
    print("  the budget decides --fail-over-share; the cycle's share and grant do not")
    print(
        f"  from {TIERED_SINCE} only the paid tiers asked for are counted (base "
        f"{_show(tier_price('base'))}, plus {_show(tier_price('plus'))}, apex "
        f"{_show(tier_price('apex'))}); a lite review is free"
    )
    if rows:
        print("\n  spent on:")
        for number, count, when in sorted(rows, key=lambda row: row[2], reverse=True):
            plural = "s" if count != 100 else ""
            print(f"    {when}  {TETHER}#{number}  {_show(count)} credit{plural}")
    if fail_over_share and used >= 100 * budget.credits:
        print(f"\nerror: Tether has used its budget of {budget.credits}", file=sys.stderr)
        return EXIT_OVER_BUDGET
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--cycle",
        help=f"YYYY-MM, the cycle that starts on day {CYCLE_DAY} of it; defaults to the cycle now",
    )
    parser.add_argument(
        "--fail-over-budget",
        action="store_true",
        help="exit 1 when the seat is out of included credits (for a scheduled check)",
    )
    parser.add_argument(
        "--repo",
        action="append",
        choices=REPOS,
        help=(
            "count only this repository (repeatable). A session that can read only Tether - a "
            "cloud session - uses --repo bioedca/tether; the seat total is then not read"
        ),
    )
    parser.add_argument(
        "--fail-over-share",
        action="store_true",
        help=(
            "exit 1 when Tether has no credit left in its share and the one-time grant for the "
            "cycle, or when the whole seat was read and is empty: take the CodeRabbit fallback"
        ),
    )
    parser.add_argument(
        "--kind",
        type=int,
        metavar="PR",
        help="print whether pull request PR is 'code' (Greptile) or 'docs/test-only' (Codex alone)",
    )
    parser.add_argument(
        "--tier",
        type=int,
        metavar="PR",
        help=(
            "print the tier pull request PR's Greptile gate review is asked at - lite, base or "
            "plus, never apex - with the reason and the comment that asks for it (ADR-0175)"
        ),
    )
    args = parser.parse_args()
    if args.tier is not None:
        return report_tier(args.tier)
    if args.kind is not None:
        try:
            files = _listed(
                TETHER, f"repos/{TETHER}/pulls/{args.kind}/files", f"#{args.kind} files"
            )
        except Unreadable as exc:
            print(f"error: cannot read the changed files - {exc}", file=sys.stderr)
            return EXIT_UNKNOWN
        names = [
            name
            for entry in files
            for name in (entry.get("filename"), entry.get("previous_filename"))
            if isinstance(name, str)
        ]
        print(pull_request_kind(names))
        return 0
    selected = tuple(repo for repo in REPOS if repo in (args.repo or REPOS))
    whole_seat = selected == REPOS
    if args.fail_over_budget and not whole_seat:
        print("error: --fail-over-budget needs the whole seat; drop --repo", file=sys.stderr)
        return EXIT_UNKNOWN
    if args.fail_over_share and TETHER not in selected:
        print(f"error: --fail-over-share needs {TETHER} among the repositories", file=sys.stderr)
        return EXIT_UNKNOWN
    # The maintainer's budget governs Tether's verdict once set (#1800). `--cycle` asks for a count
    # of a cycle and `--fail-over-budget` for the whole seat's, so neither reads it.
    if TETHER in selected and not args.cycle and not args.fail_over_budget:
        try:
            budget = read_budget(os.environ)
        except (Unreadable, ValueError) as exc:
            print(f"error: cannot read the Greptile budget - {exc}", file=sys.stderr)
            print("It is UNKNOWN, not unset. Fix it before spending a credit.", file=sys.stderr)
            return EXIT_UNKNOWN
        if budget is not None:
            return report_budget(budget, args.fail_over_share)
    month = args.cycle or _current_cycle(datetime.now(UTC))
    # Validated, because every comparison here is lexicographic on ISO-8601 text. A plausible typo
    # like `2026-8` sorts BELOW every real `2026-08-..` timestamp, so it would skip every PR and
    # report all 50 credits remaining - confidently, and in exactly the direction that gets a credit
    # spent that the seat does not have.
    # The shape is checked before the calendar, because `strptime` is LENIENT about zero-padding -
    # it happily parses "2026-8", which is the exact typo that breaks the comparisons.
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        print(f"error: --cycle must be a zero-padded YYYY-MM, not {month!r}", file=sys.stderr)
        return EXIT_UNKNOWN
    try:
        datetime.strptime(month, "%Y-%m")  # noqa: DTZ007 - a calendar month, not an instant
    except ValueError:
        print(f"error: --cycle is not a real calendar month: {month!r}", file=sys.stderr)
        return EXIT_UNKNOWN
    start, end = _cycle(month)

    per_repo: Counter[str] = Counter()
    prs: Counter[str] = Counter()
    detail: list[tuple[str, int, int, str]] = []
    try:
        for repo in selected:
            credits, seen, rows = _credits(repo, start, end)
            per_repo[repo] = credits
            prs[repo] = seen
            detail.extend((repo, number, count, when) for number, count, when in rows)
    except Unreadable as exc:
        # Fail closed. A partial count is worse than no count: it names a remaining balance that is
        # too high, on the number a worker consults before spending a metered credit.
        print(f"error: cannot count the seat - {exc}", file=sys.stderr)
        print(
            "The remaining balance is UNKNOWN, not the partial figure this run could reach. "
            "Re-run, or read Settings -> Usage, before spending a credit.",
            file=sys.stderr,
        )
        return EXIT_UNKNOWN

    # The grant: what was drawn on it in the cycles before this one, each read whole like this one -
    # the seat's credits above its 50 where the whole seat is read, Tether's above that cycle's
    # share where only Tether is (45 before 2026-12, the whole 50 from it on; ADR-0163). A past
    # cycle can read low (ADR-0099: a summary edited later counts in the later cycle), and the
    # dashboard settles it.
    granted = month >= GRANT_CYCLE and TETHER in selected
    used = sum(per_repo.values())
    grant_before = drawn = 0
    if granted:
        earlier: list[int] = []
        cycles: list[str] = []
        past = GRANT_CYCLE
        try:
            while past < month:
                counted = REPOS if whole_seat else (TETHER,)
                earlier.append(sum(_credits(repo, *_cycle(past))[0] for repo in counted))
                cycles.append(past)
                past = _next_month(past)
        except Unreadable as exc:
            print(f"error: cannot count the grant - {exc}", file=sys.stderr)
            print("The grant left is UNKNOWN. Re-run, or read Settings -> Usage.", file=sys.stderr)
            return EXIT_UNKNOWN
        if whole_seat:
            draws = grant_draws([*earlier, used], INCLUDED_CREDITS)
        else:
            draws = grant_draws([*earlier, per_repo[TETHER]], [share(c) for c in [*cycles, month]])
        grant_before = GRANT_CREDITS - sum(draws[:-1])
        drawn = draws[-1]
    tether_share = share(month)
    limit = tether_share + grant_before

    # The seat holds its included 50 and what is left of the grant (ADR-0142).
    left = INCLUDED_CREDITS + grant_before - used
    print(f"Greptile credits — seat {SEAT}, cycle {start} to {end} (exclusive)")
    if whole_seat and granted:
        print(
            f"  used {used} of {INCLUDED_CREDITS} included plus {grant_before} of the one-time "
            f"grant; {left} remaining"
        )
    elif whole_seat:
        print(f"  used {used} of {INCLUDED_CREDITS} included; {left} remaining")
    else:
        # No seat balance is printed from a partial count: it would read HIGH by exactly what the
        # unread repositories spent. The maintainer reconciles the seat in Settings -> Usage.
        print(f"  seat total NOT READ: counted {', '.join(selected)} only")
        if granted:
            slack = INCLUDED_CREDITS - tether_share
            past = f" past {slack}" if slack else ""
            print(
                "  the other repositories draw on the grant too once the seat's 50 are used, so"
                f"\n  the grant left below reads HIGH by what they spent{past}; Settings -> Usage"
                "\n  shows the seat's credits left, and the lower figure governs"
            )
    print()
    for repo in selected:
        note = ""
        if repo == TETHER:
            note = f"  (Tether share: {per_repo[repo]}/{tether_share})"
            if granted:
                note = (
                    f"  (Tether share: {per_repo[repo]}/{tether_share}; one-time grant: {drawn} "
                    f"used this cycle, {grant_before - drawn} of {GRANT_CREDITS} left; "
                    f"limit this cycle {limit})"
                )
        print(f"  {repo:<26} {per_repo[repo]:>2} credit(s) over {prs[repo]} PR(s){note}")

    if detail:
        print("\n  spent on:")
        for repo, number, count, when in sorted(detail, key=lambda row: row[3], reverse=True):
            plural = "s" if count != 1 else ""
            print(f"    {when}  {repo}#{number}  {count} credit{plural}")

    print(
        "\n  A proxy, not an invoice, and it can err BOTH ways: a TREX run that a rule started,"
        "\n  not a request, costs 3 credits that are not seen here, while a re-triggered review is"
        "\n  counted twice on the assumption - undocumented - that it bills twice. Reconcile"
        "\n  against Settings -> Usage before relying on the remaining figure."
    )
    if args.fail_over_budget and left <= 0:
        print("\nerror: the seat has no credits left this cycle", file=sys.stderr)
        return EXIT_OVER_BUDGET
    if args.fail_over_share and per_repo[TETHER] >= limit:
        print(f"\nerror: Tether has used its limit of {limit} this cycle", file=sys.stderr)
        return EXIT_OVER_BUDGET
    # The grant counts in `left`, so a seat whose included 50 are used still has the grant to
    # spend (Codex P2 on #1369).
    if args.fail_over_share and whole_seat and left <= 0:
        # Tether's share is a ceiling inside the seat, never a credit of its own: where the whole
        # seat was read and it is empty, nothing may be spent however little Tether used (Codex
        # P2 on #1036). A partial count cannot see this, which is why ADR-0099 has the maintainer
        # reconcile the seat.
        print("\nerror: the seat has no credits left this cycle", file=sys.stderr)
        return EXIT_OVER_BUDGET
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
