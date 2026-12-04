# SPDX-FileCopyrightText: 2026 The Tether Authors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ``git push`` claim route (#1678), against real repositories rather than a fake.

The mutex here is git's own compare-and-swap, so the race is reproduced with two real pushes to a
local bare repository standing in for GitHub. Only the API reads (eligibility, the activity record)
go through a fake transport, as in ``test_claim.py``.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("tether_claim_push", ROOT / ".agents/bin/claim.py")
assert _spec is not None and _spec.loader is not None
claim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(claim)

REF = "refs/heads/agent/issue-7"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed executable
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """A bare stand-in for GitHub with one commit on main, and a clone. Returns (remote, base)."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    _git(tmp_path, "init", "--quiet", "--bare", str(remote))
    _git(tmp_path, "init", "--quiet", str(work))
    _git(work, "-c", "user.name=t", "-c", "user.email=t@invalid", "commit", "-q", "--allow-empty",
         "-m", "base")  # fmt: skip
    base = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "--quiet", str(remote), "HEAD:refs/heads/main")
    monkeypatch.chdir(work)
    return str(remote), base


def _tip(remote: str, ref: str = REF) -> str | None:
    return claim._remote_tip(remote, ref)


def test_a_second_claimant_on_the_same_base_is_refused(repos: tuple[str, str]) -> None:
    remote, base = repos
    first = claim._push_create(remote, REF, base, "claim: #7")
    assert first is not None and first != base
    assert claim._push_create(remote, REF, base, "claim: #7") is None
    assert _tip(remote) == first, "the loser must not move the winner's ref"


def test_pushing_the_base_itself_would_report_a_second_win(repos: tuple[str, str]) -> None:
    """Why the claim commit must be fresh: the second identical push exits 0, "up to date"."""
    remote, base = repos
    for _ in range(2):
        claim._git("push", "--porcelain", remote, f"{base}:{REF}")  # neither raises
    first = claim._push_create(remote, "refs/heads/agent/issue-8", base, "claim: #8")
    second = claim._git("commit-tree", f"{base}^{{tree}}", "-p", base, "-m", "claim: #8")
    assert first != second.strip(), "two claim commits on one base must differ"


def test_a_ref_already_at_the_base_is_not_fast_forwarded(repos: tuple[str, str]) -> None:
    """An API-route claim sits at the base; a commit on that base would fast-forward it."""
    remote, base = repos
    claim._git("push", remote, f"{base}:{REF}")
    assert claim._push_create(remote, REF, base, "claim: #7") is None
    assert _tip(remote) == base


def test_a_refused_push_with_nothing_holding_the_ref_is_an_error(
    repos: tuple[str, str], tmp_path: Path
) -> None:
    """A proxy's 403 is a failure to ask, never a lost race (exit 4) and never a win."""
    remote, base = repos
    hook = Path(remote) / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(claim.ClaimError, match="nothing holds it"):
        claim._push_create(remote, REF, base, "claim: #7")


def _activity(remote: str) -> list[dict[str, Any]]:
    tip = _tip(remote)
    return [] if tip is None else [{"id": 50, "activity_type": "branch_creation", "after": tip}]


def _transport(remote: str, after: str | None = None) -> Any:
    def transport(method: str, path: str, body: Any = None) -> tuple[int, Any]:
        if path.startswith("/repos/bioedca/tether/activity"):
            entries = _activity(remote)
            if after is not None:
                entries = [{"id": 50, "activity_type": "branch_creation", "after": after}]
            return 200, entries
        if "/git/ref/heads/agent/issue-7" in path:
            return (200, {}) if _tip(remote) else (404, None)
        return (201 if method == "POST" else 200), []

    return transport


def _args(remote: str, base: str, **values: Any) -> Any:
    defaults = {"issue": 7, "vendor": "claude", "owner": "bioedca", "base": base}
    defaults.update(via="push", remote=remote, attempts=4, **values)
    return type("Args", (), defaults)()


def test_claim_check_and_release_through_push(
    repos: tuple[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    remote, base = repos
    monkeypatch.setattr(claim, "_check_eligible", lambda number, owner: {})
    monkeypatch.setattr(claim, "_request", _transport(remote))
    claim._cmd_claim(_args(remote, base))
    record = json.loads(capsys.readouterr().out)
    generation = record["generation"]
    assert generation == _tip(remote) and claim.SHA_RE.match(generation)

    claim._cmd_check(_args(remote, base, generation=generation))
    with pytest.raises(SystemExit) as stale:
        claim._cmd_check(_args(remote, base, generation="f" * 40))
    assert stale.value.code == claim.EXIT_SUPERSEDED

    with pytest.raises(SystemExit) as lost:
        claim._cmd_claim(_args(remote, base))
    assert lost.value.code == claim.EXIT_LOST

    claim._cmd_release(_args(remote, base, generation=generation))
    assert _tip(remote) is None


def test_release_refuses_a_successors_ref_while_the_feed_still_names_ours(
    repos: tuple[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reaped and reclaimed, but the activity feed lags: the ancestry test is what refuses."""
    remote, base = repos
    ours = claim._push_create(remote, REF, base, "claim: #7")
    assert ours is not None
    claim._git("push", f"--force-with-lease={REF}:{ours}", remote, f":{REF}")
    successor = claim._push_create(remote, REF, base, "claim: #7")
    monkeypatch.setattr(claim, "_request", _transport(remote, after=ours))
    with pytest.raises(SystemExit) as refused:
        claim._cmd_release(_args(remote, base, generation=ours))
    assert refused.value.code == claim.EXIT_SUPERSEDED
    assert "successor" in capsys.readouterr().err
    assert _tip(remote) == successor


def test_release_refuses_a_successor_that_based_its_claim_on_ours(
    repos: tuple[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CodeRabbit on #1683: a successor claiming with `--base` set to our claim commit descends
    from it, so ancestry alone would pass while the feed still lags on our creation."""
    remote, base = repos
    ours = claim._push_create(remote, REF, base, "claim: #7")
    assert ours is not None
    claim._git("push", f"--force-with-lease={REF}:{ours}", remote, f":{REF}")
    successor = claim._push_create(remote, REF, ours, "claim: #7")
    monkeypatch.setattr(claim, "_request", _transport(remote, after=ours))
    with pytest.raises(SystemExit) as refused:
        claim._cmd_release(_args(remote, base, generation=ours))
    assert refused.value.code == claim.EXIT_SUPERSEDED
    assert "successor" in capsys.readouterr().err
    assert _tip(remote) == successor


def test_a_branch_pushed_back_unchanged_after_a_reap_does_not_revive_the_claim(
    repos: tuple[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Codex P1 on #1683: recreated at the same claim commit, the ref names the old SHA again."""
    remote, base = repos
    sha = claim._push_create(remote, REF, base, "claim: #7")
    assert sha is not None
    entries = [
        {"id": 50, "activity_type": "branch_creation", "after": sha},
        {"id": 60, "activity_type": "branch_deletion"},
        {"id": 70, "activity_type": "branch_creation", "after": sha},
    ]
    monkeypatch.setattr(claim, "_request", lambda method, path, body=None: (200, entries))
    for command in (claim._cmd_check, claim._cmd_release):
        with pytest.raises(SystemExit) as refused:
            command(_args(remote, base, generation=sha))
        assert refused.value.code == claim.EXIT_SUPERSEDED
    assert _tip(remote) == sha, "release must not delete the recreated ref"


def test_reserve_adr_through_push_advances_past_both_namespaces(
    repos: tuple[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    remote, base = repos

    def transport(method: str, path: str, body: Any = None) -> tuple[int, Any]:
        if path.endswith("/git/matching-refs/adr-reservations"):
            return 200, [{"ref": "refs/adr-reservations/0058"}]
        if path.endswith("/git/matching-refs/heads/adr-reservations"):
            return 200, [{"ref": "refs/heads/adr-reservations/0059"}]
        if path.endswith("/contents/docs/adr"):
            return 200, [{"name": "0057-a.md"}]
        if "/git/ref/heads/main" in path:
            return 200, {"object": {"sha": base}}
        if path.endswith("/git/ref/adr-reservations/0060"):  # the API route took it meanwhile
            return 200, {"ref": "refs/adr-reservations/0060"}
        return 404, None

    monkeypatch.setattr(claim, "_request", transport)
    claim._cmd_reserve_adr(_args(remote, base))
    assert json.loads(capsys.readouterr().out)["adr"] == "0061"
    assert _tip(remote, "refs/heads/adr-reservations/0061") is not None


@pytest.mark.parametrize(
    ("value", "parsed"), [("42", 42), ("a" * 40, "a" * 40), ("A" * 40, None), ("abc", None)]
)
def test_a_generation_is_an_activity_id_or_a_full_sha(value: str, parsed: object) -> None:
    if parsed is None:
        with pytest.raises(claim.argparse.ArgumentTypeError):
            claim._generation_arg(value)
    else:
        assert claim._generation_arg(value) == parsed
