# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline merge-queue tests with fake GitHub backed by a temporary Git origin."""

from __future__ import annotations

import ast
import http.client
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

_REPO = Path(__file__).resolve().parents[1]
SCRIPT = _REPO / "scripts" / "merge_queue.py"

_spec = importlib.util.spec_from_file_location("merge_queue", SCRIPT)
assert _spec is not None and _spec.loader is not None
mq = importlib.util.module_from_spec(_spec)
sys.modules["merge_queue"] = mq
_spec.loader.exec_module(mq)

REPO = "bioedca/tether"
_KEYS = "AUTHOR_NAME AUTHOR_EMAIL COMMITTER_NAME COMMITTER_EMAIL"
_WHO = {f"GIT_{key}": "dev@example.org" for key in _KEYS.split()}
_LINES = "".join(f"line {i}\n" for i in range(1, 11))
_EPOCH = 1_800_000_000  # the fake GitHub stamps request commits from here, in seconds


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None, check: bool = True) -> str:
    command = ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args]
    # A test run from a Git hook inherits `GIT_DIR` and friends; keep every call in `cwd`.
    ambient = {k: v for k, v in os.environ.items() if k not in mq.REPOSITORY_LOCATION_VARS}
    merged = {**ambient, **_WHO, **(env or {})}
    done = subprocess.run(
        command, cwd=cwd, env=merged, capture_output=True, encoding="utf-8", check=check
    )
    return done.stdout.strip()


class World:
    """The three repositories, the pull requests GitHub knows, and the fake transport."""

    def __init__(self, root: Path) -> None:
        self.origin, self.dev, self.runner = root / "origin.git", root / "dev", root / "runner"
        _git(root, "init", "--quiet", "--bare", "--initial-branch=main", str(self.origin))
        _git(root, "init", "--quiet", "--initial-branch=main", str(self.dev))
        _git(self.dev, "remote", "add", "origin", str(self.origin))
        self.commit("main", {"shared.txt": _LINES, "README": "tether\n"})
        _git(root, "clone", "--quiet", str(self.origin), str(self.runner))
        self.pulls: dict[int, dict] = {}
        self.locked: set[str] = set()  # refs whose delete GitHub rejects
        self.rejected: set[str] = set()  # refs whose creation GitHub rejects with 422
        self.calls: list[tuple[str, str]] = []
        self.merged: list[tuple[int, str, dict]] = []
        self.clock = 0
        self.contexts: list[str] | None = ["lint", "commitlint", "merge-queue"]
        self.runs: dict[str, list[dict]] = {}  # check runs by commit
        self.statuses: list[tuple[str, str, str]] = []  # (commit, state, description)
        self.comments: list[tuple[int, str]] = []
        self.comment_failures: list[str] = []  # how the next comment POSTs fail, in order
        self.labels: set[int] = set()
        self.refusal: tuple[int, str] | None = None  # the next merge answers this
        self.skew = False  # the fake merge lands the tree of `main`, not the candidate's
        self.github = mq.GitHub(REPO, self.transport)
        self.git = mq.Git(self.runner)

    def commit(self, branch: str, files: dict[str, str], start: str = "origin/main") -> str:
        if _git(self.dev, "branch", "--list", branch):
            _git(self.dev, "checkout", "--quiet", branch)
        elif _git(self.dev, "branch", "--list", "main"):  # not the first commit of all
            _git(self.dev, "checkout", "--quiet", "-B", branch, start)
        for name, text in files.items():
            (self.dev / name).write_text(text, encoding="utf-8", newline="\n")
        _git(self.dev, "add", "--all")
        _git(self.dev, "commit", "--quiet", "--allow-empty", "-m", f"change {branch}")
        _git(self.dev, "push", "--quiet", "origin", branch)
        return _git(self.dev, "rev-parse", "HEAD")

    def pull(self, number: int, files: dict[str, str]) -> str:
        _git(self.dev, "fetch", "--quiet", "origin")
        head = self.commit(f"pr-{number}", files)
        pull = {"state": "open", "draft": False, "base": {"ref": "main"}, "title": f"pr {number}"}
        self.pulls[number] = pull | {"head": {"sha": head, "repo": {"full_name": REPO}}}
        return head

    def join(self, number: int, files: dict[str, str]) -> str:
        head = self.pull(number, files)
        mq.join(self.github, number, head, f"squash message of #{number}")
        return head

    def squash(self, *numbers: int) -> list[str]:
        """Squash-merge the pull requests in order on a scratch branch; return each tree."""
        _git(self.dev, "fetch", "--quiet", "origin")
        _git(self.dev, "checkout", "--quiet", "-B", "scratch", "origin/main")
        trees = []
        for number in numbers:
            _git(self.dev, "merge", "--squash", "--quiet", self.pulls[number]["head"]["sha"])
            _git(self.dev, "commit", "--quiet", "--allow-empty", "-m", f"squash #{number}")
            trees.append(_git(self.dev, "rev-parse", "HEAD^{tree}"))
        return trees

    def plan(self) -> dict[int, mq.Step]:
        self.git.fetch()
        base = self.git.rev("refs/remotes/origin/main")
        requests = mq.read_requests(self.git)
        pulls = {r.pr: self.pulls.get(r.pr) for r in requests}
        steps = mq.plan(self.git, base, requests, pulls, REPO)
        self.steps = steps
        return {step.pr: step for step in steps}

    def origin_ref(self, ref: str) -> str | None:
        return _git(self.origin, "rev-parse", "--verify", "--quiet", ref, check=False) or None

    def passing(self, commit: str, **conclusions: str) -> None:
        """Give ``commit`` a finished run of each context, ``success`` unless named."""
        names = [c for c in self.contexts or [] if c != "merge-queue"]
        self.runs[commit] = [
            {
                "name": n,
                "status": "completed",
                "conclusion": conclusions.get(n, "success"),
                "started_at": "2026-11-26T10:00:00Z",
                "html_url": f"https://ci.example/{n}",
            }
            for n in names
        ]

    def pass_candidates(self, **conclusions: str) -> None:
        for _, commit in mq.Git(self.origin).refs("refs/heads/mq/pr-"):
            self.passing(commit, **conclusions)

    def _merge(self, number: int, payload: dict) -> tuple[int, bytes]:
        if self.refusal:
            (status, message), self.refusal = self.refusal, None
            return status, json.dumps({"message": message}).encode()
        pull = self.pulls[number]
        if payload["sha"] != pull["head"]["sha"]:
            return 409, b'{"message": "Head branch was modified. Review and try the merge again."}'
        main = _git(self.origin, "rev-parse", "main")
        out = _git(self.origin, "merge-tree", "--write-tree", main, payload["sha"])
        tree = out.splitlines()[0]
        tree = _git(self.origin, "rev-parse", "main^{tree}") if self.skew else tree
        message = f"{payload['commit_title']}\n\n{payload['commit_message']}"
        commit = _git(self.origin, "commit-tree", tree, "-p", main, "-m", message)
        _git(self.origin, "update-ref", "refs/heads/main", commit)
        pull["state"], pull["merged"], pull["merge_commit_sha"] = "closed", True, commit
        self.merged.append((number, commit, payload))
        return 200, json.dumps({"merged": True, "sha": commit}).encode()

    def transport(self, method: str, url: str, body: bytes | None) -> tuple[int, bytes]:
        path = url.removeprefix(f"https://api.github.com/repos/{REPO}")
        payload = json.loads(body) if body else None
        self.calls.append((method, path))
        if (method, path) == ("GET", "/git/ref/heads/main"):
            sha = _git(self.origin, "rev-parse", "main")
            return 200, json.dumps({"ref": "refs/heads/main", "object": {"sha": sha}}).encode()
        if method == "GET" and (found := re.fullmatch(r"/git/ref/(merge-queue/pr-\d+)", path)):
            if not (sha := self.origin_ref(f"refs/{found[1]}")):
                return 404, b"{}"
            return 200, json.dumps({"ref": f"refs/{found[1]}", "object": {"sha": sha}}).encode()
        if (method, path) == ("GET", "/rules/branches/main?per_page=100"):
            if self.contexts is None:
                return 500, b"{}"
            checks = {"required_status_checks": [{"context": c} for c in self.contexts]}
            rules = [{"type": "deletion"}, {"type": "required_status_checks", "parameters": checks}]
            return 200, json.dumps(rules).encode()
        if method == "GET" and (found := re.fullmatch(r"/commits/(\w+)/check-runs\?.*", path)):
            return 200, json.dumps({"check_runs": self.runs.get(found[1], [])}).encode()
        if method == "POST" and (found := re.fullmatch(r"/statuses/(\w+)", path)):
            self.statuses.append((found[1], payload["state"], payload["description"]))
            return 201, b"{}"
        if method == "POST" and (found := re.fullmatch(r"/issues/(\d+)/comments", path)):
            if self.comment_failures:  # this POST fails; "lost" means it lands but the reply fails
                failure = self.comment_failures.pop(0)
                if failure != "lost":
                    return 502, b"{}"
                self.comments.append((int(found[1]), payload["body"]))
                return 502, b"{}"
            self.comments.append((int(found[1]), payload["body"]))
            return 201, b"{}"
        if method == "GET" and (found := re.fullmatch(r"/issues/(\d+)/comments\?(.*)", path)):
            query = dict(part.split("=", 1) for part in found[2].split("&"))
            size, page = int(query["per_page"]), int(query["page"])
            bodies = [{"body": body} for number, body in self.comments if number == int(found[1])]
            return 200, json.dumps(bodies[(page - 1) * size : page * size]).encode()
        if method == "POST" and (found := re.fullmatch(r"/issues/(\d+)/labels", path)):
            self.labels.add(int(found[1]))
            return 200, b"[]"
        if method == "DELETE" and (found := re.fullmatch(r"/issues/(\d+)/labels/\S+", path)):
            if int(found[1]) not in self.labels:
                return 404, b"{}"
            self.labels.discard(int(found[1]))
            return 200, b"[]"
        if (method, path) == ("GET", "/issues?labels=merge-queue&state=all&per_page=100"):
            return 200, json.dumps([{"number": n} for n in sorted(self.labels)]).encode()
        if method == "PUT" and (found := re.fullmatch(r"/pulls/(\d+)/merge", path)):
            return self._merge(int(found[1]), payload)
        if method == "GET" and (found := re.fullmatch(r"/pulls/(\d+)", path)):
            pull = self.pulls.get(int(found[1]))
            return (200, json.dumps(pull).encode()) if pull else (404, b"{}")
        if method == "GET" and (found := re.fullmatch(r"/git/commits/([0-9a-f]{40})", path)):
            tree = _git(self.origin, "rev-parse", f"{found[1]}^{{tree}}")
            shown = _git(self.origin, "show", "-s", "--format=%P%x00%B", found[1])
            parents, message = shown.split("\x00", 1)
            commit = {"tree": {"sha": tree}, "message": message + "\n"}  # git ends it with one
            return 200, json.dumps(
                commit | {"parents": [{"sha": p} for p in parents.split()]}
            ).encode()
        if (method, path) == ("POST", "/git/commits"):
            self.clock += 1  # GitHub stamps the commit; each request is one second later
            when = {"GIT_COMMITTER_DATE": f"@{_EPOCH + self.clock} +0000"}
            (parent,) = payload["parents"]
            made = ["commit-tree", payload["tree"], "-p", parent, "-m", payload["message"]]
            return 201, json.dumps({"sha": _git(self.origin, *made, env=when)}).encode()
        if (method, path) == ("POST", "/git/refs"):
            if payload["ref"] in self.rejected:
                return 422, b'{"message": "Validation Failed", "errors": [{"code": "invalid"}]}'
            if self.origin_ref(payload["ref"]):
                return 422, b'{"message": "Reference already exists"}'
            _git(self.origin, "update-ref", payload["ref"], payload["sha"])
            return 201, b"{}"
        if method == "DELETE" and path.startswith("/git/refs/"):
            ref = path.removeprefix("/git/")
            if not self.origin_ref(ref) or ref in self.locked:
                return 422, b'{"message": "Reference does not exist, or a rule rejects the delete"}'
            _git(self.origin, "update-ref", "-d", ref)
            return 204, b""
        if method == "GET" and path.startswith("/git/matching-refs/"):
            prefix = "refs/" + path.removeprefix("/git/matching-refs/")
            out = _git(self.origin, "for-each-ref", "--format=%(refname) %(objectname)")
            pairs = [line.split() for line in out.splitlines()]
            found = [{"ref": n, "object": {"sha": c}} for n, c in pairs if n.startswith(prefix)]
            return 200, json.dumps(found).encode()
        return 500, b"{}"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def main_exit(world: World, *argv: str) -> int:
    return mq.main(["--repo", REPO, *argv], github=world.github, git=world.git)


def test_the_script_imports_only_the_standard_library() -> None:
    nodes = list(ast.walk(ast.parse(SCRIPT.read_text(encoding="utf-8"))))
    names = [alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names]
    names += [node.module for node in nodes if isinstance(node, ast.ImportFrom) and node.module]
    # The one sibling, verify_postmerge_checks, is held to the standard library by its own tests.
    allowed = set(sys.stdlib_module_names) | {"verify_postmerge_checks"}
    assert {name.split(".")[0] for name in names} <= allowed, names


def test_join_records_the_request_as_a_ref_and_the_second_join_loses(world: World) -> None:
    head, message = world.pull(7, {"a.txt": "a\n"}), "feat: a\n\nCloses #1"
    mq.join(world.github, 7, head, message)

    request = world.origin_ref("refs/merge-queue/pr-7")
    assert request is not None
    assert _git(world.origin, "show", "-s", "--format=%P", request) == head
    assert _git(world.origin, "show", "-s", "--format=%B", request) == message
    trees = [_git(world.origin, "rev-parse", f"{commit}^{{tree}}") for commit in (request, head)]
    assert trees[0] == trees[1]
    with pytest.raises(mq.Refused, match="already has a request"):
        mq.join(world.github, 7, head, "another message")
    assert world.origin_ref("refs/merge-queue/pr-7") == request

    world.git.fetch()
    assert mq.read_requests(world.git) == [mq.Request(7, head, message, _EPOCH + 1)]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda pull: pull.update(state="closed"), "#7 is not open"),
        (lambda pull: pull.update(draft=True), "#7 is a draft"),
        (lambda pull: pull["base"].update(ref="release"), "#7 targets release, not main"),
        (lambda pull: pull["head"]["repo"].update(full_name="x/tether"), "#7 comes from a fork"),
        (lambda pull: pull["head"].update(repo=None), "#7 comes from a fork"),
        (lambda pull: pull["head"].update(sha="f" * 40), "the head of #7 is " + "f" * 40),
    ],
    ids=["closed", "draft", "other-base", "fork", "deleted-fork", "moved-head"],
)
def test_join_refuses_a_pull_request_that_cannot_merge(world: World, change, reason: str) -> None:
    head = world.pull(7, {"a.txt": "a\n"})
    change(world.pulls[7])
    with pytest.raises(mq.Refused, match=re.escape(reason)):
        mq.join(world.github, 7, head, "message")
    assert world.origin_ref("refs/merge-queue/pr-7") is None
    assert not [call for call in world.calls if call[0] != "GET"]


def test_join_refuses_a_short_head_an_empty_message_and_an_unknown_number(
    world: World, tmp_path: Path
) -> None:
    head = world.pull(7, {"a.txt": "a\n"})
    with pytest.raises(mq.Refused, match="40-hex"):
        mq.join(world.github, 7, head[:12], "message")
    with pytest.raises(mq.Refused, match="the squash message is empty"):
        mq.join(world.github, 7, head, " \n")
    with pytest.raises(mq.Refused, match="#8 is not a pull request"):
        mq.join(world.github, 8, head, "message")
    (tmp_path / "message.txt").write_text("message\n", encoding="utf-8")
    asked = ("join", "--pr", "8", "--sha", head, "--message-file", str(tmp_path / "message.txt"))
    assert main_exit(world, *asked) == 3


def test_a_rejected_request_write_is_an_error_and_not_a_duplicate(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = world.pull(7, {"a.txt": "a\n"})
    world.rejected.add("refs/merge-queue/pr-7")
    with pytest.raises(mq.QueueError, match="did not create refs/merge-queue/pr-7"):
        mq.join(world.github, 7, head, "message")
    assert world.origin_ref("refs/merge-queue/pr-7") is None

    (tmp_path / "message.txt").write_text("message\n", encoding="utf-8")
    asked = ("join", "--pr", "7", "--sha", head, "--message-file", str(tmp_path / "message.txt"))
    capsys.readouterr()
    assert main_exit(world, *asked) == 2
    error = capsys.readouterr().err
    assert "refs/merge-queue/pr-7" in error and "already has a request" not in error

    world.rejected.clear()
    assert main_exit(world, *asked) == 0
    assert main_exit(world, *asked) == 3  # the ref exists now, so the 422 is a duplicate
    assert "#7 already has a request" in capsys.readouterr().err


_HEAD = "0123456789abcdef0123456789abcdef01234567"
_ME = ("bioedca", "131809205")


def _command(
    head: str = _HEAD, message: str = "feat: a (#7)\n\nCloses #1", fence: str = "```"
) -> str:
    return f"/merge-queue join {head}\n\n{fence}text\n{message}\n{fence}\n"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (_command(), "feat: a (#7)\n\nCloses #1"),
        # A browser posts CRLF; a footer and a note around the block stay out of the commit.
        (
            _command().replace("\n", "\r\n") + "\r\n---\r\n_footer_\r\n",
            "feat: a (#7)\r\n\r\nCloses #1",
        ),
        (
            "/merge-queue join " + _HEAD + "  \nA note.\n~~~~\nfix: b\n```\nkept\n~~~~\n",
            "fix: b\n```\nkept",
        ),
        ("/merge-queue join " + _HEAD + "\n````\nfix: c\n```\n````\nafter\n", "fix: c\n```"),
    ],
    ids=["plain", "crlf-and-footer", "tilde-holds-backticks", "longer-fence"],
)
def test_a_join_comment_names_the_head_and_the_fenced_squash_message(
    body: str, message: str
) -> None:
    assert mq.parse_command(body) == (_HEAD, message.replace("\r\n", "\n"))


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("please /merge-queue join " + _HEAD, "the first line is not `/merge-queue join <head>`"),
        ("/merge-queue joined " + _HEAD, "the first line is not"),
        ("/merge-queue join", "the full 40-hex commit"),
        (_command(head=_HEAD[:12]), "the full 40-hex commit"),
        (_command(head=_HEAD.upper()), "the full 40-hex commit"),
        (_command(head=_HEAD + " extra"), "the first line is not"),
        ("/merge-queue join " + _HEAD + "\nfeat: a\n", "there is no squash message"),
        ("/merge-queue join " + _HEAD + "\n```\nfeat: a\n", "is not closed"),
        ("/merge-queue join " + _HEAD + "\n````\nfeat: a\n```\n", "is not closed"),
        (_command(message=" \n"), "the squash message is empty"),
    ],
    ids=[
        "not-first",
        "other-verb",
        "no-head",
        "short-head",
        "upper-head",
        "trailing-word",
        "no-fence",
        "unclosed",
        "shorter-close",
        "empty-message",
    ],
)
def test_a_malformed_join_comment_is_refused_with_the_reason(body: str, reason: str) -> None:
    with pytest.raises(mq.Refused, match=re.escape(reason)):
        mq.parse_command(body)


@pytest.mark.parametrize(
    "author", [("someone", "131809205"), ("bioedca", "1"), ("someone", "1"), ("bioedca", "")]
)
def test_only_the_maintainers_login_and_account_id_pass_the_screen(author: tuple[str, str]) -> None:
    mq.screen(*_ME)
    with pytest.raises(mq.Refused, match=f"only bioedca may join by comment.*{author[0]}'s"):
        mq.screen(*author)


def test_the_maintainers_comment_joins_and_is_answered(world: World) -> None:
    head = world.pull(7, {"a.txt": "a\n"})
    report = mq.join_by_comment(world.github, 7, *_ME, _command(head=head))
    assert report == {"joined": 7, "head": head, "replied": True}
    request = world.origin_ref("refs/merge-queue/pr-7")
    assert request and _git(world.origin, "show", "-s", "--format=%P", request) == head
    assert _git(world.origin, "show", "-s", "--format=%B", request) == "feat: a (#7)\n\nCloses #1"
    ((number, said),) = world.comments
    assert number == 7 and said.startswith(f"Joined the merge queue at `{head}`")
    assert not said.startswith("/merge-queue"), "the reply must not read as a command"


def test_a_comment_naming_another_head_is_refused_and_says_why(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = world.pull(7, {"a.txt": "a\n"})
    for key, value in [("GITHUB_SERVER_URL", "https://github.com"), ("GITHUB_RUN_ID", "9")]:
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    with pytest.raises(mq.Refused, match=f"the head of #7 is {head}, not {_HEAD}"):
        mq.join_by_comment(world.github, 7, *_ME, _command())
    assert world.origin_ref("refs/merge-queue/pr-7") is None
    ((number, said),) = world.comments
    assert number == 7 and f"refused this join: the head of #7 is {head}, not {_HEAD}." in said
    assert f"(https://github.com/{REPO}/actions/runs/9)" in said


def test_a_strangers_comment_gets_no_reply_and_no_call(world: World) -> None:
    head = world.pull(7, {"a.txt": "a\n"})
    world.calls.clear()
    with pytest.raises(mq.Refused, match="only bioedca"):
        mq.join_by_comment(world.github, 7, "someone", "42", _command(head=head))
    assert world.calls == [] and world.comments == []


def test_a_failed_reply_does_not_undo_the_join(world: World) -> None:
    head = world.pull(7, {"a.txt": "a\n"})
    world.comment_failures.append("fail")
    report = mq.join_by_comment(world.github, 7, *_ME, _command(head=head))
    assert report["replied"] is False and world.origin_ref("refs/merge-queue/pr-7")


class _Answer:
    """What ``urlopen`` returns; reading it raises ``error`` when one is given."""

    def __init__(self, status: int, body: bytes, error: Exception | None = None) -> None:
        self.status, self._body, self._error = status, body, error

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        if self._error is not None:
            raise self._error
        return self._body


@pytest.mark.parametrize(
    "error",
    [http.client.IncompleteRead(b'{"id": 1'), ConnectionResetError(), TimeoutError()],
    ids=["truncated", "reset", "timeout"],
)
def test_a_reply_cut_off_after_the_request_write_still_joins(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
) -> None:
    """#1688: GitHub saved the reply and its answer is cut off. The join and a refusal stand."""
    head = world.pull(7, {"a.txt": "a\n"})

    def urlopen(request, timeout: float) -> _Answer:
        method, url = request.get_method(), request.full_url
        status, body = world.transport(method, url, request.data)
        assert status < 300, (method, url, status)
        if method == "POST" and url.endswith("/issues/7/comments"):
            assert world.origin_ref("refs/merge-queue/pr-7"), "the request is written first"
            return _Answer(status, body, error)
        return _Answer(status, body)

    monkeypatch.setattr(mq.urllib.request, "urlopen", urlopen)
    github = mq.GitHub(REPO, mq.urllib_transport(None))
    body = tmp_path / "body"
    asked = ["--repo", REPO, "comment", "--pr", "7", "--author", _ME[0], "--author-id", _ME[1]]
    asked += ["--body-file", str(body)]
    body.write_text(_command(head=head), encoding="utf-8")
    capsys.readouterr()
    assert mq.main(asked, github=github) == 0
    assert json.loads(capsys.readouterr().out) == {"joined": 7, "head": head, "replied": False}
    assert world.origin_ref("refs/merge-queue/pr-7") and len(world.comments) == 1

    body.write_text(_command(), encoding="utf-8")  # another head: refused, and the reply is cut
    assert mq.main(asked, github=github) == 3
    assert len(world.comments) == 2


def test_a_repeated_join_comment_is_answered_again_and_a_different_one_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1688: the same command again repeats a lost answer and records nothing new."""
    head = world.pull(7, {"a.txt": "a\n"})
    world.comment_failures.append("fail")
    assert mq.join_by_comment(world.github, 7, *_ME, _command(head=head))["replied"] is False
    request, world.comments = world.origin_ref("refs/merge-queue/pr-7"), []

    report = mq.join_by_comment(world.github, 7, *_ME, _command(head=head))
    assert report == {"joined": 7, "head": head, "already": True, "replied": True}
    said = f"Already joined the merge queue at `{head}`, with this squash message."
    assert world.comments == [(7, said)]
    assert world.origin_ref("refs/merge-queue/pr-7") == request

    with pytest.raises(mq.Refused, match="#7 already has a request"):
        mq.join_by_comment(world.github, 7, *_ME, _command(head=head, message="feat: other"))
    assert "refused this join: #7 already has a request." in world.comments[-1][1]
    monkeypatch.setattr(world.github, "request_of", Mock(side_effect=mq.QueueError("unread")))
    with pytest.raises(mq.Refused, match="#7 already has a request"):
        mq.join_by_comment(world.github, 7, *_ME, _command(head=head))
    assert world.origin_ref("refs/merge-queue/pr-7") == request


@pytest.mark.parametrize(
    "replies",
    [
        [(200, b"{}")],
        [(200, b'{"object": {"sha": "c"}}'), (200, b'{"parents": [], "message": ""}')],
    ],
    ids=["no-commit", "no-parent"],
)
def test_a_request_ref_that_records_no_request_is_an_error(replies: list) -> None:
    assert mq.GitHub(REPO, Mock(return_value=(404, b"{}"))).request_of(7) is None
    with pytest.raises(mq.QueueError):
        mq.GitHub(REPO, Mock(side_effect=replies)).request_of(7)


def test_screen_and_comment_exit_codes_and_the_summary_of_a_refusal(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    # `screen` needs no repository and no GitHub: the job that runs it has neither.
    assert mq.main(["screen", "--author", "bioedca", "--author-id", "131809205"]) == 0
    assert mq.main(["screen", "--author", "someone", "--author-id", "42"]) == 3
    said = summary.read_text(encoding="utf-8")
    refused = "only bioedca may join by comment, and this comment is someone's"
    assert said == f"merge queue: screen refused: {refused}\n"

    head = world.pull(7, {"a.txt": "a\n"})
    body = tmp_path / "body"
    body.write_text(_command(head=head), encoding="utf-8")
    asked = ["comment", "--pr", "7", "--author", "bioedca", "--author-id", "131809205"]
    asked += ["--body-file", str(body)]
    assert main_exit(world, *asked) == 0
    assert main_exit(world, *asked) == 0  # the same command again repeats the answer (#1688)
    body.write_text(_command(head=head, message="feat: other"), encoding="utf-8")
    assert main_exit(world, *asked) == 3  # another join of the same pull request loses
    assert "comment refused: #7 already has a request" in summary.read_text(encoding="utf-8")


def test_leave_deletes_only_the_request_and_the_next_reconcile_the_candidate(world: World) -> None:
    world.join(7, {"a.txt": "a\n"})
    world.plan()
    mq.build(world.git, world.github, world.steps, window=5)
    assert world.origin_ref("refs/heads/mq/pr-7")

    assert mq.leave(world.github, 7) == {"request": True}
    assert world.origin_ref("refs/merge-queue/pr-7") is None
    assert world.origin_ref("refs/heads/mq/pr-7"), "the candidate is the reconcile's to delete"
    assert mq.leave(world.github, 7) == {"request": False}
    world.plan()
    assert mq.build(world.git, world.github, world.steps, window=5)["deleted"] == [7]
    assert world.origin_ref("refs/heads/mq/pr-7") is None


def test_a_reconcile_that_read_before_a_leave_is_undone_by_the_one_after_it(world: World) -> None:
    world.join(7, {"a.txt": "a\n"})
    world.plan()  # a reconcile reads the requests ...
    stale = world.steps
    mq.leave(world.github, 7)  # ... a leave runs ...
    mq.build(world.git, world.github, stale, window=5)  # ... and the stale reconcile pushes
    assert world.origin_ref("refs/heads/mq/pr-7")
    assert not [c for c in world.calls if c[0] == "DELETE" and "heads" in c[1]], "leave left it"

    world.plan()  # the reconcile that follows the leave is the last writer
    assert mq.build(world.git, world.github, world.steps, window=5)["deleted"] == [7]
    assert world.origin_ref("refs/heads/mq/pr-7") is None


def test_a_delete_that_github_rejects_is_an_error_and_not_an_absent_ref(world: World) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(12, {"b.txt": "b\n"})
    world.locked.add("refs/merge-queue/pr-12")
    assert [mq.leave(world.github, 1)["request"] for _ in range(2)] == [True, False]  # 12 stays
    with pytest.raises(mq.QueueError, match="did not delete refs/merge-queue/pr-12"):
        mq.leave(world.github, 12)
    assert main_exit(world, "leave", "--pr", "12") == 2
    assert world.origin_ref("refs/merge-queue/pr-12")


@pytest.mark.parametrize("body", [b"<html>", b'{"state":"open"}'])
def test_malformed_pull_data_is_an_error(body: bytes) -> None:
    github = mq.GitHub(REPO, Mock(return_value=(200, body)))
    with pytest.raises(mq.QueueError):
        github.pull(1)


@pytest.mark.parametrize(
    "replies", [[(200, b"{}")], [(200, b'{"tree":{"sha":"tree"}}'), (201, b"[]")]]
)
def test_invalid_commit_data_is_an_error(replies: list[tuple[int, bytes]]) -> None:
    github = mq.GitHub(REPO, Mock(side_effect=replies))
    with pytest.raises(mq.QueueError):
        github.create_request(1, "a" * 40, "squash")


@pytest.mark.parametrize("body", [b'{"ref":"unknown"}', b"[null]"])
def test_invalid_ref_lookup_does_not_report_an_absent_ref(body: bytes) -> None:
    github = mq.GitHub(REPO, Mock(side_effect=[(422, b""), (200, body)]))
    assert mq.main(["leave", "--pr", "1"], github=github) == 2


@pytest.mark.parametrize("error", [TimeoutError(), http.client.IncompleteRead(b"{")])
def test_transport_read_is_an_error(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    monkeypatch.setattr(mq.urllib.request, "urlopen", Mock(side_effect=error))
    assert mq.main(["leave", "--pr", "1"], github=mq.GitHub(REPO, mq.urllib_transport(None))) == 2


def test_each_candidate_tree_is_the_tree_of_the_squash_merges_in_order(world: World) -> None:
    world.join(3, {"shared.txt": _LINES.replace("line 2\n", "line two\n")})
    world.join(1, {"shared.txt": _LINES.replace("line 9\n", "line nine\n"), "b.txt": "b\n"})
    world.join(2, {"c.txt": "c\n"})
    world.commit("main", {"README": "tether, moved on\n"})  # `main` moves after the joins

    steps = world.plan()

    assert [step.pr for step in world.steps] == [3, 1, 2]  # join order, not number order
    assert [step.state for step in world.steps] == [mq.CANDIDATE] * 3
    assert [steps[n].tree for n in (3, 1, 2)] == world.squash(3, 1, 2)
    assert _git(world.runner, "rev-parse", f"{steps[1].commit}^") == steps[3].commit  # stacked
    assert steps == world.plan()  # the same inputs give the same commits


def test_a_conflict_with_main_removes_and_the_one_behind_is_built_without_it(world: World) -> None:
    world.join(1, {"shared.txt": _LINES.replace("line 5\n", "line five\n")})
    world.join(2, {"c.txt": "c\n"})
    world.commit("main", {"shared.txt": _LINES.replace("line 5\n", "LINE 5\n")})

    steps = world.plan()

    assert (steps[1].state, steps[1].reason) == (mq.REMOVE, "conflict-with-main")
    assert steps[1].paths == ("shared.txt",) and steps[1].tree is None and steps[1].commit is None
    assert (steps[2].state, steps[2].tree) == (mq.CANDIDATE, world.squash(2)[0])


def test_a_conflict_with_the_pull_request_ahead_holds_until_that_one_leaves(world: World) -> None:
    world.join(1, {"shared.txt": _LINES.replace("line 5\n", "line five\n")})
    world.join(2, {"shared.txt": _LINES.replace("line 5\n", "LINE 5\n")})
    world.join(3, {"c.txt": "c\n"})

    steps = world.plan()

    assert steps[1].state == mq.CANDIDATE
    assert (steps[2].state, steps[2].blocked_by, steps[2].paths) == (mq.HELD, 1, ("shared.txt",))
    assert (steps[3].state, steps[3].tree) == (mq.CANDIDATE, world.squash(1, 3)[1])
    assert mq.build(world.git, world.github, world.steps, window=2)["pushed"] == [1, 3]

    mq.leave(world.github, 1)
    steps = world.plan()

    assert [step.pr for step in world.steps] == [2, 3]
    assert [steps[n].tree for n in (2, 3)] == world.squash(2, 3)


def test_a_closed_pull_request_and_a_moved_head_are_removed(world: World) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    world.join(3, {"c.txt": "c\n"})
    world.pulls[1]["state"] = "closed"
    world.pulls[2]["head"]["sha"] = world.commit("pr-2", {"b.txt": "pushed after the join\n"})

    steps = world.plan()

    assert (steps[1].state, steps[1].reason) == (mq.REMOVE, "closed")
    assert (steps[2].state, steps[2].reason) == (mq.REMOVE, "head-moved")
    assert (steps[3].state, steps[3].tree) == (mq.CANDIDATE, world.squash(3)[0])
    del world.pulls[3]  # GitHub answers 404
    assert world.plan()[3].reason == "closed"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda pull: pull["base"].update(ref="release"), "retargeted"),
        (lambda pull: pull.update(draft=True), "draft"),
    ],
    ids=["retargeted", "draft"],
)
def test_a_retargeted_or_draft_pull_request_is_removed_and_left_out(
    world: World, change, reason: str
) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    change(world.pulls[1])

    steps = world.plan()

    assert (steps[1].state, steps[1].reason) == (mq.REMOVE, reason)
    assert steps[1].tree is None and steps[1].commit is None
    assert (steps[2].state, steps[2].tree) == (mq.CANDIDATE, world.squash(2)[0])
    assert mq.build(world.git, world.github, world.steps, window=5)["pushed"] == [2]
    files = _git(world.origin, "ls-tree", "-r", "--name-only", "mq/pr-2").splitlines()
    assert "b.txt" in files and "a.txt" not in files
    assert world.origin_ref("refs/heads/mq/pr-1") is None


def test_build_pushes_the_window_keeps_a_same_tree_and_deletes_the_rest(world: World) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    world.join(3, {"c.txt": "c\n"})
    steps = world.plan()

    built = mq.build(world.git, world.github, world.steps, window=2)

    assert built == {"pushed": [1, 2], "kept": [], "deleted": []}
    assert world.origin_ref("refs/heads/mq/pr-1") == steps[1].commit
    assert world.origin_ref("refs/heads/mq/pr-3") is None
    world.plan()
    again = mq.build(world.git, world.github, world.steps, window=2)
    assert again == {"pushed": [], "kept": [1, 2], "deleted": []}

    # Pull request 1 merges: `main` takes its squash, and its request goes.
    world.squash(1)
    _git(world.dev, "push", "--quiet", "origin", "scratch:main")
    mq.leave(world.github, 1)
    _git(world.origin, "update-ref", "refs/heads/mq/pr-1", steps[1].commit)  # a stale branch
    before = world.origin_ref("refs/heads/mq/pr-2")
    after = world.plan()

    built = mq.build(world.git, world.github, world.steps, window=2)

    assert after[2].commit != steps[2].commit and after[2].tree == steps[2].tree
    assert built == {"pushed": [3], "kept": [2], "deleted": [1]}
    assert world.origin_ref("refs/heads/mq/pr-2") == before  # the tested commit stays
    assert world.origin_ref("refs/heads/mq/pr-1") is None
    assert _git(world.origin, "rev-parse", "mq/pr-3^{tree}") == world.squash(2, 3)[1]


def test_a_ref_that_join_did_not_write_stops_the_plan(world: World) -> None:
    world.join(1, {"a.txt": "a\n"})
    root = _git(world.origin, "rev-list", "--max-parents=0", "main")
    _git(world.origin, "update-ref", "refs/merge-queue/pr-9", root)
    world.git.fetch()
    with pytest.raises(mq.QueueError, match="refs/merge-queue/pr-9 is not a merge-queue request"):
        mq.read_requests(world.git)
    assert main_exit(world, "plan") == 2


def test_the_commands_print_json_and_write_the_step_summary(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = world.origin.parent / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    head = world.pull(1, {"shared.txt": _LINES.replace("line 5\n", "line five\n")})
    message = world.origin.parent / "message.txt"
    message.write_text("fix: five\n", encoding="utf-8")
    assert main_exit(world, "join", "--pr", "1", "--sha", head, "--message-file", str(message)) == 0
    assert json.loads(capsys.readouterr().out) == {"joined": 1, "head": head}
    world.join(2, {"shared.txt": _LINES.replace("line 5\n", "LINE 5\n")})

    assert main_exit(world, "plan") == 0
    planned = json.loads(capsys.readouterr().out)
    assert "built" not in planned and world.origin_ref("refs/heads/mq/pr-1") is None
    assert [(s["pr"], s["state"]) for s in planned["steps"]] == [(1, "candidate"), (2, "held")]

    assert main_exit(world, "build", "--window", "1") == 0
    built = json.loads(capsys.readouterr().out)
    assert built["built"] == {"pushed": [1], "kept": [], "deleted": []}
    text = summary.read_text(encoding="utf-8")
    assert "| #1 | candidate |" in text and "| #2 | held | waits for #1 (`shared.txt`) |" in text
    assert "Candidates pushed: #1" in text

    assert main_exit(world, "leave", "--pr", "2") == 0
    assert json.loads(capsys.readouterr().out) == {"left": 2, "request": True}


def test_the_json_and_the_step_summary_show_the_retargeted_and_draft_reasons(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = world.origin.parent / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    for number in (1, 2, 3):
        world.join(number, {f"{number}.txt": f"{number}\n"})
    world.pulls[1]["base"]["ref"] = "release"
    world.pulls[2]["draft"] = True

    assert main_exit(world, "plan") == 0

    planned = json.loads(capsys.readouterr().out)["steps"]
    assert [(s["pr"], s["state"], s["reason"]) for s in planned] == [
        (1, "remove", "retargeted"),
        (2, "remove", "draft"),
        (3, "candidate", None),
    ]
    text = summary.read_text(encoding="utf-8")
    assert "| #1 | remove | retargeted |" in text and "| #2 | remove | draft |" in text


def _decoy(root: Path) -> tuple[Path, dict[str, str]]:
    """A separate repository, and ambient variables that point Git at it."""
    decoy = root / "decoy"
    _git(root, "init", "--quiet", "--initial-branch=main", str(decoy))
    (decoy / "decoy.txt").write_text("decoy\n", encoding="utf-8")
    _git(decoy, "add", "decoy.txt")
    _git(decoy, "commit", "--quiet", "-m", "decoy")
    dot = decoy / ".git"
    ambient = {"GIT_DIR": str(dot), "GIT_WORK_TREE": str(decoy), "GIT_COMMON_DIR": str(dot)}
    ambient |= {"GIT_INDEX_FILE": str(dot / "index"), "GIT_OBJECT_DIRECTORY": str(dot / "objects")}
    return decoy, ambient


def _state(decoy: Path) -> tuple[str, bytes]:
    """The refs and the index of ``decoy``, read with an explicit location."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    refs = subprocess.run(  # noqa: S603
        ["git", f"--git-dir={decoy / '.git'}", "for-each-ref", "--format=%(refname) %(objectname)"],
        env=clean,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout
    return refs, (decoy / ".git" / "index").read_bytes()


def test_queue_git_uses_its_checkout_whatever_the_environment_names(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy, ambient = _decoy(world.origin.parent)
    before = _state(decoy)
    world.join(1, {"a.txt": "a\n"})
    runner_head = _git(world.runner, "rev-parse", "HEAD")
    for name, value in ambient.items():
        monkeypatch.setenv(name, value)

    assert world.git.rev("HEAD") == runner_head
    steps = world.plan()
    assert mq.build(world.git, world.github, world.steps, window=5)["pushed"] == [1]

    assert world.origin_ref("refs/heads/mq/pr-1") == steps[1].commit
    assert _state(decoy) == before


def test_the_fixture_git_stays_in_its_temporary_repositories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy, ambient = _decoy(tmp_path)
    before = _state(decoy)
    for name, value in ambient.items():
        monkeypatch.setenv(name, value)

    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world")
    head = world.join(1, {"a.txt": "a\n"})

    assert world.origin_ref("refs/heads/pr-1") == head
    assert world.origin_ref("refs/merge-queue/pr-1")
    assert _state(decoy) == before


# --- part 2 (#1268): the verdict, the merge, the removal and the `on` mode -----------------------


def run_on(world: World, window: int = 5) -> dict:
    return mq.run_on(world.git, world.github, window)


def _writes(world: World) -> list[tuple[str, str]]:
    """The calls of part 2 that write: statuses, comments, labels and merges."""
    kinds = ("/statuses/", "/comments", "/labels", "/merge")
    return [(m, p) for m, p in world.calls if m != "GET" and any(k in p for k in kinds)]


def _run(name: str, conclusion: str | None, started: str, url: str = "") -> dict:
    status = "completed" if conclusion else "in_progress"
    return {
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "started_at": started,
        "html_url": url,
    }


def test_the_required_contexts_come_from_the_active_rules_without_the_queue(world: World) -> None:
    assert world.github.required_contexts() == ["lint", "commitlint"]
    world.contexts = None  # the rules cannot be read
    world.join(1, {"a.txt": "a\n"})
    with pytest.raises(mq.QueueError, match="HTTP 500"):
        run_on(world)
    assert main_exit(world, "build", "--mode", "on") == 2
    world.contexts = ["merge-queue"]  # the rules require nothing else
    with pytest.raises(mq.QueueError, match="require no check"):
        run_on(world)
    assert not _writes(world) and world.origin_ref("refs/heads/mq/pr-1") is None


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([_run("lint", "success", "1"), _run("lint", "failure", "2")], mq.FAILED),  # newest wins
        ([_run("lint", "failure", "1"), _run("lint", "success", "2")], mq.PASSED),  # a re-run
        ([_run("lint", "success", "1"), _run("lint", None, "2")], mq.PENDING),  # not finished
        ([_run("commitlint", "skipped", "1")], mq.PASSED),  # the one exemption
        ([_run("lint", "skipped", "1")], mq.FAILED),  # and only for commitlint
        ([], mq.PENDING),  # no run is pending, never passed
    ],
    ids=["newest-failure", "re-run", "unfinished", "commitlint-skipped", "lint-skipped", "none"],
)
def test_the_verdict_is_the_release_guards_rule_by_import(runs: list, expected: str) -> None:
    context = runs[0]["name"] if runs else "lint"
    assert mq.checks.__file__ == str(_REPO / "scripts" / "verify_postmerge_checks.py")
    assert mq.verdict(runs, [context])[0] == expected


def test_a_failure_counts_only_when_every_candidate_ahead_passed(world: World) -> None:
    ok, bad, wait = mq.PASSED, mq.FAILED, mq.PENDING
    assert mq.judge_train([ok, bad, bad]) == [ok, bad, wait]
    assert mq.judge_train([wait, bad]) == [wait, wait]
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    run_on(world)  # builds both; no runs yet, so nothing is judged
    world.passing(world.origin_ref("refs/heads/mq/pr-2"), lint="failure")

    report = run_on(world)

    assert report["verdicts"] == {1: wait, 2: wait} and not world.comments
    assert world.origin_ref("refs/merge-queue/pr-2"), "#2 may have failed because of #1"


def test_passed_candidates_at_the_front_merge_in_order_in_one_run(world: World) -> None:
    heads = {n: world.join(n, {f"{n}.txt": f"{n}\n"}) for n in (1, 2, 3)}
    run_on(world)
    trees = {n: _git(world.origin, "rev-parse", f"mq/pr-{n}^{{tree}}") for n in (1, 2, 3)}
    world.pass_candidates()

    report = run_on(world)

    assert [number for number, _, _ in world.merged] == [1, 2, 3]
    for number, commit, payload in world.merged:
        assert payload == {
            "merge_method": "squash",
            "sha": heads[number],
            "commit_title": f"pr {number} (#{number})",
            "commit_message": f"squash message of #{number}",
        }
        assert _git(world.origin, "rev-parse", f"{commit}^{{tree}}") == trees[number]
        assert (heads[number], "success") in [(c, s) for c, s, _ in world.statuses]
    assert [m["pr"] for m in report["merged"]] == [1, 2, 3]
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")
    assert not world.labels and not world.comments


def test_a_tree_that_differs_after_a_merge_fails_the_run_and_merges_nothing_more(
    world: World,
) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    run_on(world)
    candidate = world.origin_ref("refs/heads/mq/pr-1")
    world.pass_candidates()
    world.skew = True

    with pytest.raises(mq.QueueError) as error:
        run_on(world)

    (merged,) = [commit for _, commit, _ in world.merged]
    tree = _git(world.runner, "rev-parse", f"{candidate}^{{tree}}")
    assert merged in str(error.value) and candidate in str(error.value) and tree in str(error.value)
    assert world.origin_ref("refs/merge-queue/pr-2"), "#2 waits for a run that can trust main"
    ((number, body),) = world.comments  # the merged pull request says so, where people look
    assert number == 1 and merged in body and tree in body


def test_main_that_moved_after_the_verdict_stops_the_merge_and_rebuilds(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    write, moved = world.github.set_status, []

    def move_main_then_write(commit: str, state: str, description: str) -> None:
        if state == "success" and not moved:  # a direct merge lands after the verdict
            moved.append(world.commit("main", {"README": "moved on\n"}))
        write(commit, state, description)

    monkeypatch.setattr(world.github, "set_status", move_main_then_write)
    run_on(world)

    assert not world.merged, "the candidate was tested on the old main, not this one"
    assert world.origin_ref("refs/merge-queue/pr-1") and not world.comments
    assert _git(world.origin, "rev-parse", "mq/pr-1^") == moved[0], "rebuilt on the new main"


def test_a_refused_merge_removes_the_pull_request_and_quotes_github(world: World) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    world.refusal = (405, 'Required status check "lint" is expected.')

    report = run_on(world)

    assert report["removed"] == [{"pr": 1, "reason": "merge-refused"}] and not world.merged
    ((number, body),) = world.comments
    assert number == 1 and '> Required status check "lint" is expected.' in body
    assert (head, "failure") == world.statuses[-1][:2]
    assert world.origin_ref("refs/merge-queue/pr-1") is None


def test_a_failed_front_is_removed_with_one_comment_naming_the_checks(world: World) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    run_on(world)
    world.passing(world.origin_ref("refs/heads/mq/pr-1"), lint="failure")

    report = run_on(world)
    run_on(world)  # a second run comments no second time

    assert report["removed"][0] == {"pr": 1, "reason": "failed-checks"}
    ((number, body),) = world.comments
    assert number == 1 and "- `lint` concluded `failure`: https://ci.example/lint" in body
    assert "To rejoin" in body and "-f pr=1" in body
    assert [s for c, s, _ in world.statuses if c == head][-1] == "failure"
    assert world.origin_ref("refs/heads/mq/pr-1") is None
    # The train behind is built again without it: #2 now sits on `main` alone.
    assert _git(world.origin, "rev-parse", "mq/pr-2^{tree}") == world.squash(2)[0]


def test_a_conflict_and_a_moved_head_are_removed_with_their_reason(world: World) -> None:
    world.join(1, {"shared.txt": _LINES.replace("line 5\n", "line five\n")})
    pinned = world.join(2, {"b.txt": "b\n"})
    world.commit("main", {"shared.txt": _LINES.replace("line 5\n", "LINE 5\n")})
    world.pulls[2]["head"]["sha"] = world.commit("pr-2", {"b.txt": "pushed after the join\n"})

    run_on(world)

    bodies = dict(world.comments)
    assert len(world.comments) == 2
    assert "conflicts with `main` in `shared.txt`" in bodies[1]
    assert f"its head moved after the join, which pinned `{pinned}`" in bodies[2]
    assert all("To rejoin" in body for body in bodies.values())


def test_a_held_and_a_queued_pull_request_are_pending_and_labelled(world: World) -> None:
    head1 = world.join(1, {"shared.txt": _LINES.replace("line 5\n", "line five\n")})
    head2 = world.join(2, {"shared.txt": _LINES.replace("line 5\n", "LINE 5\n")})
    head3 = world.join(3, {"c.txt": "c\n"})

    run_on(world)

    latest = {commit: description for commit, _, description in world.statuses}
    assert {state for _, state, _ in world.statuses} == {"pending"}
    assert latest[head2] == "held: waits for #1"
    assert (
        latest[head1] == "place 1 of 3 in the train"
        and latest[head3] == "place 3 of 3 in the train"
    )
    assert world.labels == {1, 2, 3} and not world.comments

    mq.leave(world.github, 3)
    run_on(world)
    assert world.labels == {1, 2}, "the label goes when the pull request leaves"


def test_a_request_whose_head_is_now_a_fork_is_removed(world: World) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.pulls[1]["head"]["repo"] = {"full_name": "someone/tether"}

    assert world.plan()[1].reason == "fork"
    run_on(world)
    assert "its head is not in this repository" in world.comments[0][1]
    assert world.origin_ref("refs/heads/mq/pr-1") is None


def test_a_pull_request_that_left_during_the_run_is_not_merged(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    read = world.github.check_runs

    def leave_then_read(commit: str) -> list:
        mq.leave(world.github, 1)  # a leave lands after this pass read the requests
        return read(commit)

    monkeypatch.setattr(world.github, "check_runs", leave_then_read)
    run_on(world)
    assert not world.merged and world.origin_ref("refs/heads/mq/pr-1") is None


def test_a_closed_pull_request_leaves_quietly(world: World) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pulls[1]["state"] = "closed"  # merged the direct way, around the queue
    world.statuses.clear()

    assert run_on(world)["removed"] == [{"pr": 1, "reason": "closed"}]
    assert not world.comments and head not in [c for c, _, _ in world.statuses]
    assert not world.labels and world.origin_ref("refs/merge-queue/pr-1") is None


def _observe_scenario(world: World, kind: str) -> None:
    """Set up a state in which `on` mode would write ``kind``."""
    five = {"shared.txt": _LINES.replace("line 5\n", "line five\n")}
    other = {"shared.txt": _LINES.replace("line 5\n", "LINE 5\n")}
    world.join(1, five if kind in ("conflict", "held") else {"a.txt": "a\n"})
    if kind in ("merge", "failed", "refused", "label-gone"):
        run_on(world)
        world.pass_candidates(**({"lint": "failure"} if kind == "failed" else {}))
    world.refusal = (405, "no") if kind == "refused" else None
    if kind == "conflict":
        world.commit("main", other)
    elif kind == "held":
        world.join(2, other)
    elif kind == "label-gone":
        mq.leave(world.github, 1)
    world.calls.clear()
    world.statuses.clear()
    world.comments.clear()


@pytest.mark.parametrize("kind", ["merge", "failed", "refused", "conflict", "held", "label-gone"])
def test_observe_mode_writes_no_status_comment_label_or_merge(world: World, kind: str) -> None:
    _observe_scenario(world, kind)
    labels, merged = set(world.labels), list(world.merged)

    assert main_exit(world, "build") == 0  # the default mode is observe
    assert main_exit(world, "build", "--mode", "observe") == 0

    assert not _writes(world), kind
    assert (world.labels, world.merged, world.comments) == (labels, merged, [])


def test_the_on_mode_command_prints_what_it_merged(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = world.origin.parent / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    world.join(1, {"a.txt": "a\n"})
    assert main_exit(world, "build", "--mode", "on") == 0
    world.pass_candidates()
    capsys.readouterr()

    assert main_exit(world, "build", "--mode", "on") == 0

    assert [m["pr"] for m in json.loads(capsys.readouterr().out)["merged"]] == [1]
    assert "Merged: #1" in summary.read_text(encoding="utf-8")


def test_a_rejoin_during_the_run_merges_the_new_request_and_not_the_old(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    read, raced = world.github.check_runs, []

    def rejoin_then_read(commit: str) -> list:
        if not raced:  # a leave and a rejoin land after the pass read the requests
            raced.append(mq.leave(world.github, 1))
            mq.join(world.github, 1, head, "the replacement message")
        return read(commit)

    monkeypatch.setattr(world.github, "check_runs", rejoin_then_read)
    run_on(world)

    ((_, _, payload),) = world.merged
    assert payload["commit_message"] == "the replacement message"


def test_a_rejoin_during_the_run_is_not_removed_for_the_old_candidate(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates(lint="failure")
    read, raced = world.github.check_runs, []

    def rejoin_then_read(commit: str) -> list:
        if not raced:  # the author leaves and rejoins at a corrected head mid-pass
            raced.append(mq.leave(world.github, 1))
            world.pulls[1]["head"]["sha"] = world.commit("pr-1", {"a.txt": "fixed\n"})
            mq.join(world.github, 1, world.pulls[1]["head"]["sha"], "message")
        return read(commit)

    monkeypatch.setattr(world.github, "check_runs", rejoin_then_read)
    run_on(world)

    assert world.origin_ref("refs/merge-queue/pr-1"), "the new request is judged on its own"
    assert not world.comments and "failure" not in [s for _, s, _ in world.statuses]


# --- #1480: one write boundary and a durable removal comment -------------------------------------


def _race_the_take(world: World, monkeypatch: pytest.MonkeyPatch, race) -> None:
    """Run ``race`` once, just before the first atomic push: after the last read of the pass."""
    update, raced = world.git.update_refs, []

    def race_then_update(moves: dict) -> bool:
        if not raced:
            raced.append(race())
        return update(moves)

    monkeypatch.setattr(world.git, "update_refs", race_then_update)


def test_a_rejoin_just_before_the_merge_never_merges_the_old_message(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()

    def rejoin() -> None:
        mq.leave(world.github, 1)
        mq.join(world.github, 1, head, "the replacement message")

    _race_the_take(world, monkeypatch, rejoin)
    run_on(world)

    ((_, _, payload),) = world.merged
    assert payload["commit_message"] == "the replacement message"
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue")


def test_a_leave_just_before_the_merge_merges_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    _race_the_take(world, monkeypatch, lambda: mq.leave(world.github, 1))

    run_on(world)

    assert not world.merged and not world.comments
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")


def test_a_leave_after_the_take_is_too_late_and_the_merge_goes_on(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    read, left = world.github.main_commit, []

    def leave_then_read() -> str:
        left.append(mq.leave(world.github, 1))  # the request is taken: nothing to delete
        return read()

    monkeypatch.setattr(world.github, "main_commit", leave_then_read)
    run_on(world)

    assert left[0] == {"request": False}
    ((_, _, payload),) = world.merged
    assert payload["commit_message"] == "squash message of #1"


def test_a_rejoin_just_before_a_removal_keeps_the_replacement_request(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates(lint="failure")

    def rejoin() -> None:
        mq.leave(world.github, 1)
        world.pulls[1]["head"]["sha"] = world.commit("pr-1", {"a.txt": "fixed\n"})
        mq.join(world.github, 1, world.pulls[1]["head"]["sha"], "message")

    _race_the_take(world, monkeypatch, rejoin)
    run_on(world)

    request = mq.read_requests(world.git)[0]
    assert request.head == world.pulls[1]["head"]["sha"], "the new request is judged on its own"
    assert not world.comments and "failure" not in [s for _, s, _ in world.statuses]


@pytest.mark.parametrize("failure", ["refused", "lost"])
def test_a_failed_removal_comment_is_written_exactly_once_by_a_later_run(
    world: World, failure: str
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.passing(world.origin_ref("refs/heads/mq/pr-1"), lint="failure")
    world.comment_failures = [failure]  # "lost": the comment lands, but its reply fails

    assert main_exit(world, "build", "--mode", "on") == 2
    assert world.origin_ref("refs/merge-queue/pr-1") is None, "out of the queue"
    assert world.origin_ref("refs/merge-queue/pending/pr-1"), "the comment is still owed"
    assert mq.leave(world.github, 1) == {"request": False}, "a leave cannot drop what is owed"

    report = run_on(world)
    run_on(world)

    assert report["finished"] == [{"pr": 1, "action": "remove"}]
    ((number, body),) = world.comments
    assert number == 1 and "- `lint` concluded `failure`" in body and "To rejoin" in body
    assert [s for c, s, _ in world.statuses if c == head][-1] == "failure"
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")
    assert not world.labels


def test_a_merge_call_that_errors_puts_the_request_back(world: World) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    world.refusal = (502, "bad gateway")  # no verdict from GitHub: an error, not a refusal

    with pytest.raises(mq.QueueError, match="HTTP 502"):
        run_on(world)
    assert world.origin_ref("refs/merge-queue/pending/pr-1") and not world.merged

    report = run_on(world)

    assert report["finished"] == [{"pr": 1, "action": "merge"}]
    ((_, _, payload),) = world.merged
    assert payload["commit_message"] == "squash message of #1" and not world.comments
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")


def test_a_ref_update_that_fails_for_another_reason_is_an_error(world: World) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.git.fetch()
    (request,) = mq.read_requests(world.git)
    world.git.remote = str(world.origin.parent / "missing.git")

    with pytest.raises(mq.QueueError):
        mq.take(world.git, request, mq.REMOVE)


@pytest.mark.parametrize(("count", "tagged"), [(1000, None), (1050, 1049)], ids=["1000", "page-11"])
def test_the_comment_lookup_reads_every_page(world: World, count: int, tagged: int | None) -> None:
    world.comments = [
        (1, f"comment {i}" + (" <!-- tag -->" if i == tagged else "")) for i in range(count)
    ]

    assert world.github.commented(1, "<!-- tag -->") is (tagged is not None)
    pages = [p for m, p in world.calls if m == "GET" and "/comments?" in p]
    assert len(pages) == count // 100 + 1


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Body.\n\nCloses #1485", [1485]),
        ("Body.\n\nfixes #3, closes #4 and #5.\nResolved: #3", [3, 4, 5]),
        ("Fixes #6, closes #6", [6]),  # once each, within a line too
        ("This does not close #7; #8 stays open.\nRefs #9", []),  # a sentence names nothing
        ("Closes #10 because it is done", []),  # a closing line holds only references
        ("Fixes other/repo#11", []),  # another repository's issue is not the queue's to name
    ],
    ids=["trailer", "several", "same-line", "negated", "sentence", "other-repo"],
)
def test_the_closing_lines_of_a_squash_message_name_the_issues(message: str, expected) -> None:
    assert mq.closing_issues(message) == expected


def test_a_merge_comments_once_with_the_issues_its_message_closes(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = world.pull(1, {"a.txt": "a\n"})
    message = "It says why.\n\nThis does not close #7.\n\nCloses #1485"
    mq.join(world.github, 1, head, message)
    world.join(2, {"b.txt": "b\n"})  # its message names no issue: it gets no comment
    run_on(world)
    world.pass_candidates()
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    assert main_exit(world, "build", "--mode", "on") == 0

    assert [number for number, _, _ in world.merged] == [1, 2]
    ((number, body),) = world.comments
    assert number == 1 and "- #1485" in body and "#7" not in body and "*completed*" in body
    assert "Issues to close by hand: #1485" in summary.read_text(encoding="utf-8")
    assert not [p for m, p in world.calls if p.startswith("/issues/1485")], "no Issues permission"


def _join_closing(world: World, number: int, closes: int) -> None:
    head = world.pull(number, {f"{number}.txt": f"{number}\n"})
    mq.join(world.github, number, head, f"Body.\n\nFixes #{closes}")


@pytest.mark.parametrize("failure", ["fail", "lost"])
def test_a_failed_close_by_hand_comment_does_not_stop_the_queue(world: World, failure: str) -> None:
    _join_closing(world, 1, 42)
    world.join(2, {"b.txt": "b\n"})
    run_on(world)
    world.pass_candidates()
    world.comment_failures = [failure]  # "lost": the comment lands, but its reply fails

    report = run_on(world)

    assert [number for number, _, _ in world.merged] == [1, 2], "the train behind goes on"
    (first, _) = report["merged"]
    assert first["close_by_hand"] == [42] and "HTTP 502" in first["close_by_hand_error"]
    summary = mq._summary(report)
    assert "Issues to close by hand: #42" in summary
    assert "The close-by-hand comment on #1 failed" in summary
    assert len(world.comments) == (failure == "lost")
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")


def test_a_failed_close_by_hand_comment_still_compares_the_landed_tree(world: World) -> None:
    _join_closing(world, 1, 42)
    run_on(world)
    world.pass_candidates()
    world.comment_failures = ["fail"]
    world.skew = True

    with pytest.raises(mq.QueueError, match="merging nothing more"):
        run_on(world)
    ((number, body),) = world.comments
    assert number == 1 and "merged a tree it did not test" in body


def test_a_merge_that_a_later_run_finishes_writes_the_comment_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _join_closing(world, 1, 42)
    run_on(world)
    world.pass_candidates()
    remove, calls = world.github.remove_label, []

    def fail_once(number: int) -> None:  # the run stops after the comment, before the clear
        calls.append(number)
        if len(calls) == 1:
            raise mq.QueueError("label delete failed")
        remove(number)

    monkeypatch.setattr(world.github, "remove_label", fail_once)
    with pytest.raises(mq.QueueError, match="label delete failed"):
        run_on(world)
    assert world.merged and world.origin_ref("refs/merge-queue/pending/pr-1"), "still owed"

    report = run_on(world)
    run_on(world)

    assert report["finished"] == [{"pr": 1, "action": "merge", "close_by_hand": [42]}]
    assert "Issues to close by hand: #42" in mq._summary(report), "the recovered run lists it"
    ((number, body),) = world.comments
    assert number == 1 and "- #42" in body
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")


@pytest.mark.parametrize("stop", ["clear", "tree"])
def test_a_merge_that_a_later_run_finishes_still_compares_the_landed_tree(
    world: World, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    run_on(world)
    candidate = world.origin_ref("refs/heads/mq/pr-1")
    tree = _git(world.runner, "rev-parse", f"{candidate}^{{tree}}")
    world.pass_candidates()
    world.skew = True  # `main` gets a tree that differs from the candidate's
    name = "tree_of" if stop == "tree" else "remove_label"
    real, calls = getattr(world.github, name), []

    def fail_once(*args: object) -> object:  # the run stops after the merge, before the clear
        if world.merged and not calls:
            calls.append(args)
            raise mq.QueueError(f"{name} failed")
        return real(*args)

    monkeypatch.setattr(world.github, name, fail_once)
    with pytest.raises(mq.QueueError, match=f"{name} failed"):
        run_on(world)
    (merged,) = [commit for _, commit, _ in world.merged]
    assert world.origin_ref("refs/merge-queue/pending/pr-1"), "the merge is still to finish"

    with pytest.raises(mq.QueueError, match="merging nothing more") as error:
        run_on(world)
    assert merged in str(error.value) and candidate in str(error.value) and tree in str(error.value)
    assert len(world.merged) == 1 and world.origin_ref("refs/merge-queue/pr-2"), "#2 waits"
    ((number, body),) = world.comments  # once, however many runs finish it
    assert number == 1 and "merged a tree it did not test" in body and tree in body
    assert world.origin_ref("refs/merge-queue/pending/pr-1") is None, "finished"


def test_a_pending_merge_that_records_no_candidate_fails_once_and_does_not_stall(
    world: World,
) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.git.fetch()
    (request,) = mq.read_requests(world.git)
    assert mq.take(world.git, request, mq.MERGE), "a take that names no tested candidate"
    main = world.origin_ref("refs/heads/main")
    world.pulls[1] |= {"state": "closed", "merged": True, "merge_commit_sha": main}
    world.join(2, {"b.txt": "b\n"})

    with pytest.raises(mq.QueueError, match="records no tested candidate") as error:
        run_on(world)
    assert "merging nothing more" in str(error.value) and main in str(error.value)
    assert not world.merged, "nothing merges in the run that could not check the tree"
    ((number, body),) = world.comments  # never a pass: a person reads why it was not checked
    assert number == 1 and "could not check" in body and main in body
    assert world.origin_ref("refs/merge-queue/pending/pr-1") is None, "it does not stall"

    run_on(world)
    world.pass_candidates()
    run_on(world)

    assert [number for number, _, _ in world.merged] == [2], "the next runs go on"
    assert len(world.comments) == 1


def _last_status(world: World, head: str) -> str:
    """The state of the last ``merge-queue`` status written on ``head``."""
    return [state for commit, state, _ in world.statuses if commit == head][-1]


def test_main_that_moved_after_the_verdict_does_not_leave_success_on_the_head(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    write = world.github.set_status

    def move_main_then_write(commit: str, state: str, description: str) -> None:
        write(commit, state, description)
        if state == "success":  # a direct merge lands after the verdict was written
            world.commit("main", {"README": "moved on\n"})
            monkeypatch.setattr(world.github, "set_status", write)

    monkeypatch.setattr(world.github, "set_status", move_main_then_write)
    restore, seen = mq._restore, []

    def restore_and_stop(git: mq.Git, pending: mq.Pending) -> None:
        seen.append(_last_status(world, head))
        restore(git, pending)
        raise SystemExit("the run stops right after the restore")

    monkeypatch.setattr(mq, "_restore", restore_and_stop)
    with pytest.raises(SystemExit):
        run_on(world)

    assert not world.merged and seen == ["pending"], "withdrawn before the request went back"
    assert _last_status(world, head) == "pending"


@pytest.mark.parametrize("where", ["main", "merge"])
def test_a_call_that_raises_after_the_verdict_does_not_leave_success_on_the_head(
    world: World, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    if where == "merge":
        world.refusal = (502, "bad gateway")
    else:
        monkeypatch.setattr(world.github, "main_commit", Mock(side_effect=mq.QueueError("lost")))

    with pytest.raises(mq.QueueError):
        run_on(world)

    assert "success" in [state for commit, state, _ in world.statuses if commit == head]
    assert _last_status(world, head) == "pending" and not world.merged
    assert world.origin_ref("refs/merge-queue/pending/pr-1"), "the next run finishes the take"


def test_a_failed_withdrawal_names_both_errors(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    world.refusal = (502, "bad gateway")
    write = world.github.set_status

    def fail_after_success(commit: str, state: str, description: str) -> None:
        if state != "success":
            raise mq.QueueError("POST /statuses returned HTTP 502")
        write(commit, state, description)

    monkeypatch.setattr(world.github, "set_status", fail_after_success)
    with pytest.raises(mq.QueueError, match=r"merge returned HTTP 502.*could not be withdrawn"):
        run_on(world)


def test_a_later_run_that_puts_a_merge_back_withdraws_its_success_first(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    monkeypatch.setattr(world.github, "main_commit", Mock(side_effect=SystemExit("killed")))
    with pytest.raises(SystemExit):  # the run dies between the success and the merge call
        run_on(world)
    assert _last_status(world, head) == "success"
    monkeypatch.undo()
    restore, seen = mq._restore, []

    def restore_and_stop(git: mq.Git, pending: mq.Pending) -> None:
        seen.append(_last_status(world, head))
        restore(git, pending)
        raise SystemExit("the later run stops right after the restore")

    monkeypatch.setattr(mq, "_restore", restore_and_stop)
    with pytest.raises(SystemExit):
        run_on(world)

    assert seen == ["pending"] and not world.merged


def test_a_status_write_that_keeps_failing_keeps_the_take_until_it_succeeds(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates()
    monkeypatch.setattr(world.github, "main_commit", Mock(side_effect=SystemExit("killed")))
    with pytest.raises(SystemExit):  # the run dies between the success and the merge call
        run_on(world)
    monkeypatch.undo()
    monkeypatch.setattr(
        world.github, "set_status", Mock(side_effect=mq.QueueError("POST /statuses failed"))
    )

    for _ in range(2):  # GitHub keeps refusing: the take stays, nothing merges or goes back
        with pytest.raises(mq.QueueError, match="POST /statuses failed"):
            run_on(world)
        assert world.origin_ref("refs/merge-queue/pending/pr-1") and not world.merged
        assert world.origin_ref("refs/merge-queue/pr-1") is None
    assert _last_status(world, head) == "success", "nothing could withdraw it"
    monkeypatch.undo()
    before = len(world.statuses)

    run_on(world)

    after = [state for commit, state, _ in world.statuses[before:] if commit == head]
    assert after[0] == "pending" and world.merged, "withdrawn first, then judged and merged"
