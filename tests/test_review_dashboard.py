# SPDX-FileCopyrightText: 2026 The Tether Authors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The review dashboard (#1681), rendered from recorded inputs.

`.agents/bin/review_dashboard.py` rewrites one pinned issue with the CodeRabbit queue, Tether's
Greptile credits, CodeRabbit's pace, allowance and account credits, and the open sprint charters.
What is asserted is the body it writes from recorded inputs, that a source it cannot read shows as
unreadable without failing the rest, and that the narrowed Greptile search still reaches every pull
request that can carry a credit. Nothing here reaches GitHub or CodeRabbit.

Stdlib only, so it runs on the base 3-OS `test` matrix.
"""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
_BIN = _REPO / ".agents" / "bin"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"test_{name}", _BIN / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dash = _load("review_dashboard")
NOW = datetime(2026, 12, 3, 4, 7, 2, tzinfo=UTC)

#: `cr_next_free.py`'s answer for anyone, as it printed it on 2026-12-03 with two entries added.
QUEUE_OUT = """\
queue        refs/heads/review-queue/pr-<N> and refs/heads/review-slot/<window> on origin
now          2026-12-03 04:07Z
pace         one review each 60 minutes, from allowance 4/hour at 03:10Z (url); pace 1/hour
priority     1 pull request(s) go first, in the order of priority.md (marked P)
queue 1      P #1700 (joined 03:30Z) Add the @someone check <!-- tether-review-dashboard -->
queue 2      #1701 (joined 03:40Z) Fix the reader
running      a CodeRabbit review is in progress on #1699
slot opens   05:09Z, from review on #1699 started 04:09Z (estimate: one review each 60 minutes)
"""
CHARTERS = {
    "charters": [
        {
            "number": 1690,
            "title": "Sprint A1: imaging",
            "body": "<!-- tether-sprint-charter -->\nIssues: #1695, #1696 and see #1690.",
        }
    ]
}
GREPTILE_LINES = [
    "Greptile credits — seat bioedca, cycle 2026-11-17 to 2026-12-17 (exclusive)",
    "  used 94 of 50 included plus 50 of the one-time grant; 6 remaining",
    "  bioedca/tether             94 credit(s) over 94 PR(s)  (Tether share: 94/45)",
]


def _inputs(**overrides) -> dict:
    inputs = {
        "now": NOW,
        "run_url": "https://github.com/bioedca/tether/actions/runs/1",
        "queue": {"lines": QUEUE_OUT.splitlines()},
        "pulls": {1700: "Closes #1695.", 1701: "Fixes #1500."},
        "charters": CHARTERS,
        "greptile": {"lines": GREPTILE_LINES, "at": NOW},
        "credits": {
            "balances": {
                "prepaid": {"state": "available", "remaining": 12, "granted": 50, "org": "x@y"},
                "legacyCli": {"state": "unavailable", "reason": "not_available"},
            }
        },
    }
    inputs.update(overrides)
    return inputs


def test_the_body_shows_every_line_of_business_from_recorded_inputs() -> None:
    body = dash.render(_inputs())
    assert body.startswith(dash.MARKER + "\n")
    assert "last at 2026-12-03 04:07Z" in body and "actions/runs/1" in body
    # The queue in turn order, each with its project.
    first = "1. #1700 (priority), joined 03:30Z: Add the @​someone check &lt;!-- tether-"
    assert first in body
    assert "Project: #1690 Sprint A1: imaging" in body
    assert "2. #1701, joined 03:40Z: Fix the reader. Project: no open charter" in body
    assert body.index("#1700") < body.index("#1701")
    # CodeRabbit's pace, allowance and next slot, as the queue script read them.
    assert "- pace one review each 60 minutes, from allowance 4/hour at 03:10Z" in body
    assert "- slot opens 05:09Z" in body and "- running a CodeRabbit review" in body
    assert "now 2026" not in body and "priority 1" not in body
    # Greptile, with the time it was counted, inside the section the next run carries.
    assert "<!-- greptile-counted 2026-12-03T04:07:02Z -->" in body
    assert "used 94 of 50 included plus 50 of the one-time grant; 6 remaining" in body
    # CodeRabbit's credits, available and not.
    assert "- prepaid: granted 50, remaining 12\n" in body, "numbers only: the issue is public"
    assert "- legacy CLI: unreadable (not_available)" in body
    # The open charters and their issues.
    assert "- #1690 Sprint A1: imaging. Issues: #1695, #1696" in body
    # Nothing copied in can mention anyone or forge the marker.
    assert body.count(dash.MARKER) == 1
    assert "@someone" not in body


def test_each_unreadable_source_says_so_and_the_rest_still_renders() -> None:
    body = dash.render(
        _inputs(
            queue={"unreadable": "unknown: could not read GitHub (403)"},
            greptile={"unreadable": "error: cannot count the seat - rate limited"},
            credits={"unreadable": "the CODERABBIT_API_KEY secret is not set"},
            charters={"unreadable": "the open issues could not be listed (502)"},
        )
    )
    assert "Unreadable: unknown: could not read GitHub (403)" in body
    assert "Unreadable: error: cannot count the seat - rate limited" in body
    assert "- prepaid: unreadable (the CODERABBIT_API_KEY secret is not set)" in body
    assert "- legacy CLI: unreadable (the CODERABBIT_API_KEY secret is not set)" in body
    assert "Unreadable: the open issues could not be listed (502)" in body
    assert "None open." not in body


def test_only_a_marker_on_a_line_of_its_own_makes_a_charter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issues = [
        {"number": 1, "title": "a", "body": f"intro\n  {dash.CHARTER_MARKER}\n#5"},
        {"number": 2, "title": "b", "body": f"Should charters carry {dash.CHARTER_MARKER}? #6"},
        {"number": 3, "title": "c", "body": dash.CHARTER_MARKER, "pull_request": {}},
        # The web form saves CRLF (Codex P2 on #1690).
        {"number": 4, "title": "d", "body": f"Intro\r\n{dash.CHARTER_MARKER}\r\nIssues: #123"},
    ]
    monkeypatch.setattr(dash, "gh", lambda *a, **k: issues)
    assert [c["number"] for c in dash.read_charters()["charters"]] == [1, 4]


def test_a_project_that_cannot_be_read_is_unreadable_not_none() -> None:
    body = dash.render(
        _inputs(pulls={1700: None, 1701: "Closes #1."}, charters={"unreadable": "x"})
    )
    assert "Project: unreadable (the pull request could not be read)" in body
    assert "Project: unreadable (the charters could not be listed)" in body


def test_an_answer_with_a_section_missing_is_unreadable_on_that_line() -> None:
    body = dash.render(_inputs(credits={"balances": {"prepaid": {"state": "available"}}}))
    assert "- prepaid: available, with no figures" in body
    assert "- legacy CLI: unreadable (not in CodeRabbit's answer)" in body


def test_a_missing_secret_is_named_and_nothing_is_sent() -> None:
    assert dash.read_credits(None) == {"unreadable": "the CODERABBIT_API_KEY secret is not set"}
    assert dash.read_credits("") == {"unreadable": "the CODERABBIT_API_KEY secret is not set"}


def test_a_refused_credit_read_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request, timeout):
        assert request.get_header("X-coderabbitai-api-key") == "k"
        raise urllib.error.HTTPError(dash.CREDITS_URL, 401, "no", {}, None)

    monkeypatch.setattr(dash.urllib.request, "urlopen", refuse)
    assert dash.read_credits("k") == {"unreadable": "CodeRabbit answered HTTP 401"}


@pytest.mark.parametrize(
    ("body", "shown"),
    [
        # CodeRabbit's documented error body (Context7 /websites/coderabbit_ai, 2026-12-04).
        (
            {"error": {"code": "NOT_ADMIN", "message": "Only administrators can"}},
            ", code NOT_ADMIN",
        ),
        ({"error": {"code": "FORBIDDEN", "message": "no"}}, ", code FORBIDDEN"),
        # Anything but a short code is dropped, never published.
        ({"error": {"code": "<img src=x> @someone", "message": "m"}}, ""),
        ({"error": {"code": "A" * 41}}, ""),
        ({"error": "NOT_ADMIN"}, ""),
        ({"message": "forbidden"}, ""),
        (None, ""),
    ],
)
def test_a_403_shows_coderabbits_code_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch, body: object, shown: str
) -> None:
    raw = b"not json" if body is None else json.dumps(body).encode()

    def refuse(request, timeout):
        raise urllib.error.HTTPError(dash.CREDITS_URL, 403, "no", {}, io.BytesIO(raw))

    monkeypatch.setattr(dash.urllib.request, "urlopen", refuse)
    assert dash.read_credits("k") == {"unreadable": f"CodeRabbit answered HTTP 403{shown}"}


def test_a_403_whose_body_cannot_be_read_keeps_the_status(monkeypatch: pytest.MonkeyPatch) -> None:
    class Truncated(io.BytesIO):
        def read(self, *args):
            raise dash.http.client.IncompleteRead(b"{")

    def refuse(request, timeout):
        raise urllib.error.HTTPError(dash.CREDITS_URL, 403, "no", {}, Truncated())

    monkeypatch.setattr(dash.urllib.request, "urlopen", refuse)
    assert dash.read_credits("k") == {"unreadable": "CodeRabbit answered HTTP 403"}


def test_an_unavailable_section_shows_its_reason_only_when_it_is_a_short_code() -> None:
    balances = {
        "prepaid": {"state": "unavailable", "reason": "forbidden"},
        "legacyCli": {"state": "unavailable", "reason": "ask <b>@admin</b> for access"},
    }
    body = dash.render(_inputs(credits={"balances": balances}))
    assert "- prepaid: unreadable (forbidden)\n" in body
    assert "- legacy CLI: unreadable (CodeRabbit gave no short reason)\n" in body
    assert "admin" not in body


def test_a_queue_script_that_cannot_read_github_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done = subprocess.CompletedProcess([], 2, stdout="queue x\nunknown: could not read GitHub\n")
    monkeypatch.setattr(dash.subprocess, "run", lambda *a, **k: done)
    assert dash.read_queue() == {"unreadable": "unknown: could not read GitHub"}
    waiting = subprocess.CompletedProcess([], 1, stdout=QUEUE_OUT)
    monkeypatch.setattr(dash.subprocess, "run", lambda *a, **k: waiting)
    assert dash.queued_numbers(dash.read_queue()) == [1700, 1701]


def _search_stub(pages: dict[str, list[list[dict]]], seen: list[tuple[str, ...]]):
    def original(*args: str) -> object:
        seen.append(args)
        if "search/issues" not in args:
            return ["passed through"]
        fields = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "-f")
        extra = next(key for key in pages if fields["q"].endswith(key))
        batches = pages[extra]
        page = int(fields["page"])
        items = batches[page - 1] if page <= len(batches) else []
        return {"total_count": 999, "incomplete_results": False, "items": items}

    return original


def _pr(number: int, updated: str) -> dict:
    return {"number": number, "updated_at": updated, "user": {"login": "bioedca"}}


def test_the_greptile_search_is_the_union_of_the_narrowed_searches() -> None:
    involved = [[_pr(n, f"2026-11-{18 + n % 10}T00:00:00Z") for n in range(100)], [_pr(100, "x")]]
    mentioned = [[_pr(5, "2026-11-23T00:00:00Z"), _pr(200, "2026-11-17T00:00:00Z")]]
    seen: list[tuple[str, ...]] = []
    gh_call = dash.narrowed(
        _search_stub(dict(zip(dash.GREPTILE_NARROW, [involved, mentioned], strict=True)), seen)
    )
    base = ("api", "-X", "GET", "search/issues", "-f", "q=repo:r is:pr", "-f", "per_page=100")
    first = gh_call(*base, "-f", "page=1")
    numbers = [item["number"] for item in first["items"]]
    assert sorted(numbers) == [*range(101), 200] and len(numbers) == len(set(numbers))
    assert first["total_count"] == 102 and first["incomplete_results"] is False
    assert numbers[0] == 200, "oldest update first, as the caller asked"
    assert gh_call(*base, "-f", "page=2")["items"] == []
    assert gh_call("api", "--paginate", "repos/r/pulls/1/reviews") == ["passed through"]


def test_greptile_usage_still_routes_its_search_through_the_narrowed_call() -> None:
    usage = _load("greptile_usage")
    seen: list[tuple[str, ...]] = []
    pages = {extra: [[_pr(7, "2026-11-20T00:00:00Z")]] for extra in dash.GREPTILE_NARROW}
    usage._gh = dash.narrowed(_search_stub(pages, seen))
    found = usage._pull_requests("bioedca/tether", "2026-11-17")
    assert [pull["number"] for pull in found] == [7]
    queries = [arg for args in seen for arg in args if arg.startswith("q=")]
    assert all(any(q.endswith(extra) for extra in dash.GREPTILE_NARROW) for q in queries)
    assert len(queries) == len(dash.GREPTILE_NARROW)


def test_a_count_from_this_hour_is_carried_and_an_older_one_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    section = dash.render(_inputs()).split("<!-- greptile:start -->\n")[1]
    section = section.split("<!-- greptile:end -->")[0]
    later = datetime(2026, 12, 3, 4, 37, tzinfo=UTC)
    assert dash.read_greptile(section, later) == {"carried": section}
    assert dash.GREPTILE_SECTION.search(dash.render(_inputs(greptile={"carried": section})))

    class Usage:
        TETHER = "bioedca/tether"
        _gh = staticmethod(lambda *a: None)

        @staticmethod
        def main() -> int:
            print("Greptile credits — Tether\n\n  spent on:\n    2026-12-03  #1  1 credit")
            return 1

    monkeypatch.setattr(dash, "_sibling", lambda name: Usage)
    stale = datetime(2026, 12, 3, 5, 7, tzinfo=UTC)
    assert dash.read_greptile(section, stale) == {
        "lines": ["Greptile credits — Tether"],
        "at": stale,
    }


def test_publish_rewrites_the_issue_or_opens_and_pins_one(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []

    def gh(*args, payload=None):
        calls.append((args, payload))
        if args[0] == "graphql":
            raise dash.Unreadable("Resource not accessible by integration")
        return {"number": 9, "node_id": "I_1"}

    monkeypatch.setattr(dash, "gh", gh)
    assert dash.publish({"number": 4}, "body") == "rewrote #4"
    assert calls == [(("-X", "PATCH", "repos/bioedca/tether/issues/4"), {"body": "body"})]
    calls.clear()
    assert dash.publish(None, "body") == "opened #9"
    assert calls[0][1] == {"title": "Review dashboard", "body": "body"}
    assert calls[1][0][0] == "graphql" and "id=I_1" in calls[1][0]


def test_only_the_bot_issue_with_the_marker_is_the_dashboard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = {"login": "github-actions[bot]"}
    items = [
        {"number": 3, "title": "Review dashboard", "user": {"login": "x"}, "body": dash.MARKER},
        {"number": 5, "title": "Review dashboard", "user": bot, "body": "no marker"},
        {"number": 8, "title": "Review dashboard", "user": bot, "body": dash.MARKER + "\n"},
        {"number": 6, "title": "Review dashboard", "user": bot, "body": dash.MARKER},
    ]
    monkeypatch.setattr(dash, "gh", lambda *a, **k: {"items": items})
    assert dash.find_issue()["number"] == 6


def test_the_workflow_runs_on_state_changes_with_the_schedule_kept() -> None:
    workflow = yaml.safe_load((_REPO / ".github/workflows/review-dashboard.yml").read_text("utf-8"))
    # `on:` reads as True under YAML 1.1.
    assert workflow[True] == {
        "schedule": [{"cron": "7,37 * * * *"}],
        "workflow_dispatch": None,
        "issue_comment": {"types": ["created"]},
        "workflow_run": {"workflows": ["merge-queue"], "types": ["completed"]},
    }, "no trigger that runs pull-request code: no pull_request*, no push to a queue ref"
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["review-dashboard"]
    assert job["permissions"] == {
        "contents": "read",
        "issues": "write",
        "pull-requests": "read",
        "checks": "read",
    }
    assert "github.event.issue.pull_request" in job["if"]
    assert job["concurrency"] == {"group": "review-dashboard", "cancel-in-progress": False}
    assert "concurrency" not in workflow, "a skipped run must not replace a waiting one"
    (checkout,) = [s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout")]
    assert checkout["with"] == {"persist-credentials": False}, "main's code, never a PR ref"
    (step,) = [s for s in job["steps"] if s.get("run")]
    assert step["run"] == "python .agents/bin/review_dashboard.py"
    assert step["env"]["CODERABBIT_API_KEY"] == "${{ secrets.CODERABBIT_API_KEY }}"
    longest_wait = dash.MIN_INTERVAL + dash.WRITE_SLACK
    assert job["timeout-minutes"] * 60 > longest_wait.total_seconds() + 15 * 60


def test_a_run_started_by_an_event_waits_out_the_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issue = {"body": dash.render(_inputs())}
    assert dash.REWRITTEN.search(issue["body"]).group(1) == "2026-12-03T04:07:02Z"
    later = NOW + timedelta(minutes=3)
    # The interval, plus the longest a write can take after its stamp (CodeRabbit on #1696).
    full = dash.MIN_INTERVAL + dash.WRITE_SLACK
    for event in dash.EVENTS:
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        assert dash.wait_for_interval(issue, later) == full - timedelta(minutes=3)
        assert dash.wait_for_interval(issue, NOW + full) == timedelta(0)
        assert dash.wait_for_interval(None, later) == timedelta(0)
        # A clock behind the last rewrite never waits longer than the full interval.
        assert dash.wait_for_interval(issue, NOW - timedelta(hours=1)) == full
    for event in ("schedule", "workflow_dispatch"):
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        assert dash.wait_for_interval(issue, later) == timedelta(0)
    monkeypatch.delenv("GITHUB_EVENT_NAME")
    assert dash.wait_for_interval(issue, later) == timedelta(0)


def test_the_interval_runs_from_when_github_says_the_write_landed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_run")
    body = dash.render(_inputs())  # stamped 04:07:02
    # The write landed four minutes after its stamp (CodeRabbit on #1696): GitHub's time governs.
    issue = {"body": body, "updated_at": "2026-12-03T04:11:02Z"}
    later = NOW + timedelta(minutes=5)
    left = timedelta(minutes=4, seconds=1) + dash.MIN_INTERVAL - timedelta(minutes=5)
    assert dash.wait_for_interval(issue, later) == left
    # A write that landed at once still waits out the stamp plus the slack.
    issue["updated_at"] = "2026-12-03T04:07:03Z"
    assert dash.wait_for_interval(issue, later) == dash.MIN_INTERVAL + dash.WRITE_SLACK - (
        later - NOW
    )
    # No stamp (an older body): the write time alone; a malformed time: the stamp alone.
    assert dash.wait_for_interval({"updated_at": "2026-12-03T04:11:02Z"}, later) == left
    assert dash.wait_for_interval({"body": body, "updated_at": "soon"}, later) == (
        dash.MIN_INTERVAL + dash.WRITE_SLACK - (later - NOW)
    )


def test_a_waiting_run_sleeps_then_reads_the_issue_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issue_comment")
    recent = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=4)
    body = dash.render(_inputs(now=recent))
    found, slept, written = [], [], []
    monkeypatch.setattr(dash, "find_issue", lambda: found.append(1) or {"number": 4, "body": body})
    refreshed: list[tuple] = []
    monkeypatch.setattr(
        dash, "gh", lambda *a, **k: refreshed.append(a) or {"number": 4, "body": body}
    )
    monkeypatch.setattr(dash.time, "sleep", slept.append)
    monkeypatch.setattr(dash, "read_queue", lambda: {"lines": []})
    monkeypatch.setattr(dash, "read_charters", lambda: {"charters": []})
    monkeypatch.setattr(dash, "read_greptile", lambda previous, now: {"carried": previous})
    monkeypatch.setattr(dash, "read_credits", lambda key: {"unreadable": "x"})
    monkeypatch.setattr(dash, "publish", lambda issue, text: written.append(text) or "rewrote #4")
    assert dash.main([]) == 0
    assert len(found) == 2 and len(slept) == 1
    assert refreshed == [("repos/bioedca/tether/issues/4",)], "read once by REST, not search"
    expected = (dash.MIN_INTERVAL + dash.WRITE_SLACK - timedelta(minutes=4)).total_seconds()
    assert expected - 65 <= slept[0] <= expected + 5
    assert written and dash.REWRITTEN.search(written[0]).group(1) > f"{recent:%Y-%m-%dT%H:%M:%SZ}"


def test_the_interval_runs_from_the_rewrite_not_from_a_slow_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [NOW]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    def slow_queue():
        clock[0] = NOW + timedelta(minutes=15)  # the reads take a quarter of an hour
        return {"lines": []}

    written: list[str] = []
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    monkeypatch.setattr(dash, "datetime", Clock)
    monkeypatch.setattr(dash, "find_issue", lambda: None)
    monkeypatch.setattr(dash, "read_queue", slow_queue)
    monkeypatch.setattr(dash, "read_charters", lambda: {"charters": []})
    monkeypatch.setattr(dash, "read_greptile", lambda previous, now: {"unreadable": "x"})
    monkeypatch.setattr(dash, "read_credits", lambda key: {"unreadable": "x"})
    monkeypatch.setattr(dash, "publish", lambda issue, text: written.append(text) or "opened #4")
    assert dash.main([]) == 0
    assert dash.REWRITTEN.search(written[0]).group(1) == "2026-12-03T04:22:02Z"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issue_comment")
    soon = NOW + timedelta(minutes=16)
    later = dash.MIN_INTERVAL + dash.WRITE_SLACK - timedelta(minutes=1)
    assert dash.wait_for_interval({"body": written[0]}, soon) == later
