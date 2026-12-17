# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Decide whether a push to ``main`` may rest on its merge-queue candidate's result (#1908).

When the merge queue merges a candidate onto the ``main`` it was built on, the commit that lands
on ``main`` has the tree of the candidate that passed every required check. The run on ``main``
would repeat work whose result is known, so the first job of ``ci.yml``, ``sidecar.yml`` and
``schema-guard.yml`` runs this script and the other jobs skip their work when it says ``reuse``
(ADR-0173). The proof is read from the GitHub API alone, never from a commit message, a label or a
branch name:

1. GitHub links the pushed commit to one pull request, merged by the queue's App at that commit.
2. The pushed commit has one parent, the ``before`` of the push, so the push added one commit.
3. A commit that the required workflows ran on, on the pull request's ``mq/pr-N`` branch, has the
   same tree, and its parent has the same tree as the pushed commit's parent: ``main`` did not
   move under the merge.
4. Every check that the rules of ``main`` require concluded ``success`` on that candidate, with
   the one ``commitlint`` exemption, judged by the release guard's own rules
   (``verify_postmerge_checks.evaluate``).

Anything else gives ``full``: a re-run (attempt 2 or later, which is how a full run is asked for),
a failed or unreadable call, a missing field. Doubt never passes, and the script never fails the
job: an error is a ``full`` verdict with its reason. It runs on the bare runner Python, so it
imports the standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_postmerge_checks as checks  # noqa: E402

BASE = "main"
QUEUE_APP = "tether-merge-queue[bot]"
CANDIDATE_PREFIX = "mq/pr-"
QUEUE_STATUS = "merge-queue"  # the queue's own required status: never a candidate check
REUSE, FULL = "reuse", "full"
TIMEOUT_SECONDS = 30

#: ``fetch(path)`` returns the decoded JSON of ``GET https://api.github.com/repos/<repo><path>``.
Fetch = Callable[[str], Any]


class Doubt(Exception):
    """A reason to run everything."""


@dataclass(frozen=True)
class Decision:
    verdict: str
    reason: str
    candidate: str = ""
    run: str = ""


def _get(data: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            raise Doubt(f"the API reply has no {'.'.join(keys)}")
        data = data[key]
    return data


def _commit(fetch: Fetch, sha: str) -> tuple[str, list[str]]:
    """Return the tree and the parents of ``sha``."""
    commit = fetch(f"/git/commits/{sha}")
    parents = [_get(p, "sha") for p in _get(commit, "parents")]
    return str(_get(commit, "tree", "sha")), parents


def _pull_request(fetch: Fetch, commit: str) -> int:
    """The pull request the queue merged at ``commit``: proof that this is a queue merge."""
    linked = fetch(f"/commits/{commit}/pulls")
    merged = [p for p in linked if isinstance(p, dict) and p.get("merge_commit_sha") == commit]
    if len(merged) != 1:
        raise Doubt(f"GitHub links {len(merged)} merged pull requests to {commit}, not one")
    number = _get(merged[0], "number")
    pull = fetch(f"/pulls/{number}")
    if not _get(pull, "merged") or _get(pull, "merge_commit_sha") != commit:
        raise Doubt(f"pull request #{number} was not merged at {commit}")
    if _get(pull, "base", "ref") != BASE:
        raise Doubt(f"pull request #{number} was not merged into {BASE}")
    merged_by = _get(pull, "merged_by")
    if (_get(merged_by, "login"), _get(merged_by, "type")) != (QUEUE_APP, "Bot"):
        raise Doubt(f"pull request #{number} was merged by {merged_by.get('login')}, not the queue")
    return int(number)


def required_contexts(fetch: Fetch) -> list[str]:
    """The contexts the active rules of ``main`` require, without the queue's own status."""
    contexts: list[str] = []
    for rule in fetch(f"/rules/branches/{BASE}?per_page=100"):
        if isinstance(rule, dict) and rule.get("type") == "required_status_checks":
            for item in _get(rule, "parameters", "required_status_checks"):
                context = _get(item, "context")
                if context != QUEUE_STATUS and context not in contexts:
                    contexts.append(context)
    if not contexts:
        raise Doubt(f"the rules of {BASE} require no check")
    return contexts


def _check_runs(fetch: Fetch, commit: str) -> list[dict]:
    runs: list[dict] = []
    for page in range(1, 11):
        listed = _get(fetch(f"/commits/{commit}/check-runs?per_page=100&page={page}"), "check_runs")
        runs += [run for run in listed if isinstance(run, dict)]
        if len(listed) < 100:
            return runs
    raise Doubt(f"{commit} carries more than 1000 check runs")


def decide(
    fetch: Fetch, repo: str, commit: str, before: str, workflow: str, attempt: int
) -> Decision:
    """The verdict for a push of ``commit`` (after ``before``) to ``main``, for ``workflow``."""
    if attempt != 1:
        return Decision(FULL, f"run attempt {attempt}: a re-run always runs in full")
    try:
        number = _pull_request(fetch, commit)
        tree, parents = _commit(fetch, commit)
        if parents != [before]:
            raise Doubt(f"{commit} is not one commit on top of {before}: {parents}")
        base_tree = _commit(fetch, before)[0]
        branch = f"{CANDIDATE_PREFIX}{number}"
        listed = _get(
            fetch(f"/actions/runs?branch={branch}&event=push&per_page=100"), "workflow_runs"
        )
        runs = [r for r in listed if (r.get("head_repository") or {}).get("full_name") == repo]
        candidate = ""
        for sha in dict.fromkeys(str(_get(r, "head_sha")) for r in runs):  # newest first
            candidate_tree, candidate_parents = _commit(fetch, sha)
            if candidate_tree != tree or len(candidate_parents) != 1:
                continue
            if _commit(fetch, candidate_parents[0])[0] == base_tree:
                candidate = sha
                break
        if not candidate:
            raise Doubt(
                f"no candidate on {branch} has the tree {tree} on the base tree {base_tree}"
            )
        contexts = required_contexts(fetch)
        failed = checks.evaluate(_check_runs(fetch, candidate), contexts, candidate)
        if failed:
            raise Doubt("; ".join(failed))
        mine = [r for r in runs if r.get("head_sha") == candidate and r.get("path") == workflow]
        run = str(mine[0].get("html_url") or "") if mine else ""
        if not run.startswith(f"https://github.com/{repo}/actions/runs/") or not run.isprintable():
            raise Doubt(f"{workflow} has no run on candidate {candidate}")
    except Doubt as doubt:
        return Decision(FULL, str(doubt))
    except Exception as error:  # noqa: BLE001 — any failure is a doubt, and doubt never passes
        return Decision(FULL, f"{type(error).__name__}: {error}")
    said = f"the tree {tree} of {commit} is the tree of candidate {candidate} of #{number}"
    return Decision(
        REUSE, f"{said}, which passed all {len(contexts)} required checks", candidate, run
    )


def api_fetch(repo: str, token: str | None) -> Fetch:
    """``fetch`` over the GitHub REST API; any reply but 200 raises."""

    def fetch(path: str) -> Any:
        url = f"https://api.github.com/repos/{repo}{path}"
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        headers["User-Agent"] = "tether-reuse-candidate-result"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(url, headers=headers)  # noqa: S310 — a fixed https host
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as reply:  # noqa: S310
            return json.loads(reply.read())

    return fetch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--commit", required=True, help="the pushed commit (github.sha)")
    parser.add_argument("--before", required=True, help="main before the push (event.before)")
    parser.add_argument("--workflow", required=True, help="this workflow's path, for its link")
    parser.add_argument("--attempt", required=True, help="GITHUB_RUN_ATTEMPT")
    args = parser.parse_args(argv)
    attempt = int(args.attempt) if args.attempt.isdigit() else 0
    fetch = api_fetch(args.repo, os.environ.get("GH_TOKEN"))
    decision = decide(fetch, args.repo, args.commit, args.before, args.workflow, attempt)
    print(f"verdict: {decision.verdict} ({decision.reason})")
    outputs = f"verdict={decision.verdict}\ncandidate={decision.candidate}\nrun={decision.run}\n"
    summary = f"Candidate reuse: **{decision.verdict}**. {decision.reason}.\n"
    for name, text in (("GITHUB_OUTPUT", outputs), ("GITHUB_STEP_SUMMARY", summary)):
        if path := os.environ.get(name):
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
