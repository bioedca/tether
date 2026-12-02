# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The repository copy of the CodeRabbit queue script, tested on what it does.

`.agents/bin/cr_next_free.py` is the repository copy of the CodeRabbit queue (ADR-0137), and since
#1680 it keeps the queue in refs on GitHub. What is asserted is behaviour: that a join never
replaces another entry, that two writers taking one window are told apart by git's own
compare-and-swap, how the pace follows CodeRabbit's own words, and that it says ASK only when
nothing is running and the window is free. A local bare repository stands in for GitHub's refs and
a stub for its API; nothing here reaches either.

Stdlib only, so it runs on the base 3-OS `test` matrix.
"""

from __future__ import annotations

import importlib.util
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
SCRIPT = _REPO / ".agents" / "bin" / "cr_next_free.py"

_spec = importlib.util.spec_from_file_location("tether_cr_next_free", SCRIPT)
assert _spec is not None and _spec.loader is not None
queue = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(queue)


def _stamp(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed executable
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


def _clone(tmp_path: Path, name: str) -> Path:
    work = tmp_path / name
    _git(tmp_path, "init", "--quiet", str(work))
    return work


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A bare stand-in for GitHub's refs, and a clone of it as the working directory."""
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "--quiet", "--bare", str(bare))
    monkeypatch.chdir(_clone(tmp_path, "work"))
    monkeypatch.setattr(queue, "REMOTE", str(bare))
    return bare


def _refs(bare: Path, prefix: str) -> dict[str, str]:
    """Each ref under ``prefix`` on the stand-in remote, with its SHA."""
    out = _git(bare, "for-each-ref", "--format=%(refname) %(objectname)", prefix)
    return dict(line.split(" ", 1) for line in out.splitlines())


def test_the_priority_list_is_the_one_tracked_on_main() -> None:
    assert queue.PRIORITY == _REPO / ".agents" / "review-queue" / "priority.md"
    ranks = queue.priority()
    lines = queue.PRIORITY.read_text(encoding="utf-8").splitlines()
    numbered = [line for line in lines if queue.RANKED.match(line.strip())]
    assert ranks, "the tracked priority list ranks nothing"
    assert len(ranks) == len(numbered), "a header line was read as a pull request"


def test_a_join_never_replaces_an_entry_and_a_leave_removes_only_its_own(
    remote: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert queue.join(11, "first title") == 0
    entry = _refs(remote, queue.QUEUE_DIR)
    assert list(entry) == [f"{queue.QUEUE_DIR}pr-11"]
    assert queue.join(11, "another title") == 0
    assert _refs(remote, queue.QUEUE_DIR) == entry
    assert queue.join(12, "other") == 0
    assert queue.leave(11) == 0
    assert list(_refs(remote, queue.QUEUE_DIR)) == [f"{queue.QUEUE_DIR}pr-12"]
    assert [number for _when, number, _title in queue.entries(queue.refresh())] == [12]
    assert "already in   #11 |" in capsys.readouterr().out


def test_where_deletion_is_refused_a_leave_marks_the_entry_left(
    remote: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A cloud session's proxy refuses every ref deletion; the queue must still let it leave."""
    _git(remote, "config", "receive.denyDeletes", "true")
    queue.join(13, "cloud lane")
    joined = _refs(remote, queue.QUEUE_DIR)
    assert queue.leave(13) == 0
    assert "left         #13" in capsys.readouterr().out
    assert list(_refs(remote, queue.QUEUE_DIR)) == list(joined), "the entry stays, marked left"
    assert queue.entries(queue.refresh()) == []
    assert queue.leave(13) == 0
    assert "not in queue #13" in capsys.readouterr().out
    assert queue.join(13, "back again") == 0, "a left entry must take a new join on top of itself"
    assert [n for _w, n, _t in queue.entries(queue.refresh())] == [13]


def test_two_writers_taking_one_window_one_wins_and_the_other_is_told(
    remote: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two clones stand for two accounts; the window ref is created by exactly one push."""
    open_at = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
    now = open_at + timedelta(minutes=1)
    assert queue.take_window(open_at, 0, 21, now) == 21
    held = _refs(remote, queue.SLOT_DIR)
    monkeypatch.chdir(_clone(tmp_path, "other-account"))
    assert queue.take_window(open_at, 0, 22, now) == 21, "the loser must be told who holds it"
    assert _refs(remote, queue.SLOT_DIR) == held, "the loser must not move the winner's ref"
    assert queue.take_window(open_at, 1, 22, now) == 22, "the next window is a new ref"


def test_a_window_push_refused_with_nothing_holding_it_is_unknown(
    remote: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue, "REMOTE", str(remote.parent / "absent.git"))
    with pytest.raises(queue.QueueError):
        queue.take_window(datetime(2026, 12, 2, tzinfo=UTC), 0, 23, datetime.now(UTC))


def test_a_leave_prunes_dead_windows_and_left_entries(remote: Path) -> None:
    now = queue.utcnow().replace(microsecond=0)
    assert queue.take_window(now - timedelta(hours=30), 0, 24, now - timedelta(hours=30)) == 24
    assert queue.take_window(now - timedelta(hours=2), 0, 25, now - timedelta(hours=2)) == 25
    _git(remote, "config", "receive.denyDeletes", "true")
    queue.join(26, "leaving")
    queue.leave(26)
    _git(remote, "config", "receive.denyDeletes", "false")
    queue.join(27, "leaving where it can delete")
    assert queue.leave(27) == 0
    windows = sorted(_refs(remote, queue.SLOT_DIR))
    assert windows == [f"{queue.SLOT_DIR}{now - timedelta(hours=2):%Y%m%dT%H%M%S}-w0"]
    assert _refs(remote, queue.QUEUE_DIR) == {}


def _bot(body: str, when: datetime) -> dict:
    return {
        "user": {"login": queue.BOT},
        "body": body,
        "created_at": _stamp(when),
        "updated_at": _stamp(when),
        "html_url": "https://github.com/bioedca/tether/pull/5#issuecomment-1",
    }


def test_the_pace_is_one_review_an_hour_whatever_the_allowance() -> None:
    """The maintainer, 2026-11-23: "one coderabbit review per hour" (ADR-0142)."""
    now = datetime(2026, 11, 19, 20, 0, tzinfo=UTC)
    reading = _bot("set your current allowance at 10 reviews per hour.", now - timedelta(hours=1))
    assert queue.pace([reading], now)[0] == timedelta(minutes=60)
    refusal = _bot("Review rate limited. available in 20 minutes", now - timedelta(minutes=5))
    assert queue.pace([reading, refusal], now)[0] == queue.SLOW
    assert queue.pace([], now)[0] == queue.SLOW


def _github(
    monkeypatch: pytest.MonkeyPatch, comments: list[dict], checks: dict[int, list[dict]]
) -> None:
    pulls = [{"number": n, "head": {"sha": f"{n:040x}"}} for n in checks]

    def gh_all(path: str, **_fields: str) -> list:
        return comments if path.endswith("/issues/comments") else pulls

    def gh(path: str, **_fields: str):
        if "/check-runs" in path:
            number = int(path.split("/commits/")[1].split("/")[0], 16)
            return {"check_runs": checks[number]}
        return {"mergeable_state": "clean"}

    monkeypatch.setattr(queue, "gh_all", gh_all)
    monkeypatch.setattr(queue, "gh", gh)


def test_ask_is_given_once_per_window(
    remote: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queue.join(21, "first")
    queue.join(22, "second")
    _github(monkeypatch, [], {21: [], 22: []})
    assert queue.status(21) == 0
    assert "answer       ASK" in capsys.readouterr().out
    assert len(_refs(remote, queue.SLOT_DIR)) == 1
    assert queue.status(22) == 1, "a second pull request read ASK in the same window"


def test_a_running_review_on_any_pull_request_means_wait(
    remote: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queue.join(31, "waiting")
    running = {
        "name": queue.CHECK,
        "status": "in_progress",
        "conclusion": None,
        "started_at": _stamp(datetime.now(UTC) - timedelta(minutes=3)),
    }
    _github(monkeypatch, [], {31: [], 32: [running]})
    assert queue.status(31) == 1
    out = capsys.readouterr().out
    assert "running      a CodeRabbit review is in progress on #32" in out
    assert _refs(remote, queue.SLOT_DIR) == {}


def test_an_unanswered_request_holds_the_slot(
    remote: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queue.join(41, "waiting")
    request = {
        "user": {"login": "bioedca"},
        "body": "@coderabbitai full review",
        "created_at": _stamp(datetime.now(UTC) - timedelta(seconds=5)),
        "updated_at": _stamp(datetime.now(UTC) - timedelta(seconds=5)),
        "html_url": "https://github.com/bioedca/tether/pull/42#issuecomment-2",
    }
    _github(monkeypatch, [request], {41: [], 42: []})
    assert queue.status(41) == 1
    assert "WAIT" in capsys.readouterr().out


def test_a_refusal_older_than_the_pace_lookback_still_holds_its_named_wait(
    remote: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Codex P1 on #1296: a 6-hour wait named 4 hours ago is still in force."""
    queue.join(51, "waiting")
    refusal = _bot(
        "Review rate limited. Next review available in 6 hours.",
        datetime.now(UTC) - timedelta(hours=4),
    )
    refusal["html_url"] = "https://github.com/bioedca/tether/pull/52#issuecomment-3"
    seen: dict[str, str] = {}

    def gh_all(path: str, **fields: str) -> list:
        if path.endswith("/issues/comments"):
            seen.update(fields)
            return [refusal]
        return [{"number": 51, "head": {"sha": f"{51:040x}"}}]

    monkeypatch.setattr(queue, "gh_all", gh_all)
    monkeypatch.setattr(
        queue,
        "gh",
        lambda path, **_f: (
            {"check_runs": []} if "/check-runs" in path else {"mergeable_state": "clean"}
        ),
    )
    assert queue.status(51) == 1
    assert "answer       WAIT" in capsys.readouterr().out
    assert queue.parse(seen["since"]) <= datetime.now(UTC) - timedelta(hours=5)


def test_a_refused_rejoin_of_a_left_entry_is_unknown_not_success(
    remote: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CodeRabbit on #1689: a refused push left the entry left, yet the join reported success."""
    _git(remote, "config", "receive.denyDeletes", "true")
    queue.join(14, "first")
    queue.leave(14)
    left = _refs(remote, queue.QUEUE_DIR)[f"{queue.QUEUE_DIR}pr-14"]
    monkeypatch.setattr(queue, "push", lambda _ref, _new, lease: lease)  # refused, tip unchanged
    with pytest.raises(queue.QueueError):
        queue.join(14, "back again")
    assert _refs(remote, queue.QUEUE_DIR)[f"{queue.QUEUE_DIR}pr-14"] == left


def test_ask_is_never_given_for_a_window_that_ended_while_it_was_taken(
    remote: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CodeRabbit on #1689: the pushes that take a window can outlast the window itself."""
    queue.join(28, "slow push")
    _github(monkeypatch, [], {28: []})
    real = queue.take_window

    def slow(open_at: datetime, k: int, mine: int, now: datetime) -> int:
        held = real(open_at, k, mine, now)
        monkeypatch.setattr(queue, "utcnow", lambda: now + queue.TAKEOVER)
        return held

    monkeypatch.setattr(queue, "take_window", slow)
    assert queue.status(28) == 1
    out = capsys.readouterr().out
    assert "answer       ASK" not in out
    assert "answer       WAIT" in out
