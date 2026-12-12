# SPDX-FileCopyrightText: 2026 The Tether Authors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The review dashboard (#1681), rendered from recorded inputs.

`.agents/bin/review_dashboard.py` rewrites one pinned issue with the CodeRabbit queue, Tether's
Greptile credits, CodeRabbit's pace, allowance and account credits, and the open sprint charters.
What is asserted is the body it writes from recorded inputs, that a source it cannot read shows as
unreadable without failing the rest, that the narrowed Greptile search still reaches every pull
request that can carry a credit, and that a merge-queue run which changed nothing and a failed write
both cost no early reads (#1697). Nothing here reaches GitHub or CodeRabbit.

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
        "workflow_dispatch": {
            "inputs": {
                "hand_off": {
                    "description": "Hand off to the wait timer instead of rewriting at once",
                    "type": "boolean",
                    "default": False,
                }
            }
        },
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
    assert "concurrency" not in workflow, "a skipped run must not join the queue"
    wait = workflow["jobs"]["review-dashboard-wait"]
    assert wait["needs"] == "review-dashboard"
    # GitHub holds the wait timer with no runner, and nothing is deployed (#1910). Outside the
    # group, so a run waiting out its timer holds up no run queued behind it.
    assert wait["environment"] == {"name": "review-dashboard-interval", "deployment": False}
    assert "concurrency" not in wait and wait["permissions"] == {}
    assert wait["timeout-minutes"] <= 3
    later = workflow["jobs"]["review-dashboard-later"]
    assert later["permissions"] == job["permissions"]
    assert later["needs"] == ["review-dashboard", "review-dashboard-wait"]
    assert "environment" not in later
    for each, command in ((job, ""), (later, " --after-wait")):
        # One group for every write, and no queued run is ever replaced: each decides for itself.
        assert each["concurrency"] == {
            "group": "review-dashboard",
            "cancel-in-progress": False,
            "queue": "max",
        }
        steps = each["steps"]
        (checkout,) = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout")]
        assert checkout["with"] == {"persist-credentials": False}, "main's code, never a PR ref"
        (step,) = [s for s in steps if s.get("run")]
        assert step["run"] == f"python .agents/bin/review_dashboard.py{command}"
        assert step["env"]["CODERABBIT_API_KEY"] == "${{ secrets.CODERABBIT_API_KEY }}"
        assert step["env"][dash.FAILED_ENV] == "review-dashboard-state/failed-at"
        assert dash.HAND_OFF_ENV not in step["env"] or each is job
        cached = [s for s in steps if str(s.get("uses", "")).startswith("actions/cache/")]
        restore, save = cached
        assert steps.index(restore) < steps.index(step) < steps.index(save)
        assert restore["with"]["restore-keys"] == "review-dashboard-failed-"
        assert save["with"]["key"].startswith("review-dashboard-failed-")
        assert restore["with"]["path"] == save["with"]["path"] == "review-dashboard-state"
        assert "failure()" in save["if"] and "steps.rewrite.outcome == 'failure'" in save["if"]
    assert later["steps"][-2]["env"][dash.SEEN_ENV] == "${{ needs.review-dashboard.outputs.seen }}"
    assert job["steps"][-2]["env"][dash.HAND_OFF_ENV] == "${{ inputs.hand_off }}"
    assert job["outputs"] == {
        "deferred": "${{ steps.rewrite.outputs.deferred }}",
        "seen": "${{ steps.rewrite.outputs.seen }}",
    }
    # The first job only reads (`cr_next_free.py` may take 15 minutes); the second may still sleep
    # out the interval where the timer did not cover it.
    assert job["timeout-minutes"] * 60 > 15 * 60
    assert later["timeout-minutes"] * 60 > dash.MIN_INTERVAL.total_seconds() + 15 * 60
    assert set(workflow["jobs"]["report"]["needs"]) == set(workflow["jobs"]) - {"report"}


def _evaluator():
    spec = importlib.util.spec_from_file_location(
        "dash_expressions", _REPO / "tests" / "test_workflow_concurrency.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._resolve


@pytest.mark.parametrize(
    ("event", "pull_request", "conclusion", "moved", "compares", "rewrites"),
    [
        ("issue_comment", {"url": "u"}, None, "", False, True),
        ("issue_comment", None, None, "", False, False),
        # A comment that is not a join command skips every merge-queue job (#1697).
        ("workflow_run", None, "skipped", "", False, False),
        ("workflow_run", None, "success", "false", True, False),
        ("workflow_run", None, "success", "true", True, True),
        ("workflow_run", None, "failure", "true", True, True),
        ("workflow_run", None, "cancelled", "true", True, True),
        ("workflow_run", None, "success", "", True, True),  # the comparison failed: unknown
        ("schedule", None, None, "", False, True),
        ("workflow_dispatch", None, None, "", False, True),
    ],
)
def test_only_a_merge_queue_run_that_moved_the_queue_starts_a_rewrite(
    event: str,
    pull_request: dict | None,
    conclusion: str | None,
    moved: str,
    compares: bool,
    rewrites: bool,
) -> None:
    jobs = yaml.safe_load((_REPO / ".github/workflows/review-dashboard.yml").read_text("utf-8"))[
        "jobs"
    ]
    context = {
        "github.event_name": event,
        "github.event.issue.pull_request": pull_request,
        "github.event.workflow_run.conclusion": conclusion,
        "needs.queue-moved.outputs.moved": moved,
    }
    resolve = _evaluator()
    assert bool(resolve(jobs["queue-moved"]["if"], context)) is compares
    # The run is not cancelled; the evaluator reads only `format` among the functions.
    condition = jobs["review-dashboard"]["if"].replace("cancelled()", "false")
    assert "!false &&" in condition, "past a skipped queue-moved job, as every other event has"
    assert bool(resolve(condition, context)) is rewrites


@pytest.mark.parametrize(
    "event", ["issue_comment", "workflow_run", "schedule", "workflow_dispatch"]
)
@pytest.mark.parametrize(
    ("result", "deferred", "waits"),
    [
        ("success", "true", True),
        ("success", "", False),  # it rewrote, or found nothing to do
        ("failure", "", False),  # a failed write fails the run; the next run waits
        ("skipped", "", False),  # a comment on an issue, or a queue that did not move
    ],
)
def test_a_hand_off_reaches_the_wait_and_the_rewrite_past_a_skipped_comparison(
    event: str, result: str, deferred: str, waits: bool
) -> None:
    # queue-moved is skipped on every event but a merge-queue run, and that skip passes down to
    # any job keeping the implicit success() (Codex on #1987): each job past it says what it needs.
    jobs = yaml.safe_load((_REPO / ".github/workflows/review-dashboard.yml").read_text("utf-8"))[
        "jobs"
    ]
    resolve = _evaluator()
    context = {
        "github.event_name": event,
        "needs.queue-moved.result": "success" if event == "workflow_run" else "skipped",
        "needs.review-dashboard.result": result,
        "needs.review-dashboard.outputs.deferred": deferred,
    }
    for name in ("review-dashboard-wait", "review-dashboard-later"):
        assert "!cancelled() &&" in jobs[name]["if"], f"{name} runs past a skipped ancestor"
    wait = jobs["review-dashboard-wait"]["if"].replace("cancelled()", "false")
    assert bool(resolve(wait, context)) is waits
    later = jobs["review-dashboard-later"]["if"].replace("cancelled()", "false")
    for timer in ("success", "skipped", "failure", "cancelled"):
        context["needs.review-dashboard-wait.result"] = timer
        assert bool(resolve(later, context)) is (timer == "success")


def test_the_comparison_runs_outside_the_group_and_writes_nothing() -> None:
    jobs = yaml.safe_load((_REPO / ".github/workflows/review-dashboard.yml").read_text("utf-8"))[
        "jobs"
    ]
    gate = jobs["queue-moved"]
    assert "concurrency" not in gate, "a run with nothing to show never replaces a waiting one"
    assert gate["permissions"] == {"contents": "read", "issues": "read"}
    assert gate["outputs"] == {"moved": "${{ steps.compare.outputs.moved }}"}
    (step,) = [s for s in gate["steps"] if s.get("run")]
    assert step["id"] == "compare"
    assert step["run"] == 'python .agents/bin/review_dashboard.py --queue-moved >> "$GITHUB_OUTPUT"'
    assert jobs["review-dashboard"]["needs"] == "queue-moved"


def test_a_run_started_by_an_event_waits_out_the_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # `updated_at` is GitHub's time for when the last write landed (CodeRabbit on #1696).
    issue = {"body": dash.render(_inputs()), "updated_at": "2026-12-03T04:07:02Z"}
    later = NOW + timedelta(minutes=3)
    for event in dash.EVENTS:
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        left = dash.MIN_INTERVAL - timedelta(minutes=3) + timedelta(seconds=1)
        assert dash.wait_for_interval(issue, later) == left
        assert dash.wait_for_interval(issue, NOW + dash.MIN_INTERVAL + timedelta(seconds=1)) == (
            timedelta(0)
        )
        assert dash.wait_for_interval(None, later) == timedelta(0), "no issue yet: nothing to wait"
        # A clock behind the last write never waits longer than the interval.
        assert dash.wait_for_interval(issue, NOW - timedelta(hours=1)) == dash.MIN_INTERVAL
    for event in ("schedule", "workflow_dispatch"):
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        assert dash.wait_for_interval(issue, later) == timedelta(0)
    monkeypatch.delenv("GITHUB_EVENT_NAME")
    assert dash.wait_for_interval(issue, later) == timedelta(0)


def test_an_unknown_write_time_waits_the_whole_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_run")
    later = NOW + timedelta(minutes=30)
    for issue in ({"number": 4}, {"updated_at": None}, {"updated_at": "soon"}, {"updated_at": 7}):
        assert dash.wait_for_interval(issue, later) == dash.MIN_INTERVAL, issue
    # REST unreadable: the search result's own `updated_at` may lag, so it is not trusted.
    stale = {"number": 4, "body": "old", "updated_at": "2026-12-03T03:00:00Z"}

    def refuse(*args, **kwargs):
        raise dash.Unreadable("HTTP 502")

    monkeypatch.setattr(dash, "gh", refuse)
    assert dash.wait_for_interval(dash.fresh(stale), later) == dash.MIN_INTERVAL
    # An answer that is not this issue is not a REST read of it (CodeRabbit on #1696).
    for answer in ({}, [], {"number": 5, "updated_at": "2026-12-03T04:30:00Z"}):
        monkeypatch.setattr(dash, "gh", lambda *a, answer=answer, **k: answer)
        assert dash.wait_for_interval(dash.fresh(stale), later) == dash.MIN_INTERVAL, answer
    current = {"number": 4, "body": "new", "updated_at": "2026-12-03T04:30:00Z"}
    monkeypatch.setattr(dash, "gh", lambda *a, **k: current)
    assert dash.fresh(stale) is current


def _never(*args, **kwargs):
    raise AssertionError("nothing may be read, slept or written here")


def _outputs(path: Path) -> dict[str, str]:
    lines = path.read_text("utf-8").splitlines() if path.exists() else []
    return dict(line.split("=", 1) for line in lines)


def test_a_run_inside_the_interval_hands_off_without_sleeping_or_reading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issue_comment")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    recent = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=4)
    body = dash.render(_inputs(now=recent))
    current = {"number": 4, "body": body, "updated_at": f"{recent:%Y-%m-%dT%H:%M:%SZ}"}
    refreshed: list[tuple] = []
    monkeypatch.setattr(dash, "find_issue", lambda: {"number": 4, "body": body})
    monkeypatch.setattr(dash, "gh", lambda *a, **k: refreshed.append(a) or current)
    for name in ("read_queue_state", "read_queue", "read_charters", "read_greptile"):
        monkeypatch.setattr(dash, name, _never)
    monkeypatch.setattr(dash, "publish", _never)
    monkeypatch.setattr(dash.time, "sleep", _never)
    assert dash.main([]) == 0
    assert refreshed == [("repos/bioedca/tether/issues/4",)], "read once by REST, not search"
    assert _outputs(tmp_path / "out") == {
        "deferred": "true",
        "seen": f"{recent:%Y-%m-%dT%H:%M:%SZ}",
    }


@pytest.mark.parametrize(
    ("event", "asked", "hands_off"),
    [
        ("workflow_dispatch", "true", True),
        ("workflow_dispatch", "false", False),
        ("workflow_dispatch", "", False),
        ("schedule", "true", False),  # only a run by hand can ask
        ("issue_comment", "true", False),
    ],
)
def test_a_run_by_hand_can_ask_to_hand_off_to_show_the_wait(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, event: str, asked: str, hands_off: bool
) -> None:
    # Long past the interval, so only the input can make the run hand off (#1910).
    old = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    issue = {
        "number": 4,
        "body": dash.render(_inputs(now=old)),
        "updated_at": f"{old:%Y-%m-%dT%H:%M:%SZ}",
    }
    written: list[str] = []
    _stub_reads(monkeypatch, issue, written)
    monkeypatch.setattr(dash, "read_queue_state", lambda: None)
    monkeypatch.setattr(dash.time, "sleep", _never)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv(dash.HAND_OFF_ENV, asked)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.delenv(dash.FAILED_ENV, raising=False)
    assert dash.main([]) == 0
    assert (_outputs(tmp_path / "out").get("deferred") == "true") is hands_off
    assert bool(written) is not hands_off, "a hand-off reads and writes nothing"
    if hands_off:
        assert _outputs(tmp_path / "out")["seen"] == f"{old:%Y-%m-%dT%H:%M:%SZ}"


def _after_wait(
    monkeypatch: pytest.MonkeyPatch, current: dict, seen: str, slept: list[float]
) -> list[str]:
    written: list[str] = []
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_run")
    monkeypatch.setenv(dash.SEEN_ENV, seen)
    monkeypatch.setattr(dash, "find_issue", lambda: current)
    monkeypatch.setattr(dash, "gh", lambda *a, **k: current)
    monkeypatch.setattr(dash, "read_queue_state", lambda: None)
    monkeypatch.setattr(dash, "read_queue", lambda: {"lines": []})
    monkeypatch.setattr(dash, "read_charters", lambda: {"charters": []})
    monkeypatch.setattr(dash, "read_greptile", lambda previous, now: {"unreadable": "x"})
    monkeypatch.setattr(dash, "read_credits", lambda key: {"unreadable": "x"})
    monkeypatch.setattr(dash, "publish", lambda issue, text: written.append(text) or "rewrote #4")
    monkeypatch.setattr(dash.time, "sleep", slept.append)
    assert dash.main(["--after-wait"]) == 0
    return written


def test_after_the_wait_timer_a_run_rewrites_unless_a_rewrite_landed_since_the_hand_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    old = now - dash.MIN_INTERVAL - timedelta(minutes=1)
    seen = f"{old:%Y-%m-%dT%H:%M:%SZ}"
    unchanged = {"number": 4, "body": dash.render(_inputs(now=old)), "updated_at": seen}
    slept: list[float] = []
    # The timer covered the interval and nothing landed since the hand-off: it rewrites at once.
    written = _after_wait(monkeypatch, unchanged, seen, slept)
    assert len(written) == 1 and slept == []
    # A rewrite landed after the hand-off: its reads came after the event, so nothing is read.
    newer = now - timedelta(minutes=2)
    landed = {
        "number": 4,
        "body": dash.render(_inputs(now=newer)),
        "updated_at": f"{newer:%Y-%m-%dT%H:%M:%SZ}",
    }
    for name in ("read_queue_state", "read_queue", "read_charters", "read_greptile"):
        monkeypatch.setattr(dash, name, _never)
    monkeypatch.setenv(dash.SEEN_ENV, seen)
    monkeypatch.setattr(dash, "find_issue", lambda: landed)
    monkeypatch.setattr(dash, "gh", lambda *a, **k: landed)
    monkeypatch.setattr(dash, "publish", _never)
    monkeypatch.setattr(dash.time, "sleep", _never)
    assert dash.main(["--after-wait"]) == 0


def test_a_timer_shorter_than_the_interval_sleeps_the_rest_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The environment does not exist yet, or its timer is short: the second job still never
    # reads inside the interval (the behaviour before #1910).
    recent = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=4)
    seen = f"{recent:%Y-%m-%dT%H:%M:%SZ}"
    current = {"number": 4, "body": dash.render(_inputs(now=recent)), "updated_at": seen}
    slept: list[float] = []
    written = _after_wait(monkeypatch, current, seen, slept)
    expected = (dash.MIN_INTERVAL - timedelta(minutes=4)).total_seconds()
    assert len(slept) == 1 and expected - 5 <= slept[0] <= expected + 5
    assert written and dash.REWRITTEN.search(written[0]).group(1) > seen


class _Store:
    """The dashboard issue, a clock, and the reads, for a burst of events run end to end."""

    READS = timedelta(minutes=1)

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.clock = NOW
        self.issue: dict | None = None
        self.writes: list[tuple[datetime, datetime]] = []  # (reads started, write landed)
        self.tmp = tmp_path
        store = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return store.clock

        def read_queue_state():
            store.started = store.clock
            store.clock += store.READS
            return None

        def publish(issue, text):
            store.issue = {
                "number": 4,
                "body": text,
                "updated_at": f"{store.clock:%Y-%m-%dT%H:%M:%SZ}",
            }
            store.writes.append((store.started, store.clock))
            return "rewrote #4"

        monkeypatch.setattr(dash, "datetime", Clock)
        monkeypatch.setattr(dash, "find_issue", lambda: store.issue and dict(store.issue))
        monkeypatch.setattr(dash, "gh", lambda *a, **k: store.issue and dict(store.issue))
        monkeypatch.setattr(dash, "read_queue_state", read_queue_state)
        monkeypatch.setattr(dash, "read_queue", lambda: {"lines": []})
        monkeypatch.setattr(dash, "read_charters", lambda: {"charters": []})
        monkeypatch.setattr(dash, "read_greptile", lambda previous, now: {"unreadable": "x"})
        monkeypatch.setattr(dash, "read_credits", lambda key: {"unreadable": "x"})

        def sleep(seconds: float) -> None:
            store.slept.append(seconds)
            store.clock += timedelta(seconds=seconds)

        self.slept: list[float] = []
        monkeypatch.setattr(dash, "publish", publish)
        monkeypatch.setattr(dash.time, "sleep", sleep)
        monkeypatch.setenv("GITHUB_EVENT_NAME", "issue_comment")
        monkeypatch.delenv(dash.FAILED_ENV, raising=False)
        self.monkeypatch = monkeypatch

    def job(self, at: datetime, seen: str | None, n: int) -> dict[str, str]:
        out = self.tmp / f"out-{n}"
        self.monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        self.clock = max(self.clock, at)
        if seen is None:
            self.monkeypatch.delenv(dash.SEEN_ENV, raising=False)
            assert dash.main([]) == 0
        else:
            self.monkeypatch.setenv(dash.SEEN_ENV, seen)
            assert dash.main(["--after-wait"]) == 0
        return _outputs(out)


@pytest.mark.parametrize(
    "minutes",
    [
        (0, 1, 2, 3),
        (0, 0.5, 4, 9.5, 10.5, 11, 25),
        (0, 9, 9.9, 10.1, 19, 19.5, 30, 30.2, 41),
        tuple(range(0, 40, 2)),
    ],
)
def test_a_burst_rewrites_once_an_interval_and_shows_its_last_event(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    minutes: tuple[float, ...],
) -> None:
    """Every writing job of the workflow, in the one queue that runs them one at a time.

    The wait timer runs on a job outside the queue, so a hand-off rejoins the queue an interval
    after it ended (#1910).
    """
    store = _Store(monkeypatch, tmp_path)
    store.issue = {
        "number": 4,
        "body": dash.render(_inputs(now=NOW - timedelta(hours=1))),
        "updated_at": f"{NOW - timedelta(hours=1):%Y-%m-%dT%H:%M:%SZ}",
    }
    events = [NOW + timedelta(minutes=m) for m in minutes]
    # (when it may start, order queued, its hand-off stamp or None for the first job)
    queue: list[tuple[datetime, int, str | None]] = [(at, i, None) for i, at in enumerate(events)]
    timer = dash.MIN_INTERVAL
    n = len(queue)
    while queue:
        queue.sort(key=lambda job: (job[0], job[1]))
        at, _, seen = queue.pop(0)
        outputs = store.job(at, seen, n)
        n += 1
        if outputs.get("deferred") == "true":
            assert seen is None, "the second job never hands off again"
            queue.append((store.clock + timer, n, outputs["seen"]))
    assert store.writes, "the burst was shown"
    # A 10-minute timer leaves at most the second GitHub's whole-second times are rounded to.
    assert all(seconds <= 1 for seconds in store.slept), store.slept
    for (_, landed), (started, _) in zip(store.writes, store.writes[1:], strict=False):
        assert started - landed >= dash.MIN_INTERVAL, "at most once in an interval"
    for event in events:
        shown = [landed for started, landed in store.writes if started >= event]
        assert shown, f"the event at {event:%H:%M:%S} was never shown"
        # Within one interval of the event, past the reads themselves and one run ahead of it.
        assert shown[0] - event <= dash.MIN_INTERVAL + 2 * store.READS, event


def test_the_shown_time_is_when_the_reads_were_done(monkeypatch: pytest.MonkeyPatch) -> None:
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
    monkeypatch.setattr(dash, "read_queue_state", lambda: None)
    monkeypatch.setattr(dash, "read_queue", slow_queue)
    monkeypatch.setattr(dash, "read_charters", lambda: {"charters": []})
    monkeypatch.setattr(dash, "read_greptile", lambda previous, now: {"unreadable": "x"})
    monkeypatch.setattr(dash, "read_credits", lambda key: {"unreadable": "x"})
    monkeypatch.setattr(dash, "publish", lambda issue, text: written.append(text) or "opened #4")
    assert dash.main([]) == 0
    assert dash.REWRITTEN.search(written[0]).group(1) == "2026-12-03T04:22:02Z"
    assert "last at 2026-12-03 04:22Z" in written[0]


def _refs(*pairs: tuple[str, str]) -> list[dict]:
    return [{"ref": ref, "object": {"sha": sha * 40}} for ref, sha in pairs]


def test_the_queue_state_moves_only_with_a_request_or_pending_ref(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple] = []
    answer: list[object] = [None]
    monkeypatch.setattr(dash, "gh", lambda *a, **k: calls.append(a) or answer[0])

    def state(value: object) -> str | None:
        answer[0] = value
        return dash.read_queue_state()

    queued = state(_refs(("refs/merge-queue/pr-7", "a"), ("refs/merge-queue/pr-9", "b")))
    assert calls[0] == ("repos/bioedca/tether/git/matching-refs/merge-queue",)
    assert queued == state(_refs(("refs/merge-queue/pr-9", "b"), ("refs/merge-queue/pr-7", "a")))
    other = ("refs/merge-queue-old/pr-1", "c")
    assert queued == state(
        _refs(("refs/merge-queue/pr-7", "a"), ("refs/merge-queue/pr-9", "b"), other)
    )
    # A join adds a request, a merge or a removal takes it (pending first), and each is a new state.
    empty = state([])
    taken = state(_refs(("refs/merge-queue/pending/pr-7", "d"), ("refs/merge-queue/pr-9", "b")))
    done = state(_refs(("refs/merge-queue/pr-9", "b")))
    assert len({empty, queued, taken, done}) == 4
    # An answer that cannot be read is never a state, so it never matches the last one.
    for bad in ({}, None, "x", ["x"], [{"ref": "refs/merge-queue/pr-1"}], [{"ref": 5}]):
        assert state(bad) is None, bad

    def refuse(*args, **kwargs):
        raise dash.Unreadable("HTTP 502")

    monkeypatch.setattr(dash, "gh", refuse)
    assert dash.read_queue_state() is None


def _stub_reads(monkeypatch: pytest.MonkeyPatch, issue: dict, written: list[str]) -> None:
    monkeypatch.setattr(dash, "find_issue", lambda: issue)
    monkeypatch.setattr(dash, "gh", lambda *a, **k: issue)  # the REST read of the issue
    monkeypatch.setattr(dash, "read_queue", lambda: {"lines": []})
    monkeypatch.setattr(dash, "read_charters", lambda: {"charters": []})
    monkeypatch.setattr(dash, "read_greptile", lambda previous, now: {"unreadable": "x"})
    monkeypatch.setattr(dash, "read_credits", lambda key: {"unreadable": "x"})
    monkeypatch.setattr(dash, "publish", lambda issue, text: written.append(text) or "rewrote #4")


def test_the_comparison_says_false_only_when_the_refs_match(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state, moved = "a" * 64, "b" * 64
    body = dash.render(_inputs(queue_state=state))
    assert dash.QUEUE_STATE.search(body).group(1) == state
    issue = {"number": 4, "body": body, "updated_at": "2026-12-03T04:07:02Z"}
    _stub_reads(monkeypatch, issue, [])

    def never(*args, **kwargs):
        raise AssertionError("the comparison reads no source, waits for nothing and writes nothing")

    for name in ("read_queue", "read_charters", "read_greptile", "read_credits", "publish"):
        monkeypatch.setattr(dash, name, never)
    monkeypatch.setattr(dash.time, "sleep", never)

    def compare(current: str | None, found: object = issue) -> str:
        monkeypatch.setattr(dash, "read_queue_state", lambda: current)
        monkeypatch.setattr(dash, "find_issue", found if callable(found) else lambda: found)
        monkeypatch.setattr(dash, "gh", lambda *a, **k: found)  # the REST read of the issue
        assert dash.main(["--queue-moved"]) == 0
        return capsys.readouterr().out

    assert compare(state) == "moved=false\n"
    # A queue that moved, cannot be read, or was never recorded is a move.
    assert compare(moved) == "moved=true\n"
    assert compare(None) == "moved=true\n"
    assert compare(state, {"number": 4, "body": dash.render(_inputs())}) == "moved=true\n"
    assert compare(state, None) == "moved=true\n"

    def unfound():
        raise dash.Unreadable("HTTP 502")

    assert compare(state, unfound) == "moved=true\n"


# A comment rewrites even when the queue has not moved, and so does a merge-queue run past the
# comparison: it may have replaced a waiting run that had something to show (Greptile on #1716).
@pytest.mark.parametrize(
    ("event", "current"),
    [("workflow_run", "b" * 64), ("workflow_run", "a" * 64), ("issue_comment", "a" * 64)],
)
def test_any_other_run_rewrites_and_records_the_queue_it_read(
    monkeypatch: pytest.MonkeyPatch, event: str, current: str
) -> None:
    body = dash.render(_inputs(queue_state="a" * 64))
    issue = {"number": 4, "body": body, "updated_at": "2026-12-03T03:00:00Z"}
    written: list[str] = []
    _stub_reads(monkeypatch, issue, written)
    monkeypatch.setattr(dash, "read_queue_state", lambda: current)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    assert dash.main([]) == 0
    assert dash.QUEUE_STATE.search(written[0]).group(1) == current
    # A state that could not be read is not recorded, so the next merge-queue run rewrites.
    monkeypatch.setattr(dash, "read_queue_state", lambda: None)
    assert dash.main([]) == 0
    assert not dash.QUEUE_STATE.search(written[1])


def test_a_failed_write_makes_the_next_run_wait_without_holding_a_runner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record = tmp_path / "state" / "failed-at"
    written: list[str] = []
    _stub_reads(monkeypatch, {"number": 4, "body": ""}, written)
    monkeypatch.setattr(dash, "read_queue_state", lambda: None)
    monkeypatch.setattr(dash.time, "sleep", _never)
    monkeypatch.setenv(dash.FAILED_ENV, str(record))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)

    def refuse(issue, text):
        raise dash.Unreadable("HTTP 403")

    monkeypatch.setattr(dash, "publish", refuse)
    assert dash.main([]) == 2, "the failed write still fails the run, and sleeps nothing"
    failed = dash.last_failure(str(record))
    assert failed is not None
    assert datetime.now(UTC) - failed < timedelta(minutes=1)
    # The next run, whatever started it, waits before it reads: it hands off at once.
    for name in ("read_queue", "read_charters", "read_greptile", "read_credits", "publish"):
        monkeypatch.setattr(dash, name, _never)
    monkeypatch.setattr(dash, "read_queue_state", _never)
    for event in ("schedule", "workflow_dispatch", *dash.EVENTS):
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        (tmp_path / "out").unlink(missing_ok=True)
        assert dash.main([]) == 0
        assert _outputs(tmp_path / "out")["deferred"] == "true", event
    # Once the interval has passed, the record no longer delays anything.
    later = failed + dash.MIN_INTERVAL + timedelta(seconds=1)
    assert dash.wait_for_interval(None, later, failed) == timedelta(0)
    assert dash.wait_for_interval(None, failed, failed) == dash.MIN_INTERVAL
    assert dash.wait_for_interval(None, failed - timedelta(hours=1), failed) == dash.MIN_INTERVAL


def test_a_slow_failed_write_counts_the_interval_from_when_it_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clock = [NOW]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    def slow_refusal(issue, text):
        clock[0] = NOW + timedelta(minutes=2)  # gh's 120-second timeout (Codex on #1987)
        raise dash.Unreadable("timed out")

    record = tmp_path / "failed-at"
    _stub_reads(monkeypatch, {"number": 4, "body": ""}, [])
    monkeypatch.setattr(dash, "datetime", Clock)
    monkeypatch.setattr(dash, "read_queue_state", lambda: None)
    monkeypatch.setattr(dash, "publish", slow_refusal)
    monkeypatch.setenv(dash.FAILED_ENV, str(record))
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    assert dash.main([]) == 2
    assert record.read_text("utf-8").strip() == "2026-12-03T04:09:02Z"


def test_a_stamp_rest_did_not_read_never_skips_the_rewrite_after_the_wait(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A search result can lag the last write. Read through it, a stamp proves nothing: a deferral
    # records it as unknown, and the run after the wait then reads and rewrites (Codex on #1987).
    recent = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=4)
    lagging = {"number": 4, "body": dash.render(_inputs(now=recent - timedelta(hours=1)))}
    monkeypatch.setenv("GITHUB_EVENT_NAME", "issue_comment")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setattr(dash, "find_issue", lambda: dict(lagging))

    def refuse(*args, **kwargs):
        raise dash.Unreadable("HTTP 502")

    monkeypatch.setattr(dash, "gh", refuse)
    monkeypatch.setattr(dash.time, "sleep", _never)
    assert dash.main([]) == 0
    assert _outputs(tmp_path / "out") == {"deferred": "true", "seen": dash.UNKNOWN}
    # After the wait REST answers, with a stamp that differs from the lagging one.
    older = datetime.now(UTC).replace(microsecond=0) - dash.MIN_INTERVAL - timedelta(minutes=1)
    current = {
        "number": 4,
        "body": dash.render(_inputs(now=older)),
        "updated_at": f"{older:%Y-%m-%dT%H:%M:%SZ}",
    }
    slept: list[float] = []
    assert _after_wait(monkeypatch, current, dash.UNKNOWN, slept), "it rewrote"
    # A stamp REST read at the hand-off, against one it cannot read now: no skip either.
    seen = f"{older:%Y-%m-%dT%H:%M:%SZ}"
    written = _after_wait(monkeypatch, current, seen, slept)
    monkeypatch.setattr(dash, "find_issue", lambda: dict(lagging))
    monkeypatch.setattr(dash, "gh", refuse)
    monkeypatch.setattr(dash.time, "sleep", slept.append)
    assert dash.main(["--after-wait"]) == 0
    assert len(written) == 2, "read and rewritten, never skipped on a stamp REST did not read"


def test_the_failure_record_reads_missing_as_none_and_unreadable_as_now(tmp_path: Path) -> None:
    assert dash.last_failure(None) is None
    assert dash.last_failure(str(tmp_path / "absent")) is None
    garbled = tmp_path / "garbled"
    garbled.write_text("soon\n", "utf-8")
    assert datetime.now(UTC) - dash.last_failure(str(garbled)) < timedelta(minutes=1)
    dash.record_failure(str(tmp_path / "made" / "failed-at"), NOW)
    assert dash.last_failure(str(tmp_path / "made" / "failed-at")) == NOW


# The maintainer's Greptile budget (#1800): copied into the body for sessions that cannot read it.


@pytest.mark.parametrize(
    ("environ", "line"),
    [
        ({}, None),
        ({"TETHER_GREPTILE_BUDGET": "", "TETHER_GREPTILE_BUDGET_SINCE": ""}, "none"),
        (
            {"TETHER_GREPTILE_BUDGET": "35", "TETHER_GREPTILE_BUDGET_SINCE": "2026-12-07T23:07Z"},
            "35 since 2026-12-07T23:07:00Z",
        ),
        ({"TETHER_GREPTILE_BUDGET": "35", "TETHER_GREPTILE_BUDGET_SINCE": ""}, "invalid"),
    ],
)
def test_the_budget_is_copied_from_the_variables_the_workflow_passes(
    environ: dict[str, str], line: str | None
) -> None:
    copy = dash.read_budget_copy(environ)
    assert copy == (None if line is None else f"<!-- greptile-budget {line} -->")
    body = dash.render(_inputs(budget_copy=copy))
    assert (copy in body.splitlines()[:4]) if copy else "greptile-budget" not in body


def test_the_workflow_passes_both_repository_variables_to_the_dashboard() -> None:
    workflow = yaml.safe_load((_REPO / ".github/workflows/review-dashboard.yml").read_text())
    env = next(
        step["env"]
        for job in workflow["jobs"].values()
        for step in job["steps"]
        if "review_dashboard.py" in step.get("run", "") and "--queue-moved" not in step["run"]
    )
    assert env["TETHER_GREPTILE_BUDGET"] == "${{ vars.GREPTILE_BUDGET }}"
    assert env["TETHER_GREPTILE_BUDGET_SINCE"] == "${{ vars.GREPTILE_BUDGET_SINCE }}"


def test_the_budgets_dashboard_lookup_is_not_narrowed() -> None:
    gh_call = dash.narrowed(lambda *args: ["passed through"])
    query = 'q=repo:bioedca/tether is:issue is:open in:title "Review dashboard"'
    assert gh_call("api", "-X", "GET", "search/issues", "-f", query) == ["passed through"]
