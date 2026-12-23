# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The seat-wide credit counter, tested on behaviour rather than on the prose that describes it.

`tests/test_greptile_config.py` already pins the configuration that stops Greptile firing unasked.
This file covers the other half: the number a worker is told to read before spending a credit.

An earlier draft of this file asserted phrases and their textual order in the review-gate prose.
Codex rejected that on PR #385, correctly: it reinstates the prose-drift category
`.agents/bin/scope_guard.py` retired, where a harmless rewording turns the base matrix red while
executable behaviour can contradict the document and still pass. So what is asserted below is what
the counter *does* - which repositories it totals, which reviews it bills, and what it prints when
it cannot tell - never how any document happens to word it.

Stdlib only, so it runs on the base 3-OS `test` matrix.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

_REPO = Path(__file__).resolve().parents[1]
SCRIPT = _REPO / ".agents" / "bin" / "greptile_usage.py"

_spec = importlib.util.spec_from_file_location("tether_greptile_usage", SCRIPT)
assert _spec is not None and _spec.loader is not None
usage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usage)


@pytest.fixture(autouse=True)
def _no_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test runs with no maintainer's budget unless it sets one (#1800).

    Defined but empty is "no budget", so no test reaches for the repository variables through the
    real `gh` of whoever runs the suite.
    """
    for name in usage.BUDGET_ENV:
        monkeypatch.setenv(name, "")


def _pr(number: int, author: str = "bioedca", updated: str = "2026-08-18T00:00:00Z") -> dict:
    """One item of GitHub's REST search for pull requests (`search/issues`)."""
    return {"number": number, "user": {"login": author}, "updated_at": updated}


def _review(bot: str = "greptile-apps[bot]", when: str = "2026-08-18T00:00:00Z") -> dict:
    return {"user": {"login": bot}, "submitted_at": when}


def _summary(reviews: int | None = 1, when: str = "2026-08-18T00:00:00Z") -> dict:
    """Greptile's summary comment, the only trace a clean review leaves (#996)."""
    counter = f"Reviews ({reviews}) · " if reviews is not None else ""
    body = (
        "<!-- greptile_summary -->\nConfidence Score: 5/5\nNo actionable issues were found.\n"
        f"{counter}Last reviewed commit: [docs](https://github.com/bioedca/tether/commit/"
        f"{'a' * 40})"
    )
    return {"user": {"login": "greptile-apps[bot]"}, "updated_at": when, "body": body}


def _query_repo(args: tuple[str, ...]) -> str:
    query = next(arg for arg in args if arg.startswith("q="))
    return next(term for term in query[2:].split() if term.startswith("repo:"))[5:]


def _fake_gh(
    prs: dict[str, list],
    reviews: dict[int, Any],
    fail: set[str] | None = None,
    comments: dict[int, Any] | None = None,
):
    """Stand in for `_gh`.

    Branches on the endpoint rather than substring-matching the whole argv: a repository name
    appears inside the review path too, so a single lookup table would answer the review call with
    the pull-request list.
    """

    def call(*args: str) -> Any:
        if "search/issues" in args:  # the REST search that lists one repository's pull requests
            repo = _query_repo(args)
            if repo in (fail or set()):
                raise subprocess.CalledProcessError(1, args, stderr=b"rate limit exceeded")
            items = prs.get(repo, [])
            return {"total_count": len(items), "incomplete_results": False, "items": items}
        # `api --paginate repos/<owner>/<name>/pulls/<n>/reviews` or `.../issues/<n>/comments` - a
        # bare list, because `--paginate` concatenates the pages of an array endpoint itself. It
        # used to carry `--slurp`, which wrapped the pages in an outer list the caller flattened
        # straight back out; dropping it (#417) is what makes this readable on gh 2.45.0 in WSL.
        path = args[-1]
        if path.endswith("/comments"):
            return (comments or {}).get(int(path.rsplit("/issues/", 1)[1].split("/")[0]), [])
        return reviews.get(int(path.rsplit("/pulls/", 1)[1].split("/")[0]), [])

    return call


def test_the_seat_total_spans_every_repository_not_just_this_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Credits are billed per SEAT, so a per-repository number cannot say what is left.

    One credit in each of two repositories is two credits against the same 50 - the arithmetic a
    Tether-only counter gets wrong by construction.
    """
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(1)], "bioedca/Yeliztli": [_pr(2)], "bioedca/tbox-finder": []},
            {1: [_review()], 2: [_review()]},
        ),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    out = capsys.readouterr().out
    assert f"used 2 of {usage.INCLUDED_CREDITS}" in out
    assert "48 remaining" in out


def test_an_unreadable_repository_makes_the_total_unknown_rather_than_low(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fail closed. This is the finding Codex raised on PR #385.

    Recording zero for a repository that could not be listed reads as *unused* and overstates the
    remaining balance - on the one number the review lane tells a worker to consult before spending
    a credit. A partial count is worse than no count, because it looks like an answer.
    """
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh({"bioedca/tether": [_pr(1)]}, {1: [_review()]}, fail={"bioedca/Yeliztli"}),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    captured = capsys.readouterr()
    assert "UNKNOWN" in captured.err
    assert "remaining" not in captured.out, "a balance must not be printed when it is not known"


def test_a_missing_gh_is_unknown_not_over_budget(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`gh` absent from PATH must exit 2, never 1. Codex raised this on PR #392.

    `FileNotFoundError` is not `CalledProcessError` - the process never ran - so it escaped every
    handler and fell out as an unhandled traceback, exit 1. That is the code reserved for the
    definite answer *the seat is over budget*, so a caller that stops on 1 and retries on 2 would
    have read a missing dependency as an exhausted budget and skipped a review it could afford.
    """

    def _no_gh(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError(2, "No such file or directory", "gh")

    # `subprocess.run` is patched rather than `_gh`, so the real `_gh` runs and its OSError arm is
    # what the exit code is being read from.
    monkeypatch.setattr(subprocess, "run", _no_gh)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    assert usage.EXIT_UNKNOWN != usage.EXIT_OVER_BUDGET
    captured = capsys.readouterr()
    assert "gh" in captured.err
    assert "remaining" not in captured.out, "no balance may be printed when gh never ran"


def test_a_gh_too_old_for_a_flag_is_reported_as_that_not_as_usage_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """#417: a rejected flag must name the flag and the build found, not a fragment of help.

    This is how `--slurp` failed in the WSL lane, where `gh` is the apt package at 2.45.0 and the
    documented `python3` invocation resolves to it. `gh` answers `unknown flag: --x` and then prints
    its **whole usage block**, so the last stderr line - which is what the handler used to report -
    is a line of syntax help. The balance came back UNKNOWN, correctly, for a reason that named
    nothing anyone could act on.

    The flag is gone (`--paginate` already concatenates an array endpoint's pages), so this asserts
    the *diagnosis* rather than the flag: any future flag this script grows must fail legibly on a
    `gh` too old for it.
    """
    usage_text = (
        "unknown flag: --slurp\n\nUsage:  gh api <endpoint> [flags]\n\nFlags:\n  --cache duration\n"
    )

    def _rejects_the_flag(*args: object, **_kwargs: object) -> object:
        argv = args[0] if args else []
        if isinstance(argv, list) and "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout=b"gh version 2.45.0 (2025-07-18)\n")
        raise subprocess.CalledProcessError(1, argv, stderr=usage_text.encode())

    monkeypatch.setattr(subprocess, "run", _rejects_the_flag)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    captured = capsys.readouterr()
    assert "--slurp" in captured.err, "the rejected flag must be named"
    assert "2.45.0" in captured.err, "the build actually found must be named"
    assert usage.MINIMUM_GH in captured.err, "the required floor must be named"
    assert "Usage:" not in captured.err, "the usage block is what this replaced"
    assert "remaining" not in captured.out, (
        "an unreadable seat must print no balance - the whole point of failing closed"
    )


def test_output_that_is_not_json_is_unknown_rather_than_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A zero exit carrying a proxy login page is not a repository with no pull requests."""

    def _html(*_args: str, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(["gh"], 0, b"<html>login</html>", b"")

    monkeypatch.setattr(subprocess, "run", _html)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    assert "remaining" not in capsys.readouterr().out


def test_pages_that_arrive_unmerged_are_unknown_rather_than_a_short_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """If `--paginate` ever emitted one array per page, the answer must be UNKNOWN, never a number.

    Raised as `P1` on #422 against dropping `--slurp`: the concern was that gh 2.45.0 emits separate
    JSON arrays for a multi-page response, which `_gh` decodes as a single document.

    **It does not** — measured against `pulls/385/reviews`, 112 reviews over four pages, on 2.45.0
    itself: `--paginate` merges them and the whole script traverses that PR in the WSL lane. So this
    is not pinning current behaviour.

    What it pins is that the *feared* behaviour stays safe if a future `gh` ever adopts it.
    Concatenated arrays are not valid JSON, so `json.loads` raises and `_gh` takes its `Unreadable`
    arm. The balance is then unknown, which is the honest answer; the direction that would matter is
    reading page one only and reporting the shortfall as spare budget, and nothing here can do that.
    `--slurp` never protected against this either - it wrapped pages the caller unwrapped again -
    so removing it neither created nor closed the hole.
    """

    def _unmerged_pages(*_args: str, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(["gh"], 0, b'[{"id": 1}]\n[{"id": 2}]\n', b"")

    monkeypatch.setattr(subprocess, "run", _unmerged_pages)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    captured = capsys.readouterr()
    assert "remaining" not in captured.out, "a partial page count must never print a balance"
    assert "UNKNOWN" in captured.err


def test_only_reviews_the_seat_is_billed_for_are_counted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The credit is charged to the PR AUTHOR, so another author's PR is not this seat's cost."""
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh({"bioedca/tether": [_pr(1, author="someone-else")]}, {1: [_review()]}),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    assert "used 0 of" in capsys.readouterr().out


def test_a_review_from_another_cycle_is_not_this_cycles_spend(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Credits reset per billing period, so the cycle filter is the whole point of the number."""
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(1, updated="2026-08-18T00:00:00Z")]},
            {1: [_review(when="2026-08-16T00:00:00Z")]},
        ),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    assert "used 0 of" in capsys.readouterr().out


def test_over_budget_and_unknown_are_different_exit_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Over-budget is a known answer; unreadable is no answer. A caller may want to retry one."""
    assert usage.EXIT_OVER_BUDGET != usage.EXIT_UNKNOWN
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(n) for n in range(1, 51)]},
            {n: [_review()] for n in range(1, 51)},
        ),
    )
    monkeypatch.setattr(
        "sys.argv", ["greptile_usage.py", "--cycle", "2026-08", "--fail-over-budget"]
    )
    assert usage.main() == usage.EXIT_OVER_BUDGET


def test_a_malformed_month_fails_closed_rather_than_reporting_a_full_balance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every comparison here is lexicographic on ISO-8601 text.

    `2026-8` sorts below every real `2026-08-..` timestamp, so it would skip every PR and report all
    50 credits remaining - confidently, and in the direction that gets a credit spent that the seat
    does not have.
    """
    monkeypatch.setattr(usage, "_gh", _fake_gh({}, {}))
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-8"])
    assert usage.main() == usage.EXIT_UNKNOWN


def test_the_cycle_is_queried_server_side_not_filtered_after_a_capped_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A capped newest-N fetch cannot detect truncation, so the month is part of the query.

    An older PR that Greptile reviewed this month would drop out of a capped fetch, and an omitted
    PR reads as unspent credits. The listing is the REST search, not `gh pr list`, which reads
    GraphQL - refused by the proxy of a cloud session (#1035).
    """
    seen: list[tuple[str, ...]] = []

    def spy(*args: str) -> Any:
        seen.append(args)
        if "search/issues" in args:
            return {"total_count": 0, "incomplete_results": False, "items": []}
        return []

    monkeypatch.setattr(usage, "_gh", spy)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    listings = [a for a in seen if "search/issues" in a]
    assert listings, "the repositories must actually be listed"
    assert not [a for a in seen if a and a[0] == "pr"], "`gh pr list` reads GraphQL"
    for call in listings:
        query = next(arg for arg in call if arg.startswith("q="))
        assert "updated:>=2026-08-17" in query, "the cycle start must be part of the query"
        assert "updated:<" not in query and ".." not in query, (
            "lower bound only - an upper bound drops a PR reviewed in the month but touched later"
        )
        assert "sort=updated" in call and "order=asc" in call


def test_a_clean_review_that_left_only_a_summary_is_a_credit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A clean Greptile review posts a summary comment and NO review object (#996, 2026-11-14).

    Counting review objects alone read that credit as unspent - a balance read high.
    """
    monkeypatch.setattr(
        usage, "_gh", _fake_gh({"bioedca/tether": [_pr(1)]}, {1: []}, comments={1: [_summary()]})
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    assert f"used 1 of {usage.INCLUDED_CREDITS}" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("submitted", "counter", "expected"),
    [(1, 1, 1), (1, 2, 2), (2, 1, 2), (0, None, 1)],
)
def test_a_review_object_and_its_summary_are_one_credit_not_two(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    submitted: int,
    counter: int | None,
    expected: int,
) -> None:
    """A review with findings leaves BOTH a review object and the summary, so take the larger."""
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(1)]},
            {1: [_review() for _ in range(submitted)]},
            comments={1: [_summary(counter)]},
        ),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    assert f"used {expected} of {usage.INCLUDED_CREDITS}" in capsys.readouterr().out


def _asks_trex(when: str = "2026-08-18T00:00:00Z") -> dict:
    """A comment that asks Greptile for a TREX run on demand (its handle, then ``trex``)."""
    return {"user": {"login": "bioedca"}, "created_at": when, "body": "@greptileai trex"}


@pytest.mark.parametrize(
    ("asks", "expected"),
    [
        ([], 1),
        ([_asks_trex()], 1 + usage.TREX_CREDITS),
        ([_asks_trex(), _asks_trex()], 1 + 2 * usage.TREX_CREDITS),
        ([_asks_trex(when="2026-08-16T23:59:59Z")], 1),
    ],
)
def test_a_trex_run_asked_in_the_cycle_costs_three_on_top_of_its_review(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    asks: list[dict],
    expected: int,
) -> None:
    """A TREX run costs 3 credits on top of the review (CodeRabbit `Major` on #1038).

    Counted as one review, fifteen TREX runs read as 15 of a 45 share that was already spent.
    """
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(1)]},
            {1: [_review()]},
            comments={1: [_summary(1), *asks]},
        ),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    assert f"used {expected} of {usage.INCLUDED_CREDITS}" in capsys.readouterr().out


def test_trex_runs_count_against_the_share(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fifteen reviews that each asked a TREX run spend 60, past the share, not 15 under it."""
    prs = [_pr(n) for n in range(1, 16)]
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": prs},
            {n: [_review()] for n in range(1, 16)},
            comments={n: [_asks_trex()] for n in range(1, 16)},
        ),
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "greptile_usage.py",
            "--cycle",
            "2026-08",
            "--repo",
            "bioedca/tether",
            "--fail-over-share",
        ],
    )
    assert usage.main() == usage.EXIT_OVER_BUDGET
    assert "Tether share: 60/45" in capsys.readouterr().out


def test_a_summary_written_in_another_cycle_is_not_this_cycles_spend(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(1)]},
            {1: []},
            comments={1: [_summary(when="2026-08-16T00:00:00Z")]},
        ),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    assert "used 0 of" in capsys.readouterr().out


def test_an_unreadable_comment_list_is_unknown(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh({"bioedca/tether": [_pr(1)]}, {1: []}, comments={1: {"message": "Not Found"}}),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    assert "remaining" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "page",
    [
        {"total_count": 1, "incomplete_results": True, "items": [_pr(1)]},
        {"total_count": 1001, "incomplete_results": False, "items": [_pr(1)]},
        {"message": "Validation Failed"},
        {"total_count": 1, "incomplete_results": False, "items": [None]},
    ],
    ids=["incomplete", "over-the-search-cap", "error-envelope", "non-object-item"],
)
def test_a_search_that_cannot_be_trusted_is_unknown(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], page: dict
) -> None:
    """A short or marked-incomplete search would read as unspent credits."""

    def call(*args: str) -> Any:
        return page if "search/issues" in args else []

    monkeypatch.setattr(usage, "_gh", call)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    assert "remaining" not in capsys.readouterr().out


def test_every_page_of_the_search_is_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A full page means there may be another, and a page left unread is unspent credit."""
    pages = {
        "1": [_pr(n) for n in range(1, usage.PER_PAGE + 1)],
        "2": [_pr(usage.PER_PAGE + 1)],
    }

    def call(*args: str) -> Any:
        if "search/issues" in args:
            if "repo:bioedca/tether" not in next(a for a in args if a.startswith("q=")):
                return {"total_count": 0, "incomplete_results": False, "items": []}
            page = next(a for a in args if a.startswith("page="))[5:]
            items = pages.get(page, [])
            return {"total_count": usage.PER_PAGE + 1, "incomplete_results": False, "items": items}
        if args[-1].endswith("/comments"):
            return []
        return [_review()]

    monkeypatch.setattr(usage, "_gh", call)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    assert f"used {usage.PER_PAGE + 1} of" in capsys.readouterr().out


def test_repo_counts_tether_alone_and_prints_no_seat_balance(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A cloud session can read only Tether (#1035). Its count must not pose as the seat's.

    The other repositories are never queried, so their unreadability cannot make the answer
    UNKNOWN - and no "remaining" figure is printed, because a balance from part of the seat reads
    high by exactly what the unread repositories spent.
    """
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(1), _pr(2)]},
            {1: [_review()], 2: [_review()]},
            fail={"bioedca/Yeliztli", "bioedca/tbox-finder"},
        ),
    )
    monkeypatch.setattr(
        "sys.argv", ["greptile_usage.py", "--cycle", "2026-08", "--repo", "bioedca/tether"]
    )
    assert usage.main() == 0
    out = capsys.readouterr().out
    assert f"(Tether share: 2/{usage.EARLIER_SHARE})" in out
    assert "remaining;" not in out and "remaining\n" not in out, "no seat balance from part of it"
    assert "NOT READ" in out


@pytest.mark.parametrize(("spent", "code"), [(44, 0), (45, 1), (46, 1)])
def test_fail_over_share_stops_at_tethers_forty_five(
    monkeypatch: pytest.MonkeyPatch, spent: int, code: int
) -> None:
    """The Greptile route asks only while a credit is left in Tether's share of 45 (ADR-0099)."""
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(n) for n in range(1, spent + 1)]},
            {n: [_review()] for n in range(1, spent + 1)},
        ),
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "greptile_usage.py",
            "--cycle",
            "2026-08",
            "--repo",
            "bioedca/tether",
            "--fail-over-share",
        ],
    )
    assert usage.main() == (usage.EXIT_OVER_BUDGET if code else 0)


def test_fail_over_share_refuses_an_empty_seat_whatever_tethers_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tether's share is a ceiling inside the seat, not a credit of its own (Codex P2 on #1036).

    44 for Tether and 3 in each other repository is 50 of 50: Tether is under its share, and the
    seat still has nothing to spend.
    """
    counts = {"bioedca/tether": 44, "bioedca/Yeliztli": 3, "bioedca/tbox-finder": 3}
    prs: dict[str, list] = {}
    reviews: dict[int, list] = {}
    number = 0
    for repo, count in counts.items():
        prs[repo] = []
        for _ in range(count):
            number += 1
            prs[repo].append(_pr(number))
            reviews[number] = [_review()]
    monkeypatch.setattr(usage, "_gh", _fake_gh(prs, reviews))
    monkeypatch.setattr(
        "sys.argv", ["greptile_usage.py", "--cycle", "2026-08", "--fail-over-share"]
    )
    assert usage.main() == usage.EXIT_OVER_BUDGET


def test_the_seat_verdict_is_never_given_from_part_of_the_seat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--fail-over-budget` is a statement about all 50, so a partial count cannot answer it."""
    monkeypatch.setattr(usage, "_gh", _fake_gh({}, {}))
    monkeypatch.setattr(
        "sys.argv",
        ["greptile_usage.py", "--repo", "bioedca/tether", "--fail-over-budget"],
    )
    assert usage.main() == usage.EXIT_UNKNOWN


def test_tethers_own_spend_is_printed_against_its_share_of_the_seat(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The stand-in rule reads two figures, and the seat total is only one of them.

    `AGENTS.md` §Review lets a Greptile review stand in for a refused CodeRabbit only while Tether
    is under its share of the seat (ADR-0099), so the counter has to print Tether's own spend
    against that share - and against Tether's reviews alone, not the seat's. Two credits here and
    one in another repository are three against the 50 and two against the share.
    """
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {
                "bioedca/tether": [_pr(1), _pr(2)],
                "bioedca/Yeliztli": [_pr(3)],
                "bioedca/tbox-finder": [],
            },
            {1: [_review()], 2: [_review()], 3: [_review()]},
        ),
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == 0
    out = capsys.readouterr().out
    assert usage.share("2026-08") == 45, "Tether's share was 45 a cycle before 2026-12 (ADR-0099)"
    assert "(Tether share: 2/45)" in out
    assert f"used 3 of {usage.INCLUDED_CREDITS}" in out


def test_the_configured_repositories_are_the_ones_billed_to_this_seat() -> None:
    """A repository that receives reviews and is not listed makes the remaining count read HIGH.

    Structural, not prose: the list is the unit the 50 applies to, so it is asserted where it is
    used rather than where it is described.
    """
    assert usage.INCLUDED_CREDITS == 50, "Greptile Pro includes 50 credits per seat per month"
    assert set(usage.REPOS) == {
        "bioedca/tether",
        "bioedca/Yeliztli",
        "bioedca/tbox-finder",
    }
    assert json.loads(json.dumps(list(usage.REPOS))), (
        "REPOS must stay JSON-serialisable for reports"
    )


def test_a_review_list_holding_a_non_object_is_unknown_rather_than_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The container was type-checked and its CONTENTS were not (CodeRabbit `Major` on #422).

    `isinstance(reviews, list)` catches GitHub's error envelope, which is a dict. It does not catch
    a list carrying `null`, and `review.get(...)` then raises `AttributeError` — which `main` does
    not catch, because everything else that cannot be read in this file raises `Unreadable`. So the
    one command a worker must run before spending a metered credit exited on a traceback rather
    than reporting UNKNOWN, and an unreadable balance that *looks* like a crash invites re-running
    it rather than treating the budget as unknown.

    The control is the same payload with a real review object, so what separates them is the entry
    type alone and not the plumbing — and the control asserts the **count**, not the exit code.
    `main() == 0` only means *under budget*, which is equally what a version that silently dropped
    every review would produce, so an exit-code control would have passed against the failure it
    exists to exclude (CodeRabbit `Minor` on #422 — in this very test, one round after the same
    shape was fixed elsewhere in the stack).
    """
    monkeypatch.setattr(usage, "_gh", _fake_gh({"bioedca/tether": [_pr(1)]}, {1: [None]}))
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    captured = capsys.readouterr()
    assert "remaining" not in captured.out, "an unreadable list must never print a balance"
    assert "UNKNOWN" in captured.err

    monkeypatch.setattr(usage, "_gh", _fake_gh({"bioedca/tether": [_pr(1)]}, {1: [_review()]}))
    assert usage.main() == 0
    counted = capsys.readouterr().out
    assert f"used 1 of {usage.INCLUDED_CREDITS}" in counted, (
        "the control must show the review was COUNTED; a zero exit only says under-budget"
    )
    assert f"{usage.INCLUDED_CREDITS - 1} remaining" in counted


def test_an_error_envelope_where_a_review_list_belongs_is_unknown(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CONTAINER guard, which had no test of its own until now.

    GitHub answers a failed read with an object — `{"message": "Not Found", ...}` — where the
    reviews endpoint would answer an array. Iterating that yields its KEYS, so every truthy filter
    below would run against strings and the pull request would contribute zero credits: a spend
    subtracted, and a balance that reads higher than it is. That is the one direction this file
    exists to avoid.

    Written after a mutation sweep found that deleting `isinstance(reviews, list)` failed nothing.
    It fails nothing because the entry check added beside it happens to reject the envelope's keys
    too — so the behaviour is safe either way, and neither guard was pinned to the reason it exists.
    """
    monkeypatch.setattr(
        usage, "_gh", _fake_gh({"bioedca/tether": [_pr(1)]}, {1: {"message": "Not Found"}})
    )
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", "2026-08"])
    assert usage.main() == usage.EXIT_UNKNOWN
    captured = capsys.readouterr()
    assert "remaining" not in captured.out, "an envelope must never be counted as zero reviews"
    assert "UNKNOWN" in captured.err


@pytest.mark.parametrize(
    ("when", "counted"),
    [
        ("2026-08-16T23:59:59Z", False),
        ("2026-08-17T00:00:00Z", True),
        ("2026-09-16T23:59:59Z", True),
        ("2026-09-17T00:00:00Z", False),
    ],
)
def test_a_cycle_runs_from_the_17th_to_the_next_17th(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], when: str, counted: bool
) -> None:
    """The maintainer's cycle starts on the 17th at 00:00 UTC, not on the 1st (ADR-0099)."""
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh(
            {"bioedca/tether": [_pr(1, updated="2026-09-20T00:00:00Z")]},
            {1: [_review(when=when)]},
        ),
    )
    monkeypatch.setattr(
        "sys.argv", ["greptile_usage.py", "--cycle", "2026-08", "--repo", "bioedca/tether"]
    )
    assert usage.main() == 0
    out = capsys.readouterr().out
    assert "cycle 2026-08-17 to 2026-09-17" in out
    assert f"(Tether share: {int(counted)}/{usage.EARLIER_SHARE})" in out


@pytest.mark.parametrize(
    ("now", "cycle"),
    [
        ("2026-11-16T23:59:59", "2026-10"),
        ("2026-11-17T00:00:00", "2026-11"),
        ("2026-12-31T12:00:00", "2026-12"),
        ("2027-01-05T12:00:00", "2026-12"),
    ],
)
def test_the_default_cycle_is_the_one_running_now(now: str, cycle: str) -> None:
    """Before the 17th, the running cycle started in the previous month, across a year end too."""
    moment = datetime.fromisoformat(now).replace(tzinfo=UTC)
    assert usage._current_cycle(moment) == cycle


def test_a_december_cycle_ends_in_january() -> None:
    assert usage._cycle("2026-12") == ("2026-12-17", "2027-01-17")


# --- The one-time grant (ADR-0142, #1316 decision 2) and the "code" test (decision 1 and 5) ---


def _tether(counts: dict[str, int]) -> tuple[dict[str, list], dict[int, list]]:
    """Tether pull requests with one Greptile review each, ``counts[date]`` of them on ``date``."""
    prs: list = []
    reviews: dict[int, list] = {}
    for when, count in counts.items():
        for _ in range(count):
            number = len(prs) + 1
            prs.append(_pr(number, updated="2027-01-20T00:00:00Z"))
            reviews[number] = [_review(when=when)]
    return {"bioedca/tether": prs}, reviews


def _paged(prs: dict[str, list], reviews: dict[int, list]):
    """`_fake_gh`, with the search answered one page of `PER_PAGE` at a time as GitHub does."""
    inner = _fake_gh(prs, reviews)

    def call(*args: str) -> Any:
        result = inner(*args)
        if "search/issues" in args:
            page = int(next(arg for arg in args if arg.startswith("page="))[5:])
            size = usage.PER_PAGE
            result = {**result, "items": result["items"][(page - 1) * size : page * size]}
        return result

    return call


_NOV = "2026-11-20T00:00:00Z"
_DEC = "2026-12-20T00:00:00Z"


def _run(monkeypatch: pytest.MonkeyPatch, cycle: str, *extra: str) -> int:
    monkeypatch.setattr(
        "sys.argv",
        ["greptile_usage.py", "--cycle", cycle, "--repo", "bioedca/tether", *extra],
    )
    return usage.main()


def test_credits_above_forty_five_draw_on_the_grant(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """53 in the grant's cycle is 45 of the share and 8 of the grant, with 42 left to ask from."""
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_NOV: 53})))
    assert _run(monkeypatch, "2026-11", "--fail-over-share") == 0
    out = capsys.readouterr().out
    assert "(Tether share: 53/45; one-time grant: 8 used this cycle, 42 of 50 left;" in out
    assert "limit this cycle 95)" in out


@pytest.mark.parametrize(("spent", "code"), [(94, 0), (95, 1), (96, 1)])
def test_fail_over_share_stops_at_the_share_plus_the_grant(
    monkeypatch: pytest.MonkeyPatch, spent: int, code: int
) -> None:
    """In the grant's cycle the limit is 45 + 50: a worker asks Greptile below it, never at it."""
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_NOV: spent})))
    assert _run(monkeypatch, "2026-11", "--fail-over-share") == code


@pytest.mark.parametrize(("spent", "code"), [(49, 0), (50, 1)])
def test_the_limit_is_the_whole_seat_once_the_grant_is_used(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], spent: int, code: int
) -> None:
    """95 in November uses the whole grant, so December's limit is the seat's 50 alone."""
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_NOV: 95, _DEC: spent})))
    assert _run(monkeypatch, "2026-12", "--fail-over-share") == code
    assert "0 of 50 left; limit this cycle 50)" in capsys.readouterr().out


def test_what_an_earlier_cycle_left_of_the_grant_carries_forward(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """60 in November draws 15 above its share of 45, so December may use 50 + 35 = 85."""
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_NOV: 60, _DEC: 84})))
    assert _run(monkeypatch, "2026-12", "--fail-over-share") == 0
    assert "34 used this cycle, 1 of 50 left; limit this cycle 85)" in capsys.readouterr().out


# --- The whole seat as Tether's share from the 2026-12 cycle on (ADR-0163, #1685) ---


@pytest.mark.parametrize(
    ("month", "expected"),
    [("2026-10", 45), ("2026-11", 45), ("2026-12", 50), ("2027-01", 50), ("2028-06", 50)],
)
def test_the_share_is_the_whole_seat_from_the_2026_12_cycle_on(month: str, expected: int) -> None:
    assert usage.share(month) == expected
    assert usage.REPO_SHARE == usage.INCLUDED_CREDITS == 50


@pytest.mark.parametrize(("spent", "code"), [(50, 0), (51, 1)])
def test_november_keeps_its_share_of_45_and_december_takes_the_whole_seat(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], spent: int, code: int
) -> None:
    """94 in November draws 49 above 45, as it always did; December's limit is then 50 + 1."""
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_NOV: 94, _DEC: spent})))
    assert _run(monkeypatch, "2026-12", "--fail-over-share") == code
    out = capsys.readouterr().out
    assert f"(Tether share: {spent}/50; one-time grant: " in out
    assert f"{51 - spent} of 50 left; limit this cycle 51)" in out


def test_november_still_draws_on_the_grant_above_45(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The cycle before the boundary is counted exactly as before: 50 in it draws 5."""
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_NOV: 50})))
    assert _run(monkeypatch, "2026-11", "--fail-over-share") == 0
    out = capsys.readouterr().out
    assert "(Tether share: 50/45; one-time grant: 5 used this cycle, 45 of 50 left;" in out
    assert "limit this cycle 95)" in out


def test_december_draws_on_the_grant_only_above_the_whole_seat(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """50 in December is within the seat, so it draws nothing where 45 would have drawn 5."""
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_DEC: 50})))
    assert _run(monkeypatch, "2026-12", "--fail-over-share") == 0
    out = capsys.readouterr().out
    assert "(Tether share: 50/50; one-time grant: 0 used this cycle, 50 of 50 left;" in out
    assert "limit this cycle 100)" in out
    assert "by what they spent;" in out, "from 2026-12 the share leaves the others nothing"


def test_a_later_cycle_reads_each_earlier_cycle_at_its_own_share(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """January: November's 60 draws 15 (above 45) and December's 60 draws 10 (above 50)."""
    jan = "2027-01-20T00:00:00Z"
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_NOV: 60, _DEC: 60, jan: 1})))
    assert _run(monkeypatch, "2027-01", "--fail-over-share") == 0
    assert "0 used this cycle, 25 of 50 left; limit this cycle 75)" in capsys.readouterr().out


def test_grant_draws_takes_one_base_for_each_cycle() -> None:
    assert usage.grant_draws([50, 50], [45, 50]) == [5, 0]
    assert usage.grant_draws([60, 60], 50) == [10, 10]
    with pytest.raises(ValueError, match="one base for each cycle"):
        usage.grant_draws([50, 50], [45])


def test_a_cycle_before_the_grant_has_the_share_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({"2026-10-20T00:00:00Z": 45})))
    assert _run(monkeypatch, "2026-10", "--fail-over-share") == usage.EXIT_OVER_BUDGET
    assert "grant" not in capsys.readouterr().out


def test_an_unreadable_earlier_cycle_makes_the_grant_unknown(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A grant left that could not be counted is UNKNOWN, never the full 50."""
    inner = _paged(*_tether({_DEC: 50}))

    def call(*args: str) -> Any:
        if any(arg.endswith("updated:>=2026-11-17") for arg in args):
            raise subprocess.CalledProcessError(1, args, stderr=b"rate limit exceeded")
        return inner(*args)

    monkeypatch.setattr(usage, "_gh", call)
    assert _run(monkeypatch, "2026-12", "--fail-over-share") == usage.EXIT_UNKNOWN
    assert "UNKNOWN" in capsys.readouterr().err


def _others(prs: dict[str, list], reviews: dict[int, list], counts: dict[str, int]) -> None:
    """Add Yeliztli pull requests with one Greptile review each, ``counts[date]`` on ``date``."""
    prs["bioedca/Yeliztli"] = []
    for when, count in counts.items():
        for _ in range(count):
            number = 1000 + len(prs["bioedca/Yeliztli"])
            prs["bioedca/Yeliztli"].append(_pr(number, updated="2027-01-20T00:00:00Z"))
            reviews[number] = [_review(when=when)]


def _seat(monkeypatch: pytest.MonkeyPatch, cycle: str) -> int:
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--cycle", cycle, "--fail-over-share"])
    return usage.main()


def test_the_seat_holds_its_fifty_and_what_is_left_of_the_grant(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """53 for Tether and 2 elsewhere is 55 of the 50 + 50 the seat holds in the grant's cycle."""
    prs, reviews = _tether({_NOV: 53})
    _others(prs, reviews, {_NOV: 2})
    monkeypatch.setattr(usage, "_gh", _paged(prs, reviews))
    assert _seat(monkeypatch, "2026-11") == 0
    assert "used 55 of 50 included plus 50 of the one-time grant; 45 remaining" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize(("tether", "others"), [(53, 5), (44, 6)])
def test_a_seat_past_its_fifty_still_spends_the_grant(
    monkeypatch: pytest.MonkeyPatch, tether: int, others: int
) -> None:
    """Codex P2 on #1369: with the seat's included 50 used, the grant is still credit on it."""
    prs, reviews = _tether({_NOV: tether})
    _others(prs, reviews, {_NOV: others})
    monkeypatch.setattr(usage, "_gh", _paged(prs, reviews))
    assert _seat(monkeypatch, "2026-11") == 0


@pytest.mark.parametrize(("others", "code"), [(9, 0), (10, 1)])
def test_the_seat_is_empty_when_its_fifty_and_the_grant_are_used(
    monkeypatch: pytest.MonkeyPatch, others: int, code: int
) -> None:
    """November's 95 + 5 used the whole grant, so December's seat holds 50: 40 + 10 empties it."""
    prs, reviews = _tether({_NOV: 95, _DEC: 40})
    _others(prs, reviews, {_NOV: 5, _DEC: others})
    monkeypatch.setattr(usage, "_gh", _paged(prs, reviews))
    assert _seat(monkeypatch, "2026-12") == (usage.EXIT_OVER_BUDGET if code else 0)


def test_with_the_whole_seat_the_grant_is_drawn_by_the_seat(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """November: Tether 40 and Yeliztli 20 is 60, 10 past the seat's 50, so 40 of the grant are
    left in December, whatever Tether's own count was (the dashboard, 2026-11-24: 29 left)."""
    prs, reviews = _tether({_NOV: 40, _DEC: 1})
    _others(prs, reviews, {_NOV: 20})
    monkeypatch.setattr(usage, "_gh", _paged(prs, reviews))
    assert _seat(monkeypatch, "2026-12") == 0
    assert "40 of 50 left; limit this cycle 90)" in capsys.readouterr().out


def test_tether_alone_says_the_grant_left_can_read_high(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(usage, "_gh", _paged(*_tether({_NOV: 53})))
    assert _run(monkeypatch, "2026-11", "--fail-over-share") == 0
    assert "the lower figure governs" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("paths", "kind"),
    [
        (["docs/tutorial.md", "docs/assets/step.png", "README.md"], "docs/test-only"),
        (["tests/test_io.py", "tests/fixtures/a.json"], "docs/test-only"),
        (["docs/glossary.md", "tests/test_glossary.py"], "docs/test-only"),
        (["AGENTS.md"], "code"),
        (["sidecar/AGENTS.md"], "code"),
        (["CLAUDE.md"], "code"),
        (["docs/PRD.md", "docs/tutorial.md"], "code"),
        (["src/tether/io/reader.py"], "code"),
        (["docs/tutorial.md", "mkdocs.yml"], "code"),
        ([], "code"),
    ],
)
def test_the_code_test_reads_the_file_list_alone(paths: list[str], kind: str) -> None:
    """Two workers reach one answer from the changed files (#1316, work item 1)."""
    assert usage.pull_request_kind(paths) == kind


def test_kind_reads_a_renamed_file_by_both_names(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Python file renamed into `docs/` is still a changed code file."""
    files = [{"filename": "docs/old_tool.md", "previous_filename": "scripts/old_tool.py"}]
    monkeypatch.setattr(usage, "_gh", lambda *args: files)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--kind", "7"])
    assert usage.main() == 0
    assert capsys.readouterr().out.strip() == "code"


def test_kind_is_unknown_when_the_files_cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usage, "_gh", lambda *args: {"message": "Not Found"})
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--kind", "7"])
    assert usage.main() == usage.EXIT_UNKNOWN


# The maintainer's budget (#1800). The script's count is right; his limit moves, so he sets it.

_TETHER_SHARE = ["greptile_usage.py", "--repo", "bioedca/tether", "--fail-over-share"]


def _budget(monkeypatch: pytest.MonkeyPatch, credits: str, since: str) -> None:
    monkeypatch.setenv("TETHER_GREPTILE_BUDGET", credits)
    monkeypatch.setenv("TETHER_GREPTILE_BUDGET_SINCE", since)


def _reviewed(numbers: range, when: str) -> tuple[dict, dict]:
    return {"bioedca/tether": [_pr(n, updated=when) for n in numbers]}, {
        n: [_review(when=when)] for n in numbers
    }


@pytest.mark.parametrize(("spent", "code"), [(34, 0), (35, 1), (36, 1)])
def test_a_budget_decides_fail_over_share_in_place_of_the_share(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], spent: int, code: int
) -> None:
    """Credits earlier in the cycle say nothing once a budget of 35 since tonight is set."""
    _budget(monkeypatch, "35", "2026-12-07T23:07Z")
    before, before_reviews = _reviewed(range(1000, 1060), "2026-11-20T00:00:00Z")
    since, since_reviews = _reviewed(range(1, spent + 1), "2026-12-08T01:00:00Z")
    prs = {"bioedca/tether": before["bioedca/tether"] + since["bioedca/tether"]}
    monkeypatch.setattr(usage, "_gh", _fake_gh(prs, {**before_reviews, **since_reviews}))
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    assert usage.main() == (usage.EXIT_OVER_BUDGET if code else 0)
    out = capsys.readouterr().out
    assert "35 credit(s) since 2026-12-07T23:07:00Z, read from the environment" in out
    assert f"used {spent} over {spent} PR(s)" in out


def test_resetting_the_budget_starts_a_new_count(monkeypatch: pytest.MonkeyPatch) -> None:
    prs, reviews = _reviewed(range(1, 6), "2026-12-08T01:00:00Z")
    monkeypatch.setattr(usage, "_gh", _fake_gh(prs, reviews))
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    _budget(monkeypatch, "5", "2026-12-07")
    assert usage.main() == usage.EXIT_OVER_BUDGET
    _budget(monkeypatch, "5", "2026-12-08T02:00:00-06:00")  # 08:00Z, after all five
    assert usage.main() == 0


@pytest.mark.parametrize(("before", "used", "code"), [(2, 1, 0), (1, 2, 1), (0, 3, 1)])
def test_a_summary_from_before_the_budget_reads_its_counter_less_the_reviews_before(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    before: int,
    used: int,
    code: int,
) -> None:
    """Only review objects before the start come off "Reviews (3)"; clean ones leave none."""
    _budget(monkeypatch, "2", "2026-12-07T23:07Z")
    edited = _summary(reviews=3, when="2026-12-08T01:00:00Z")
    edited["created_at"] = "2026-11-20T00:00:00Z"
    prs = {"bioedca/tether": [_pr(1, updated="2026-12-08T01:00:00Z")]}
    earlier = {1: [_review(when=f"2026-11-2{n}T00:00:00Z") for n in range(before)]}
    monkeypatch.setattr(usage, "_gh", _fake_gh(prs, earlier, comments={1: [edited]}))
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    assert usage.main() == code
    assert f"used {used} over 1 PR(s)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("credits", "since"),
    [("35", ""), ("", "2026-12-07"), ("35.5", "2026-12-07"), ("x", "2026-12-07"),
     ("35", "2026-12-07T23:07"), ("35", "2026-13-01"), ("35", "yesterday")],
)  # fmt: skip
def test_a_budget_that_does_not_parse_is_unknown_not_unset(
    monkeypatch: pytest.MonkeyPatch, credits: str, since: str
) -> None:
    _budget(monkeypatch, credits, since)
    monkeypatch.setattr(usage, "_gh", _fake_gh({}, {}))
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    assert usage.main() == usage.EXIT_UNKNOWN


def _variables_gh(answers: dict[str, Any], dashboard: str = ""):
    """`_gh` with the two repository variables (a value, or the HTTP status gh fails with), the
    dashboard issue, and one pull request with one review since the budget's start."""
    dash = {"number": 1691, "title": "Review dashboard", "user": {"login": "github-actions[bot]"}}

    def call(*args: str) -> Any:
        path = next(arg for arg in args if arg.startswith(("repos/", "search/")))
        name = path.rsplit("/", 1)[1]
        if "/actions/variables/" in path and isinstance(answers[name], int):
            stderr = f"gh: Error (HTTP {answers[name]})".encode()
            raise subprocess.CalledProcessError(1, args, stderr=stderr)
        if "/actions/variables/" in path:
            return {"name": name, "value": answers[name]}
        if path == "search/issues":
            items = [dash] if "is:issue" in " ".join(args) else [_pr(1, updated="2026-12-08T01Z")]
            return {"total_count": 1, "incomplete_results": False, "items": items}
        if path.endswith("/1691"):
            return {"number": 1691, "body": dashboard}
        return [_review(when="2026-12-08T01:00:00Z")] if path.endswith("/reviews") else []

    return call


@pytest.mark.parametrize(
    ("budget", "since", "code"),
    [("1", "2026-12-07", 1), ("2", "2026-12-07", 0), (404, 404, 0), (502, 404, 2), ("1", 404, 2)],
)
def test_the_repository_variables_are_read_where_the_environment_says_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], budget, since, code: int
) -> None:
    """404 is unset, and the default limit decides; any other failure is unknown."""
    for name in usage.BUDGET_ENV:
        monkeypatch.delenv(name)
    answers = {"GREPTILE_BUDGET": budget, "GREPTILE_BUDGET_SINCE": since}
    monkeypatch.setattr(usage, "_gh", _variables_gh(answers))
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    assert usage.main() == code
    out = capsys.readouterr().out
    assert ("read from the repository variables" in out) is isinstance(since, str)


@pytest.mark.parametrize(
    ("copy", "code"),
    [("1 since 2026-12-07T23:07:00Z", 1), ("2 since 2026-12-07T23:07:00Z", 0), ("none", 0),
     ("invalid", 2), (None, 2)],
)  # fmt: skip
def test_a_refused_variables_read_takes_the_dashboards_copy(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], copy, code: int
) -> None:
    """A cloud session's proxy answers 403 on every variables path."""
    for name in usage.BUDGET_ENV:
        monkeypatch.delenv(name)
    line = f"<!-- greptile-budget {copy} -->" if copy else ""
    body = f"<!-- tether-review-dashboard -->\n<!-- rewritten 2026-12-08T00:00:00Z -->\n{line}\n"
    answers = {"GREPTILE_BUDGET": 403, "GREPTILE_BUDGET_SINCE": 403}
    monkeypatch.setattr(usage, "_gh", _variables_gh(answers, body))
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    assert usage.main() == code
    copied = "Review dashboard's copy (#1691, written 2026-12-08T00:00:00Z)"
    assert (copied in capsys.readouterr().out) is (code < 2 and copy != "none")


def test_the_copy_line_round_trips() -> None:
    line = usage.budget_copy_line(usage.parse_budget("35", "2026-12-07T17:07-06:00", "x"))
    assert line == "<!-- greptile-budget 35 since 2026-12-07T23:07:00Z -->"
    assert usage.BUDGET_COPY_VALUE.fullmatch(usage.BUDGET_COPY.search(line).group(1))
    assert usage.budget_copy_line(None) == "<!-- greptile-budget none -->"


# The tiers (ADR-0175). On Core a lite review is free; the changed files and the budget decide when
# a pull request's gate review is asked at base or plus, and nothing here ever answers apex.


def _file(name: str, changes: int = 1, previous: str | None = None) -> dict:
    entry: dict = {"filename": name, "changes": changes}
    return {**entry, "previous_filename": previous} if previous else entry


def _changed(*files: dict) -> list:
    return [
        (tuple(n for n in (f["filename"], f.get("previous_filename")) if n), f["changes"])
        for f in files
    ]


@pytest.mark.parametrize(
    ("files", "tier"),
    [
        ([_file("schema/parity_tolerance.json")], "plus"),
        ([_file("src/tether/io/schema.py"), _file("docs/PRD.md")], "plus"),
        ([_file("src/tether/project/lock.py", 2)], "plus"),
        ([_file("src/tether/analysis/dwell.py", 90), _file("src/tether/fret/e.py", 60)], "plus"),
        ([_file("src/tether/analysis/dwell.py", 149)], "base"),
        ([_file("src/tether/imaging/extract.py", 3), _file("tests/test_extract.py", 900)], "base"),
        ([_file("AGENTS.md")], "base"),
        ([_file("docs/agents/AGENTS.md")], "base"),
        ([_file("CLAUDE.md")], "base"),
        ([_file(".agents/bin/claim.py")], "base"),
        ([_file("sidecar/conda-lock.yml", 4000)], "base"),
        ([_file(".github/workflows/merge-queue.yml")], "base"),
        ([_file("src/tether/project/core.py", 50), _file("src/tether/io/sif.py", 30)], "base"),
        ([_file("src/tether/project/core.py", 79)], "lite"),
        ([_file("src/tether/gui/shell.py", 900), _file("src/tether/services/a.py", 900)], "lite"),
        ([_file("docs/PRD.md", 400), _file("docs/tutorial.md")], "lite"),
        ([_file("tests/test_io.py", 5000)], "lite"),
        ([_file(".greptile/README.md", 90)], "lite"),
        ([_file(".agents/skills/tether-worker/SKILL.md"), _file("schema/README.md")], "lite"),
        ([_file("src/tether/analysis/README.md", 400), _file("tests/test_dwell.py")], "lite"),
        ([_file(".greptile/README.md"), _file(".greptile/config.json")], "base"),
        ([_file(".github/workflows/docs.yml"), _file("mkdocs.yml")], "lite"),
        ([], "lite"),
    ],
)  # fmt: skip
def test_the_changed_files_decide_the_tier(files: list[dict], tier: str) -> None:
    """Two workers reach one tier from the changed files, and most pull requests are lite."""
    assert usage.review_tier(_changed(*files))[0] == tier


def test_a_renamed_file_is_read_by_both_names_and_counted_once() -> None:
    """Moved out of a scientific package it is still a change there, at its own size."""
    moved = _file("src/tether/services/dwell.py", 100, previous="src/tether/analysis/dwell.py")
    assert usage.review_tier(_changed(moved))[0] == "base"
    inside = _file("src/tether/analysis/b.py", 100, previous="src/tether/analysis/a.py")
    assert usage.review_tier(_changed(inside))[0] == "base", "100 lines, not 200"


def test_every_path_the_tiers_name_is_in_the_repository() -> None:
    """A renamed directory would otherwise route to lite, silently and for every pull request."""
    named = (*usage.PLUS_PATHS, *usage.SCIENCE_PATHS, *usage.STORE_PATHS, *usage.BASE_PATHS)
    missing = [path for path in named if not (_REPO / path).exists()]
    assert not missing, f"the tier table names paths that do not exist: {missing}"


def test_no_tier_the_router_prints_is_apex() -> None:
    """Only the maintainer asks apex: no route, no step-down and no comment text reaches it."""
    assert "apex" not in usage.ROUTED_TIERS
    assert set(usage.ASK) == set(usage.ROUTED_TIERS)
    assert not any("apex" in text.lower() for text in usage.ASK.values())
    for wanted in usage.ROUTED_TIERS:
        for left in (0, 19, 20, 59, 60, 10_000):
            assert usage.affordable_tier(wanted, left, 10_000) in usage.ROUTED_TIERS


def test_a_review_costs_its_tier_less_the_discount() -> None:
    assert [usage.tier_price(t) for t in ("base", "plus", "apex")] == [20, 60, 200]
    assert [usage._show(n) for n in (0, 20, 100, 1960)] == ["0", "0.20", "1", "19.60"]


@pytest.mark.parametrize(
    ("wanted", "left", "tier"),
    [
        ("plus", 60, "plus"),
        ("plus", 59, "base"),  # what cannot have plus takes base, out of the reserve
        ("plus", 19, "lite"),
        ("base", 1020, "base"),  # a budget of 50: the last fifth, 10 credits, is kept for plus
        ("base", 1019, "lite"),
        ("lite", 5000, "lite"),
    ],
)
def test_the_budget_steps_a_tier_down_and_keeps_a_reserve_for_plus(
    wanted: str, left: int, tier: str
) -> None:
    assert usage.affordable_tier(wanted, left, 5000) == tier


@pytest.mark.parametrize(
    ("body", "tier"),
    [
        ("@greptileai review this at plus", "plus"),
        ("@greptile base review", "base"),
        ("@GreptileAI tier: Apex", "apex"),
        ("@greptileai review this at base, or plus if it is large", "plus"),
        ("@greptileai review", None),
        ("@greptileai review this draft", None),
        ("@greptileai review the database queries", None),
        ("plus is what this wants\n@greptileai review", None),
        ("we will ask at plus later", None),
    ],
)
def test_a_paid_tier_is_read_from_the_line_that_asks_for_the_review(
    body: str, tier: str | None
) -> None:
    assert usage.asked_tier(body) == tier


def _ask(body: str, when: str, author: str = "bioedca") -> dict:
    return {"user": {"login": author}, "created_at": when, "updated_at": when, "body": body}


_AFTER = "2026-12-24T00:00:00Z"


def test_from_the_tiered_plan_on_only_the_paid_tiers_asked_for_are_counted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Lite reviews, however many, cost nothing; base is 0.20 and plus 0.60."""
    _budget(monkeypatch, "50", "2026-12-23")
    prs = {"bioedca/tether": [_pr(n, updated=_AFTER) for n in (1, 2, 3)]}
    reviews = {n: [_review(when=_AFTER)] * 4 for n in (1, 2, 3)}
    comments = {
        1: [_ask("@greptileai review this draft", _AFTER), _summary(reviews=4, when=_AFTER)],
        2: [_ask("@greptileai review this at base", _AFTER)],
        3: [_ask("@greptileai review this at plus", _AFTER), _ask("@greptileai trex", _AFTER)],
    }
    monkeypatch.setattr(usage, "_gh", _fake_gh(prs, reviews, comments=comments))
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    assert usage.main() == 0
    out = capsys.readouterr().out
    assert "used 3.80 over 2 PR(s) since then; 46.20 left" in out  # 0.20, and 0.60 with a TREX 3
    assert "#2  0.20 credits" in out and "#1 " not in out


def test_a_budget_from_before_the_tiered_plan_counts_its_earlier_reviews_at_one_credit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The count does not drop when the plan changes: what was a credit stays one."""
    _budget(monkeypatch, "10", "2026-12-07T23:07Z")
    before = "2026-12-10T00:00:00Z"
    prs = {
        "bioedca/tether": [_pr(1, updated=before), _pr(2, updated=_AFTER), _pr(3, updated=_AFTER)]
    }
    carried = _summary(reviews=3, when=_AFTER)  # written before the plan and edited after it
    carried["created_at"] = before
    comments = {2: [_ask("@greptileai review this at plus", _AFTER)], 3: [carried]}
    reviews = {1: [_review(when=before)], 2: [_review(when=_AFTER)]}
    monkeypatch.setattr(usage, "_gh", _fake_gh(prs, reviews, comments=comments))
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    assert usage.main() == 0
    assert "used 4.60 over 3 PR(s) since then; 5.40 left" in capsys.readouterr().out


@pytest.mark.parametrize(("since", "used"), [("2026-12-07T23:07Z", 4), ("2026-12-12", 3)])
def test_a_free_review_after_the_plan_does_not_erase_the_credits_counted_before_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], since: str, used: int
) -> None:
    """A summary a later review edits keeps its whole counter (Codex P1 on #2120).

    Three clean reviews before the plan read `Reviews (3)`, three credits. A free review after it
    edits that comment to `Reviews (4)`, and clean reviews leave no object to count them by: read
    as one, the three credits became one and a spent budget had room again. The counter is read
    whole, which is one high here, the safe way. Where the comment is older than the budget, the
    review objects from before the budget come off it, as they always did.
    """
    _budget(monkeypatch, "3", since)
    before = "2026-12-10T00:00:00Z"
    carried = _summary(reviews=4, when=_AFTER)
    carried["created_at"] = before
    reviews = {1: [_review(when=before)]}  # the one of the four that left an object
    monkeypatch.setattr(
        usage,
        "_gh",
        _fake_gh({"bioedca/tether": [_pr(1, updated=_AFTER)]}, reviews, comments={1: [carried]}),
    )
    monkeypatch.setattr("sys.argv", _TETHER_SHARE)
    assert usage.main() == usage.EXIT_OVER_BUDGET
    assert f"used {used} over 1 PR(s) since then; 0 left" in capsys.readouterr().out


def _tier_gh(files: list[dict], comments: list[dict], spent: list[dict] | None = None):
    """`_gh` for `--tier 7`: its files and comments, and pull request 8 carrying ``spent``."""

    def call(*args: str) -> Any:
        if "search/issues" in args:
            items = [_pr(8, updated=_AFTER)] if spent else []
            return {"total_count": len(items), "incomplete_results": False, "items": items}
        path = args[-1]
        if path.endswith("/pulls/7/files"):
            return files
        return {"7": comments, "8": spent or []}[path.rsplit("/issues/", 1)[1].split("/")[0]]

    return call


def _tier(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], gh) -> list[str]:
    monkeypatch.setattr(usage, "_gh", gh)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--tier", "7"])
    assert usage.main() == 0
    return capsys.readouterr().out.splitlines()


_FROZEN = [_file("schema/parity_tolerance.json"), _file("tests/test_parity.py", 40)]


def test_tier_prints_the_tier_then_the_reason_and_the_comment_that_asks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _budget(monkeypatch, "50", "2026-12-23")
    out = _tier(monkeypatch, capsys, _tier_gh(_FROZEN, []))
    assert out[0] == "plus"
    assert "call for plus: schema/parity_tolerance.json" in out[1]
    assert "50 of 50 credit(s) left" in out[2] and "plus costs 0.60" in out[2]
    assert out[3].strip() == "ask: @greptileai review this at plus"


def test_tier_is_lite_without_a_budget_whatever_the_files_call_for(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No budget set means no credit to spend, not the old cycle's share."""
    out = _tier(monkeypatch, capsys, _tier_gh(_FROZEN, []))
    assert out[0] == "lite" and "call for plus" in out[1] and "no budget is set" in out[2]


def test_tier_is_lite_once_the_pull_request_has_asked_for_a_paid_review(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One paid review per pull request (ADR-0069): the lite reviews after it stay free."""
    _budget(monkeypatch, "50", "2026-12-23")
    asked = [_ask("@greptileai review this at plus", _AFTER)]
    out = _tier(monkeypatch, capsys, _tier_gh(_FROZEN, asked))
    assert out[0] == "lite" and "one paid review" in out[2]


def test_tier_steps_down_when_the_budget_does_not_cover_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _budget(monkeypatch, "1", "2026-12-23")
    spent = [_ask("@greptileai review this at plus", _AFTER)]  # 0.60 of the 1 credit, on #8
    out = _tier(monkeypatch, capsys, _tier_gh(_FROZEN, [], spent))
    assert out[0] == "base" and "0.40 of 1 credit(s) left" in out[2]
    assert out[3].strip() == "ask: @greptileai review this at base"


def test_tier_does_not_read_the_budget_for_a_lite_pull_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Most pull requests are lite, and theirs is one read: the changed files."""
    _budget(monkeypatch, "not a number", "2026-12-23")
    out = _tier(monkeypatch, capsys, _tier_gh([_file("src/tether/gui/shell.py", 300)], []))
    assert out[0] == "lite" and len(out) == 3


@pytest.mark.parametrize("broken", ["files", "comments", "budget"])
def test_tier_is_unknown_when_anything_it_needs_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], broken: str
) -> None:
    """Unknown is never lite by default: a worker re-runs rather than under-reviewing."""
    _budget(monkeypatch, "50" if broken != "budget" else "fifty", "2026-12-23")
    error = {"message": "Not Found"}
    gh = _tier_gh(error if broken == "files" else _FROZEN, error if broken == "comments" else [])
    monkeypatch.setattr(usage, "_gh", gh)
    monkeypatch.setattr("sys.argv", ["greptile_usage.py", "--tier", "7"])
    assert usage.main() == usage.EXIT_UNKNOWN
    assert capsys.readouterr().out == ""
