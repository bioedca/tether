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
        self.scanning: list = []  # the `code_scanning` rules of `main`: none unless a test adds one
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

    def require_scan(self, *tools: str) -> None:
        """Add a ``code_scanning`` rule to ``main`` that requires a result of each of ``tools``."""
        thresholds = {"alerts_threshold": "errors", "security_alerts_threshold": "high_or_higher"}
        listed = [{"tool": tool} | thresholds for tool in tools]
        self.scanning.append(
            {"type": "code_scanning", "parameters": {"code_scanning_tools": listed}}
        )

    def scanned(
        self, commit: str, tool: str = "CodeQL", conclusion: str | None = "success"
    ) -> None:
        """Give ``commit`` a check run of ``tool``: finished, or still running with ``None``."""
        self.runs.setdefault(commit, []).append(_run(tool, conclusion, "2026-12-22T10:00:00Z"))

    def unscanned(self, number: int, files: dict[str, str]) -> str:
        """Join a pull request whose head has finished every check and was never analyzed."""
        head = self.join(number, files)
        self.passing(head)
        return head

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
            return 200, json.dumps(rules + self.scanning).encode()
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


def _fail_front(world: World, number: int = 1) -> str:
    """Fail ``lint`` on the commit that ``mq/pr-N`` holds now, and return that commit."""
    tip = world.origin_ref(f"refs/heads/mq/pr-{number}")
    assert tip is not None
    world.passing(tip, lint="failure")
    return tip


def _removals(world: World) -> list[tuple[int, str]]:
    """The removal comments, without the comment of a second attempt."""
    return [(n, body) for n, body in world.comments if "removed this pull request" in body]


def test_a_front_that_fails_twice_is_removed_with_one_comment_naming_the_checks(
    world: World,
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    run_on(world)
    first = _fail_front(world)
    assert run_on(world)["retried"] == [{"pr": 1, "candidate": first}]  # tested once more first
    _fail_front(world)

    report = run_on(world)
    run_on(world)  # a later run comments no second time

    assert report["removed"][0] == {"pr": 1, "reason": "failed-checks"}
    assert len(world.comments) == 2, "the comment of the second attempt, then one removal"
    ((number, body),) = _removals(world)
    assert number == 1 and "- `lint` concluded `failure`: https://ci.example/lint" in body
    assert "in the second run of the same tree" in body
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


@pytest.mark.parametrize("attempt", [1, 2], ids=["first-failure", "second-failure"])
def test_a_rejoin_during_the_run_is_not_tested_again_or_removed_for_the_old_candidate(
    world: World, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    world.pass_candidates(lint="failure")
    if attempt == 2:
        assert run_on(world)["retried"], "the first failure is tested once more"
        world.pass_candidates(lint="failure")
    written = list(world.comments)  # nothing yet, or the comment of the second attempt
    read, raced = world.github.check_runs, []

    def rejoin_then_read(commit: str) -> list:
        if not raced:  # the author leaves and rejoins at a corrected head mid-pass
            raced.append(mq.leave(world.github, 1))
            world.pulls[1]["head"]["sha"] = world.commit("pr-1", {"a.txt": "fixed\n"})
            mq.join(world.github, 1, world.pulls[1]["head"]["sha"], "message")
        return read(commit)

    monkeypatch.setattr(world.github, "check_runs", rejoin_then_read)
    report = run_on(world)

    assert world.origin_ref("refs/merge-queue/pr-1"), "the new request is judged on its own"
    assert world.comments == written and "failure" not in [s for _, s, _ in world.statuses]
    assert report["retried"] == [] and report["removed"] == []
    tip = world.origin_ref("refs/heads/mq/pr-1")
    assert _git(world.origin, "rev-parse", f"{tip}^{{tree}}") == world.squash(1)[0]
    assert mq.ATTEMPT not in _git(world.origin, "show", "-s", "--format=%B", tip)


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
    assert run_on(world)["retried"], "the first failure is tested once more"
    world.pass_candidates(lint="failure")
    written = list(world.comments)  # the comment of the second attempt

    def rejoin() -> None:
        mq.leave(world.github, 1)
        world.pulls[1]["head"]["sha"] = world.commit("pr-1", {"a.txt": "fixed\n"})
        mq.join(world.github, 1, world.pulls[1]["head"]["sha"], "message")

    _race_the_take(world, monkeypatch, rejoin)
    run_on(world)

    request = mq.read_requests(world.git)[0]
    assert request.head == world.pulls[1]["head"]["sha"], "the new request is judged on its own"
    assert world.comments == written and "failure" not in [s for _, s, _ in world.statuses]


@pytest.mark.parametrize("failure", ["refused", "lost"])
def test_a_failed_removal_comment_is_written_exactly_once_by_a_later_run(
    world: World, failure: str
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    first = _fail_front(world)
    assert run_on(world)["retried"] == [{"pr": 1, "candidate": first}]  # tested once more first
    _fail_front(world)
    world.comment_failures = [failure]  # "lost": the comment lands, but its reply fails

    assert main_exit(world, "build", "--mode", "on") == 2
    assert world.origin_ref("refs/merge-queue/pr-1") is None, "out of the queue"
    assert world.origin_ref("refs/merge-queue/pending/pr-1"), "the comment is still owed"
    assert mq.leave(world.github, 1) == {"request": False}, "a leave cannot drop what is owed"

    report = run_on(world)
    run_on(world)

    assert report["finished"] == [{"pr": 1, "action": "remove"}]
    assert len(world.comments) == 2, "the comment of the second attempt, then one removal"
    ((number, body),) = _removals(world)
    assert number == 1 and "- `lint` concluded `failure`" in body and "To rejoin" in body
    assert "in the second run of the same tree" in body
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


# --- ADR-0177: a head with no code-scanning result is left out before a candidate is built -------


def _head_reads(world: World, head: str) -> list[str]:
    """The check-run reads that the queue made for ``head``."""
    return [path for _, path in world.calls if f"/commits/{head}/check-runs" in path]


def test_the_scanning_tools_come_from_the_code_scanning_rules_once_each_in_order(
    world: World,
) -> None:
    assert world.github.scanning_tools() == [], "the fake has no such rule unless a test adds one"
    world.require_scan("CodeQL", "Other")
    world.scanning.append({"type": "code_scanning"})  # an unreadable rule beside readable ones
    world.require_scan("Other", "Alpha", "CodeQL")
    named = {"parameters": {"code_scanning_tools": [{"tool": "Elsewhere"}]}}
    world.scanning.append({"type": "code_quality"} | named)  # the type decides, not the shape

    assert world.github.scanning_tools() == ["CodeQL", "Other", "Alpha"], "the order of the rules"
    assert world.github.scanning_tools([{"type": "code_scanning"} | named]) == ["Elsewhere"]
    assert world.github.required_contexts() == ["lint", "commitlint"], "the contexts are untouched"
    world.contexts = None  # the rules cannot be read: an error, as for every call
    with pytest.raises(mq.QueueError, match="HTTP 500"):
        world.github.scanning_tools()


def test_the_unscanned_tools_have_no_completed_run_and_no_conclusion_is_judged() -> None:
    runs = [_run("CodeQL", "failure", "1"), _run("Other", None, "1"), _run("lint", "success", "1")]
    assert mq.unscanned(runs, ["CodeQL", "Other", "Third"]) == ["Other", "Third"]
    assert mq.unscanned(runs, []) == [] and mq.unscanned([], ["CodeQL"]) == ["CodeQL"]
    odd = [{"name": ["CodeQL"], "status": "completed"}, {"status": "completed"}]
    assert mq.unscanned(odd, ["CodeQL"]) == ["CodeQL"], "a name that is no string names no tool"
    part = [_run("Analyze (CodeQL)", "success", "1")]
    assert mq.unscanned(part, ["CodeQL"]) == ["CodeQL"], "only the whole name is the tool"


def test_the_removal_comment_names_one_two_or_three_tools_in_a_sentence() -> None:
    assert mq._named(["a"]) == "`a`" and mq._named(["a", "b"]) == "`a` and `b`"
    assert mq._named(["a", "b", "c"]) == "`a`, `b` and `c`"


def test_the_plan_removes_an_unscanned_request_after_head_moved_and_before_any_merge(
    world: World,
) -> None:
    world.join(1, {"shared.txt": _LINES.replace("line 5\n", "line five\n")})
    world.join(2, {"b.txt": "b\n"})
    world.join(3, {"c.txt": "c\n"})
    world.commit("main", {"shared.txt": _LINES.replace("line 5\n", "LINE 5\n")})  # #1 conflicts
    world.pulls[2]["head"]["sha"] = world.commit("pr-2", {"b.txt": "pushed after the join\n"})
    world.git.fetch()
    base = world.git.rev("refs/remotes/origin/main")
    requests = mq.read_requests(world.git)
    missing = {1: ["CodeQL"], 2: ["CodeQL"]}

    planned = mq.plan(world.git, base, requests, world.pulls, REPO, missing)

    steps = {step.pr: step for step in planned}
    assert (steps[1].state, steps[1].reason) == (mq.REMOVE, "no-code-scanning")
    assert steps[1].tools == ("CodeQL",) and steps[1].paths == (), "it was never merged"
    assert (steps[2].reason, steps[2].tools) == ("head-moved", ())
    assert (steps[3].state, steps[3].tree) == (mq.CANDIDATE, world.squash(3)[0])
    assert world.plan()[1].reason == "conflict-with-main", "no argument, so no screen"


def test_a_head_with_no_code_scanning_result_is_removed_before_any_candidate_is_built(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.require_scan("CodeQL")
    head = world.unscanned(1, {"a.txt": "a\n"})
    world.scanned(world.join(2, {"b.txt": "b\n"}))
    push, pushed = world.git.push, []

    def record_then_push(commit: str, branch: str) -> None:
        pushed.append(branch)
        push(commit, branch)

    monkeypatch.setattr(world.git, "push", record_then_push)

    report = run_on(world)
    run_on(world)  # a later run comments no second time

    assert report["removed"] == [{"pr": 1, "reason": "no-code-scanning"}]
    assert pushed == ["mq/pr-2"], "no candidate of #1 was built or pushed"
    assert world.origin_ref("refs/heads/mq/pr-1") is None
    assert world.origin_ref("refs/merge-queue/pr-1") is None
    assert world.origin_ref("refs/merge-queue/pending/pr-1") is None
    ((number, body),) = world.comments
    assert number == 1 and f"its head `{head}` has no result from `CodeQL`" in body
    assert "which the rules of `main` require, and no check run on that head is still" in body
    assert "a new push to the branch starts one" in body and "Wait for" not in body
    assert "To rejoin, merge `main` into the branch" in body and "-f pr=1" in body
    assert report["unscreened"] == [], "both heads were judged"
    assert _last_status(world, head) == "failure" and world.labels == {2}
    # The request behind is built without it: #2 sits on `main` alone.
    assert _git(world.origin, "rev-parse", "mq/pr-2^") == world.origin_ref("refs/heads/main")
    assert _git(world.origin, "rev-parse", "mq/pr-2^{tree}") == world.squash(2)[0]


_ANALYZE = "Analyze (python)"  # a job of the analysis; the tool posts `CodeQL` at its first upload


@pytest.mark.parametrize("status", ["queued", "in_progress"])
@pytest.mark.parametrize("ends", ["with-the-result", "without-a-result"])
def test_a_head_is_not_judged_while_a_check_run_on_it_is_queued_or_running(
    world: World,
    status: str,
    ends: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    summary = world.origin.parent / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    world.require_scan("CodeQL")
    head = world.unscanned(1, {"a.txt": "a\n"})
    world.scanned(world.join(2, {"b.txt": "b\n"}))
    world.runs[head].append(_run(_ANALYZE, None, "2026-12-22T10:00:00Z") | {"status": status})

    assert main_exit(world, "build", "--mode", "on") == 0  # the analysis is still on its way

    report = json.loads(capsys.readouterr().out)
    assert report["removed"] == [] and report["unscreened"] == [1] and not world.comments
    assert "Not judged yet for a code-scanning result: #1" in summary.read_text(encoding="utf-8")
    assert world.origin_ref("refs/heads/mq/pr-1") and world.origin_ref("refs/merge-queue/pr-1")
    assert _last_status(world, head) == "pending"

    world.runs[head][-1] = _run(
        _ANALYZE, "success" if ends == "with-the-result" else "cancelled", "1"
    )
    if ends == "with-the-result":
        world.scanned(head)
    report = run_on(world)

    gone = [] if ends == "with-the-result" else [{"pr": 1, "reason": "no-code-scanning"}]
    assert report["removed"] == gone and report["unscreened"] == []
    assert bool(world.origin_ref("refs/heads/mq/pr-1")) == (not gone), "its candidate goes with it"
    assert len(world.comments) == len(gone)


@pytest.mark.parametrize("listing", ["empty", "unreadable"])
def test_a_head_whose_check_runs_are_empty_or_unreadable_is_not_judged_and_the_run_goes_on(
    world: World, listing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.require_scan("CodeQL")
    head = world.join(1, {"a.txt": "a\n"})  # the fake lists no check run for it
    world.scanned(world.join(2, {"b.txt": "b\n"}))
    answer = world.github._transport

    def refuse_the_head(method: str, url: str, body: bytes | None) -> tuple[int, bytes]:
        if f"/commits/{head}/check-runs" in url:
            return 502, b"{}"
        return answer(method, url, body)

    if listing == "unreadable":
        monkeypatch.setattr(world.github, "_transport", refuse_the_head)

    report = run_on(world)

    assert report["removed"] == [] and report["unscreened"] == [1] and not world.comments
    assert report["built"]["pushed"] == [1, 2], "the screen is no gate: both candidates are built"
    assert world.origin_ref("refs/merge-queue/pr-1") and _last_status(world, head) == "pending"


@pytest.mark.parametrize("queued", [1, 3])
def test_no_request_is_removed_for_a_tool_whose_result_no_queued_head_shows(
    world: World, queued: int
) -> None:
    # A token that cannot read the results of the tool sees every head so. The screen must not
    # empty the queue on that evidence, so it removes only for a tool that it saw on a head.
    world.require_scan("CodeQL")
    heads = [world.unscanned(n, {f"{n}.txt": f"{n}\n"}) for n in range(1, queued + 1)]

    report = run_on(world)

    assert report["removed"] == [] and not world.comments
    assert report["unscreened"] == list(range(1, queued + 1))
    assert report["built"]["pushed"] == list(range(1, queued + 1)), "each one gets its candidate"
    assert {_last_status(world, head) for head in heads} == {"pending"}

    world.scanned(world.join(9, {"9.txt": "9\n"}))  # one head shows that the result can be read
    report = run_on(world)

    gone = [{"pr": n, "reason": "no-code-scanning"} for n in range(1, queued + 1)]
    assert report["removed"] == gone and report["unscreened"] == []
    assert world.origin_ref("refs/merge-queue/pr-9") and len(world.comments) == queued


def test_a_request_is_removed_only_for_the_tools_that_a_queued_head_shows(world: World) -> None:
    world.require_scan("CodeQL", "Other")
    world.scanned(world.unscanned(1, {"a.txt": "a\n"}), "CodeQL")  # no queued head shows `Other`
    world.unscanned(2, {"b.txt": "b\n"})  # neither

    report = run_on(world)

    assert report["removed"] == [{"pr": 2, "reason": "no-code-scanning"}]
    assert report["unscreened"] == [1], "its one missing result is of a tool that no head shows"
    ((number, body),) = world.comments
    assert number == 2 and "has no result from `CodeQL`, which" in body and "`Other`" not in body


def test_a_head_that_github_does_not_analyze_passes_on_its_neutral_run(world: World) -> None:
    # The live shape of a Dependabot head (#2116 at 23eecb5): no analysis job, and one completed
    # `CodeQL` run that GitHub posts itself. Its rule does not apply to such a pull request.
    world.require_scan("CodeQL")
    head = world.unscanned(1, {"a.txt": "a\n"})
    posted = {"output": {"title": "2 configurations not found"}}
    world.runs[head].append(_run("CodeQL", "neutral", "2026-12-22T10:00:00Z") | posted)

    report = run_on(world)

    assert report["removed"] == [] and report["unscreened"] == [] and not world.comments
    assert world.origin_ref("refs/heads/mq/pr-1")


def test_a_request_that_the_plan_removes_first_is_not_read_for_the_screen(world: World) -> None:
    world.require_scan("CodeQL")
    heads = [world.unscanned(n, {f"{n}.txt": f"{n}\n"}) for n in (1, 2, 3)]
    del world.pulls[1]  # GitHub answers 404
    world.pulls[2]["state"] = "closed"
    world.pulls[3]["head"]["sha"] = world.commit("pr-3", {"3.txt": "pushed after the join\n"})

    report = run_on(world)

    reasons = {item["pr"]: item["reason"] for item in report["removed"]}
    assert reasons == {1: "closed", 2: "closed", 3: "head-moved"}
    assert [len(_head_reads(world, head)) for head in heads] == [0, 0, 0]
    assert [number for number, _ in world.comments] == [3], "a closed one leaves quietly"


@pytest.mark.parametrize(
    "conclusion", ["success", "neutral", "failure", "cancelled", "skipped", "timed_out"]
)
def test_a_completed_code_scanning_run_keeps_its_head_whatever_it_concluded(
    world: World, conclusion: str
) -> None:
    world.require_scan("CodeQL")
    head = world.join(1, {"a.txt": "a\n"})
    world.scanned(head, conclusion=conclusion)

    report = run_on(world)

    assert report["removed"] == [] and not world.comments, "GitHub judges the alerts at the merge"
    assert world.origin_ref("refs/heads/mq/pr-1") and world.origin_ref("refs/merge-queue/pr-1")
    assert _last_status(world, head) == "pending"


def test_without_a_code_scanning_rule_no_head_is_screened_or_read(world: World) -> None:
    head = world.join(1, {"a.txt": "a\n"})

    report = run_on(world)

    assert report["removed"] == [] and world.origin_ref("refs/heads/mq/pr-1")
    assert not _head_reads(world, head), "no rule names a tool, so no head is read"


@pytest.mark.parametrize(
    "rule",
    [
        {"type": "code_scanning"},
        {"type": "code_scanning", "parameters": None},
        {"type": "code_scanning", "parameters": {"code_scanning_tools": "CodeQL"}},
        {"type": "code_scanning", "parameters": {"code_scanning_tools": [{"tool": 5}, "x", {}]}},
        {"type": "code_scanning", "parameters": {"code_scanning_tools": [{"tool": ""}]}},
        "code_scanning",
    ],
    ids=[
        "no-parameters",
        "null-parameters",
        "tools-not-a-list",
        "tool-not-a-string",
        "empty-tool-name",
        "not-a-rule",
    ],
)
def test_a_code_scanning_rule_that_cannot_be_read_screens_nothing(world: World, rule) -> None:
    world.scanning.append(rule)
    head = world.join(1, {"a.txt": "a\n"})

    assert world.github.scanning_tools() == []
    report = run_on(world)

    assert report["removed"] == [] and world.origin_ref("refs/heads/mq/pr-1")
    assert not _head_reads(world, head) and not world.comments, "the screen fails open"


@pytest.mark.parametrize(
    "rules", [[("CodeQL", "Other")], [("CodeQL",), ("Other",)]], ids=["two-tools", "two-rules"]
)
def test_every_tool_of_every_code_scanning_rule_is_required(
    world: World, rules: list[tuple[str, ...]]
) -> None:
    for tools in rules:
        world.require_scan(*tools)
    world.scanned(world.join(1, {"a.txt": "a\n"}), "CodeQL")  # one of the two
    world.unscanned(2, {"b.txt": "b\n"})  # neither
    both = world.join(3, {"c.txt": "c\n"})
    world.scanned(both, "CodeQL")
    world.scanned(both, "Other")

    report = run_on(world)

    gone = [{"pr": 1, "reason": "no-code-scanning"}, {"pr": 2, "reason": "no-code-scanning"}]
    assert report["removed"] == gone
    bodies = dict(world.comments)
    assert "has no result from `Other`, which" in bodies[1] and "`CodeQL`" not in bodies[1]
    assert "has no result from `CodeQL` and `Other`, which" in bodies[2]
    assert "a new push to the branch starts one" in bodies[2]
    assert world.origin_ref("refs/heads/mq/pr-3") and len(world.comments) == 2


def test_a_request_that_was_queued_before_is_screened_by_the_next_run(world: World) -> None:
    head = world.unscanned(1, {"a.txt": "a\n"})
    world.scanned(world.join(2, {"b.txt": "b\n"}))
    run_on(world)
    assert world.origin_ref("refs/heads/mq/pr-1"), "queued, with a candidate"
    world.require_scan("CodeQL")  # the rule is new, and the head carries no result

    report = run_on(world)

    assert report["removed"] == [{"pr": 1, "reason": "no-code-scanning"}]
    assert world.origin_ref("refs/heads/mq/pr-1") is None, "its candidate goes with it"
    assert _last_status(world, head) == "failure" and len(world.comments) == 1


def test_a_head_with_every_result_is_read_once_in_a_run_of_several_passes(world: World) -> None:
    world.require_scan("CodeQL")
    world.unscanned(1, {"a.txt": "a\n"})  # removed in the first pass, so the run makes a second
    heads = [world.join(n, {f"{n}.txt": f"{n}\n"}) for n in (2, 3)]
    for head in heads:
        world.scanned(head)
    rules = ("GET", "/rules/branches/main?per_page=100")
    before = world.calls.count(rules)

    report = run_on(world)

    assert [item["pr"] for item in report["removed"]] == [1] and len(report["steps"]) == 2
    assert [len(_head_reads(world, head)) for head in heads] == [1, 1]
    assert world.calls.count(rules) - before == 1, "one read a run gives the contexts and the tools"
    run_on(world)
    assert [len(_head_reads(world, head)) for head in heads] == [2, 2], "each run screens again"


def test_a_rejoin_at_a_new_head_that_has_the_result_is_accepted(world: World) -> None:
    world.require_scan("CodeQL")
    world.unscanned(1, {"a.txt": "a\n"})
    world.scanned(world.join(2, {"b.txt": "b\n"}))
    assert run_on(world)["removed"] == [{"pr": 1, "reason": "no-code-scanning"}]
    new = world.pulls[1]["head"]["sha"] = world.commit("pr-1", {"a.txt": "pushed again\n"})
    world.scanned(new)  # the push started an analysis, and it finished
    mq.join(world.github, 1, new, "squash message of #1")

    report = run_on(world)

    assert report["removed"] == [] and world.origin_ref("refs/merge-queue/pr-1")
    assert _git(world.origin, "rev-parse", "mq/pr-1^{tree}") == world.squash(2, 1)[1], "behind #2"
    assert len(world.comments) == 1, "only the removal of the first head"


def test_a_request_with_no_result_behind_a_good_candidate_is_removed_and_never_built(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.require_scan("CodeQL")
    world.scanned(world.join(1, {"a.txt": "a\n"}))
    world.unscanned(2, {"b.txt": "b\n"})
    world.scanned(world.join(3, {"c.txt": "c\n"}))
    push, pushed = world.git.push, []

    def record_then_push(commit: str, branch: str) -> None:
        pushed.append(branch)
        push(commit, branch)

    monkeypatch.setattr(world.git, "push", record_then_push)

    report = run_on(world)

    assert report["removed"] == [{"pr": 2, "reason": "no-code-scanning"}]
    assert pushed == ["mq/pr-1", "mq/pr-3"], "no candidate of #2 was built or pushed"
    assert world.origin_ref("refs/heads/mq/pr-2") is None
    # The request behind is built on the one ahead, without #2.
    assert _git(world.origin, "rev-parse", "mq/pr-3^") == world.origin_ref("refs/heads/mq/pr-1")
    assert _git(world.origin, "rev-parse", "mq/pr-3^{tree}") == world.squash(1, 3)[1]
    assert [number for number, _ in world.comments] == [2] and world.labels == {1, 3}


def test_with_the_rule_a_failed_front_is_tested_again_and_then_merges(world: World) -> None:
    world.require_scan("CodeQL")
    head = world.join(1, {"a.txt": "a\n"})
    world.scanned(head)
    run_on(world)
    first = _fail_front(world)

    report = run_on(world)

    assert report["retried"] == [{"pr": 1, "candidate": first}]
    assert report["removed"] == [] and report["unscreened"] == []
    again = world.origin_ref("refs/heads/mq/pr-1")
    assert again is not None and again != first
    world.passing(again)

    report = run_on(world)

    assert [item["pr"] for item in report["merged"]] == [1] and report["removed"] == []
    ((number, _, payload),) = world.merged
    assert (number, payload["sha"]) == (1, head)


def test_a_rejoin_at_the_same_head_is_accepted_once_its_result_is_there(world: World) -> None:
    world.require_scan("CodeQL")
    head = world.unscanned(1, {"a.txt": "a\n"})
    world.scanned(world.join(2, {"b.txt": "b\n"}))
    assert run_on(world)["removed"] == [{"pr": 1, "reason": "no-code-scanning"}]
    world.scanned(head)  # the result came late, on the same head
    mq.join(world.github, 1, head, "squash message of #1")

    report = run_on(world)

    assert report["removed"] == [] and report["unscreened"] == []
    assert world.origin_ref("refs/heads/mq/pr-1") and world.origin_ref("refs/merge-queue/pr-1")
    assert _last_status(world, head) == "pending"
    assert len(world.comments) == 1, "only the removal of the first join"


def test_observe_mode_reads_no_rule_and_screens_no_head(world: World) -> None:
    world.require_scan("CodeQL")
    head = world.join(1, {"a.txt": "a\n"})

    assert main_exit(world, "build") == 0  # the default mode is observe

    assert world.origin_ref("refs/heads/mq/pr-1") and world.origin_ref("refs/merge-queue/pr-1")
    assert not _head_reads(world, head) and not _writes(world)
    assert ("GET", "/rules/branches/main?per_page=100") not in world.calls


def test_a_failed_no_code_scanning_comment_is_written_once_by_a_later_run(world: World) -> None:
    world.require_scan("CodeQL", "Other")
    head = world.unscanned(1, {"a.txt": "a\n"})
    other = world.join(2, {"b.txt": "b\n"})
    world.scanned(other, "CodeQL")
    world.scanned(other, "Other")
    world.comment_failures = ["refused"]

    assert main_exit(world, "build", "--mode", "on") == 2
    assert world.origin_ref("refs/merge-queue/pending/pr-1"), "the comment is still owed"

    report = run_on(world)
    run_on(world)

    assert report["finished"] == [{"pr": 1, "action": "remove"}]
    ((number, body),) = world.comments
    step = mq.Step(1, mq.REMOVE, head, reason="no-code-scanning", tools=("CodeQL", "Other"))
    written = mq.removal_comment(step) + "\n\n<!-- merge-queue removal"
    assert number == 1 and body.startswith(written), "the pending ref kept every paragraph"
    left = _git(
        world.origin, "for-each-ref", "--format=%(refname)", "refs/merge-queue", "refs/heads/mq"
    )
    assert left.split() == ["refs/heads/mq/pr-2", "refs/merge-queue/pr-2"], "nothing of #1 is left"


# --- ADR-0177: a failed front candidate is tested once more before it is removed -----------------


def _message(world: World, commit: str) -> str:
    return _git(world.origin, "show", "-s", "--format=%B", commit)


def _tree(world: World, commit: str) -> str:
    return _git(world.origin, "rev-parse", f"{commit}^{{tree}}")


def test_a_failed_front_is_tested_once_more_and_not_removed(world: World) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    assert run_on(world)["second_run"] == []
    assert world.statuses[-1] == (head, "pending", "place 1 of 1 in the train")
    first = _fail_front(world)
    main = world.origin_ref("refs/heads/main")
    candidate = f"merge queue candidate for #1\n\nMerge-Queue-Head: {head}"
    assert _message(world, first) == candidate, "the first candidate message is unchanged"

    report = run_on(world)

    assert report["retried"] == [{"pr": 1, "candidate": first}] and report["removed"] == []
    assert world.origin_ref("refs/merge-queue/pr-1"), "the pull request keeps its place"
    assert world.origin_ref("refs/merge-queue/pending/pr-1") is None
    again = world.origin_ref("refs/heads/mq/pr-1")
    assert again is not None and again != first
    assert _tree(world, again) == _tree(world, first), "the same tree is tested"
    assert _git(world.origin, "show", "-s", "--format=%P", again) == main
    assert _message(world, again) == f"{candidate}\nMerge-Queue-Attempt: 2"
    ((number, body),) = world.comments
    assert number == 1 and body.endswith(f"<!-- merge-queue retry {first} -->")
    assert "- `lint` concluded `failure`: https://ci.example/lint" in body
    assert "tests the same tree once more" in body and "keeps its place" in body
    assert "If the second run also fails, the queue removes the pull request." in body
    assert "removed this pull request" not in body and "To rejoin" not in body
    assert world.statuses[-1][:2] == (head, "pending") and "once more" in world.statuses[-1][2]
    assert "failure" not in [state for _, state, _ in world.statuses]
    assert 1 in world.labels

    refs = _git(world.origin, "for-each-ref")
    report = run_on(world)  # the new commit has no runs yet

    assert report["retried"] == [] and report["verdicts"] == {1: mq.PENDING}
    assert _git(world.origin, "for-each-ref") == refs and len(world.comments) == 1
    assert report["built"] == {"pushed": [], "kept": [1], "deleted": []}
    assert report["second_run"] == [{"pr": 1, "candidate": again}], "the commit under test now"
    assert world.statuses[-1] == (head, "pending", "place 1 of 1 in the train, second run")


def test_a_second_attempt_that_passes_merges_and_its_commit_is_the_one_recorded(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    first = _fail_front(world)
    run_on(world)
    again = world.origin_ref("refs/heads/mq/pr-1")
    assert again is not None and again != first
    tree = _tree(world, again)
    world.passing(again)
    take, taken = mq.take, []

    def take_and_record(*args: object) -> mq.Pending | None:
        taken.append(take(*args))
        return taken[-1]

    monkeypatch.setattr(mq, "take", take_and_record)
    report = run_on(world)

    ((number, merged, payload),) = world.merged
    assert (number, payload["sha"]) == (1, head) and _tree(world, merged) == tree
    assert [item["pr"] for item in report["merged"]] == [1] and report["removed"] == []
    (pending,) = taken
    assert pending is not None and pending.comment == f"candidate {again} tree {tree}"
    assert len(world.comments) == 1, "only the comment of the second attempt"
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")


def test_the_candidate_behind_keeps_its_commit_and_its_runs_across_a_second_attempt(
    world: World,
) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    run_on(world)
    first, behind = _fail_front(world), world.origin_ref("refs/heads/mq/pr-2")
    assert behind is not None and _git(world.origin, "rev-parse", f"{behind}^") == first
    world.passing(behind)  # it was built on the first attempt, and its runs passed

    report = run_on(world)  # the front is tested again
    later = run_on(world)

    assert report["retried"] == [{"pr": 1, "candidate": first}]
    assert world.origin_ref("refs/heads/mq/pr-2") == behind, "not pushed again: it keeps its runs"
    for built in (report["built"], later["built"]):
        assert built == {"pushed": [], "kept": [1, 2], "deleted": []}
    again = world.origin_ref("refs/heads/mq/pr-1")
    assert again is not None and again != first
    world.passing(again)
    trees = world.squash(1, 2)

    run_on(world)

    assert [number for number, _, _ in world.merged] == [1, 2], "both merge, #2 on its first runs"
    assert [_tree(world, commit) for _, commit, _ in world.merged] == trees


@pytest.mark.parametrize("failure", ["refused", "lost"])
def test_a_failed_second_attempt_comment_is_written_exactly_once_by_a_later_run(
    world: World, failure: str
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    first = _fail_front(world)
    world.comment_failures = [failure]  # "lost": the comment lands, but its reply fails

    assert main_exit(world, "build", "--mode", "on") == 2
    assert world.origin_ref("refs/heads/mq/pr-1") == first, "the first attempt stays in place"
    assert world.origin_ref("refs/merge-queue/pr-1"), "still queued"

    report = run_on(world)
    run_on(world)

    assert report["retried"] == [{"pr": 1, "candidate": first}]
    ((number, body),) = world.comments
    assert number == 1 and body.endswith(f"<!-- merge-queue retry {first} -->")
    again = world.origin_ref("refs/heads/mq/pr-1")
    assert again is not None and again != first and mq.ATTEMPT in _message(world, again)


def test_a_failure_behind_the_front_is_not_judged_and_not_tested_again(world: World) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    run_on(world)  # builds both; the front has no runs yet
    behind = _fail_front(world, 2)

    report = run_on(world)

    assert report["verdicts"] == {1: mq.PENDING, 2: mq.PENDING}
    assert report["retried"] == [] and report["removed"] == [] and not world.comments
    assert world.origin_ref("refs/heads/mq/pr-2") == behind, "#2 may have failed because of #1"
    assert world.origin_ref("refs/merge-queue/pr-2")


def test_a_candidate_rebuilt_on_a_main_that_moved_starts_at_a_first_attempt(world: World) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    first = _fail_front(world)
    run_on(world)
    second = world.origin_ref("refs/heads/mq/pr-1")
    assert second is not None and mq.ATTEMPT in _message(world, second)
    main = world.commit("main", {"README": "tether, moved on\n"})  # the tree to test changes

    run_on(world)

    rebuilt = world.origin_ref("refs/heads/mq/pr-1")
    assert rebuilt is not None and _tree(world, rebuilt) != _tree(world, second)
    assert _message(world, rebuilt) == f"merge queue candidate for #1\n\nMerge-Queue-Head: {head}"
    world.passing(rebuilt, lint="failure")

    report = run_on(world)

    assert report["retried"] == [{"pr": 1, "candidate": rebuilt}] and report["removed"] == []
    assert world.origin_ref("refs/merge-queue/pr-1"), "a new tree gets its own second attempt"
    tags = [body.rsplit("\n", 1)[-1] for _, body in world.comments]
    assert tags == [f"<!-- merge-queue retry {tip} -->" for tip in (first, rebuilt)]
    again = world.origin_ref("refs/heads/mq/pr-1")
    assert again is not None and _git(world.origin, "show", "-s", "--format=%P", again) == main
    assert _tree(world, again) == _tree(world, rebuilt) and mq.ATTEMPT in _message(world, again)


def test_a_leave_during_the_run_stops_the_second_attempt(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    _fail_front(world)
    read = world.github.check_runs

    def leave_then_read(commit: str) -> list:
        mq.leave(world.github, 1)  # a leave lands after this pass read the requests
        return read(commit)

    monkeypatch.setattr(world.github, "check_runs", leave_then_read)
    report = run_on(world)

    assert report["retried"] == [] and not world.comments, "nothing is written for a request gone"
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")


def test_a_leave_during_the_comment_of_a_second_attempt_stops_its_push_and_its_status(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.join(1, {"a.txt": "a\n"})
    run_on(world)
    first = _fail_front(world)
    comment, update, pushes = world.github.comment, world.git.update_refs, []

    def leave_then_comment(number: int, body: str) -> None:
        mq.leave(world.github, 1)  # a leave lands after `retry` read the request once more
        comment(number, body)

    def update_and_record(moves: dict) -> bool:
        done = update(moves)
        pushes.append((sorted(moves), done, world.origin_ref("refs/heads/mq/pr-1")))
        return done

    monkeypatch.setattr(world.github, "comment", leave_then_comment)
    monkeypatch.setattr(world.git, "update_refs", update_and_record)
    report = run_on(world)

    both = ["refs/heads/mq/pr-1", "refs/merge-queue/pr-1"]
    assert pushes == [(both, False, first)], "one push, refused, and the branch did not move"
    assert report["retried"] == [] and len(world.comments) == 1, "the comment is the whole cost"
    assert not [said for _, _, said in world.statuses if "once more" in said]
    assert not _git(world.origin, "for-each-ref", "refs/merge-queue", "refs/heads/mq")


def test_a_second_attempt_of_a_candidate_that_failed_behind_the_front_is_built_on_main(
    world: World,
) -> None:
    world.join(1, {"a.txt": "a\n"})
    world.join(2, {"b.txt": "b\n"})
    run_on(world)
    front, behind = world.origin_ref("refs/heads/mq/pr-1"), _fail_front(world, 2)
    assert front is not None and _git(world.origin, "rev-parse", f"{behind}^") == front
    world.passing(front)

    report = run_on(world)  # #1 merges; #2 keeps its commit by its tree and is the front now

    assert [number for number, _, _ in world.merged] == [1]
    assert report["retried"] == [{"pr": 2, "candidate": behind}] and report["removed"] == []
    again, main = world.origin_ref("refs/heads/mq/pr-2"), world.origin_ref("refs/heads/main")
    assert again is not None and mq.ATTEMPT in _message(world, again)
    assert _git(world.origin, "rev-parse", f"{again}^") == main != front, "on `main`, as built"
    assert _tree(world, again) == _tree(world, behind) == world.squash(2)[0]


def test_on_remote_reads_the_ref_of_that_name_and_no_longer_ref_that_ends_with_it(
    world: World,
) -> None:
    world.join(1, {"a.txt": "a\n"})
    request, other = world.origin_ref("refs/merge-queue/pr-1"), world.origin_ref("refs/heads/main")
    _git(
        world.origin, "update-ref", "refs/heads/refs/merge-queue/pr-1", other
    )  # `ls-remote` lists it

    assert request != other and world.git.on_remote("refs/merge-queue/pr-1") == request
    _git(world.origin, "update-ref", "-d", "refs/merge-queue/pr-1")
    assert world.git.on_remote("refs/merge-queue/pr-1") is None, "the longer ref is no request"


def test_the_report_and_the_step_summary_name_the_pull_request_tested_again(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = world.origin.parent / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    world.join(1, {"a.txt": "a\n"})
    assert main_exit(world, "build", "--mode", "on") == 0
    first = _fail_front(world)
    assert "Tested again: none" in summary.read_text(encoding="utf-8")
    capsys.readouterr()

    assert main_exit(world, "build", "--mode", "on") == 0

    assert json.loads(capsys.readouterr().out)["retried"] == [{"candidate": first, "pr": 1}]
    assert "Tested again: #1" in summary.read_text(encoding="utf-8")
    assert "In the second run" not in summary.read_text(encoding="utf-8")

    assert main_exit(world, "build", "--mode", "on") == 0  # a later run, during the second run

    assert "Tested again: none" in summary.read_text(encoding="utf-8")
    assert "In the second run of the same tree: #1" in summary.read_text(encoding="utf-8")


def test_the_second_attempt_is_the_same_commit_whichever_run_makes_it(world: World) -> None:
    head = world.join(1, {"a.txt": "a\n"})
    run_on(world)
    first = _fail_front(world)
    world.git.fetch()
    (request,) = mq.read_requests(world.git)
    base = world.git.rev("refs/remotes/origin/main")
    assert base is not None
    message = mq.candidate_message(1, head, again=True)
    expected = world.git.commit_tree(_tree(world, first), base, message, request.joined)

    run_on(world)

    assert world.origin_ref("refs/heads/mq/pr-1") == expected, "a second push of it changes nothing"
