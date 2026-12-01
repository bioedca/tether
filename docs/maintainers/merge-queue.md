---
description: "How the merge queue works: join and leave, the train, the verdict, the merge, a removal and the rejoin, the mode, the App permissions and the stop procedure."
---

# The merge queue

**Who this page is for.** Contributors and agent sessions whose pull requests merge to `main`,
and the maintainer, who sets up the App and the mode. To join or leave, you need write access to
the repository. Users do not need this page. The decision is
[ADR-0135](../adr/0135-a-merge-queue-of-our-own-tests-each-pull-request-on-the-ones-ahead-of-it.md).

When the queue merges a head onto the `main` it tested, the tree that lands passes every required
check first. A head merged directly while it carries the queue's `success` is not covered by that.
Nor is a head merged onto a `main` that moved before the merge call (see [the merge](#the-merge)).
One bad pull request delays only the ones behind it.

In `observe` mode the queue tests candidates and prints a plan, and writes
no status, comment, label or merge. In `on` mode it also judges the candidates, merges the front of
the train and removes a pull request that cannot merge. The queue tolerates a `main` that
moves without it, and builds the train again from the new `main`.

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
another head. It also refuses one whose head the maintainer has not approved: see
[the sign-off](#the-sign-off). A `leave` deletes only the request. The reconcile that runs after it deletes the
candidate and, in `on` mode, takes the label off. In observe mode, the request of a pull request
that merged stays, as `remove`, until a `leave`. In `on` mode the reconcile deletes it.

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

## The sign-off

An agent's pull request merges only with the maintainer's approval of its exact head
([ADR-0162](../adr/0162-the-maintainer-signs-off-each-agent-merge-with-an-approving-review-at-its-head.md)).
The agents act as their own account, `bioedcam`, so the maintainer, `bioedca`, can approve their
pull requests. The approval is the sign-off.

- **The rule.** The owner's latest submitted review must be **Approve**, given on the head that
  joins. A later review of the owner's, a comment included, replaces it. A draft review does not
  count until it is submitted.
- **Where it is checked.** A `join` refuses a head without it. Every reconcile pass checks it again
  before it builds the train, so before each merge. A request whose approval is gone is removed,
  with a comment, and a rejoin needs the maintainer's approval of the new head.
- **What GitHub adds.** The ruleset requires one approval, dismisses stale approvals and requires
  approval of the most recent push. GitHub dismisses an approval only when the diff changes, so the
  queue's check of the head is the binding one. The queue also merges with `sha` pinned to that
  head.
- **The switch.** The check is on unless the repository variable `MERGE_QUEUE_SIGNOFF` is `off`.
  Any other value fails the run.

To sign off, open the pull request, choose **Files changed**, then **Review changes**, then
**Approve**. Check that the head you approve is the head the clean review read. The GitHub mobile
app has the same button.

### Maintainer setup for the sign-off

Do these in order. Steps 1 to 6 change nothing for the agents, and can be done at any time.

1. **Before this change merges,** set the repository variable `MERGE_QUEUE_SIGNOFF` to `off`.
   Until the agents act as `bioedcam`, every agent pull request is authored by `bioedca`, who
   cannot approve it, so the queue would refuse every join.
2. Sign in as `bioedcam`. Turn on two-factor authentication. Under Settings, Emails, turn on
   **Keep my email addresses private**. Use the account for agent work only: GitHub allows one free
   machine account per person, for automated tasks.
3. As `bioedca`, go to the repository's Settings, Collaborators, **Add people**, and add
   `bioedcam`. A personal repository gives it write access. As `bioedcam`, accept the invitation.
4. As `bioedcam`, go to Settings, Developer settings, Personal access tokens,
   **Tokens (classic)**. Make a token with the scopes `repo` and `workflow` and an expiry of 90
   days. A fine-grained token cannot contribute to a repository where its user is a collaborator.
   Keep the token in a password manager. Never paste it in a chat, an issue or a file.
5. Make an SSH signing key for each local lane, WSL and Windows:
   `ssh-keygen -t ed25519 -C "bioedcam signing" -f ~/.ssh/bioedcam_signing`. Add each `.pub`
   file to `bioedcam` under Settings, SSH and GPG keys, as a **Signing Key**. Unsigned commits on a
   branch block its squash merge.
6. Check that each review provider (Codex, Greptile, CodeRabbit) answers a request that
   `bioedcam` makes on a draft test pull request. A seat or connection tied to `bioedca` may
   not. Fix any that stays silent before step 8.
7. Merge or close every open agent pull request. Each was opened by `bioedca`, so it could never
   get an approval that counts.
8. Move each lane to `bioedcam`. In WSL and in native PowerShell:

   ```sh
   gh auth login          # GitHub.com, HTTPS, paste the bioedcam token
   gh auth setup-git
   git config --global user.name bioedcam
   git config --global user.email <the noreply address of bioedcam>
   git config --global gpg.format ssh
   git config --global user.signingkey ~/.ssh/bioedcam_signing.pub
   git config --global commit.gpgsign true
   gh auth logout -u bioedca
   ```

   `gh auth status` must show `bioedcam`. Check that `GH_TOKEN` and `GITHUB_TOKEN` are not set to
   the old token, because they win over the `gh` login. `claim.py claim` refuses to run as
   `bioedca`. Do your own approvals in the browser or the mobile app, so no lane holds `bioedca`.
9. For cloud sessions, connect the claude.ai GitHub connection as `bioedcam`. The Claude GitHub
   App stays installed on `bioedca/tether`. This step was not verified when ADR-0162 was written:
   start a cloud session and check which account its comments appear under.
10. Open Settings, Rules, Rulesets, `main-baseline`, and find **Require a pull request before
    merging**. Set the required approvals to **1**. Keep **Dismiss stale pull request approvals**
    on. Turn on **Require approval of the most recent reviewable push**. Under **Require status
    checks to pass**, list the status `merge-queue` with `tether-merge-queue` as its source
    (ADR-0159). Save.
11. Delete the variable `MERGE_QUEUE_SIGNOFF`, or set it to `on`.
12. Prove it on a test pull request, and record the result on #1672:
    - With no approval, the join is refused and a direct merge is blocked.
    - An approval followed by a push is refused.
    - An approval at the head merges.

When the `bioedcam` token expires, make a new one and repeat `gh auth login` in each lane. If it
leaks, revoke it in the account's Developer settings.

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
| `remove` | It closed, was retargeted, comes from a fork, became a draft, its head moved, or it conflicts with `main`. The plan gives the reason, and the train is built without it. |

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

## A removal and the rejoin

A pull request is removed for a `remove` state of the plan, or when GitHub refuses its merge. It is
also removed when its candidate failed and every candidate ahead passed. The queue takes the
request and sets the status `merge-queue` to `failure` on the pinned head. It writes **one**
comment, deletes the candidate, takes the label off and, last, deletes the pending ref.

**A durable comment.** The pending ref holds the comment until it is written. Its commit message
is the comment, and its one parent is the request commit. When the comment POST fails, the run
fails, and the pull request is out of the queue with the pending ref still there. Every run
finishes the pending refs it finds before it builds the train, so the next run writes the comment.
A `leave` does not delete a pending ref.

Each comment ends with a hidden tag that names the pending commit. A run writes the comment only
when no comment on the pull request has that tag. So a POST whose reply was lost, after GitHub
saved the comment, gets no second comment.

The comment gives the reason, which is one of these:

- the failed checks, with links to their runs
- the reason GitHub gave when it refused the merge
- the paths that conflict with `main`
- that the head moved after the join
- that the maintainer's latest review is no longer an approval of the pinned head

The train behind is built again without it, and the other pull requests go on.

A pull request that closed (it merged the direct way, say) leaves quietly, with no status or comment.

**The rejoin.** The thread of the removed pull request merges `main` and fixes the cause. It gets
the closing review on the new head and joins again at that head, under the go-ahead it already had.
The comment gives the command.

## Statuses and the label (mode `on`)

| The pull request | Status `merge-queue` on the pinned head | Label `merge-queue` |
|---|---|---|
| queued (a candidate) | `pending`, with its place in the train | yes |
| held | `pending`, with the number of the pull request it waits for; no comment | yes |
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

The workflow never runs code from a pull request. It writes as a private GitHub App, because an
event that `GITHUB_TOKEN` causes starts no run, and only `main` can read the App key.

## App permissions

The App's install permissions are only what `on` mode needs. The token of each run asks for less.
A `join`, a `leave` and every `observe` run ask only for Contents and Workflows write and Pull
requests read.

| Permission | Access | The calls that need it |
|---|---|---|
| Contents | write | push and delete `mq/pr-N`; create and delete `refs/merge-queue/pr-N` (`POST /git/commits`, `POST /git/refs`, `DELETE /git/refs/...`); the take, a `git push` of `refs/merge-queue/pr-N` and `refs/merge-queue/pending/pr-N`; the merge (`PUT /pulls/N/merge`) |
| Workflows | write | push a candidate whose tree changes a file under `.github/workflows/` |
| Pull requests | write | read a pull request (`GET /pulls/N`) and its reviews (`GET /pulls/N/reviews`, the sign-off); the comment (`POST /issues/N/comments`, and `GET /issues/N/comments` to find a comment already written); the label (`POST /issues/N/labels`, `DELETE /issues/N/labels/merge-queue`, `GET /issues?labels=merge-queue`) |
| Commit statuses | write | the status `merge-queue` (`POST /statuses/SHA`) |
| Checks | read | the runs of a candidate (`GET /commits/SHA/check-runs`) |
| Metadata | read | the required checks (`GET /rules/branches/main`); every App has it |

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
