<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0177 — The merge queue screens for a code-scanning result and tests a failed front once more

- **Status:** accepted; amends [ADR-0135](0135-a-merge-queue-of-our-own-tests-each-pull-request-on-the-ones-ahead-of-it.md) on the removal of a failed front candidate
- **Date:** 2026-12-22 (the maintainer asked for this change in a chat session, outside the sprint map)
- **Deciders:** bioedca
- **PRD anchor:** §12.6 (CI merge gate)
- **Milestone:** none (cross-cutting)

## Context and problem statement

The merge queue (ADR-0135) tests each pull request as a candidate commit on `mq/pr-N`, stacked on
the candidates ahead of it. When the queue removes a pull request, it builds every candidate behind
again. Each rebuild costs hours of macOS runner time.

On 2026-12-22 the queue made six removals:

- **Two** came after the candidate had passed every required check. They were pull request 2101
  at head 44d1d14 and pull request 2107 at head b59f002. GitHub refused the first merge with
  "Repository rule violations found / Code scanning is waiting for results from CodeQL for the
  commits 621c263 or 44d1d14." The first commit in that message is the test merge of the pull
  request, and the second is its head. The queue did not read the rule behind that message before
  it spent a candidate.
- **Three** were one Windows GUI timing test each. Such a test fails only sometimes.
- **One** was a macOS leg that its time limit cut off, with the conclusion `cancelled`.

The rule behind the two refusals has the type `code_scanning` and stands beside
`required_status_checks` in the rules of `main`. It names the tool `CodeQL`, with the alert
threshold `errors` and the security alert threshold `high_or_higher`. GitHub posts a completed
check run named `CodeQL` on a pull request head when the first result of an analysis arrives. The
two refused heads carried no such check run and no analysis job. Each pull request was opened as a
draft at its final head, and GitHub started no analysis for it. Why GitHub started none is not
established. The rules also hold a rule of the type `code_quality`. The screen of this record does
not read it, and GitHub applies it at the merge.

A count of the 53 failed or canceled jobs on the queue candidates of that day found none that the
pull request under test caused. So no removal of that day found a defect in a pull request, and
each one cost a rebuild of the train behind it. Which removals can the queue avoid, with no change
to what a merge must pass?

## Decision drivers

- A merge needs one run in which every required check passed on the exact tree that lands. This
  does not change.
- A removal costs the whole train behind it. The queue avoids a removal that it can foresee, or
  that a second run can settle.
- The App of the queue has no Actions permission, and its permissions do not grow.
- The script imports the standard library and one sibling script, `verify_postmerge_checks`. A
  test in `tests/test_merge_queue.py` holds this. The required workflows do not change.
- A screen that saves runner time is no second gate. It removes a request only when nothing is
  still running on its head. Where the queue cannot tell, the request stays in the train.
- A run that stops halfway leaves a state that the next run finishes. Each comment is written once.

## Considered options

1. Screen each request for a code-scanning result before the queue builds a candidate. Test a
   failed front candidate once more, as a new commit with the same tree (chosen).
2. Test once more only a check that concluded `cancelled`.
3. Run the failed jobs again through the Actions API.
4. Hold a request whose head has no code-scanning result, in place of a removal.
5. Judge the failure of a candidate behind the front before the front has a verdict.
6. Change nothing, and let each removed pull request join again.

## Decision outcome

Option 1, as two rules of the `on` mode in `scripts/merge_queue.py`.

**Rule 1: the code-scanning screen.** Each run reads the rules of `main` once, for the required
checks and for the screen. It takes the tool names of every rule of the type `code_scanning`.
Before the plan, it reads the check runs of each open request at its pinned head. A tool has a
result when the head carries a completed check run with the name of the tool.

The queue removes a request with the reason `no-code-scanning` when all of these hold:

- A required tool has no result on the head.
- Every check run on the head has completed.
- The same run saw a result of that tool on another queued head.

The third condition shows that the queue can read the results of the tool. Without it, a token
that could not read them would make the queue remove every request. A request that is alone in the
queue is therefore not judged when its result is missing.

While a check run on the head is queued or running, an analysis can still post its result. The
queue does not judge such a request in that run. The request stays in the train, the queue builds
its candidate, and the next run reads its head again. The report of the run and its step summary
name each request that the run did not judge.

The plan checks this reason after `head-moved` and before it merges the head with the train. So the
queue builds no candidate for that request, and it builds the requests behind without it. The
removal takes the existing path: the take, the `failure` status and one comment. The comment names
the head and each tool that the removal rests on. Those are the tools whose result is missing on
the head and that the run saw on another queued head. The comment does not name a tool whose
result no queued head shows, because the queue cannot tell such a missing result from one that it
cannot read. The comment says that the head needs a new push, because nothing else was seen to
start an analysis.

The screen is an optimization and never a gate:

- **It removes only on what it can read.** A rule whose shape the queue cannot read names no
  tool. With no tool, the queue reads no head. A listing of check runs that is empty, or that the
  queue cannot read, removes nothing. GitHub still applies its rule at the merge.
- **It judges no conclusion.** A completed check run of the tool is a result, whatever it
  concluded. GitHub applies the alert thresholds of its rule at the merge.
- **A head that GitHub does not analyze passes.** GitHub posts a `neutral` check run of the tool
  on such a head, for example a Dependabot head. That run is completed, so the screen passes it.
  GitHub does not apply the rule to such a pull request.
- A failed read of the rules is an error and stops the run, as it does for the required checks.
- `observe` mode does not screen.

**Rule 2: one second attempt for the front candidate.** The front candidate can fail while its
branch tip is a first attempt. Then the queue does not remove the pull request. It pushes a new
commit to `mq/pr-N` with the same tree and the parent `main`. The message is that of the first
candidate plus the trailer line `Merge-Queue-Attempt: 2`. Every required workflow runs again on that
commit.

A tip is a second attempt when its message carries that trailer line. When such a tip fails, the
queue removes the pull request as before. The removal comment says that this was the second run of
the same tree.

The order of the writes makes a stopped run safe:

1. The queue reads the request ref again. When a `leave` or a rejoin changed it, the queue writes
   nothing and builds the train again.
2. It writes one comment, which lists the failed checks. A hidden tag names the failed commit, so a
   later run finds the comment and writes no second one.
3. It pushes the new commit. The push moves the branch only from the failed commit, and only
   while the remote still shows the request. The identity and the date of the commit are fixed,
   so a second push changes nothing.
4. It sets the status `merge-queue` to `pending` on the pinned head.

The report of the run and its step summary name the pull request as tested again. A later run
names it as in its second run, and the status of its head ends with `second run`.

The candidates behind the front are stacked on the first commit. The queue keeps a branch whose
tree matches, so those candidates keep their branches and their runs. A candidate that the queue
builds again with a new tree starts at a first attempt. A candidate behind the front gets no second
attempt, because the queue does not judge its failure yet.

A merge after a second attempt records the second commit in its pending ref. The run on `main`
reuses the result of that commit (ADR-0173). It is the newest commit on `mq/pr-N` with the landed
tree, and its parent is the `main` of before the merge.

Each required workflow cancels its unfinished run of the first commit when the second commit
arrives. `ci.yml` and `schema-guard.yml` set `cancel-in-progress` for every ref but `main`, in a
`concurrency` group of the workflow and the ref. `sidecar.yml` does the same for a push. The queue
cancels nothing through the API.

### Consequences

- **The gate does not change.** The second attempt is a full run of every required check on the
  same tree. Nothing merges without one run in which every required check passed on that tree.
- **A test that fails only sometimes passes the queue more often than before.** This is the
  trade-off. Before, one failure in N runs removed the pull request, and a person read the removal.
  Now the second run usually passes, and the pull request merges. The failure stays visible only in
  the comment of the second attempt and in the report of the run. Nobody has to act on either, so
  such a test can stay unrepaired for longer.
- **A front candidate that fails again for the same cause costs one more cycle.** The cause can
  be a defect of the pull request. It can also be a cause outside it that repeats, such as a
  runner time limit. The queue builds the train behind again one cycle of the required checks
  later than before.
- The screen removes a request before a runner starts for it, when every check run on its head
  has completed at its join. A request that joins while a check run is still running gets a
  candidate. A later run removes it when the result did not come.
- **The cause of a missing analysis stays open.** This change does not find out why GitHub started
  no analysis for a head. The queue still removes such a head, and its author still pushes and
  joins again. The removal now comes before the candidate and not after it.
- The screen costs one read of the check runs for each queued head in each run. The rules are read
  once in each run, as before.
- The second attempt is not behind the take. A `leave` or a rejoin can land after the queue read
  the request ref again. The push is then refused, so the cost is the one comment. Git checks the
  request against what the remote shows when the push starts, and not with the write itself. A
  `leave` in the moment of the push is not seen. The branch then moves and the status is written,
  and the reconcile that follows every `leave` deletes the branch.
- The second attempt sits on the `main` that the run fetched. When `main` has moved since, the
  next run replaces it with a first attempt of the new tree. That candidate can get a second
  attempt of its own. So a front candidate with a real defect can take more than two runs to
  leave the train while direct merges move `main`.
- The second attempt rests on a push of a new commit with an unchanged tree. The three workflows
  of the required checks have no path filter for a push, so each one starts for it. No such push
  was made to this repository before this change. The first failed front candidate after the
  change shows whether each workflow starts.
- A request that is alone in the queue with a missing result is not screened. It costs one
  candidate, as before this change.
- The permissions of the App do not change. The screen reads with Checks read and Metadata read,
  which the `on` mode already asks for.
- `tests/test_merge_queue.py` tests both rules offline. `tests/test_reuse_candidate_result.py`
  tests the reuse after a second attempt.

## Pros and cons of the rejected options

- **Test once more only a `cancelled` check.** It covers the macOS leg of 2026-12-22. It does not
  cover the three timing tests, which concluded `failure`. The conclusion does not tell a test that
  fails only sometimes from a real defect.
- **Run the failed jobs again through the API.** It would run fewer jobs than a new commit does. It
  needs an Actions permission, which the App does not have. A new commit needs only the
  permissions that every candidate push already uses.
- **Hold a request without a result.** A held request gets no comment, so nothing tells its author
  to push when no analysis is running. When the result arrives, the request goes back to its old
  place in the train. Every candidate behind that place then changes its tree and is built again.
  That is the cost this decision removes. A removed request joins again at the end of the train.
  The queue does wait in one case: a check run is still running on the head, so a result can still
  arrive. It builds that request in its place, so no tree behind it changes.
- **Judge a follower's failure early.** A failure behind the front can come from a pull request
  ahead (ADR-0135). The queue would then remove a pull request, or test it again, for a fault that
  is not its own.
- **Change nothing.** The six removals of 2026-12-22 each cost a rebuild of the train behind and a
  new join. None of them found a defect in a pull request.

## More information

- This record amends one rule of [ADR-0135](0135-a-merge-queue-of-our-own-tests-each-pull-request-on-the-ones-ahead-of-it.md), under "Hold and remove". That rule removed a
  pull request whose candidate failed after every candidate ahead passed. Now the queue removes it
  only after a second attempt. The other rules of ADR-0135 govern unchanged.
- ADR-0159 (every merge goes through the queue). ADR-0173 (the run on `main` reuses the result of
  a candidate with the same tree).
- `docs/maintainers/merge-queue.md` describes both rules for the people who use the queue.
- The facts in the context come from the six removals that the queue made on 2026-12-22, and from
  the rules of `main` on that day. The chat session in which the maintainer asked for this change
  collected them.
- A `code_scanning` rule lists its tools under `parameters.code_scanning_tools`, and each entry
  has a `tool` name and two thresholds. `GET /rules/branches/main` returns only the active rules,
  so the queue does not screen for a rule that GitHub only evaluates. GitHub's REST reference
  states both (read through Context7 `/github/docs`, data version fpt-2026-03-10, on 2026-12-22).
- GitHub's page on merge protection with rulesets says that the rule does not apply to Dependabot
  pull requests that default setup analyzes (read through Context7 `/github/docs` on 2026-12-23).
  Four such heads on this repository each carried one completed `CodeQL` check run with the
  conclusion `neutral` and the title "2 configurations not found", and no analysis job.
- On seven heads the check run `CodeQL` appeared 29 to 45 seconds after the analysis started.
  When the analysis jobs waited for a runner, it appeared up to 9 minutes later. So the screen
  does not judge a head while a check run on it is queued or running.
