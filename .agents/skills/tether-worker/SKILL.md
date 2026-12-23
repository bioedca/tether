---
name: tether-worker
description: Work one accepted Tether issue or private security advisory as a short-lived peer worker — claim it with the atomic ref mutex, implement it in an isolated worktree, open a draft pull request, get it reviewed, and finish with either a PR-ready handoff or an explicitly authorized merge — never infer merge authority. Use when an agent is asked to solve, resume, or hand off a single work item, alone or as a thread a sprint coordinator started; the coordinator never claims or merges for you.
---

# Tether worker

Root `AGENTS.md` is the operational contract and `docs/PRD.md` the product detail. This skill adds
only what is specific to being **one peer worker among several**; it never restates or relaxes them.

**GitHub is the source of truth for your claim, and nothing holds it for you** (ADR-0057). A sprint
coordinator may start you on an issue (ADR-0163), but you claim it yourself under the same mutex, and
the coordinator never claims, writes your branch or bypasses your claim. Nothing serializes you and
nothing renews a lease for you. You are short-lived: claim, work, push, get reviewed, hand off or
merge, exit.

## Shell

The lanes run in **different shells**: `claude` in WSL bash, `codex` and `copilot` in native
PowerShell. This file is **not templated** — both lanes read these same lines — so every command
below is written to be valid in either: a bare executable name followed by arguments. Never the
PowerShell `&` call operator, and never an absolute path such as
`C:\Program Files\GitHub CLI\gh.exe`, which does not exist inside WSL.

`<py>` is your lane's interpreter — **`python3` in WSL bash, `python` in native PowerShell**. WSL
provides no `python` at all, and on Windows the python.org installer registers `python` while
`python3` may be an unconfigured Store stub, so neither name is safe for both. Substitute it as you
read; that single token is the entire difference. If neither name resolves, report it; do not paste
a path. `gh` needs no such rule.

`claim.py` reads issue bodies with `markdown-it-py` (ADR-0066), the one package `<py>` must
carry that a bare interpreter does not: `<py>` is the lane's own interpreter, not the restored
project environment, so neither the base lock nor the `dev` extra puts it there. Install it once,
at the version the base lock pins, before the first claim:

```sh
<py> -m pip install "markdown-it-py==4.2.0"
```

An interpreter that lacks it is told exactly this when `claim.py` starts, naming the interpreter
that failed; that is a missing prerequisite, never a verdict about the issue.

Where a command takes `--vendor`, pass your own lane.

## Claim

1. Confirm the issue number and the terminal condition. Eligibility is a **precondition** of the
   claim, not a consequence: open, `status:ready`, no competing assignee, a body declaring
   `agent-can-do-alone` (or the older `agent can complete alone`, which `claim.py` still accepts),
   and a maintainer approval bound to the exact title/body snapshot you are about to act on.
2. Take the mutex. One call decides it — it pushes a fresh claim commit to `agent/issue-N`, and
   the push that creates the ref is yours while every later one is refused:

   ```sh
   <py> .agents/bin/claim.py claim --issue N --vendor <your lane>
   ```

   Exit `3` is *ineligible* (do not work it), `4` is *lost* (stop; do not open a second branch or
   PR for that issue). Success prints the branch, the base SHA, and your **generation**: the claim
   commit's SHA, or an activity id under `--via api`, the `POST /git/refs` route a cloud session's
   proxy refuses. Work on top of the claim commit; never push the base itself as a claim, because a
   second identical push answers "up to date" and reads as a win.
3. Record the generation. Before every authoritative write — a push you intend to be merged, a PR
   state change — revalidate:

   ```sh
   <py> .agents/bin/claim.py check --issue N --generation G
   ```

   Exit `5` means a reaper reclaimed the claim and a successor owns it. **Stop writing.** Your work
   is not lost; it is simply no longer authoritative.
4. Work in your own worktree on `agent/issue-N`, starting from the claim commit (fetch the branch;
   work started on the base is refused as a non-fast-forward push), or from the recorded base SHA
   under `--via api`. Never share a branch or worktree, and never edit another worker's checkout.

If you must abandon the work, release the claim rather than letting it rot:

```sh
<py> .agents/bin/claim.py release --issue N --generation G --vendor <your lane>
```

A cloud session cannot delete a ref at all, so there `release` fails and leaves the claim for the
reaper, which retires it once it has gone quiet with no open pull request.

`release` refuses when the ref's generation is not yours, so a stale worker cannot delete a
successor's claim.

## Work

Follow `AGENTS.md` §Agile execution: smallest complete increment, implementation and tests and docs
and provenance in one PR, the local gates before review. Inside a sprint, edit only paths in the charter's fence; a file
needed outside it goes to the coordinator as a desk question, never an edit. Solve the claimed item and nothing else —
a reproducible unrelated finding becomes a separate templated issue, never extra scope here.

Need an ADR? Reserve the number atomically instead of picking one:

```sh
<py> .agents/bin/claim.py reserve-adr
```

Gaps in ADR numbering are legal and expected. Never reuse a number, and never renumber to close a
gap — that is what invalidated reviews across three PRs at once under the old model.

## Finish

**Open the PR as a draft** and get the checks green there. Then follow `AGENTS.md` §Review: an
external provider reads the final head, and you fix what is serious and defer or drop the rest.
The changed files decide the metered gate: a docs-only or test-only PR closes on a clean Codex
review alone, and a code PR takes its Greptile gate review at the tier `greptile_usage.py --tier`
prints (ADR-0175), or CodeRabbit when Greptile refuses even a `lite` review. A `lite` review is
free, so ask it as often as it helps; no agent asks `apex` or TREX. If the gate review left
findings and none is outstanding, a fresh **posted** Codex review
of the final head closes the gate in its place — §Review carries the conditions, and no maintainer
is waited on for it. Posted, because the closer has to name the head it read; a local CLI run
satisfies no leg. §Review says how to read the kind of a PR and its Greptile tier, and this page
states none of those conditions.

A CodeRabbit turn comes from the queue, which lives in refs on GitHub (`review-queue/pr-N` for each
entry, `review-slot/<window>` for who holds a window), written by `git push`, so every lane and
either account reads the same one. Join once, ask only on `ASK`, and leave after the review:

```sh
<py> .agents/bin/cr_next_free.py --join N --title "<thread title>"
<py> .agents/bin/cr_next_free.py --pr N
<py> .agents/bin/cr_next_free.py --leave N
```

Two lanes reading `ASK` in the same window cannot both hold it: the push that creates the window's
ref wins and the other is told who holds it. A cloud session cannot delete a ref, so its leave
marks the entry left instead, and a lane that can delete refs prunes it later.

You do not have to sit and watch it. A review takes as long as it takes, and a short-lived worker
that polls is spending tokens to wait — so **write the state into the PR body before you go**:
which step it is on, what was asked, what is outstanding. A later session reads that and continues.

Merge under explicit authority, per PR or an approved sprint charter's (`AGENTS.md` §Sprint projects
and the Decision Desk), by joining the merge queue, then exit:

```sh
gh workflow run merge-queue.yml --ref main -f action=join -f pr=N -f sha=<SHA> -f message="<squash message>"
```

Where `gh workflow run` is unavailable, as in a cloud session, make the REST call it wraps:

```sh
gh api -X POST repos/bioedca/tether/actions/workflows/merge-queue.yml/dispatches -f ref=main -f "inputs[action]=join" -f "inputs[pr]=N" -f "inputs[sha]=<SHA>" -f "inputs[message]=<squash message>"
```

`204` means only that GitHub accepted the run, not that the queue recorded the join. What records
it is the request ref, `refs/merge-queue/pr-N`: a commit whose parent is the head it pins. It stays
for as long as the pull request is in the train, whichever join made it, and the queue refuses a
second join as a duplicate. So the pull request is queued at your head exactly when
`gh api repos/bioedca/tether/git/ref/merge-queue/pr-N` finds that ref and its commit's parent is your
head. A `404` there means no request, unless `refs/merge-queue/pending/pr-N` exists: then a merge or
a removal is under way. It ends in a merge, in a removal (a `failure` status, or the pull request
closed), or in the request ref coming back, when a merge did not happen; until then, record
membership as unconfirmed. The `merge-queue` status and label are reports, not proof: a `leave`
deletes only the ref, the next reconcile takes the label off, and the status stays. A refused
dispatch writes nothing, and says why only on the run page. Do not wait for it: record the dispatch
(time, head, inputs) in the PR body and exit; whoever picks the PR up next reads the ref. Never join
by comment from a cloud session: the comment reaches GitHub with its command altered, and the
queue ignores it without a reply (`docs/maintainers/merge-queue.md`).

`<SHA>` is the 40-hex head the clean review read, and you supply it from that review. Re-reading it
from the pull request while joining compares the head against itself and binds nothing. The queue
refuses a join at any other head, tests the pull request on top of the ones ahead of it, and merges
it; once `main` requires the queue's `merge-queue` status, GitHub refuses a direct merge of a head
the queue has not passed (ADR-0159).

If the queue removes your pull request for a conflict or a failed check, it is still yours: merge
`main`, fix it, meet `AGENTS.md` §Review on the new head and join again under the go-ahead you
already have. Ask the maintainer only when the fix lies outside your item. A candidate that failed
for a cause outside the pull request (a runner fault, a flaky test) joins again at the same head.

## Maintainer-side commands

Approving a scope snapshot is a maintainer action, not a worker one. It prints both the digest and
the marker to paste:

```sh
<py> .agents/bin/claim.py scope-hash --issue N
```

The digest covers the normalized title and body, so any later edit to either provably invalidates
the approval and a fresh one is required.
