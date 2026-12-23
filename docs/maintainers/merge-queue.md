---
description: "How the merge queue works: join (by dispatch or comment) and leave, the train, the verdict, the merge, a removal, the mode, the App permissions and the stop."
---

# The merge queue

**Who this page is for.** Contributors and agent sessions whose pull requests merge to `main`,
and the maintainer, who sets up the App and the mode. To join or leave, you need write access to
the repository. Users do not need this page. The decision is
[ADR-0135](../adr/0135-a-merge-queue-of-our-own-tests-each-pull-request-on-the-ones-ahead-of-it.md),
amended by [ADR-0177](../adr/0177-the-merge-queue-screens-for-a-code-scanning-result-and-tests-a-failed-front-once-more.md).

When the queue merges a head onto the `main` it tested, the tree that lands passes every required
check first. A head merged directly while it carries the queue's `success` is not covered by that.
Nor is a head merged onto a `main` that moved before the merge call (see [the merge](#the-merge)).
One bad pull request delays only the ones behind it.

In `observe` mode the queue tests candidates and prints a plan, and its reconcile writes no status,
comment, label or merge. The one comment it writes in `observe` mode is the reply to a
[join by comment](#the-join-by-comment), which answers the join and not the reconcile. In `on` mode
it also judges the candidates, merges the front of the train and removes a pull request that cannot
merge. It tests a failed front candidate once more before it removes the pull request. The queue
tolerates a `main` that moves without it, and builds the train again from the new `main`.

**The contract sends every pull request to `main` through the queue** (ADR-0159). Once the ruleset
requires the status `merge-queue`, a direct merge of a head the queue has not passed is refused. A
head that carries the queue's `success` can still be merged directly, as the ADR explains.

## Join and leave

A pull request joins with the 40-hex head that the clean review read and the squash message:

```sh
gh workflow run merge-queue.yml --ref main -f action=join -f pr=N -f sha=<head> -f message="<squash message>"
gh workflow run merge-queue.yml --ref main -f action=leave -f pr=N
```

A `join` refuses a pull request that is closed, a draft, from a fork, not for `main`, or at
another head. A `leave` deletes only the request. The reconcile that runs after it deletes the
candidate and, in `on` mode, takes the label off. In observe mode, the request of a pull request
that merged stays, as `remove`, until a `leave`. In `on` mode the reconcile deletes it.

A cloud session joins by the same dispatch, through the REST call that `gh workflow run` wraps.
The call is `POST /repos/bioedca/tether/actions/workflows/merge-queue.yml/dispatches`, with
`ref=main` and the four inputs. It never joins by comment (see
[the join by comment](#the-join-by-comment)).

**One owner.** Every write but the request ref is the reconcile's. Reconciles run one at a time
and one follows every `leave`, so the last writer of `mq/pr-N` always read after the `leave`.

**One write boundary: the take.** A `join` or `leave` and the reconcile run in different
concurrency groups, so they can overlap. The request ref is the boundary between them. Before a
merge or a removal writes anything, the reconcile *takes* the request with one atomic push
(`git push --atomic` with `--force-with-lease`). The push deletes `refs/merge-queue/pr-N` only if
it still holds the request this pass read, and creates `refs/merge-queue/pending/pr-N` in the same
step. Git applies both refs or neither.

- A `leave` or a rejoin that lands **before** the take changes the request ref, so the push fails
  and the run writes nothing. The run builds the train again and judges only the request it now
  reads. A merge never uses an old squash message, and a removal never deletes the new request.
- A `leave` that lands **after** the take finds no request and changes nothing (its output says
  `"request": false`). The merge or removal goes on, as it would if the `leave` came after it. A
  rejoin after the take records a new request. If the pull request merged, the next run removes
  that request quietly, because the pull request is closed.

A server without atomic pushes makes the push fail, and the run fails with an error. It does not
fall back to a write that is not atomic.

## The join by comment

A comment on the pull request joins it too (#1679). The first line is the command with the 40-hex
head that the clean review read. The squash message is the first fenced code block after it:

````markdown
/merge-queue join <head>

```text
<squash message>
```
````

Text outside the block, such as a footer, stays out of the commit. A comment carries no PR number,
because it is the pull request it is posted on. Only `created` counts, so editing a comment joins
nothing. Post it only under the go-ahead for that pull request and when the review gate is met,
as `AGENTS.md` says. It joins exactly as the dispatched `join` above does.

**The join by comment is for a person posting by hand** (#1700). A join comment posted from a
cloud session reaches GitHub altered. A filter inserts characters into the slash command, so that
a bot command does not run on its own. The command no longer matches, so the queue
ignores the comment and writes no reply, and nothing tells the session it did not join. A cloud
session joins by the dispatch above.

**Only `bioedca` joins by comment.** The workflow checks both the login and the account id
(131809205), since a login can be renamed and then taken. Any account can comment, so the first
job, `mode`, checks the author in its condition (#1688).

Another account's command ends the run there, like any other comment. No runner starts and no run
fails. The cost is that the run page shows only skipped jobs, and not why. The queue writes no
reply to it, so a stranger can never make the App write.

Two more checks follow for the maintainer's comment. A token-free job, `screen`, checks the author
again with the script. Only after it passes does the job that holds the App key run, and that job
checks the same identity a third time. A stranger's comment starts no reconcile either.

For the maintainer's comment, the queue replies on the pull request with the outcome, in `observe`
mode as in `on` mode. The reply names the head it joined at, or the reason it refused and a link to
the run. A cloud session cannot read the run, so the reply is where it learns the outcome. The
reasons are those of a `join`, such as a head other than the current head of the pull request. The
comment adds its own: no head or one that is not 40-hex, no fenced block or one not closed, or an
empty message.

**A lost reply can be asked for again** (#1688). The queue writes the request before the reply.
GitHub may refuse the reply, or the connection may drop while GitHub answers. Either way the join
stands and the run goes on to its reconcile.

To get the reply, post the same command again. A command whose head and squash message are those of
the request already recorded is answered `Already joined the merge queue at <head>` and changes
nothing. A command that differs from the recorded request in either is refused as a duplicate, as a
second dispatched `join` is. To change the head or the message, `leave` first.

## The train and a candidate

A **request** is the ref `refs/merge-queue/pr-N`: a commit whose only parent is the pinned head
and whose message is the squash message. The **train** is the requests, the oldest first.

A **candidate** is the candidate ahead (or `main`) plus its own squash, with the tree of
`git merge-tree --write-tree <candidate ahead> <head>`. The first five go to `mq/pr-N`, where
`ci.yml`, `sidecar.yml` and `schema-guard.yml` run, and no advisory workflow. A branch that holds
its tree already is not pushed again, so it keeps its runs.

| State | Meaning |
|---|---|
| `candidate` | It merges cleanly on top of the candidate ahead. |
| `held` | It conflicts with a pull request ahead, not with `main`. The plan names the blocker. |
| `remove` | It closed, was retargeted, comes from a fork, became a draft, its head moved, its head has no code-scanning result (mode `on` only), or it conflicts with `main`. The plan gives the reason, and the train is built without it. |

## The code-scanning screen (mode `on`)

The rules of `main` can hold a rule of the type `code_scanning`. The rule names tools, such as
`CodeQL`, whose result GitHub requires before a merge. GitHub refuses the merge of a head that has
no result, even after its candidate passed every required check. On 2026-12-22 the queue removed
two pull requests for that reason. Each removal built every candidate behind it again.

So the queue looks for the result before it builds a candidate
([ADR-0177](../adr/0177-the-merge-queue-screens-for-a-code-scanning-result-and-tests-a-failed-front-once-more.md)).
Each run reads the tools from the rules of `main`, in the same read that gives the required checks.
For each open request at its pinned head, the run reads the check runs of that head. A tool has a
result when the head carries a completed check run with the name of the tool.

The queue removes a request with the reason `no-code-scanning` when all of these hold:

- A required tool has no result on the head.
- Every check run on the head has completed, so no analysis is still on its way.
- The same run saw a result of that tool on another queued head. That shows that the queue can
  read the results of the tool.

The queue builds no candidate for that request, and it builds the requests behind without it. This
holds also for a request that an earlier run queued.

The third condition guards the whole queue. Without it, a token that could not read the results of
a tool would make the queue remove every request. So a request that is alone in the queue is not
judged when its result is missing. It gets its candidate, and GitHub applies its rule at the merge.

**A head with a check run that is queued or running is not judged yet.** GitHub posts the check
run of the tool some time after the analysis starts, so its result can still arrive. The request
stays in the train and gets its candidate. Each later run reads the head again. The step summary
names each request that the run did not judge under **Not judged yet for a code-scanning result**.

The screen saves candidates. It is not a gate:

- It does not judge the conclusion of the check run. GitHub applies the alert thresholds of its
  rule at the merge.
- A head that GitHub does not analyze passes, for example a Dependabot head. GitHub posts a
  `neutral` check run of the tool on such a head.
- A rule that the queue cannot read names no tool, and with no tool the queue reads no head.
  A listing of check runs that is empty, or that the queue cannot read, removes nothing. GitHub
  still applies its rule at the merge. A refused merge removes the pull request, as
  [a removal](#a-removal-and-the-rejoin) describes.
- `observe` mode does not screen.

The removal comment names the head and each tool that the removal rests on. The result of such a
tool is missing on the head, and the run saw it on another queued head. The comment does not name a
tool whose result no queued head shows. Such a head needs a new push,
because nothing was running on it and only a push was seen to start an analysis. The merge of
`main` is such a push when `main` has moved. Then get the closing review on the new head and join
again at that head, as for every rejoin.

## The verdict (mode `on`)

The required checks are the ones the active rules of `main` require, without `merge-queue` itself.
When the rules cannot be read, or require nothing, there is no verdict and no merge, and the run
fails. A candidate is judged on the commit its branch holds now, so a branch kept for its tree keeps
its runs.

The queue imports two rules from the release guard, `scripts/verify_postmerge_checks.py`. One picks
the run that decides each check. The other is the one exemption: `commitlint` reports `skipped` on a
push. A candidate is `passed` when every required check passed, and `failed` when one failed.
Otherwise it is `pending`. A check with no run, or whose deciding run has not finished, is pending
and never passed.

A candidate counts as `failed` only when every candidate ahead of it passed, because a failure can
come from a pull request ahead. Until then it is `pending`.

**The queue tests a failed front candidate once more**
([ADR-0177](../adr/0177-the-merge-queue-screens-for-a-code-scanning-result-and-tests-a-failed-front-once-more.md)).
The first failure of the front candidate does not remove its pull request. The queue pushes a new
commit with the same tree to `mq/pr-N`, so every required workflow runs again on that tree. The
parent of the new commit is `main`, and its message ends with the line `Merge-Queue-Attempt: 2`.
Each required workflow cancels its unfinished run of the first commit, through its `concurrency`
group.

The queue first reads the request ref again. When a `leave` or a rejoin changed it, the queue
writes nothing and builds the train again. Otherwise it writes **one** comment on the pull request,
then pushes the commit, then sets the status `merge-queue` to `pending`. The comment lists the
failed checks with links to their runs. It says that the pull request keeps its place and that its
author needs to do nothing.

The push moves `mq/pr-N` only from the failed commit, and only while the remote still shows the
request when the push starts. A `leave` or a rejoin that lands during the comment stops the push, so
it costs that one comment and nothing more. Git checks the request before it writes and not with
the write. A `leave` in the moment of the push itself is therefore not seen, and the reconcile that
follows every `leave` deletes the branch.

The comment ends with a hidden tag that names the failed commit. A run that stops after the comment
leaves the first commit on the branch. The next run finds the tag, writes no second comment, and
pushes. The step summary of the run names the pull request under **Tested again**. Each later run
names it under **In the second run of the same tree**, and the status on its head ends with
`second run`.

The queue judges the second commit like any candidate. When it passes, the queue merges the pull
request, and the pending ref records the second commit. When it fails, the queue removes the pull
request (see [a removal](#a-removal-and-the-rejoin)). So a merge still needs one run in which every
required check passed on the tree that lands.

The candidates behind the front keep their branches and their runs, because their trees do not
change. A candidate gets one second attempt for each tree. When `main` moves, the queue builds the
front candidate again with a new tree, and that candidate starts at a first attempt. A candidate
that is not the front gets no second attempt, because the queue does not judge its failure yet.

**What the second attempt costs.** A test that fails only sometimes now passes the queue more often
than before. Only the comment and the report of the run record its first failure. When the front
candidate fails again for the same cause, the second attempt adds one cycle of the required checks.
That cause can be a defect of the pull request, or one outside it that repeats, such as a runner
time limit. The candidates behind wait for that cycle before the queue builds them again.

## The merge

When the front candidate passed, the queue takes the request (see
[the take](#join-and-leave)) and sets the status `merge-queue` to `success` on the pinned head.
Then it reads `main` again. When `main` moved after the verdict, the queue sets the status back to
`pending` first. It then puts the request back and builds the train again instead of merging.

When reading `main` or the merge call fails, the queue also sets `pending` before the run stops.
A later run may find the take unfinished and the pull request not merged. That run also sets
`pending` before it puts the request back (#1565). So a head normally carries the queue's
`success` only in the instant before the merge call. A run killed in that instant, or one whose
`pending` write also fails, leaves the `success` until a later run withdraws it. A failed
`pending` write fails the run, and after a failed read of `main` or merge call its error names
both failures.

Otherwise the queue squash-merges the pull request through the API with `sha` equal to
the pinned head. The
title is `<pull request title> (#N)` and the message is the squash message of the join. A push
after the join makes GitHub refuse. The commit of the pending ref records the candidate that passed
and its tree, as `candidate <commit> tree <tree>` (#1564).

Then the queue writes the close-by-hand comment below and compares the trees (see below). Last, it
deletes the candidate, takes the label off and deletes the pending ref.

When the merge call fails with an error, the queue cannot tell whether GitHub merged, so the
pending ref stays.
The next run asks GitHub whether the pull request merged. If it did not, the run puts the request
back in its place in the train. If it did, the run finishes the merge the same way. It uses the
merge commit that GitHub reports: the comment, the tree comparison, and then the deletes.

**The linked issue stays open, and a person closes it.** GitHub closes an issue that a closing
keyword names in a commit message when the commit reaches the default branch. A queue merge does
not close it (#1529).

The 2026-11-27 trial shows why. Each squash message ended with its closing line. On each issue,
GitHub recorded a `referenced` event for the merge commit, made by `tether-merge-queue[bot]`. No
issue had a `closed` event until the coordinator closed it by hand. A direct squash merge by the
maintainer that day closed its issue three seconds after the merge, as the maintainer. Neither
kind of pull request body held a closing keyword, so the body is not the difference.

GitHub closes the issue as the actor who merged, and the App has no Issues permission (see
[App permissions](#app-permissions)). GitHub's documentation does not name that condition, so
the cause is inferred from these events.

So before it deletes the pending ref of a merge, the queue writes **one** comment on the merged
pull request. The comment lists each issue that a closing line of the squash message names. It
asks a person to close each one with the reason *completed*, and the step summary lists them too.

A closing line holds only closing keywords and `#N` references, such as `Closes #12` or
`Fixes #12, closes #13`. A keyword inside a sentence or a reference to another repository names
no issue. The queue does not close the issue itself, because that needs the Issues permission
(`PATCH /issues/N`), which the App does not have.

The comment is not allowed to stop the queue. When GitHub refuses it or the call fails, the merge
has landed all the same. The run goes on to the tree comparison below and to the pull requests
behind, and the step summary names the issues and the failure. Then nothing writes the comment
again, so a person reads the summary.

The comment ends with a hidden tag that names the pending
commit. A run that stops before it deletes the pending ref leaves the merge to the next run. That
run writes the comment only when no comment has that tag.

After a merge, the queue compares the tree of the merge commit with the tree of the candidate that
the pending ref records. When they differ, because `main` moved in the instant before the merge,
the queue comments on the merged pull request. The run then fails with an error that names both
trees, and it merges nothing more in that run. Otherwise the run builds the train again and goes
on, so several passed candidates at the front merge in order in one run.

**A merge that a later run finishes is compared too** (#1564). The comparison comes before the
pending ref is deleted. So a run that stops after the merge and before the comparison leaves the
pending ref. The next run then compares the trees, comments and fails in the same way. The comment
ends with a hidden tag that names the pending commit, so it is written once, however many runs
finish the merge.

An earlier revision of the queue wrote pending merges that record no candidate. For such a merge,
the queue cannot tell what was tested, so it does not count the merge as checked. It writes one
comment on the merged pull request, deletes the pending ref and fails that run. The next run goes on.

**Before a rollback, finish the pending merges.** An earlier revision of the queue finishes a
pending merge without comparing the trees. So before the workflow runs an earlier revision of the
script, check that no `refs/merge-queue/pending/pr-N` holds a merge. If one does, let a run of this
revision finish it first.

**The base window is narrowed to one instant, not closed.** `main` can still move in the instant
between the last read of `main` and `PUT /pulls/N/merge`, because the merge API does not pin the
base. Then an untested tree lands on `main`. The queue detects it after the merge, as above, but
cannot stop it. The maintainer decided (2026-11-27, #1480) that the queue's code does not close
this window.

The required `merge-queue` status (#1269, ADR-0159) refuses a direct merge of any head without the
queue's `success`. After #1565 that `success` normally stays on a head only in the same instant.
A run killed there, or one whose `pending` write also fails, leaves it until a later run withdraws
it. In that instant an actor who already has merge permission can still merge the head directly.
The status binds who posts it, not who merges.

## The run on main after a merge

A queue merge lands the tree of the candidate that passed, so the run on `main` would repeat work
whose result is known (#1908,
[ADR-0173](../adr/0173-the-run-on-main-reuses-the-result-of-a-candidate-with-the-same-tree.md)).
`ci.yml`, `sidecar.yml` and `schema-guard.yml` each start a push to `main` with a decision by
`scripts/reuse_candidate_result.py`. It reads its proof from the API alone, never from a commit
message, a label or a branch name:

- GitHub links the pushed commit to one pull request, merged by `tether-merge-queue[bot]` at that
  commit.
- The pushed commit has one parent, the `main` of before the push.
- A commit on `mq/pr-N` that the required workflows ran on has the same tree. Its parent has the
  same tree as the pushed commit's parent, so `main` did not move under the merge.
- Every check that the rules of `main` require concluded `success` on that candidate. The one
  exemption is that of the release guard: `commitlint` reports `skipped` on a push.

After a second attempt, two commits on `mq/pr-N` have that tree. The script reads the newest one,
which is the second attempt.

Then the verdict is `reuse`. Every required job still runs and reports under its own name. It
only writes a notice that links the candidate run, so the run ends in a few minutes. A reused test leg
takes an Ubuntu runner, not a macOS or Windows one. The workflow run also reports one job named
`reused result`. The test reports and the coverage report of that tree are in the candidate run.

**Any doubt runs everything.** The verdict is then `full`, with its reason in the step summary. A
tree that differs gives it, as do a direct push and a push of more than one commit. So does a `main`
that moved, a candidate or a check that cannot be read, and a check that is missing or failed. An
error in the decision is a doubt too. To get a full run of a commit that reused, re-run all jobs of
its workflow run: a re-run never reuses.

**A release tag needs a full run of its own.** The release guard,
`scripts/verify_postmerge_checks.py`, refuses a required check whose workflow run holds a
`reused result` that did not skip. Before you tag a commit that reused, re-run all jobs of each
workflow run that reused. The nightly `sidecar` run gives `sidecar / parity` a full run of its own.

## A removal and the rejoin

A pull request is removed for a `remove` state of the plan, or when GitHub refuses its merge. It is
also removed when the second attempt of its front candidate failed (see
[the verdict](#the-verdict-mode-on)). The queue takes the request and sets the status `merge-queue`
to `failure` on the pinned head. It writes **one** comment, deletes the candidate, takes the label
off and, last, deletes the pending ref.

**A durable comment.** The pending ref holds the comment until it is written. Its commit message
is the comment, and its one parent is the request commit. When the comment POST fails, the run
fails, and the pull request is out of the queue with the pending ref still there. Every run
finishes the pending refs it finds before it builds the train, so the next run writes the comment.
A `leave` does not delete a pending ref.

Each comment ends with a hidden tag that names the pending commit. A run writes the comment only
when no comment on the pull request has that tag. So a POST whose reply was lost, after GitHub
saved the comment, gets no second comment.

The comment gives the reason, which is one of these:

- the failed checks of the second attempt, with links to their runs
- the reason GitHub gave when it refused the merge
- the paths that conflict with `main`
- that the head moved after the join
- that the head has no result from a code-scanning tool, with the name of each tool that the
  removal rests on

The train behind is built again without it, and the other pull requests go on.

A pull request that closed (it merged the direct way, say) leaves quietly, with no status or comment.

**The rejoin.** The thread of the removed pull request merges `main` and fixes the cause. It gets
the closing review on the new head and joins again at that head, under the go-ahead it already had.
The comment gives the command. A head that the [screen](#the-code-scanning-screen-mode-on) removed
had no analysis running, so it needs a new push like any other removed head. If the result of the
tool does appear on that same head later, the head can join again unchanged.

## Statuses and the label (mode `on`)

| The pull request | Status `merge-queue` on the pinned head | Label `merge-queue` |
|---|---|---|
| queued (a candidate) | `pending`, with its place in the train, and `second run` during a second attempt | yes |
| held | `pending`, with the number of the pull request it waits for; no comment | yes |
| at the front, after a first failure | `pending`, and one comment that the queue tests the tree once more | yes |
| merged | `success` | removed |
| removed | `failure`, and one comment | removed |

The label goes when the pull request leaves, by any route.

## A pull request that is not queued

The maintainer adds the status `merge-queue` to the required checks of `main`
([ADR-0159](../adr/0159-every-merge-to-main-goes-through-the-merge-queue.md)). After that, this is
what you see on a pull request that has not joined the queue:

- The checks list shows `merge-queue` as **Expected — Waiting for status to be reported**. That is
  normal. Only the queue's App sets this status, and only on a pull request that joined.
- The merge box says that merging is blocked, even when the other checks are green. The **Squash
  and merge** button and `gh pr merge` are refused, for the maintainer too.
- A `merge-queue` status that someone else posts does not unblock it. The rule accepts the status
  only from the queue's App.
- Auto-merge does not help. It waits for the same status.

To merge, join the queue with the join command in [Join and leave](#join-and-leave). Join only
under the go-ahead for that pull request. The status then turns `pending`, with the place of the
pull request in the train. A pull request that the queue removed shows the status `failure`. It
also gets one comment that gives the reason.

## When it runs, and the mode

It runs on a manual `join`, `leave` or `reconcile`. It also runs when a required workflow completes
on an `mq/**` branch, on a push to `main`, and once an hour. A `reconcile` builds the candidates and
prints the plan in the step summary. It is never cancelled, and a newer waiting `reconcile` reads
every request, so no request is lost. The repository variable `MERGE_QUEUE_MODE` is `off` (or not
set), `observe` or `on`. Off ends the run before any write.

The maintainer's join command in a pull request comment starts a run too. Every other comment ends
its run in the first job, a join command from another account included.

The workflow never runs code from a pull request. It writes as a private GitHub App, because an
event that `GITHUB_TOKEN` causes starts no run, and only `main` can read the App key.

## App permissions

The App's install permissions are only what `on` mode needs. The token of each run asks for less.
A `join`, a `leave` and every `observe` run ask only for Contents and Workflows write and Pull
requests read. A join by comment asks for Pull requests write as well, for its reply, in either
mode.

| Permission | Access | The calls that need it |
|---|---|---|
| Contents | write | push and delete `mq/pr-N`; create and delete `refs/merge-queue/pr-N` (`POST /git/commits`, `POST /git/refs`, `DELETE /git/refs/...`); the take, a `git push` of `refs/merge-queue/pr-N` and `refs/merge-queue/pending/pr-N`; the merge (`PUT /pulls/N/merge`) |
| Workflows | write | push a candidate whose tree changes a file under `.github/workflows/` |
| Pull requests | write | read a pull request (`GET /pulls/N`); the comment (`POST /issues/N/comments`, and `GET /issues/N/comments` to find a comment already written); the label (`POST /issues/N/labels`, `DELETE /issues/N/labels/merge-queue`, `GET /issues?labels=merge-queue`) |
| Commit statuses | write | the status `merge-queue` (`POST /statuses/SHA`) |
| Checks | read | the runs of a candidate, and of a pinned head for the code-scanning screen (`GET /commits/SHA/check-runs`) |
| Metadata | read | the required checks and the code-scanning tools (`GET /rules/branches/main`); every App has it |

GitHub's REST reference names these permissions for these endpoints (read through Context7
`/github/docs`, data version fpt-2026-03-10, on 2026-11-26).

**Candidate runs.** A run on `mq/**` gets no secret or write grant that the `pull_request` run of
the same pull request lacks. The three required workflows name no secret but `GITHUB_TOKEN`. They
use no environment, and they declare each permission as a literal. Their one job that writes acts on
a push only to the default branch.

`tests/test_merge_queue_workflow.py` checks all of this. The reconcile also removes a request from
a fork.

## The stop procedure

1. Set the repository variable `MERGE_QUEUE_MODE` to `off`. New runs end before any write.
2. Drain the runs: on the Actions page, wait for the `merge-queue` runs that started before the
   change, or cancel them.
3. Delete the candidate branches, because their CI still runs on a push and they stay with `off`:
   `git ls-remote origin 'refs/heads/mq/*'`, then `git push origin --delete mq/pr-N` for each.
   Delete the requests the same way (`git push origin --delete refs/merge-queue/pr-N`) to empty the
   queue, and take the label `merge-queue` off the pull requests. A pending ref
   (`refs/merge-queue/pending/pr-N`) is a merge or removal that a run did not finish, and the
   first line of its commit message says which. For a removal, the rest of the message is the
   comment, if it has one. Check that the comment is on the pull request before you delete the
   ref, because nothing writes it once the ref is gone. For a merge, check whether the pull
   request merged. If it did not, its pinned head may still carry the queue's `success`. A
   direct merge of that head would then pass the required status (#1565). Check the `merge-queue`
   status on that head before you delete the ref. While it reads `success`, keep the ref. A run
   in mode `on` writes `pending` on the head before it gives the request back, and it keeps the
   ref while that write fails. Where no such run can happen, push a commit to the pull request
   first: the new head carries no status of the queue. After you delete the ref, you can join the
   pull request again.

## Maintainer setup

1. On GitHub, go to Settings, Developer settings, GitHub Apps, New GitHub App. Name it
   `tether-merge-queue`, with the repository address as the homepage and no active webhook. Give
   it exactly the repository permissions in [App permissions](#app-permissions), and no other.
   Install it only on this account. An App made before #1268 had Actions read: remove it.
2. On the App page, generate a private key. Install the App on `bioedca/tether` only.
3. In the repository, go to Settings, Environments, and make the environment `merge-queue` with
   the deployment branch `main` only. Add the secret `MERGE_QUEUE_APP_PRIVATE_KEY` (the whole key
   file) and the variable `MERGE_QUEUE_APP_CLIENT_ID` (the Client ID of the App).
4. Make the label `merge-queue` on the repository's Labels page.
5. Set the repository variable `MERGE_QUEUE_MODE` to `observe`, or to `on` for a batch the
   maintainer sends through the queue. To stop it, follow [the stop procedure](#the-stop-procedure).
