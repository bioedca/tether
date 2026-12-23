# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests of ``scripts/reuse_candidate_result.py`` and of its use in the workflows (#1908).

The API replies are cut down from real ones: the merge of pull request #2021 by the queue on
2026-12-15 (``d4ff4f6d``, after ``d800d4cf``), whose candidate ``c3e3cee7`` on ``mq/pr-2021`` has
the same tree (``3ec74e52``) on a parent with the same tree (``53b8792f``), read through the REST
API on 2026-12-15. Every doubt case starts from that merge and changes one thing, and each ends in
a full run.
"""

from __future__ import annotations

import ast
import copy
import importlib.util
import sys
from pathlib import Path

import pytest
import yaml  # provided by the base conda-lock (a mkdocs dependency)

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "reuse_candidate_result.py"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

sys.path.insert(0, str(SCRIPT.parent))
_spec = importlib.util.spec_from_file_location("reuse_candidate_result", SCRIPT)
assert _spec is not None and _spec.loader is not None
reuse = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = reuse  # dataclasses look the module up
_spec.loader.exec_module(reuse)

REPO = "bioedca/tether"
COMMIT = "d4ff4f6d44aba3c1e72b3d88188cf9c7201cb21a"
BEFORE = "d800d4cf48cd1e4033caec7323e7b202362ea1d6"
CANDIDATE = "c3e3cee7e56bdac41b4823aa5d04a25e145c5f24"
OLDER = "7ce7055db098d9ca01a2231dd56ca79643733472"  # an earlier candidate of #2021, cancelled
TREE, BASE_TREE = (
    "3ec74e52c323210609f95354d7c3ea38711b0147",
    "53b8792fb979d72011717ad48d8a8b66d568e9b2",
)
CI = ".github/workflows/ci.yml"
RUN = f"https://github.com/{REPO}/actions/runs/49585625558"
CONTEXTS = [
    "lint",
    "test (ubuntu-latest)",
    "test (macos-latest)",
    "test (windows-latest)",
    "pre-commit",
    "commitlint",
    "secret-scan",
    "conda-lock-verify",
    "docs-build",
    "schema-guard",
    "sidecar / parity",
]


def _commit(tree: str, *parents: str) -> dict:
    return {"tree": {"sha": tree}, "parents": [{"sha": p} for p in parents]}


def _check(name: str, conclusion: str = "success") -> dict:
    return {
        "name": name,
        "status": "completed",
        "conclusion": conclusion,
        "started_at": "2026-12-15T16:10:41Z",
        "completed_at": "2026-12-15T17:22:27Z",
    }


def _run(sha: str, path: str, run_id: int) -> dict:
    return {
        "head_sha": sha,
        "path": path,
        "head_repository": {"full_name": REPO},
        "html_url": f"https://github.com/{REPO}/actions/runs/{run_id}",
    }


def _replies() -> dict:
    """The API as it answered for the merge of #2021, newest candidate run first."""
    checks = [_check(c, "skipped" if c == "commitlint" else "success") for c in CONTEXTS]
    rule = {
        "type": "required_status_checks",
        "parameters": {
            "required_status_checks": [{"context": c} for c in [*CONTEXTS, "merge-queue"]]
        },
    }
    return {
        f"/commits/{COMMIT}/pulls": [{"number": 2021, "merge_commit_sha": COMMIT}],
        "/pulls/2021": {
            "merged": True,
            "merge_commit_sha": COMMIT,
            "base": {"ref": "main"},
            "merged_by": {"login": "tether-merge-queue[bot]", "type": "Bot"},
        },
        f"/git/commits/{COMMIT}": _commit(TREE, BEFORE),
        f"/git/commits/{BEFORE}": _commit(BASE_TREE, "5ed8af2d3228331e2390e4e136f073d49d4d484c"),
        f"/git/commits/{CANDIDATE}": _commit(TREE, BEFORE),
        f"/git/commits/{OLDER}": _commit("b1f04ea2e5d2c2f8a0b6f6b7d2c5c3a1e9f0d4c7", "aa" * 20),
        "/actions/runs?branch=mq/pr-2021&event=push&per_page=100": {
            "workflow_runs": [
                _run(CANDIDATE, ".github/workflows/schema-guard.yml", 49585625668),
                _run(CANDIDATE, ".github/workflows/sidecar.yml", 49585625556),
                _run(CANDIDATE, CI, 49585625558),
                _run(OLDER, CI, 49554315408),
            ]
        },
        "/rules/branches/main?per_page=100": [rule, {"type": "deletion"}],
        f"/commits/{CANDIDATE}/check-runs?per_page=100&page=1": {"check_runs": checks},
    }


def _decide(replies: dict, *, before: str = BEFORE, attempt: int = 1, workflow: str = CI):
    def fetch(path: str):
        if path not in replies:
            raise OSError(f"HTTP 404 for {path}")
        return copy.deepcopy(replies[path])

    return reuse.decide(fetch, REPO, COMMIT, before, workflow, attempt)


def test_a_queue_merge_with_the_candidate_tree_reuses_its_result() -> None:
    decision = _decide(_replies())
    assert (decision.verdict, decision.candidate, decision.run) == ("reuse", CANDIDATE, RUN)
    assert "passed all 11 required checks" in decision.reason


def test_a_kept_candidate_built_on_the_candidate_ahead_reuses_when_the_base_trees_agree() -> None:
    """The queue keeps a branch whose tree still matches after the pull request ahead merged."""
    replies = _replies()
    ahead = "22d69617ab580fdf7651b31bc0b12d0c6436bed2"
    replies[f"/git/commits/{CANDIDATE}"] = _commit(TREE, ahead)
    replies[f"/git/commits/{ahead}"] = _commit(BASE_TREE, "ab" * 20)
    assert _decide(replies).verdict == "reuse"


def test_a_second_attempt_with_the_same_tree_is_the_candidate_the_result_rests_on() -> None:
    """The queue tests a failed front once more, as a newer commit with the same tree (ADR-0177).

    The commit id and the run ids of the second attempt are made up. The replies of #2021 stand
    for the first attempt, here with one failed check.
    """
    replies = _replies()
    second = "5e" * 20
    replies[f"/git/commits/{second}"] = _commit(TREE, BEFORE)
    first = replies[f"/commits/{CANDIDATE}/check-runs?per_page=100&page=1"]
    replies[f"/commits/{second}/check-runs?per_page=100&page=1"] = copy.deepcopy(first)
    first["check_runs"][3] = _check("test (windows-latest)", "failure")
    listed = replies["/actions/runs?branch=mq/pr-2021&event=push&per_page=100"]["workflow_runs"]
    older = list(listed)
    listed[:0] = [_run(second, ".github/workflows/sidecar.yml", 1), _run(second, CI, 2)]

    decision = _decide(replies)

    assert (decision.verdict, decision.candidate) == ("reuse", second)
    assert decision.run == f"https://github.com/{REPO}/actions/runs/2"
    listed[:] = older  # without the second attempt, the failed first attempt gives a full run
    _full(replies, "'test (windows-latest)' latest completed run concluded 'failure'")


def _full(replies: dict, said: str, **kwargs) -> None:
    decision = _decide(replies, **kwargs)
    assert (decision.verdict, decision.candidate, decision.run) == ("full", "", "")
    assert said in decision.reason


def test_a_differing_tree_runs_in_full() -> None:
    replies = _replies()
    replies[f"/git/commits/{COMMIT}"] = _commit("cd" * 20, BEFORE)
    _full(replies, "no candidate on mq/pr-2021 has the tree")


def test_a_main_that_moved_under_the_merge_runs_in_full() -> None:
    replies = _replies()
    replies[f"/git/commits/{CANDIDATE}"] = _commit(TREE, "ef" * 20)
    replies[f"/git/commits/{'ef' * 20}"] = _commit("12" * 20, "34" * 20)
    _full(replies, "no candidate on mq/pr-2021 has the tree")


@pytest.mark.parametrize(
    "path",
    [
        f"/git/commits/{CANDIDATE}",
        f"/commits/{CANDIDATE}/check-runs?per_page=100&page=1",
        "/actions/runs?branch=mq/pr-2021&event=push&per_page=100",
        "/rules/branches/main?per_page=100",
        f"/commits/{COMMIT}/pulls",
    ],
)
def test_an_unreadable_reply_runs_in_full(path: str) -> None:
    replies = _replies()
    del replies[path]
    _full(replies, "OSError: HTTP 404")


def test_a_reply_missing_a_field_runs_in_full() -> None:
    replies = _replies()
    del replies[f"/git/commits/{CANDIDATE}"]["tree"]
    _full(replies, "the API reply has no tree.sha")


def test_rules_that_require_nothing_run_in_full() -> None:
    replies = _replies()
    replies["/rules/branches/main?per_page=100"] = [{"type": "deletion"}]
    _full(replies, "the rules of main require no check")


def test_a_missing_check_runs_in_full() -> None:
    replies = _replies()
    runs = replies[f"/commits/{CANDIDATE}/check-runs?per_page=100&page=1"]["check_runs"]
    runs[:] = [r for r in runs if r["name"] != "sidecar / parity"]
    _full(replies, "'sidecar / parity' has no check run")


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out", "skipped"])
def test_a_check_that_did_not_succeed_runs_in_full(conclusion: str) -> None:
    replies = _replies()
    runs = replies[f"/commits/{CANDIDATE}/check-runs?per_page=100&page=1"]["check_runs"]
    runs[2] = _check("test (macos-latest)", conclusion)
    _full(replies, f"'test (macos-latest)' latest completed run concluded '{conclusion}'")


def test_a_check_still_running_runs_in_full() -> None:
    replies = _replies()
    runs = replies[f"/commits/{CANDIDATE}/check-runs?per_page=100&page=1"]["check_runs"]
    runs[0] = {"name": "lint", "status": "in_progress", "started_at": "2026-12-15T16:10:41Z"}
    _full(replies, "has status 'in_progress'")


def test_a_direct_push_with_no_pull_request_runs_in_full() -> None:
    replies = _replies()
    replies[f"/commits/{COMMIT}/pulls"] = []
    _full(replies, "links 0 merged pull requests")


def test_a_pull_request_merged_by_a_person_runs_in_full() -> None:
    """Real shape: #1514 was squash-merged by the maintainer at 38bc09f6, before the queue."""
    replies = _replies()
    replies["/pulls/2021"]["merged_by"] = {"login": "bioedca", "type": "User"}
    _full(replies, "merged by bioedca, not the queue")


def test_a_pull_request_linked_but_not_merged_at_the_commit_runs_in_full() -> None:
    replies = _replies()
    replies["/pulls/2021"]["merge_commit_sha"] = "ef" * 20
    _full(replies, "was not merged at")


@pytest.mark.parametrize("before", ["ef" * 20, "0" * 40])
def test_a_push_of_more_than_one_commit_runs_in_full(before: str) -> None:
    _full(_replies(), "is not one commit on top of", before=before)


def test_a_re_run_always_runs_in_full() -> None:
    _full(_replies(), "run attempt 2", attempt=2)


def test_a_candidate_with_no_run_of_this_workflow_runs_in_full() -> None:
    _full(_replies(), "has no run on candidate", workflow=".github/workflows/other.yml")


def test_main_writes_the_verdict_and_never_fails(tmp_path: Path, monkeypatch) -> None:
    replies = _replies()
    monkeypatch.setattr(reuse, "api_fetch", lambda repo, token: lambda path: replies[path])
    output, summary = tmp_path / "out", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    argv = ["--repo", REPO, "--commit", COMMIT, "--before", BEFORE, "--workflow", CI]
    assert reuse.main([*argv, "--attempt", "1"]) == 0
    assert output.read_text() == f"verdict=reuse\ncandidate={CANDIDATE}\nrun={RUN}\n"
    assert reuse.main([*argv, "--attempt", "x"]) == 0
    assert output.read_text().endswith("verdict=full\ncandidate=\nrun=\n")
    assert "Candidate reuse: **full**. run attempt 0" in summary.read_text()


def test_the_script_imports_the_standard_library_only() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    names = {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    }
    names |= {
        n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
    }
    assert names - {"verify_postmerge_checks"} <= set(sys.stdlib_module_names)


# --- The workflows -------------------------------------------------------------------------------

ON_MAIN = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
READS = dict.fromkeys(("actions", "checks", "contents", "pull-requests"), "read")


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _decides(step: dict, name: str) -> None:
    assert "${{" not in step["run"], "values pass through env:"
    assert f"--workflow .github/workflows/{name}" in step["run"]
    assert '--attempt "$GITHUB_RUN_ATTEMPT"' in step["run"]
    assert step["env"]["BEFORE"] == "${{ github.event.before }}"


@pytest.mark.parametrize("name", ["ci.yml", "schema-guard.yml"])
def test_ci_and_schema_guard_decide_once_on_a_push_to_main_only(name: str) -> None:
    jobs = _load(name)["jobs"]
    decide = jobs["reuse"]
    assert (decide["if"], decide["permissions"]) == (f"${{{{ {ON_MAIN} }}}}", READS)
    (step,) = [s for s in decide["steps"] if "reuse_candidate_result.py" in s.get("run", "")]
    _decides(step, name)
    marker = jobs["reused"]
    assert (marker["name"], marker["needs"]) == ("reused result", "reuse")
    assert marker["if"] == "${{ needs.reuse.outputs.verdict == 'reuse' }}"


def _guarded(name: str, job_id: str, job: dict) -> None:
    """Each step does its work only on a full run; the note names the run the job rests on."""
    for step in job["steps"]:
        condition = " ".join(str(step.get("if", "")).split())
        if step.get("name") == "Rest on the candidate's result":
            assert condition == "needs.reuse.outputs.verdict == 'reuse'", (name, job_id)
            assert "$RUN" in step["run"] and step["env"]["RUN"] == "${{ needs.reuse.outputs.run }}"
        elif "steps.pytest.outcome ==" in condition:  # those follow the guarded pytest step
            continue
        elif condition == "runner.os != 'Linux'":  # a reused leg runs on ubuntu (below), so never
            assert job_id == "test", (name, job_id, step)
        else:
            assert "needs.reuse.outputs.verdict != 'reuse'" in condition, (name, job_id, step)


@pytest.mark.parametrize("name", ["ci.yml", "schema-guard.yml"])
def test_every_other_job_still_reports_and_skips_its_work_only_on_reuse(name: str) -> None:
    for job_id, job in _load(name)["jobs"].items():
        if job_id in {"reuse", "reused", "commitlint"}:
            continue
        assert job["needs"] == "reuse", (name, job_id)
        assert job["if"] == "${{ !cancelled() }}", f"{job_id} must run when reuse skips or fails"
        _guarded(name, job_id, job)


def test_sidecar_decides_inside_parity_and_a_failed_decision_runs_the_live_suite() -> None:
    """``parity`` keeps its one ``needs``; the decision is a step that cannot fail the job."""
    jobs = _load("sidecar.yml")["jobs"]
    parity = jobs["parity"]
    assert parity["permissions"] == READS
    (decide,) = [s for s in parity["steps"] if s.get("id") == "decide"]
    assert (decide["if"], decide["continue-on-error"]) == (ON_MAIN, True)
    _decides(decide, "sidecar.yml")
    (relevance,) = [s for s in parity["steps"] if s.get("id") == "relevance"]
    assert relevance["env"]["REUSED"] == "${{ steps.decide.outputs.verdict }}"
    assert 'if [ "$REUSED" = "reuse" ]; then' in relevance["run"]
    assert parity["outputs"]["reused"] == "${{ steps.decide.outputs.verdict }}"
    marker = jobs["reused"]
    assert (marker["name"], marker["needs"]) == ("reused result", "parity")
    assert marker["if"] == "${{ !cancelled() && needs.parity.outputs.reused == 'reuse' }}"


def test_the_sidecar_marker_runs_although_classify_dispatch_skipped() -> None:
    """A skipped job before ``parity`` makes the implicit ``success()`` false (#2085).

    ``classify-dispatch`` skips on every event but ``workflow_dispatch``, so on a push to ``main``
    a marker ``if`` without a status function skips whatever the decision says, and the release
    guard never sees that parity rested on a candidate.
    """
    jobs = _load("sidecar.yml")["jobs"]
    assert jobs["classify-dispatch"]["if"] == "${{ github.event_name == 'workflow_dispatch' }}"
    assert jobs["parity"]["needs"] == "classify-dispatch"
    condition = jobs["reused"]["if"]
    assert condition.startswith("${{ !cancelled() && "), condition


def test_a_reused_test_leg_takes_no_macos_or_windows_runner() -> None:
    test = _load("ci.yml")["jobs"]["test"]
    assert test["runs-on"] == (
        "${{ needs.reuse.outputs.verdict == 'reuse' && 'ubuntu-latest' || matrix.os }}"
    )
    assert test["name"] == "test", "the matrix keeps the names test (<os>)"
