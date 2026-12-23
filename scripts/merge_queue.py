# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Record merge-queue requests, build the train of candidates and merge it (#1266, #1268).

It runs on bare runner Python (ADR-0135). In ``observe`` mode it writes only request refs,
candidate branches and the reply to a join comment. In ``on`` mode the reconcile also judges the
candidates, merges the front of the train, removes a pull request that cannot merge and writes the
statuses, comments and label. The reconcile is the one owner of every write but the request ref
and that reply: a ``leave`` deletes only the request ref.

Before it merges or removes, the reconcile *takes* the request (#1480): one atomic push deletes the
request ref, if it still holds the request the pass read, and creates a pending ref that records
what the run is doing. A ``leave`` or a rejoin that lands first makes the push fail, so the run
writes nothing; one that lands later finds no request to change. A run that stops halfway leaves
the pending ref, and the next run finishes it, writing the removal comment exactly once. A merge
records the candidate it tested in its pending ref, so the run that finishes it compares the landed
tree with that candidate's, whichever run made the merge (#1564).

A pull request comment from the maintainer can also join (#1679), because a cloud session cannot
start a workflow: ``screen`` checks the author without a token, and ``comment`` joins and replies.
The same command again, at the same head with the same message, is answered again (#1688).

Two rules of the ``on`` mode save candidates (ADR-0177). A request is removed before a candidate
is built when every check run on its head has completed, none of them is the result of a
code-scanning tool that the rules of ``main`` require, and another queued head shows such a
result: GitHub refused such a merge after the candidate had passed. A front candidate that fails
is tested once more, as a new commit with the same tree, and removed only when that one fails too.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_postmerge_checks as checks  # noqa: E402  (a sibling script, standard library only)

BASE = "main"
REQUEST_PREFIX = "refs/merge-queue/pr-"
PENDING_PREFIX = "refs/merge-queue/pending/pr-"  # a taken request: a merge or a removal under way
CANDIDATE_PREFIX = "mq/pr-"
#: The trailer line that the message of a second attempt adds to a candidate's (ADR-0177).
ATTEMPT = "Merge-Queue-Attempt: 2"
DEFAULT_WINDOW = 5
TIMEOUT_SECONDS = 30
#: The variables that move Git to another repository, index or object store. A process started
#: from a Git hook inherits them. ``Git.run`` drops them so that every call stays in its checkout.
#: These are the location entries of ``git rev-parse --local-env-vars`` (git 2.43), without the
#: three configuration entries, plus ``GIT_NAMESPACE``, which moves the refs.
REPOSITORY_LOCATION_VARS = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_GRAFT_FILE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_REPLACE_REF_BASE",
        "GIT_SHALLOW_FILE",
        "GIT_WORK_TREE",
    }
)

CANDIDATE = "candidate"
HELD = "held"
REMOVE = "remove"
MERGE = "merge"  # the other action a pending ref records

OBSERVE, ON = "observe", "on"
PASSED, FAILED, PENDING = "passed", "failed", "pending"
CONTEXT = LABEL = "merge-queue"  # the commit status context and the label
MAX_PASSES = 20  # a pass that merges or removes builds the train again; each pass changes one

_SHA = re.compile(r"[0-9a-f]{40}")
#: The body of a pending merge: the candidate commit that passed and its tree (#1564).
_TESTED = re.compile(r"candidate ([0-9a-f]{40}) tree ([0-9a-f]{40})")
#: A closing line of a squash message: only closing keywords and ``#N`` references, at the start of
#: a line, as ``Closes #12`` or ``Fixes #12, closes #13``. A keyword inside a sentence is not one.
_KEYWORD = r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)"
_CLOSING_LINE = re.compile(
    rf"[ \t]*{_KEYWORD}:?[ \t]+#\d+(?:[ \t]*,?[ \t]*(?:(?:and|{_KEYWORD}:?)[ \t]+)?#\d+)*[ \t]*\.?",
    re.IGNORECASE,
)
_NAME, _EMAIL = "tether-merge-queue", "tether-merge-queue@users.noreply.github.com"
#: The one account whose pull request comment joins the queue (#1679). Both must match, since a
#: login can be renamed and then taken by someone else; the account id cannot.
MAINTAINER_LOGIN, MAINTAINER_ID = "bioedca", 131809205
#: The first line of a join comment. The squash message follows in a fenced code block, so that a
#: footer or a note around the block never reaches the commit.
COMMAND = "/merge-queue join"
_COMMAND = re.compile(rf"{re.escape(COMMAND)}(?:[ \t]+(\S+))?[ \t]*")
_FENCE = re.compile(r"[ \t]{0,3}(`{3,}|~{3,})[^`]*")

#: ``(method, url, json body or None) -> (status, body bytes)``
Transport = Callable[[str, str, bytes | None], tuple[int, bytes]]


class QueueError(RuntimeError):
    """A git or GitHub call failed. This is an error, never a verdict about a pull request."""


class Refused(Exception):
    """``join`` declined a pull request, and the message is the reason."""


class Duplicate(Refused):
    """``join`` declined because the pull request already has a request."""


@dataclass(frozen=True)
class Request:
    """One recorded request: pull request ``pr`` at ``head`` with squash message ``message``."""

    pr: int
    head: str
    message: str
    joined: int  # the committer time of the request commit, in seconds since the epoch
    commit: str = field(default="", compare=False)  # the request commit itself


@dataclass(frozen=True)
class Pending:
    """A taken request: the ref ``PENDING_PREFIX + pr`` holds ``commit``, whose one parent is the
    request commit. ``comment`` is the removal comment still to write, or empty; for a merge it
    names the candidate that was tested and its tree, as ``candidate <commit> tree <tree>``."""

    pr: int
    action: str  # MERGE or REMOVE
    commit: str
    request: Request
    comment: str = ""


@dataclass(frozen=True)
class Step:
    """A candidate tree and commit, a hold with its blocker, or a removal with its reason."""

    pr: int
    state: str
    head: str
    tree: str | None = None
    commit: str | None = None
    reason: str | None = None
    blocked_by: int | None = None
    paths: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()  # the tools that a `no-code-scanning` removal rests on (`_screen`)


def run_url() -> str | None:
    """Return the address of this workflow run, or ``None`` outside Actions."""
    env = os.environ
    parts = [env.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")]
    return "{}/{}/actions/runs/{}".format(*parts) if all(parts) else None


def urllib_transport(token: str | None) -> Transport:
    """Return the transport that calls the GitHub REST API with ``token``."""

    def send(method: str, url: str, body: bytes | None) -> tuple[int, bytes]:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "tether-merge-queue"}
        headers |= {"X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(url, data=body, headers=headers, method=method)  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()
        except urllib.error.URLError as error:
            raise QueueError(f"{method} {url} failed: {error.reason}") from error

    return send


class GitHub:
    """The few GitHub calls the queue makes. Every call of the module goes through here."""

    def __init__(self, repo: str, transport: Transport) -> None:
        self.repo = repo
        self._base = f"https://api.github.com/repos/{repo}"
        self._transport = transport

    def _call(
        self, method: str, path: str, payload: Any = None, accept=(200, 201), expect=dict
    ) -> tuple[int, Any]:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        status, data = self._transport(method, self._base + path, body)
        if status not in accept:
            raise QueueError(f"{method} {self._base}{path} returned HTTP {status}")
        if expect is None or status == 404:
            return status, None
        try:
            reply = json.loads(data)
        except ValueError as error:
            raise QueueError(f"{method} {path} returned invalid JSON") from error
        if not isinstance(reply, expect):
            raise QueueError(f"{method} {path} did not return a JSON {expect.__name__}")
        return status, reply

    def pull(self, number: int) -> dict[str, Any] | None:
        """Return pull request ``number``, or ``None`` when GitHub has none."""
        status, pull = self._call("GET", f"/pulls/{number}", accept=(200, 404))
        if status == 404:
            return None
        match pull:
            case {
                "state": "open" | "closed",
                "draft": bool(),
                "base": {"ref": str()},
                "head": {"sha": str(), "repo": None | {"full_name": str()}},
            }:
                return pull
        raise QueueError(f"GitHub returned invalid pull request data for #{number}")

    def tree_of(self, commit: str) -> str:
        """Return the tree of ``commit`` as GitHub has it."""
        tree = self._call("GET", f"/git/commits/{commit}")[1].get("tree")
        if not isinstance(tree, dict) or not isinstance(tree.get("sha"), str):
            raise QueueError(f"GitHub did not return a tree SHA for {commit}")
        return tree["sha"]

    def rules(self) -> list[Any]:
        """Return the active rules of ``main``, of every ruleset. A failed read is an error."""
        return self._call("GET", f"/rules/branches/{BASE}?per_page=100", expect=list)[1]

    def required_contexts(self, rules: Sequence[Any] | None = None) -> list[str]:
        """Return the contexts the active rules of ``main`` require, without ``merge-queue``.

        ``rules`` is the answer of ``rules``, which is read here when the caller has none. A
        failed read, or rules that require nothing, is an error: there is no verdict then.
        """
        rules = self.rules() if rules is None else rules
        contexts: list[str] = []
        for rule in rules:
            if not isinstance(rule, dict) or rule.get("type") != "required_status_checks":
                continue
            listed = (rule.get("parameters") or {}).get("required_status_checks")
            if not isinstance(listed, list):
                raise QueueError("GitHub returned an invalid required_status_checks rule")
            for item in listed:
                if not isinstance(item, dict) or not isinstance(item.get("context"), str):
                    raise QueueError("GitHub returned an invalid required status check")
                if item["context"] != CONTEXT and item["context"] not in contexts:
                    contexts.append(item["context"])
        if not contexts:
            raise QueueError(f"the active rules of {BASE} require no check; refusing a verdict")
        return contexts

    def scanning_tools(self, rules: Sequence[Any] | None = None) -> list[str]:
        """Return the tools whose result a ``code_scanning`` rule of ``main`` requires, once each.

        ``rules`` is the answer of ``rules``, which is read here when the caller has none. The
        screen that reads this saves a candidate and is never a gate (ADR-0177): a rule whose
        shape cannot be read names no tool, and GitHub still applies that rule at the merge.
        """
        rules = self.rules() if rules is None else rules
        tools: list[str] = []
        for rule in rules:
            if not isinstance(rule, dict) or rule.get("type") != "code_scanning":
                continue
            parameters = rule.get("parameters")
            listed = parameters.get("code_scanning_tools") if isinstance(parameters, dict) else None
            for item in listed if isinstance(listed, list) else []:
                tool = item.get("tool") if isinstance(item, dict) else None
                if isinstance(tool, str) and tool and tool not in tools:
                    tools.append(tool)
        return tools

    def check_runs(self, commit: str) -> list[dict[str, Any]]:
        """Return every check run at ``commit``, all pages."""
        runs: list[dict[str, Any]] = []
        for page in range(1, 11):  # 1000 runs; the endpoint itself stops at 1000 suites
            path = f"/commits/{commit}/check-runs?per_page=100&page={page}"
            listed = self._call("GET", path)[1].get("check_runs")
            if not isinstance(listed, list):
                raise QueueError(f"GitHub returned invalid check runs for {commit}")
            runs += [run for run in listed if isinstance(run, dict)]
            if len(listed) < 100:
                break
        return runs

    def set_status(self, commit: str, state: str, description: str) -> None:
        """Write the commit status ``merge-queue`` on ``commit``."""
        payload = {"state": state, "context": CONTEXT, "description": description[:140]}
        if url := run_url():
            payload["target_url"] = url
        self._call("POST", f"/statuses/{commit}", payload, accept=(201,))

    def comment(self, number: int, body: str) -> None:
        self._call("POST", f"/issues/{number}/comments", {"body": body}, accept=(201,))

    def add_label(self, number: int) -> None:
        self._call("POST", f"/issues/{number}/labels", {"labels": [LABEL]}, expect=list)

    def remove_label(self, number: int) -> None:
        """Take the label ``merge-queue`` off ``number``; one it does not carry is no error."""
        self._call("DELETE", f"/issues/{number}/labels/{LABEL}", accept=(200, 404), expect=None)

    def labelled(self) -> list[int]:
        """Return the pull requests and issues that carry the label ``merge-queue``."""
        path = f"/issues?labels={LABEL}&state=all&per_page=100"
        found = self._call("GET", path, expect=list)[1]
        if not all(isinstance(i, dict) and isinstance(i.get("number"), int) for i in found):
            raise QueueError("GitHub returned invalid labelled issues")
        return [item["number"] for item in found]

    def main_commit(self) -> str:
        """Return the commit ``main`` points at on GitHub now."""
        sha = (self._call("GET", f"/git/ref/heads/{BASE}")[1].get("object") or {}).get("sha")
        if not isinstance(sha, str):
            raise QueueError(f"GitHub returned no commit for {BASE}")
        return sha

    def commented(self, number: int, text: str) -> bool:
        """Return whether a comment on ``number`` contains ``text``, reading every page."""
        page = 1
        while True:
            path = f"/issues/{number}/comments?per_page=100&page={page}"
            listed = self._call("GET", path, expect=list)[1]
            if any(isinstance(c, dict) and text in str(c.get("body") or "") for c in listed):
                return True
            if len(listed) < 100:
                return False
            page += 1

    def merge(self, number: int, head: str, title: str, message: str) -> tuple[str | None, str]:
        """Squash-merge ``number`` pinned to ``head``: ``(new main commit, "")``, or ``(None,
        GitHub's message)`` when GitHub refuses."""
        payload = {"merge_method": "squash", "sha": head}
        payload |= {"commit_title": title, "commit_message": message}
        status, data = self._transport(
            "PUT", f"{self._base}/pulls/{number}/merge", json.dumps(payload).encode("utf-8")
        )
        try:
            reply = json.loads(data)
        except ValueError:
            reply = None
        reply = reply if isinstance(reply, dict) else {}
        if status == 200 and reply.get("merged") is True and isinstance(reply.get("sha"), str):
            return reply["sha"], ""
        if status in (405, 409, 422):
            return None, str(reply.get("message") or f"HTTP {status}")
        raise QueueError(f"PUT /pulls/{number}/merge returned HTTP {status}")

    def create_request(self, number: int, head: str, message: str) -> bool:
        """Record the request of pull request ``number``. ``False`` means it already has one."""
        payload = {"message": message, "tree": self.tree_of(head), "parents": [head]}
        commit = self._call("POST", "/git/commits", payload)[1].get("sha")
        if not isinstance(commit, str):
            raise QueueError("GitHub did not return a SHA for the request commit")
        ref = f"{REQUEST_PREFIX}{number}"
        payload = {"ref": ref, "sha": commit}
        if self._call("POST", "/git/refs", payload, accept=(201, 422), expect=None)[0] == 201:
            return True
        # GitHub answers 422 for an existing ref and also for a write that it rejects, so look.
        if self._has_ref(ref):
            return False
        raise QueueError(f"GitHub did not create {ref} (HTTP 422) and the ref does not exist")

    def request_of(self, number: int) -> tuple[str, str] | None:
        """Return ``(pinned head, squash message)`` of the request of ``number``, or ``None``."""
        path = f"/git/ref/{REQUEST_PREFIX.removeprefix('refs/')}{number}"
        status, ref = self._call("GET", path, accept=(200, 404))
        if status == 404:
            return None
        commit = (ref.get("object") or {}).get("sha")
        if not isinstance(commit, str):
            raise QueueError(f"GitHub returned no commit for {REQUEST_PREFIX}{number}")
        match self._call("GET", f"/git/commits/{commit}")[1]:
            case {"parents": [{"sha": str() as head}], "message": str() as message}:
                return head, message.rstrip("\n")
        raise QueueError(f"{REQUEST_PREFIX}{number} is not a merge-queue request (one parent)")

    def delete_ref(self, ref: str) -> bool:
        """Delete ``ref`` (``refs/...``). ``False`` means it did not exist."""
        if self._call("DELETE", f"/git/{ref}", accept=(204, 404, 422), expect=None)[0] == 204:
            return True
        # GitHub answers 422 for an absent ref and also for a delete that it rejects, so look.
        if self._has_ref(ref):
            raise QueueError(f"GitHub did not delete {ref}")
        return False

    def _has_ref(self, ref: str) -> bool:
        """Return whether ``ref`` (``refs/...``) exists, by its exact name."""
        path = f"/git/matching-refs/{ref.removeprefix('refs/')}"
        found = self._call("GET", path, expect=list)[1]
        if not all(isinstance(item, dict) and isinstance(item.get("ref"), str) for item in found):
            raise QueueError(f"GitHub returned invalid matching refs for {ref}")
        return any(item["ref"] == ref for item in found)  # `pr-7` also matches `pr-70`


class Git:
    """The git calls the queue makes, in the checkout ``cwd`` against ``remote``."""

    def __init__(self, cwd: Path | str = ".", remote: str = "origin") -> None:
        self.cwd = str(cwd)
        self.remote = remote

    def run(
        self, *args: str, env: Mapping[str, str] | None = None, ok: Sequence[int] = (0,)
    ) -> subprocess.CompletedProcess[str]:
        """Run ``git`` with ``args`` in ``cwd``. A status outside ``ok`` raises ``QueueError``.

        The ambient ``REPOSITORY_LOCATION_VARS`` are dropped; other variables and ``env`` pass.
        """
        ambient = {k: v for k, v in os.environ.items() if k not in REPOSITORY_LOCATION_VARS}
        command, merged = ["git", *args], {**ambient, **(env or {})}
        done = subprocess.run(  # noqa: S603
            command, cwd=self.cwd, env=merged, capture_output=True, encoding="utf-8", check=False
        )
        if done.returncode not in ok:
            raise QueueError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
        return done

    def fetch(self) -> None:
        """Fetch ``main``, the request refs and the candidate branches, and prune them."""
        local = f"refs/remotes/{self.remote}"
        specs = [f"+refs/heads/{BASE}:{local}/{BASE}", f"+{REQUEST_PREFIX}*:{REQUEST_PREFIX}*"]
        specs.append(f"+refs/heads/{CANDIDATE_PREFIX}*:{local}/{CANDIDATE_PREFIX}*")
        specs.append(f"+{PENDING_PREFIX}*:{PENDING_PREFIX}*")
        self.run("fetch", "--prune", "--no-tags", self.remote, *specs)

    def rev(self, name: str) -> str | None:
        """Return the commit that ``name`` resolves to, or ``None``."""
        done = self.run("rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", ok=(0, 1))
        return done.stdout.strip() or None

    def tree(self, commit: str) -> str:
        """Return the tree of ``commit``."""
        return self.run("rev-parse", f"{commit}^{{tree}}").stdout.strip()

    def merge_tree(self, ours: str, theirs: str) -> tuple[str | None, tuple[str, ...]]:
        """Merge without a worktree and return ``(tree, ())`` or ``(None, conflict_paths)``."""
        done = self.run(
            "merge-tree", "--write-tree", "--name-only", "--no-messages", ours, theirs, ok=(0, 1)
        )
        lines = done.stdout.splitlines()
        if done.returncode == 0:
            return lines[0], ()
        return None, tuple(line for line in lines[1:] if line)

    def commit_tree(self, tree: str, parent: str, message: str, date: int) -> str:
        """Commit ``tree`` on ``parent`` with the queue identity, at epoch second ``date``."""
        # A fixed identity and date make `plan` repeatable: same inputs, same commits.
        env = {f"GIT_{who}_NAME": _NAME for who in ("AUTHOR", "COMMITTER")}
        env |= {f"GIT_{who}_EMAIL": _EMAIL for who in ("AUTHOR", "COMMITTER")}
        env |= {f"GIT_{who}_DATE": f"@{date} +0000" for who in ("AUTHOR", "COMMITTER")}
        return self.run("commit-tree", tree, "-p", parent, "-m", message, env=env).stdout.strip()

    def push(self, commit: str, branch: str) -> None:
        """Point ``branch`` on the remote at ``commit``."""
        self.run("push", "--force", self.remote, f"{commit}:refs/heads/{branch}")

    def update_refs(self, moves: Mapping[str, tuple[str | None, str | None]]) -> bool:
        """Apply ``{ref: (new, expected)}`` on the remote in one atomic push, or nothing.

        ``new`` ``None`` deletes the ref; ``expected`` ``None`` means it must not exist. ``False``
        means a ref no longer held what was expected, so nothing changed. Any other failure,
        a server without atomic pushes included, raises ``QueueError``.
        """
        leases = [f"--force-with-lease={ref}:{old or ''}" for ref, (_, old) in moves.items()]
        specs = [f"{new or ''}:{ref}" for ref, (new, _) in moves.items()]
        done = self.run("push", "--atomic", "--porcelain", *leases, self.remote, *specs, ok=(0, 1))
        if done.returncode == 0:
            return True
        listed = self.run("ls-remote", self.remote, *moves).stdout.splitlines()
        now = {ref: commit for commit, ref in (line.split("\t", 1) for line in listed)}
        if any(now.get(ref) != old for ref, (_, old) in moves.items()):
            return False
        raise QueueError(f"git push of {', '.join(moves)} failed: {done.stdout.strip()}")

    def on_remote(self, ref: str) -> str | None:
        """Return the commit that ``ref`` (``refs/...``) holds on the remote now, or ``None``."""
        listed = self.run("ls-remote", self.remote, ref).stdout.splitlines()
        now = {name: commit for commit, name in (line.split("\t", 1) for line in listed)}
        return now.get(ref)  # the pattern also matches a longer ref that ends with ``ref``

    def candidates(self) -> dict[int, str]:
        """Return the candidate branches the last fetch saw, as ``{pull request: commit}``."""
        prefix = f"refs/remotes/{self.remote}/{CANDIDATE_PREFIX}"
        names = ((ref[len(prefix) :], commit) for ref, commit in self.refs(prefix))
        return {int(name): commit for name, commit in names if name.isdigit()}

    def refs(self, prefix: str) -> list[tuple[str, str]]:
        """Return ``(ref, commit)`` for each local ref whose name starts with ``prefix``."""
        # `for-each-ref` matches whole path parts, so list the folder and filter the names.
        folder = prefix.rsplit("/", 1)[0] + "/"
        out = self.run("for-each-ref", "--format=%(refname) %(objectname)", folder).stdout
        pairs = [tuple(line.split()) for line in out.splitlines()]
        return [(ref, commit) for ref, commit in pairs if ref.startswith(prefix)]


def _commit(git: Git, ref: str, prefix: str, commit: str, kind: str) -> tuple[int, str, int, str]:
    """Return ``(number, parent, committer time, message)`` of a one-parent queue commit."""
    number = ref[len(prefix) :]
    # `%ct` is seconds since the epoch. The text of `%cI` differs between git versions.
    shown = git.run("show", "-s", "--format=%P%x00%ct%x00%B", commit).stdout
    parents, joined, message = shown.split("\x00", 2)
    if not number.isdigit() or len(parents.split()) != 1:
        raise QueueError(f"{ref} is not a merge-queue {kind} (one parent, numeric name)")
    return int(number), parents.strip(), int(joined), message.rstrip("\n")


def _request(git: Git, ref: str, commit: str) -> Request:
    number, head, joined, message = _commit(git, ref, REQUEST_PREFIX, commit, "request")
    return Request(number, head, message, joined, commit)


def read_requests(git: Git) -> list[Request]:
    """Return the recorded requests, the oldest first: the order of the train."""
    requests = [_request(git, ref, commit) for ref, commit in git.refs(REQUEST_PREFIX)]
    return sorted(requests, key=lambda r: (r.joined, r.pr))


def read_pending(git: Git) -> list[Pending]:
    """Return the taken requests that a run left unfinished, by pull request number."""
    found: list[Pending] = []
    for ref, commit in git.refs(PENDING_PREFIX):
        number, parent, _, message = _commit(git, ref, PENDING_PREFIX, commit, "pending ref")
        subject, _, comment = message.partition("\n\n")
        action = subject.removeprefix("merge-queue ").removesuffix(f" #{number}")
        if action not in (MERGE, REMOVE):
            raise QueueError(f"{ref} is not a pending merge or removal")
        request = _request(git, f"{REQUEST_PREFIX}{number}", parent)
        found.append(Pending(number, action, commit, request, comment))
    return sorted(found, key=lambda p: p.pr)


def join(github: GitHub, number: int, head: str, message: str) -> None:
    """Record the pinned head and squash message, or raise ``Refused`` with the reason."""
    if not _SHA.fullmatch(head):
        raise Refused("the head must be the full 40-hex commit that the review read")
    if not message.strip():
        raise Refused("the squash message is empty")
    pull = github.pull(number)
    if pull is None:
        raise Refused(f"#{number} is not a pull request")
    if pull.get("state") != "open":
        raise Refused(f"#{number} is not open")
    if pull.get("draft"):
        raise Refused(f"#{number} is a draft")
    if pull["base"]["ref"] != BASE:
        raise Refused(f"#{number} targets {pull['base']['ref']}, not {BASE}")
    if (pull["head"].get("repo") or {}).get("full_name") != github.repo:
        # A candidate branch runs workflows with this repository's permissions.
        raise Refused(f"#{number} comes from a fork")
    if pull["head"]["sha"] != head:
        raise Refused(f"the head of #{number} is {pull['head']['sha']}, not {head}")
    if not github.create_request(number, head, message):
        raise Duplicate(f"#{number} already has a request")


def leave(github: GitHub, number: int) -> dict[str, bool]:
    """Delete the request of pull request ``number``, if it exists.

    The candidate branch, its status and the label are the reconcile's: the reconcile that
    follows every ``leave`` deletes them. One owner means that a reconcile which read the
    requests before the ``leave`` is followed by one that reads after it, and the last writer of
    ``mq/pr-N`` is always a reconcile that saw the ``leave``. A request the reconcile has taken
    is gone already, so a ``leave`` after the take finds nothing and the merge or removal goes on.
    """
    return {"request": github.delete_ref(f"{REQUEST_PREFIX}{number}")}


def parse_command(body: str) -> tuple[str, str]:
    """Return ``(head, squash message)`` from a join comment, or raise ``Refused`` with the reason.

    The first line is ``/merge-queue join <head>``. The message is the content of the first fenced
    code block after it, opened by three or more backticks or tildes and closed by at least as many
    of the same. Text outside that block is ignored.
    """
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first = lines[0].strip()
    found = _COMMAND.fullmatch(first)
    if not found:
        raise Refused(f"the first line is not `{COMMAND} <head>`")
    head = found[1] or ""
    if not _SHA.fullmatch(head):
        raise Refused("the head must be the full 40-hex commit that the review read")
    for start, line in enumerate(lines[1:], 1):
        if not (opening := _FENCE.fullmatch(line)):
            continue
        mark = opening[1]
        closing = re.compile(rf"[ \t]{{0,3}}{re.escape(mark[0])}{{{len(mark)},}}[ \t]*")
        for end in range(start + 1, len(lines)):
            if closing.fullmatch(lines[end]):
                message = "\n".join(lines[start + 1 : end]).strip("\n")
                if not message.strip():
                    raise Refused("the squash message is empty")
                return head, message
        raise Refused("the fenced block of the squash message is not closed")
    raise Refused("there is no squash message: put it in a fenced code block after the first line")


def screen(author: str, author_id: str) -> None:
    """Refuse a join comment that the maintainer did not write. It makes no GitHub call: the job
    that runs it for any account holds no token, so a stranger's comment never reaches the App key.
    """
    if author != MAINTAINER_LOGIN or author_id.strip() != str(MAINTAINER_ID):
        raise Refused(
            f"only {MAINTAINER_LOGIN} may join by comment, and this comment is {author}'s"
        )


def _reply(github: GitHub, number: int, body: str) -> bool:
    """Write the answer to a join comment. A failed write does not undo the join or the refusal.

    The request is recorded before the reply, so a reply that GitHub refuses, or whose answer is
    cut off or lost (#1688), returns ``False`` and the run goes on to its reconcile.
    """
    try:
        github.comment(number, body)
    except (QueueError, OSError, http.client.HTTPException):
        return False
    return True


def _recorded(github: GitHub, number: int) -> tuple[str, str] | None:
    """Return the head and message the request of ``number`` records, or ``None`` when unread."""
    try:
        return github.request_of(number)
    except (QueueError, OSError, http.client.HTTPException):
        return None


def join_by_comment(
    github: GitHub, number: int, author: str, author_id: str, body: str
) -> dict[str, Any]:
    """Join pull request ``number`` from the maintainer's comment and answer on the pull request.

    A refusal is answered there too, with the reason, and then raised: a cloud session that posted
    the comment cannot read the workflow run, so the reply is where it learns the outcome. A comment
    by anyone else gets no reply, so that no stranger can make the App write.

    A command whose head and message are those of the request already recorded is answered as a
    join again and changes nothing, so a reply that was lost can be asked for again (#1688). One
    that differs, or whose recorded request cannot be read, is refused as a duplicate.
    """
    screen(author, author_id)
    try:
        head, message = parse_command(body)
        try:
            join(github, number, head, message)
        except Duplicate:
            if _recorded(github, number) != (head, message):
                raise
            said = f"Already joined the merge queue at `{head}`, with this squash message."
            replied = _reply(github, number, said)
            return {"joined": number, "head": head, "already": True, "replied": replied}
    except Refused as refusal:
        said = f"The merge queue refused this join: {refusal}."
        if url := run_url():
            said += f" [The run]({url})."
        _reply(github, number, said)
        raise
    said = f"Joined the merge queue at `{head}`: the request is recorded for the reconcile."
    return {"joined": number, "head": head, "replied": _reply(github, number, said)}


def candidate_message(number: int, head: str, again: bool = False) -> str:
    """Return the commit message of a candidate of pull request ``number`` at ``head``.

    ``again`` adds the trailer line ``ATTEMPT``, which marks the second attempt (ADR-0177).
    """
    message = f"merge queue candidate for #{number}\n\nMerge-Queue-Head: {head}"
    return f"{message}\n{ATTEMPT}" if again else message


def unscanned(runs: Sequence[Mapping[str, Any]], tools: Sequence[str]) -> list[str]:
    """Return the ``tools`` that have no completed check run of that name in ``runs``.

    The conclusion is not judged. GitHub applies the alert thresholds of its rule at the merge,
    and it posts a ``neutral`` run of the tool on a head that it does not analyze, such as a
    Dependabot head.
    """
    names = [run.get("name") for run in runs if run.get("status") == "completed"]
    return [tool for tool in tools if tool not in names]


def plan(
    git: Git,
    base: str,
    requests: Sequence[Request],
    pulls: Mapping[int, Mapping[str, Any] | None],
    repo: str,
    without_scan: Mapping[int, Sequence[str]] | None = None,
) -> list[Step]:
    """Decide one state for each request, in train order.

    ``git`` holds ``base`` (the commit of ``main``) and every request head. ``requests`` is
    oldest first. ``pulls`` contains GitHub's response for each request, or ``None``.
    ``without_scan`` names, for a pull request, the code-scanning tools that its removal rests on
    (see ``_screen``). Only the ``on`` mode gives it.

    A request is removed with one reason, checked in this order: ``closed`` (closed, or GitHub
    has no such pull request), ``retargeted`` (it no longer targets ``main``), ``fork`` (its head
    is not in this repository), ``draft`` (it was converted to a draft), ``head-moved`` (its head
    is not the pinned head), ``no-code-scanning`` (``without_scan`` names it) and
    ``conflict-with-main``. The requests behind a removed one are built without it.
    """
    steps: list[Step] = []
    train: list[tuple[int, str]] = []  # the candidates so far: (pull request, commit)
    tip = base
    for request in requests:
        pull = pulls.get(request.pr)
        tree: str | None = None
        if pull is None or pull.get("state") != "open":
            step = Step(request.pr, REMOVE, request.head, reason="closed")
        elif pull["base"]["ref"] != BASE:
            # A merge goes to the base branch, so a candidate of `main` is no evidence for it.
            step = Step(request.pr, REMOVE, request.head, reason="retargeted")
        elif (pull["head"].get("repo") or {}).get("full_name") != repo:
            # `join` checks this too; a candidate branch runs with this repository's rights.
            step = Step(request.pr, REMOVE, request.head, reason="fork")
        elif pull.get("draft"):
            step = Step(request.pr, REMOVE, request.head, reason="draft")
        elif pull["head"]["sha"] != request.head:
            step = Step(request.pr, REMOVE, request.head, reason="head-moved")
        elif tools := tuple((without_scan or {}).get(request.pr, ())):
            # GitHub would refuse this merge after the candidate had passed (ADR-0177).
            step = Step(request.pr, REMOVE, request.head, reason="no-code-scanning", tools=tools)
        else:
            tree, paths = git.merge_tree(tip, request.head)
            step = Step(request.pr, HELD, request.head, paths=paths)
        if tree is not None:
            message = candidate_message(request.pr, request.head)
            tip = git.commit_tree(tree, tip, message, request.joined)
            train.append((request.pr, tip))
            step = Step(request.pr, CANDIDATE, request.head, tree=tree, commit=tip)
        elif step.state == HELD:
            alone, base_paths = git.merge_tree(base, request.head)
            if alone is None:
                step = replace(step, state=REMOVE, reason="conflict-with-main", paths=base_paths)
            else:
                # It merges with `main` alone, so a pull request ahead is in the way: wait.
                ahead = (n for n, c in train if git.merge_tree(c, request.head)[0] is None)
                step = replace(step, blocked_by=next(ahead))
        steps.append(step)
    return steps


def build(
    git: Git, github: GitHub, steps: Sequence[Step], window: int, tips: dict[int, str] | None = None
) -> dict[str, list[int]]:
    """Make the candidate branches match the first ``window`` candidates of the train.

    Keep branches whose trees match, with their runs, and remove branches outside the window.
    ``tips``, when given, receives the commit each wanted branch holds now: its runs decide.
    """
    wanted = {s.pr: s for s in [s for s in steps if s.state == CANDIDATE][:window]}
    existing = git.candidates()
    built: dict[str, list[int]] = {"pushed": [], "kept": [], "deleted": []}
    for number, step in wanted.items():
        tip = existing.get(number)
        if tip is not None and git.tree(tip) == step.tree:
            built["kept"].append(number)
        elif step.commit is not None:
            git.push(step.commit, f"{CANDIDATE_PREFIX}{number}")
            built["pushed"].append(number)
            tip = step.commit
        if tips is not None and tip is not None:
            tips[number] = tip
    for number in sorted(existing):
        if number not in wanted:
            github.delete_ref(f"refs/heads/{CANDIDATE_PREFIX}{number}")
            built["deleted"].append(number)
    return built


def verdict(
    runs: Sequence[Mapping[str, Any]], contexts: Sequence[str]
) -> tuple[str, list[tuple[str, str, str]]]:
    """Judge one candidate: ``(passed | failed | pending, [(context, conclusion, url)])``.

    The deciding run and the ``commitlint`` exemption are ``verify_postmerge_checks``'s. A
    context with no run, or whose deciding run has not finished, is pending, never passed.
    """
    failed: list[tuple[str, str, str]] = []
    pending = False
    for context in contexts:
        run = checks.deciding_run([dict(r) for r in runs], context)
        if run is None or run.get("status") != "completed":
            pending = True
        elif run.get("conclusion") not in checks.accepted(context):
            failed.append((context, str(run.get("conclusion")), str(run.get("html_url") or "")))
    return (FAILED if failed else PENDING if pending else PASSED), failed


def judge_train(raw: Sequence[str]) -> list[str]:
    """Apply the train rule to raw verdicts, front first: a failure counts only when every
    candidate ahead of it passed, because a failure can come from a pull request ahead."""
    judged, clear = [], True
    for state in raw:
        judged.append(PENDING if state == FAILED and not clear else state)
        clear = clear and state == PASSED
    return judged


REJOIN = (
    "To rejoin, merge `main` into the branch, fix the cause, get the closing review on the new "
    "head, then join again at that head with "
    "`gh workflow run merge-queue.yml --ref main -f action=join -f pr={pr} -f sha=<new head> "
    '-f message="<squash message>"`. The go-ahead you had still stands, and the pull requests '
    "behind this one go on without it."
)


def _failures(failed: Sequence[tuple[str, str, str]]) -> str:
    """The failed required checks as a list: each with its conclusion and the link to its run."""
    return "\n".join(f"- `{c}` concluded `{how}`" + (url and f": {url}") for c, how, url in failed)


def _named(names: Sequence[str]) -> str:
    """``names`` as code spans in a sentence: ``a``, ``a and b`` or ``a, b and c``."""
    spans = [f"`{name}`" for name in names]
    return ", ".join(spans[:-1]) + f" and {spans[-1]}" if len(spans) > 1 else "".join(spans)


def removal_comment(
    step: Step,
    failed: Sequence[tuple[str, str, str]] = (),
    said: str = "",
    second: bool = False,
) -> str:
    """The one comment a removal writes: the reason, then the way back.

    ``second`` says that ``failed`` is the result of the second attempt (ADR-0177).
    """
    if failed:
        run = " in the second run of the same tree" if second else ""
        why = f"its candidate failed these required checks{run}:\n\n" + _failures(failed)
    elif said:
        why = "GitHub refused the merge: \n\n> " + said.replace("\n", "\n> ")
    elif step.reason == "conflict-with-main":
        why = "it conflicts with `main` in " + ", ".join(f"`{p}`" for p in step.paths)
    elif step.reason == "head-moved":
        why = f"its head moved after the join, which pinned `{step.head}`"
    elif step.reason == "no-code-scanning":
        why = (
            f"its head `{step.head}` has no result from {_named(step.tools)}, which the rules of "
            "`main` require, and no check run on that head is still running. GitHub refuses such "
            "a merge after the candidate has passed.\n\n"
            "The head needs an analysis first, and a new push to the branch starts one. The merge "
            "of `main` is such a push when `main` has moved since the branch last merged it."
        )
    else:
        why = {"retargeted": "it no longer targets `main`", "draft": "it became a draft"}.get(
            step.reason or "", "its head is not in this repository"
        )
    return f"The merge queue removed this pull request: {why}\n\n" + REJOIN.format(pr=step.pr)


def retry_comment(failed: Sequence[tuple[str, str, str]]) -> str:
    """The one comment a second attempt writes: the failed checks, and that nothing is needed."""
    return (
        "The candidate of this pull request failed these required checks in the merge queue:\n\n"
        f"{_failures(failed)}\n\n"
        "The queue tests the same tree once more: it runs every required check again. The pull "
        "request keeps its place in the train, and you need to do nothing now. If the second run "
        "also fails, the queue removes the pull request."
    )


def closing_issues(message: str) -> list[int]:
    """Return the issues that the closing lines of a squash message name, in order, once each.

    GitHub records these references when the queue's App merges, but it does not close the
    issues (#1529). Only a whole closing line counts, so a sentence that says what this change does
    *not* close names nothing.
    """
    found: list[int] = []
    for line in message.splitlines():
        if not _CLOSING_LINE.fullmatch(line):
            continue
        for number in map(int, re.findall(r"#(\d+)", line)):
            if number not in found:
                found.append(number)
    return found


CLOSE_BY_HAND = (
    "The merge queue merged this pull request. Its squash message names these issues with a "
    "closing keyword, and GitHub does not close them when the queue's App makes the merge "
    "(#1529). Close each one by hand, with the reason *completed*:\n\n{issues}"
)


def _close_by_hand(github: GitHub, pending: Pending) -> dict[str, Any]:
    """Comment once on a merged pull request with the issues a person must close.

    Return the report fields: ``close_by_hand``, the issues, and ``close_by_hand_error`` when the
    comment could not be read or written. That failure is never fatal: the merge has landed, so the
    run goes on to the tree comparison and the rest of the train, and the step summary names the
    issues and the failure. The tag names the pending commit, so a run that finishes this merge
    again, after a run that stopped before its pending ref was deleted, writes no second comment.
    """
    issues = closing_issues(pending.request.message)
    if not issues:
        return {}
    note: dict[str, Any] = {"close_by_hand": issues}
    tag = f"<!-- merge-queue close-by-hand {pending.commit} -->"
    try:
        if not github.commented(pending.pr, tag):
            listed = "\n".join(f"- #{n}" for n in issues)
            github.comment(pending.pr, CLOSE_BY_HAND.format(issues=listed) + f"\n\n{tag}")
    except (QueueError, OSError, http.client.HTTPException) as error:
        note["close_by_hand_error"] = str(error) or type(error).__name__
    return note


def _marker(git: Git, request: Request, action: str, comment: str) -> str:
    """Make the commit of a pending ref: the request commit as parent, the action and comment."""
    message = f"merge-queue {action} #{request.pr}" + (f"\n\n{comment}" if comment else "")
    return git.commit_tree(git.tree(request.commit), request.commit, message, request.joined)


def take(git: Git, request: Request, action: str, comment: str = "") -> Pending | None:
    """Swap the request ref for a pending ref in one atomic push, before any other write.

    ``None``, and no write, when the request ref no longer holds ``request``: a leave or a rejoin
    landed after the pass read it, and the new request is judged on its own.
    """
    marker = _marker(git, request, action, comment)
    moves = {
        f"{REQUEST_PREFIX}{request.pr}": (None, request.commit),
        f"{PENDING_PREFIX}{request.pr}": (marker, None),
    }
    return Pending(request.pr, action, marker, request, comment) if git.update_refs(moves) else None


def _withdraw(github: GitHub, head: str, why: str) -> None:
    """Write ``pending`` over a ``success`` this queue wrote on ``head`` and did not merge (#1565).

    While ``head`` reads ``success`` the required ``merge-queue`` status passes, so a direct merge
    of it is not refused. Every path that writes ``success`` and returns without a merge calls this
    before it gives the request back, so a run that stops after it leaves no ``success`` behind.
    """
    github.set_status(head, "pending", f"not merged: {why}; it waits for the next verdict")


def _restore(git: Git, pending: Pending) -> None:
    """Give a taken merge back to the queue: the request again, unless a rejoin replaced it."""
    ref, mark = f"{REQUEST_PREFIX}{pending.pr}", f"{PENDING_PREFIX}{pending.pr}"
    if git.update_refs({ref: (pending.request.commit, None), mark: (None, pending.commit)}):
        return
    if not git.update_refs({mark: (None, pending.commit)}):
        raise QueueError(f"{mark} changed while this run held it")


def _clear(git: Git, github: GitHub, pending: Pending) -> None:
    """Delete the candidate, the label and, last, the pending ref of a finished take."""
    github.delete_ref(f"refs/heads/{CANDIDATE_PREFIX}{pending.pr}")
    github.remove_label(pending.pr)
    if not git.update_refs({f"{PENDING_PREFIX}{pending.pr}": (None, pending.commit)}):
        raise QueueError(f"{PENDING_PREFIX}{pending.pr} changed while this run held it")


def _untested(github: GitHub, pending: Pending, merged: str) -> str | None:
    """Compare the tree of ``merged`` with the tested candidate's; say how they differ, or ``None``.

    When they differ, comment once on the merged pull request: the tag names the pending commit, so
    a run that finishes this merge again writes no second comment. A pending merge that records no
    candidate, as an earlier revision of this script wrote it, is never a pass: nothing could be
    compared, so it is reported the same way. The caller still clears it, so it fails one run and
    does not stop every run after it.
    """
    tested = _TESTED.fullmatch(pending.comment)
    if tested is None:
        said = (
            f"{PENDING_PREFIX}{pending.pr} records no tested candidate tree, so the tree of "
            f"{BASE} commit {merged} was not compared"
        )
        body = f"The merge queue could not check the tree it merged: {said}."
    else:
        candidate, tree = tested.groups()
        landed = github.tree_of(merged)
        if landed == tree:
            return None
        said = (
            f"the tree of {BASE} commit {merged} is {landed}, but candidate {candidate} of "
            f"#{pending.pr} has {tree}"
        )
        body = f"The merge queue merged a tree it did not test: {said}."
    tag = f"<!-- merge-queue untested {pending.commit} -->"
    if not github.commented(pending.pr, tag):
        github.comment(pending.pr, f"{body}\n\n{tag}")
    return said


def _landed(git: Git, github: GitHub, pending: Pending, merged: str) -> dict[str, Any]:
    """Finish a merge that landed as ``merged``: comment, compare the tree, then clear.

    Return the close-by-hand fields and, when the landed tree is not the tested one, ``untested``
    with what differs; the caller then fails the run, merging nothing more. The comparison comes
    before the clear, so a run that stops before it leaves the pending ref for the next run.
    """
    close = _close_by_hand(github, pending)
    said = _untested(github, pending, merged)
    _clear(git, github, pending)
    return close | ({"untested": said} if said else {})


def finish(git: Git, github: GitHub, pending: Pending) -> dict[str, Any]:
    """Finish a take. Every step may run again; each comment is written once, found by its tag.

    A removal writes the ``failure`` status and its comment, unless that comment is there
    already: a run that stopped after the POST, or whose POST reply was lost, wrote it. A merge
    that did not happen goes back to the queue, its ``success`` withdrawn first (#1565); one that
    did is finished by ``_landed``, which compares the landed tree with the tested one (#1564).
    Return the report fields of that.
    """
    if pending.action == MERGE:
        pull = github.pull(pending.pr)
        if not (pull and pull.get("merged") is True):
            _withdraw(github, pending.request.head, "a run stopped before its merge call")
            _restore(git, pending)
            return {}
        merged = pull.get("merge_commit_sha")
        if not isinstance(merged, str) or not _SHA.fullmatch(merged):
            raise QueueError(f"GitHub reports #{pending.pr} merged but names no merge commit")
        return _landed(git, github, pending, merged)
    if pending.comment:
        said = "removed from the merge queue; see the comment"
        github.set_status(pending.request.head, "failure", said)
        tag = f"<!-- merge-queue removal {pending.commit} -->"
        if not github.commented(pending.pr, tag):
            github.comment(pending.pr, f"{pending.comment}\n\n{tag}")
    _clear(git, github, pending)
    return {}


def remove(git: Git, github: GitHub, step: Step, comment: str | None, request: Request) -> bool:
    """Remove ``step`` from the queue. ``comment`` is ``None`` for a closed pull request.

    ``False``, and no write, when ``take`` finds the request changed. The pending ref keeps the
    comment until it is written, so a run that fails to write it leaves the next run to.
    """
    pending = take(git, request, REMOVE, comment or "")
    if pending is None:
        return False
    finish(git, github, pending)
    return True


def _screen(
    github: GitHub,
    requests: Sequence[Request],
    pulls: Mapping[int, Mapping[str, Any] | None],
    tools: Sequence[str],
    scanned: set[str],
) -> tuple[dict[int, list[str]], list[int]]:
    """Return the ``tools`` that each removal for a missing result rests on, and who was not judged.

    A closed pull request and a moved head are not read: ``plan`` removes them first. A request
    that ``plan`` removes as retargeted, fork or draft is read too, and ``plan`` ignores the answer.
    ``scanned`` holds the heads already seen with every result, so that the passes of one run read
    a head once. With no tool there is no call at all.

    A missing result removes a request only when every check run on its head has completed. While
    one is queued or running, an analysis may still post its result. A listing that is empty, or
    that cannot be read, proves nothing. Such a request is not judged in this pass and stays in
    the train: the screen saves a candidate and is never a gate (ADR-0177).

    A missing result of a tool also removes nothing until this run has seen a result of that tool
    on a queued head. A token that could not read the results of a tool would otherwise empty the
    queue. So one request alone in the queue is not judged without its result. Only the tools
    seen so are returned for a request, and the removal comment names those and no other.
    """
    found: dict[int, list[str]] = {}
    unjudged: list[int] = []
    if not tools:
        return found, unjudged
    seen = set(tools) if scanned else set()  # a head in ``scanned`` showed every result
    read: list[tuple[int, list[str], bool]] = []
    for request in requests:
        pull = pulls.get(request.pr)
        if pull is None or pull.get("state") != "open" or pull["head"]["sha"] != request.head:
            continue
        if request.head in scanned:
            continue
        try:
            runs = github.check_runs(request.head)
        except (QueueError, OSError, http.client.HTTPException):
            runs = []
        missing = unscanned(runs, tools)
        seen.update(tool for tool in tools if runs and tool not in missing)
        if not missing:
            scanned.add(request.head)
        else:
            complete = bool(runs) and all(run.get("status") == "completed" for run in runs)
            read.append((request.pr, missing, complete))
    for number, missing, complete in read:
        shown = [tool for tool in missing if tool in seen]
        if complete and shown:
            found[number] = shown
        else:
            unjudged.append(number)
    return found, unjudged


def _is_second_attempt(git: Git, tip: str) -> bool:
    """Return whether the candidate commit ``tip`` carries the trailer line ``ATTEMPT``."""
    return ATTEMPT in git.run("show", "-s", "--format=%B", tip).stdout.splitlines()


def retry(
    git: Git,
    github: GitHub,
    request: Request,
    base: str,
    tip: str,
    failed: Sequence[tuple[str, str, str]],
) -> bool:
    """Test the front candidate of ``request`` once more, after its first attempt ``tip`` failed.

    The second attempt is a new commit on ``base``, where the front is always built, with the tree
    of ``tip`` and the trailer line ``ATTEMPT`` (ADR-0177). Its push to ``mq/pr-N`` starts every
    required workflow again on that tree. The identity and the date are fixed, so the commit is
    the same whichever run makes it, and a second push of it changes nothing.

    ``False`` when the request ref no longer holds ``request``: a leave or a rejoin landed after
    the pass read it. The first read below stops such a run before it writes anything. The push
    then moves the branch only from ``tip``, and only while the remote still shows ``request``
    at its start. So a leave or a rejoin during the comment costs that comment and nothing more:
    no push, no status, and no entry in the report. Git checks that second condition before it
    writes, and the server does not. A leave in the moment of the push itself is not seen, and
    the reconcile that follows every leave deletes the branch.

    The comment comes first and is found again by its tag, which names ``tip``. A run that stops
    after it leaves ``tip`` on the branch, so the next run pushes and writes no second comment.
    ``base`` is the ``main`` that this pass fetched. When ``main`` has moved since, the next run
    replaces the second attempt with a first attempt of the new tree.
    """
    asked, branch = f"{REQUEST_PREFIX}{request.pr}", f"refs/heads/{CANDIDATE_PREFIX}{request.pr}"
    if git.on_remote(asked) != request.commit:
        return False
    tag = f"<!-- merge-queue retry {tip} -->"
    if not github.commented(request.pr, tag):
        github.comment(request.pr, f"{retry_comment(failed)}\n\n{tag}")
    message = candidate_message(request.pr, request.head, again=True)
    again = git.commit_tree(git.tree(tip), base, message, request.joined)
    if not git.update_refs({asked: (request.commit, request.commit), branch: (again, tip)}):
        return False
    said = "its candidate failed a required check, so the queue tests the same tree once more"
    github.set_status(request.head, "pending", said)
    return True


def _pass(
    git: Git,
    github: GitHub,
    contexts: Sequence[str],
    window: int,
    report: dict[str, Any],
    tools: Sequence[str],
    scanned: set[str],
) -> bool:
    """One pass of the ``on`` mode. Return whether it merged or removed, so the train changed.

    ``tools`` are the code-scanning tools that the rules of ``main`` require, and ``scanned`` the
    heads that an earlier pass of this run saw with a result of each (see ``_screen``).
    """
    git.fetch()
    base = git.rev(f"refs/remotes/{git.remote}/{BASE}")
    if base is None:
        raise QueueError(f"the remote has no {BASE}")
    unfinished = read_pending(git)
    for pending in unfinished:  # a run that stopped halfway; nothing else is written before
        close = finish(git, github, pending)
        done = {"pr": pending.pr, "action": pending.action}
        report["finished"].append(done | close)
        if "untested" in close:
            raise QueueError(f"{close['untested']}; merging nothing more in this run")
    if unfinished:
        return True
    requests = read_requests(git)
    pulls = {r.pr: github.pull(r.pr) for r in requests}
    without_scan, unjudged = _screen(github, requests, pulls, tools, scanned)
    steps = plan(git, base, requests, pulls, github.repo, without_scan)
    report |= {"base": base, "steps": [asdict(s) for s in steps], "unscreened": unjudged}
    removals = [s for s in steps if s.state == REMOVE]
    by_pr = {r.pr: r for r in requests}
    for step in removals:
        comment = None if step.reason == "closed" else removal_comment(step)
        if remove(git, github, step, comment, by_pr[step.pr]):
            report["removed"].append({"pr": step.pr, "reason": step.reason})
    if removals:
        return True
    tips: dict[int, str] = {}
    report["built"] = build(git, github, steps, window, tips)
    train = [s for s in steps if s.state == CANDIDATE]
    raw = [
        verdict(github.check_runs(tips[s.pr]), contexts) if s.pr in tips else (PENDING, [])
        for s in train
    ]
    judged = judge_train([state for state, _ in raw])
    report["verdicts"] = {s.pr: state for s, state in zip(train, judged, strict=True)}
    second = {pr: tip for pr, tip in tips.items() if _is_second_attempt(git, tip)}
    report["second_run"] = [{"pr": pr, "candidate": tip} for pr, tip in second.items()]
    for place, step in enumerate(steps, start=1):
        pull = pulls[step.pr] or {}
        if LABEL not in [label.get("name") for label in pull.get("labels") or []]:
            github.add_label(step.pr)
        if step.state == HELD:
            github.set_status(step.head, "pending", f"held: waits for #{step.blocked_by}")
        elif not (train and step is train[0] and judged[0] != PENDING):
            said = f"place {place} of {len(steps)} in the train"
            github.set_status(step.head, "pending", said + ", second run" * (step.pr in second))
    if not train or judged[0] == PENDING:
        return False
    front, request = train[0], by_pr[train[0].pr]
    if judged[0] == FAILED:
        tip, failed = tips[front.pr], raw[0][1]
        if front.pr not in second:
            if not retry(git, github, request, base, tip, failed):
                return True  # it left or rejoined after this pass read the requests; build again
            report["retried"].append({"pr": front.pr, "candidate": tip})
            return False  # the same train: the new commit of the front has no runs yet
        comment = removal_comment(front, failed=failed, second=True)
        if remove(git, github, front, comment, request):
            report["removed"].append({"pr": front.pr, "reason": "failed-checks"})
        return True
    taken = take(git, request, MERGE, f"candidate {tips[front.pr]} tree {front.tree}")
    if taken is None:
        return True  # it left or rejoined after this pass read the requests; build again
    github.set_status(front.head, "success", "its candidate passed every required check")
    # From here every return without a merge withdraws that `success` first (#1565). The instant
    # between this write and the merge call stays open: the status binds who posts, not who merges.
    title = f"{(pulls[front.pr] or {}).get('title') or 'merge queue'} (#{front.pr})"
    try:
        moved = github.main_commit() != base
        if not moved:
            merged, said = github.merge(front.pr, front.head, title, request.message)
    except (QueueError, OSError, http.client.HTTPException) as error:
        try:
            _withdraw(github, front.head, "an error at or before its merge call")
        except (QueueError, OSError, http.client.HTTPException) as also:
            raise QueueError(
                f"{error}; and the success on {front.head} could not be withdrawn: {also}"
            ) from error
        raise
    if moved:
        _withdraw(github, front.head, f"{BASE} moved after the verdict")
        _restore(git, taken)
        return True  # `main` moved after the verdict: the candidate was not tested on it
    if merged is None:
        comment = removal_comment(front, said=said)
        marker = _marker(git, request, REMOVE, comment)
        if not git.update_refs({f"{PENDING_PREFIX}{front.pr}": (marker, taken.commit)}):
            raise QueueError(f"{PENDING_PREFIX}{front.pr} changed while this run held it")
        finish(git, github, Pending(front.pr, REMOVE, marker, request, comment))
        report["removed"].append({"pr": front.pr, "reason": "merge-refused"})
        return True
    close = _landed(git, github, taken, merged)
    report["merged"].append({"pr": front.pr, "commit": merged, **close})
    if "untested" in close:  # `main` can still move between the check above and the merge call
        raise QueueError(f"{close['untested']}; merging nothing more in this run")
    return True


def run_on(git: Git, github: GitHub, window: int) -> dict[str, Any]:
    """Reconcile in ``on`` mode: judge, merge the front, remove, and build again until stable."""
    rules = github.rules()  # one read a run, for the contexts and for the tools
    contexts = github.required_contexts(rules)  # no contexts, no verdict: this raises first
    tools = github.scanning_tools(rules)
    report: dict[str, Any] = {"mode": ON, "contexts": contexts, "merged": [], "removed": []}
    report |= {"finished": [], "retried": []}
    scanned: set[str] = set()
    for _ in range(MAX_PASSES):
        if not _pass(git, github, contexts, window, report, tools, scanned):
            break
    queued = {step["pr"] for step in report.get("steps", [])}
    for number in github.labelled():  # a pull request that left keeps no label
        if number not in queued:
            github.remove_label(number)
    return report


def _summary(report: Mapping[str, Any]) -> str:
    steps = report["steps"]
    lines = [f"## Merge queue\n\n`{BASE}` is `{report['base']}`. Requests: **{len(steps)}**.\n"]
    if steps:
        lines += ["| pull request | state | detail |", "|---|---|---|"]
    for step in steps:
        detail = step["reason"] or (step["tree"] and f"tree `{step['tree']}`") or ""
        if step["blocked_by"]:
            detail = f"waits for #{step['blocked_by']}"
        if step["paths"]:
            detail += " (" + ", ".join(f"`{p}`" for p in step["paths"]) + ")"
        lines.append(f"| #{step['pr']} | {step['state']} | {detail} |")
    for key, numbers in report.get("built", {}).items():
        lines.append(f"\nCandidates {key}: " + (", ".join(f"#{n}" for n in numbers) or "none"))
    for key, title in (("merged", "Merged"), ("removed", "Removed"), ("retried", "Tested again")):
        if key in report:
            done = ", ".join(f"#{item['pr']}" for item in report[key]) or "none"
            lines.append(f"\n{title}: {done}")
    if report.get("second_run"):
        again = ", ".join(f"#{item['pr']}" for item in report["second_run"])
        lines.append(f"\nIn the second run of the same tree: {again}")
    if report.get("unscreened"):
        waits = ", ".join(f"#{number}" for number in report["unscreened"])
        lines.append(f"\nNot judged yet for a code-scanning result: {waits}")
    done = [*report.get("finished", []), *report.get("merged", [])]
    owed = [n for item in done for n in item.get("close_by_hand", [])]
    if owed:
        lines.append("\nIssues to close by hand: " + ", ".join(f"#{n}" for n in owed))
    for item in done:
        if "close_by_hand_error" in item:
            failed = item["close_by_hand_error"]
            lines.append(f"\nThe close-by-hand comment on #{item['pr']} failed: {failed}")
    return "\n".join(lines) + "\n"


def _reconcile(git: Git, github: GitHub, window: int | None, mode: str) -> dict[str, Any]:
    if mode == ON and window is not None:
        return run_on(git, github, window)
    git.fetch()
    base = git.rev(f"refs/remotes/{git.remote}/{BASE}")
    if base is None:
        raise QueueError(f"the remote has no {BASE}")
    requests = read_requests(git)
    steps = plan(git, base, requests, {r.pr: github.pull(r.pr) for r in requests}, github.repo)
    report: dict[str, Any] = {"base": base, "steps": [asdict(s) for s in steps]}
    if window is not None:
        report["built"] = build(git, github, steps, window)
    return report


def main(
    argv: Sequence[str] | None = None, github: GitHub | None = None, git: Git | None = None
) -> int:
    """Run one command. Exit 0 on success, 2 on an error, 3 when ``join`` refuses."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    commands = parser.add_subparsers(dest="command", required=True)
    joining = commands.add_parser("join", help="record a request")
    joining.add_argument("--pr", type=int, required=True)
    joining.add_argument("--sha", required=True, help="the 40-hex head the clean review read")
    joining.add_argument("--message-file", required=True, help="the squash message")
    leaving = commands.add_parser("leave", help="delete a request and its candidate")
    leaving.add_argument("--pr", type=int, required=True)
    screening = commands.add_parser("screen", help="check who wrote a join comment; no API call")
    commenting = commands.add_parser("comment", help="join from a comment and answer it")
    commenting.add_argument("--pr", type=int, required=True)
    commenting.add_argument("--body-file", required=True, help="the comment body")
    for sub in (screening, commenting):
        sub.add_argument("--author", required=True, help="the login that wrote the comment")
        sub.add_argument("--author-id", required=True, help="the account id that wrote it")
    commands.add_parser("plan", help="print the train; write nothing")
    building = commands.add_parser("build", help="plan, then push and delete candidates")
    building.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    building.add_argument(
        "--mode", choices=(OBSERVE, ON), default=OBSERVE, help="on judges, merges and removes"
    )
    args = parser.parse_args(argv)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    try:
        if args.command == "screen":
            screen(args.author, args.author_id)
            print(json.dumps({"author": args.author, "screened": True}, indent=2, sort_keys=True))
            return 0
        if github is None:
            if not args.repo:
                raise QueueError("no repository: pass --repo or set GITHUB_REPOSITORY")
            token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
            github = GitHub(args.repo, urllib_transport(token))
        if args.command == "comment":
            body = Path(args.body_file).read_text(encoding="utf-8")
            report = join_by_comment(github, args.pr, args.author, args.author_id, body)
        elif args.command == "join":
            message = Path(args.message_file).read_text(encoding="utf-8")
            join(github, args.pr, args.sha, message.strip("\n"))
            report = {"joined": args.pr, "head": args.sha}
        elif args.command == "leave":
            report = {"left": args.pr, **leave(github, args.pr)}
        else:
            window = args.window if args.command == "build" else None
            mode = getattr(args, "mode", OBSERVE)
            report = _reconcile(git or Git(), github, window, mode)
            if summary:
                with open(summary, "a", encoding="utf-8") as handle:
                    handle.write(_summary(report))
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        if summary:  # the run page says why, for an account that gets no reply
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write(f"merge queue: {args.command} refused: {refusal}\n")
        return 3
    except QueueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except (OSError, http.client.HTTPException, UnicodeError) as error:
        print(f"error: {args.command} failed ({type(error).__name__})", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
