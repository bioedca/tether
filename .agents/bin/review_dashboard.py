#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 The Tether Authors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep one pinned issue current with the review queue and the metered review credits (#1681).

`review-dashboard.yml` runs this when a pull request is commented on or the merge queue runs, and
every 30 minutes as a fallback (#1695). It rewrites the body of one open issue titled
`Review dashboard`, found by the marker on the body's first line, and opens one (then tries to pin
it) when there is none. The body shows:

- the CodeRabbit queue in turn order, each pull request with its sprint project, and the pace,
  allowance and next slot, all read by `cr_next_free.py` itself, so the two never disagree;
- Tether's Greptile credits and its limit this cycle, and the seat's remaining where the whole seat
  can be read, as `greptile_usage.py` counts them, recounted once an hour;
- the CodeRabbit account's credit balances, from CodeRabbit's API (`CODERABBIT_API_KEY`), or
  the short code CodeRabbit gave for refusing them;
- the open sprint charters: open issues `bioedca` opened whose body carries `CHARTER_MARKER`.

Each source is read on its own. One that cannot be read shows `unreadable` and why on its own
line, and the rest still renders: an unknown is never shown as zero. The run fails only when the
issue itself cannot be written, and then records when, so the next run waits before it reads.

A run started by an event reads nothing until `MIN_INTERVAL` has passed since the last rewrite, so a
burst of events rewrites the issue at most once per interval; any run waits the same after a failed
write. It does not sleep on a runner to wait (#1910). Inside the interval it ends at once with
`deferred=true`, and the workflow's second job, `--after-wait`, starts after the wait timer of the
`review-dashboard-interval` environment, which GitHub holds with no runner. That job rewrites unless
a rewrite landed after the deferral, whose reads already came after the event. Both jobs share one
concurrency group that queues every run, so the last event of a burst is never dropped. Where the
timer is shorter than what is left (or not set), the second job sleeps the rest, as before #1910.
A finished `merge-queue` run that
joined, removed and merged nothing rewrites nothing: `--queue-moved` tells the workflow so before
its job can join the concurrency group, where it would replace a waiting run that had something to
show (#1697).

    <py> .agents/bin/review_dashboard.py --dry-run

prints the body and writes nothing. Stdlib only; GitHub is read and written through `gh api`, REST
except the one best-effort pin, which only GraphQL offers.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO = "bioedca/tether"
MAINTAINER = "bioedca"
TITLE = "Review dashboard"
MARKER = "<!-- tether-review-dashboard -->"
#: The second line of the body: when the reads behind it were done, to the second.
REWRITTEN = re.compile(r"<!-- rewritten (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) -->")
#: The events that start a run on a state change (#1695). Such a run reads nothing until this long
#: after the issue's `updated_at`, which GitHub sets when the last write lands, as REST reads it;
#: when that cannot be read it waits the whole interval. Every run, whatever started it, also
#: waits this long after a failed write (#1697).
EVENTS = ("issue_comment", "workflow_run")
MIN_INTERVAL = timedelta(minutes=10)
#: Where a failed write records its time, as `%Y-%m-%dT%H:%M:%SZ`. The workflow restores the file
#: from the Actions cache before a run and saves it after a failed write, so a failure is seen by
#: the next run even while the failed run is still reporting; unset, no failure is known.
FAILED_ENV = "TETHER_DASHBOARD_FAILED"
#: For `--after-wait`: the `rewritten` stamp the deferring run saw, `none` when it saw none, or
#: `unknown` when REST could not read the issue then.
SEEN_ENV = "TETHER_DASHBOARD_SEEN"
#: `true` on a run by hand that asked to hand off even outside the interval, to show the wait timer
#: at work (the workflow's `hand_off` input); any other run ignores it.
HAND_OFF_ENV = "TETHER_DASHBOARD_HAND_OFF"
#: The merge queue's state is its refs: `refs/merge-queue/pr-N` for each queued pull request and
#: `refs/merge-queue/pending/pr-N` while a merge or a removal is under way. A join creates one, and
#: a removal or a merge deletes it, so a `merge-queue` run that leaves them as the last rewrite read
#: them joined, removed and merged nothing (#1697). The body carries their digest on this line.
QUEUE_REFS = "refs/merge-queue/"
QUEUE_STATE = re.compile(r"<!-- merge-queue ([0-9a-f]{64}) -->")
#: A charter issue carries this line in its body, and only `MAINTAINER`'s issues count.
CHARTER_MARKER = "<!-- tether-sprint-charter -->"
CHARTER_LINE = re.compile(rf"^[ \t]*{re.escape(CHARTER_MARKER)}[ \t]*\r?$", re.M)
BOT = "github-actions[bot]"
BIN = Path(__file__).resolve().parent
#: CodeRabbit's "Read permitted credit balances" (Context7 /websites/coderabbit_ai, 2026-12-03):
#: `prepaid` and `legacyCli`, each `state` `available` with its figures, or `unavailable` with a
#: `reason`, which is unknown, not zero. Only numeric fields are shown: the issue is public, and a
#: string field the API adds later is not published unread.
CREDITS_URL = "https://api.coderabbit.ai/v1/credits"
CREDIT_KINDS = (("prepaid", "prepaid"), ("legacyCli", "legacy CLI"))
#: Why CodeRabbit refused: `error.code` of an error body (`NOT_ADMIN`, `FORBIDDEN`) or the `reason`
#: of an `unavailable` section (`forbidden`, `not_supported`). Only a value matching this is shown;
#: any other text from the answer is dropped, never published.
REASON = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
#: The Greptile count reads two API calls for each pull request Greptile touched this cycle, so it
#: is recounted once an hour and carried between; the token's budget is shared with every workflow.
GREPTILE_EVERY = timedelta(minutes=55)
GREPTILE_SECTION = re.compile(r"<!-- greptile:start -->\n(.*?)<!-- greptile:end -->", re.S)
GREPTILE_AT = re.compile(r"<!-- greptile-counted (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) -->")
#: A pull request that holds a Greptile credit has a review or a summary comment by the bot, or a
#: comment asking it for a run, so the seat's search is narrowed to the union of these; every
#: other pull request it lists would cost two calls and count zero.
GREPTILE_NARROW = ("involves:greptile-apps[bot]", "mentions:greptileai")
QUEUE_LINE = re.compile(r"^queue (\d+)\s+(P )?#(\d+) \(joined (\d\d:\d\dZ)\) (.*?)(?:  <- you)?$")
#: The lines of `cr_next_free.py` shown beside the queue, by their first word.
QUEUE_NOTES = ("pace", "slot opens", "running", "in review", "served", "stale", "parked")
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+#(\d+)\b", re.I)


class Unreadable(RuntimeError):
    """A source could not be read: shown as unreadable, never as an empty or zero value."""


def gh(*args: str, payload: dict | None = None) -> object:
    data = json.dumps(payload) if payload is not None else None
    try:
        done = subprocess.run(  # noqa: S603 - fixed executable
            ["gh", "api", *args, *(["--input", "-"] if data else [])],
            input=data,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unreadable(f"cannot run gh ({type(exc).__name__})") from exc
    if done.returncode != 0:
        raise Unreadable((done.stderr.strip().splitlines() or ["gh failed"])[-1])
    try:
        return json.loads(done.stdout or "null")
    except json.JSONDecodeError as exc:
        raise Unreadable("gh returned output that is not JSON") from exc


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"tether_{name}", BIN / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_queue() -> dict:
    """`cr_next_free.py`'s own answer for anyone: exit 0 or 1 is read, 2 is unknown."""
    try:
        done = subprocess.run(  # noqa: S603 - this interpreter, a script in this directory
            [sys.executable, str(BIN / "cr_next_free.py")],
            capture_output=True,
            text=True,
            timeout=900,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"unreadable": f"cr_next_free.py did not finish ({type(exc).__name__})"}
    lines = done.stdout.splitlines()
    if done.returncode not in (0, 1):
        why = [line for line in lines if line.startswith("unknown:")] or [f"exit {done.returncode}"]
        return {"unreadable": why[-1]}
    return {"lines": lines}


def read_queue_state() -> str | None:
    """A digest of the merge queue's refs, or None when they cannot be read, which never matches."""
    try:
        refs = gh(f"repos/{REPO}/git/matching-refs/merge-queue")
        if not isinstance(refs, list):
            return None
        lines = sorted(
            f"{ref['ref']} {ref['object']['sha']}"
            for ref in refs
            if ref["ref"].startswith(QUEUE_REFS)
        )
    except (Unreadable, KeyError, TypeError, AttributeError):
        return None
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def queue_unchanged(issue: dict | None) -> bool:
    """Whether the merge queue's refs are as the last rewrite read them; unknown is changed."""
    stored = QUEUE_STATE.search((issue or {}).get("body") or "")
    return bool(stored) and stored.group(1) == read_queue_state()


def queued_numbers(queue: dict) -> list[int]:
    found = (QUEUE_LINE.match(line) for line in queue.get("lines", []))
    return [int(match.group(3)) for match in found if match]


def read_pull_bodies(numbers: list[int]) -> dict[int, str | None]:
    """Each queued pull request's body; None where it could not be read."""
    bodies: dict[int, str | None] = {}
    for number in numbers:
        try:
            pull = gh(f"repos/{REPO}/pulls/{number}")
            bodies[number] = (pull.get("body") or "") if isinstance(pull, dict) else None
        except Unreadable:
            bodies[number] = None
    return bodies


def read_charters() -> dict:
    """The open charter issues, oldest first."""
    found: list[dict] = []
    try:
        for page in range(1, 11):
            items = gh(
                "-X", "GET", f"repos/{REPO}/issues", "-f", "state=open", "-f",
                f"creator={MAINTAINER}", "-f", "per_page=100", "-f", f"page={page}",
            )  # fmt: skip
            if not isinstance(items, list):
                raise Unreadable("the issue list is not a list")
            found += [
                {"number": it["number"], "title": it.get("title") or "", "body": it["body"]}
                for it in items
                if isinstance(it, dict) and "pull_request" not in it
                if CHARTER_LINE.search(it.get("body") or "")
            ]
            if len(items) < 100:
                return {"charters": sorted(found, key=lambda it: it["number"])}
        raise Unreadable("more than 1000 open issues")
    except (Unreadable, KeyError, TypeError) as exc:
        return {"unreadable": f"the open issues could not be listed ({exc})"}


def narrowed(original):
    """`greptile_usage._gh`, with the seat's pull-request search narrowed to `GREPTILE_NARROW`.

    Page 1 answers the union of the narrowed searches, every page of each, and later pages answer
    nothing, so the caller's own paging ends. Every other call passes through unchanged.
    """

    def gh_call(*args: str) -> object:
        if "search/issues" not in args:
            return original(*args)
        fields = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-f")
        if "is:pr" not in fields.get("q", "").split():
            return original(*args)  # not the seat's search: the budget's dashboard lookup (#1800)
        if fields.get("page", "1") != "1":
            return {"total_count": 0, "incomplete_results": False, "items": []}
        merged: dict[int, dict] = {}
        incomplete = False
        for extra in GREPTILE_NARROW:
            for page in range(1, 11):
                result = original(
                    "api", "-X", "GET", "search/issues", "-f", f"q={fields['q']} {extra}",
                    "-f", "per_page=100", "-f", f"page={page}",
                )  # fmt: skip
                if not isinstance(result, dict) or not isinstance(result.get("items"), list):
                    return result  # the caller reports it as unreadable
                incomplete |= bool(result.get("incomplete_results"))
                merged.update((item.get("number"), item) for item in result["items"])
                if len(result["items"]) < 100:
                    break
            else:
                incomplete = True
        items = sorted(merged.values(), key=lambda item: item.get("updated_at") or "")
        return {"total_count": len(items), "incomplete_results": incomplete, "items": items}

    return gh_call


def read_greptile(previous: str | None, now: datetime) -> dict:
    """`greptile_usage.py`'s summary: the whole seat, or Tether alone if the seat is unreadable."""
    counted = GREPTILE_AT.search(previous or "")
    if counted and now - datetime.fromisoformat(counted.group(1)) < GREPTILE_EVERY:
        return {"carried": previous}
    usage = _sibling("greptile_usage")
    usage._gh = narrowed(usage._gh)
    why = "no count was attempted"
    for extra in ([], ["--repo", usage.TETHER]):
        out, err = io.StringIO(), io.StringIO()
        argv, sys.argv = sys.argv, ["greptile_usage.py", *extra]
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = usage.main()
        except Exception as exc:  # noqa: BLE001 - any failure of the count is an unknown count
            code, why = 2, f"the count stopped ({type(exc).__name__})"
        finally:
            sys.argv = argv
        if code in (0, 1):
            return {"lines": greptile_summary(out.getvalue()), "at": now}
        errors = [line for line in err.getvalue().splitlines() if line.startswith("error:")]
        why = errors[0] if errors else why
    return {"unreadable": why}


def read_budget_copy(environ) -> str | None:
    """The copy line of the maintainer's Greptile budget, for sessions that cannot read it (#1800).

    `review-dashboard.yml` passes the repository variables as the environment variables, defined
    even when empty, so their absence means a run outside the workflow and no line is written: a
    copy of nothing would read as "no budget". A value that does not parse is copied as invalid,
    which every reader treats as unknown.
    """
    usage = _sibling("greptile_usage")
    if not any(name in environ for name in usage.BUDGET_ENV):
        return None
    try:
        budget = usage.parse_budget(*(environ.get(name) for name in usage.BUDGET_ENV), "")
    except ValueError:
        return usage.budget_copy_line("invalid")
    return usage.budget_copy_line(budget)


def greptile_summary(output: str) -> list[str]:
    """The counts, without the per-PR list and the closing caveat."""
    kept = []
    for line in output.splitlines():
        if line.strip().startswith(("spent on:", "A proxy")):
            break
        if line.strip():
            kept.append(line.rstrip())
    return kept


def read_credits(key: str | None) -> dict:
    if not key:
        return {"unreadable": "the CODERABBIT_API_KEY secret is not set"}
    request = urllib.request.Request(  # noqa: S310 - a fixed https URL
        CREDITS_URL,
        headers={
            "x-coderabbitai-api-key": key,
            "Accept": "application/json",
            "User-Agent": "tether-review-dashboard",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310
            data = json.load(answer)
    except urllib.error.HTTPError as exc:
        code = refusal_code(exc)
        why = f"CodeRabbit answered HTTP {exc.code}"
        return {"unreadable": f"{why}, code {code}" if code else why}
    except (OSError, ValueError) as exc:
        return {"unreadable": f"CodeRabbit could not be read ({type(exc).__name__})"}
    if not isinstance(data, dict):
        return {"unreadable": "CodeRabbit's answer is not an object"}
    return {"balances": data}


def short_code(value: object) -> str | None:
    """`value` when it is a short code `REASON` admits, else None."""
    return value if isinstance(value, str) and REASON.fullmatch(value) else None


def refusal_code(exc: urllib.error.HTTPError) -> str | None:
    """The `error.code` of CodeRabbit's error body, when it carries a short one."""
    try:
        data = json.loads(exc.read(4096) or b"null")
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return None
    error = data.get("error") if isinstance(data, dict) else None
    return short_code(error.get("code")) if isinstance(error, dict) else None


def _text(value: str) -> str:
    """Text from elsewhere, made inert: no mention fires, no HTML or marker survives."""
    return " ".join(value.split()).replace("@", "@\u200b").replace("<", "&lt;").replace("`", "'")


def charter_refs(charter: dict) -> set[int]:
    refs = {int(n) for n in re.findall(r"(?<![\w/])#(\d+)\b", charter.get("body") or "")}
    return refs - {charter["number"]}


def project_of(body: str | None, charters: dict) -> str:
    if body is None:
        return "unreadable (the pull request could not be read)"
    if "charters" not in charters:
        return "unreadable (the charters could not be listed)"
    closes = {int(number) for number in CLOSES.findall(body)}
    named = [
        f"#{c['number']} {_text(c['title'])}"
        for c in charters["charters"]
        if closes & charter_refs(c)
    ]
    return "; ".join(named) or "no open charter"


def render(inputs: dict) -> str:
    """The issue body, from recorded inputs alone: what the tests drive."""
    now: datetime = inputs["now"]
    queue, charters = inputs["queue"], inputs["charters"]
    run = f" ([run]({inputs['run_url']}))" if inputs.get("run_url") else ""
    out = [
        MARKER,
        f"<!-- rewritten {now:%Y-%m-%dT%H:%M:%SZ} -->",
        *([f"<!-- merge-queue {inputs['queue_state']} -->"] if inputs.get("queue_state") else []),
        *([inputs["budget_copy"]] if inputs.get("budget_copy") else []),
        f"Rewritten by `review-dashboard.yml`{run} after a pull request comment or a merge-queue "
        f"run that changed the queue (at most once every {MIN_INTERVAL.seconds // 60} minutes) "
        "and on a 30-minute schedule that GitHub often starts late; last at "
        f"{now:%Y-%m-%d %H:%M}Z. Edits here are overwritten. A line that says unreadable is "
        "unknown, never zero.",
        "",
        "## CodeRabbit queue",
        "",
    ]
    if "unreadable" in queue:
        out.append(f"Unreadable: {_text(queue['unreadable'])}")
    else:
        turns, notes = [], []
        for line in queue["lines"]:
            match = QUEUE_LINE.match(line)
            if match:
                place, ranked, number, joined, title = match.groups()
                project = project_of(inputs["pulls"].get(int(number)), charters)
                turns.append(
                    f"{place}. #{number}{' (priority)' if ranked else ''}, joined {joined}: "
                    f"{_text(title)}. Project: {project}"
                )
            elif line.startswith(QUEUE_NOTES):
                notes.append(f"- {_text(line)}")
        out += [*(turns or ["The queue is empty."]), "", *notes]
    out += ["", "## Greptile", "", "<!-- greptile:start -->"]
    greptile = inputs["greptile"]
    if "carried" in greptile:
        out.append(greptile["carried"].rstrip("\n"))
    elif "unreadable" in greptile:
        out.append(f"Unreadable: {_text(greptile['unreadable'])}")
    else:
        at: datetime = greptile["at"]
        out += [
            f"<!-- greptile-counted {at:%Y-%m-%dT%H:%M:%SZ} -->",
            f"Counted at {at:%H:%M}Z by `greptile_usage.py`, once an hour.",
            "",
            "```text",
            *(line.replace("`", "'") for line in greptile["lines"]),
            "```",
        ]
    out += ["<!-- greptile:end -->", "", "## CodeRabbit credits", ""]
    credits = inputs["credits"]
    for key, label in CREDIT_KINDS:
        if "unreadable" in credits:
            out.append(f"- {label}: unreadable ({_text(credits['unreadable'])})")
            continue
        balance = credits["balances"].get(key)
        if isinstance(balance, dict) and balance.get("state") == "available":
            figures = [
                f"{name} {value}"
                for name, value in sorted(balance.items())
                if isinstance(value, (int, float)) and not isinstance(value, bool)
            ]
            out.append(f"- {label}: {_text(', '.join(figures) or 'available, with no figures')}")
        elif isinstance(balance, dict) and balance.get("state") == "unavailable":
            reason = short_code(balance.get("reason")) or "CodeRabbit gave no short reason"
            out.append(f"- {label}: unreadable ({reason})")
        else:
            out.append(f"- {label}: unreadable (not in CodeRabbit's answer)")
    out += ["", "## Open sprint charters", ""]
    if "unreadable" in charters:
        out.append(f"Unreadable: {_text(charters['unreadable'])}")
    for charter in charters.get("charters", []):
        issues = ", ".join(f"#{n}" for n in sorted(charter_refs(charter))) or "none listed"
        out.append(f"- #{charter['number']} {_text(charter['title'])}. Issues: {issues}")
    if charters.get("charters") == []:
        out.append("None open.")
    return "\n".join(out) + "\n"


def find_issue() -> dict | None:
    """The oldest open dashboard issue this workflow wrote, or None."""
    query = f'repo:{REPO} is:issue is:open in:title "{TITLE}" author:app/github-actions'
    result = gh("-X", "GET", "search/issues", "-f", f"q={query}", "-f", "per_page=100")
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        raise Unreadable("the issue search did not answer a result page")
    mine = [
        item
        for item in result["items"]
        if isinstance(item, dict)
        and item.get("title") == TITLE
        and (item.get("user") or {}).get("login") == BOT
        and (item.get("body") or "").startswith(MARKER)
    ]
    return min(mine, key=lambda item: item["number"]) if mine else None


def publish(issue: dict | None, body: str) -> str:
    if issue:
        gh("-X", "PATCH", f"repos/{REPO}/issues/{issue['number']}", payload={"body": body})
        return f"rewrote #{issue['number']}"
    made = gh("-X", "POST", f"repos/{REPO}/issues", payload={"title": TITLE, "body": body})
    try:  # pinning is best effort: a maintainer can pin it by hand
        gh(
            "graphql", "-f", "query=mutation($id: ID!) { pinIssue(input: {issueId: $id}) "
            "{ issue { number } } }", "-f", f"id={made['node_id']}",
        )  # fmt: skip
    except Unreadable as exc:
        print(f"warning: #{made['number']} was opened but not pinned ({exc})", file=sys.stderr)
    return f"opened #{made['number']}"


def wait_for_interval(
    issue: dict | None, now: datetime, failed: datetime | None = None
) -> timedelta:
    """How long a run waits before it reads, so bursts coalesce (#1695) and a failed write is not
    followed by every read at once (#1697). A run started by an event waits out the interval from
    the last write that landed; any run waits it out from the last failed write."""
    left = timedelta(0)
    if failed is not None:
        left = failed + timedelta(seconds=1) + MIN_INTERVAL - now
    if os.environ.get("GITHUB_EVENT_NAME") in EVENTS and issue:
        try:
            landed = datetime.fromisoformat(issue["updated_at"].replace("Z", "+00:00"))
        except (KeyError, AttributeError, ValueError):
            return MIN_INTERVAL  # when the last write landed is unknown: wait the whole interval
        left = max(left, landed + timedelta(seconds=1) + MIN_INTERVAL - now)  # whole seconds
    return min(max(left, timedelta(0)), MIN_INTERVAL)


def last_failure(path: str | None) -> datetime | None:
    """When the last write failed, from `FAILED_ENV`'s file; None when no failure is recorded.

    A record that cannot be read is a failure now, so the run waits rather than reads."""
    if not path or not Path(path).is_file():
        return None
    try:
        text = Path(path).read_text("utf-8").strip()
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except (OSError, ValueError):
        return datetime.now(UTC).replace(microsecond=0)


def record_failure(path: str | None, now: datetime) -> None:
    if not path:
        return
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(f"{now:%Y-%m-%dT%H:%M:%SZ}\n", "utf-8")
    except OSError as exc:
        print(f"warning: the failed write could not be recorded ({exc})", file=sys.stderr)


def stamp(issue: dict | None) -> str:
    """The issue's `rewritten` stamp, which only this script's own writes change; `none` without."""
    found = REWRITTEN.search((issue or {}).get("body") or "")
    return found.group(1) if found else "none"


#: A stamp that was not read by REST: a search result can lag the last write, so it proves nothing.
UNKNOWN = "unknown"


def read(issue: dict | None) -> str:
    """`stamp(issue)` where REST read the issue (`fresh` keeps `updated_at` only then), else
    `UNKNOWN`, so a lagging search result is never taken for a rewrite since the hand-off."""
    return stamp(issue) if issue and "updated_at" in issue else UNKNOWN


def set_output(name: str, value: str) -> None:
    """A step output for the workflow (`GITHUB_OUTPUT`); nothing outside a workflow."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(f"{name}={value}\n")


def fresh(issue: dict | None) -> dict | None:
    """The issue as REST reads it now. A search result's body and `updated_at` can lag the last
    write, so when REST cannot be read the result loses its `updated_at` and the run waits."""
    if not issue:
        return issue
    try:
        current = gh(f"repos/{REPO}/issues/{issue['number']}")
    except Unreadable:
        current = None
    if isinstance(current, dict) and current.get("number") == issue.get("number"):
        return current
    return {key: value for key, value in issue.items() if key != "updated_at"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the body; write nothing")
    parser.add_argument(
        "--queue-moved",
        action="store_true",
        help="print moved=false when the merge queue's refs are as the last rewrite read them, "
        "else moved=true; write nothing",
    )
    parser.add_argument(
        "--after-wait",
        action="store_true",
        help="the run after the environment's wait timer: rewrite unless a rewrite landed since "
        f"the deferral whose stamp {SEEN_ENV} names; sleep any part of the interval still left",
    )
    args = parser.parse_args(argv)
    if args.queue_moved:
        try:
            issue = fresh(find_issue())
        except Unreadable:
            issue = None
        print(f"moved={'false' if queue_unchanged(issue) else 'true'}")
        return 0
    now = datetime.now(UTC).replace(microsecond=0)
    try:
        issue = find_issue()
    except Unreadable as exc:
        if not args.dry_run:
            print(f"error: the dashboard issue could not be found ({exc})", file=sys.stderr)
            return 2
        issue = None
    failed_path = os.environ.get(FAILED_ENV)
    if not args.dry_run:
        failed = last_failure(failed_path)
        issue = fresh(issue)
        seen = os.environ.get(SEEN_ENV)
        current = read(issue)
        if args.after_wait and UNKNOWN not in (seen, current) and seen and current != seen:
            # A rewrite landed after the deferral, and its reads came after it: already shown.
            print(f"a rewrite landed since the deferral ({seen} to {current}): nothing to do")
            return 0
        wait = wait_for_interval(issue, now, failed)
        asked = (
            os.environ.get(HAND_OFF_ENV) == "true"
            and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
        )
        if (wait or asked) and not args.after_wait:
            set_output("deferred", "true")
            set_output("seen", read(issue))
            print(
                f"deferred: {int(wait.total_seconds())} s of the interval left; the wait timer runs"
            )
            return 0
        if wait:
            # The environment's wait timer is shorter than what is left, or not set.
            print(
                f"waiting {int(wait.total_seconds())} s: the wait timer did not cover the interval"
            )
            time.sleep(wait.total_seconds())
            try:
                issue = find_issue()
            except Unreadable as exc:
                print(f"error: the dashboard issue could not be found ({exc})", file=sys.stderr)
                return 2
    previous = GREPTILE_SECTION.search((issue or {}).get("body") or "")
    queue_state = read_queue_state()  # before the reads, so a later change rewrites again
    queue = read_queue()
    inputs = {
        "run_url": os.environ.get("RUN_URL"),
        "queue_state": queue_state,
        "queue": queue,
        "pulls": read_pull_bodies(queued_numbers(queue)),
        "charters": read_charters(),
        "greptile": read_greptile(previous.group(1) if previous else None, now),
        "credits": read_credits(os.environ.get("CODERABBIT_API_KEY")),
        "budget_copy": read_budget_copy(os.environ),
    }
    # Stamped when the reads are done, so the interval runs from the rewrite and not from the start
    # of a slow run (CodeRabbit on #1696).
    inputs["now"] = datetime.now(UTC).replace(microsecond=0)
    body = render(inputs)
    if args.dry_run:
        print(body, end="")
        return 0
    try:
        print(publish(issue, body))
    except (Unreadable, KeyError, TypeError) as exc:
        print(f"error: the dashboard issue could not be written ({exc})", file=sys.stderr)
        # `updated_at` still names the last write that landed, so the next run would read every
        # source again at once. The record makes it wait as it would have after a write (#1697),
        # with no runner held for it (#1910).
        # When it failed, not when the body was stamped: a slow failure counts from its end (Codex
        # on #1987).
        record_failure(failed_path, datetime.now(UTC).replace(microsecond=0))
        print("recorded the failure so the next run waits the interval", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
