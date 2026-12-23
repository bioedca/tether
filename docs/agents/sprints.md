<!--
SPDX-FileCopyrightText: 2026 The Tether Authors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Sprint projects

These rules are part of the agent contract. `AGENTS.md` §Sprint projects and the Decision Desk
states what a desk answer authorizes, how it binds, the `bioedca` rule and a charter's merge
authority, and points here. **A coordinator that has not read this page may not coordinate a
sprint.** A worker thread needs only `AGENTS.md` and the `tether-worker` skill. ADR-0163 records
the decision and its reasons.

`<py>` is your lane's interpreter — `python3` in WSL bash, `python` in native PowerShell.

## Roles

- **The maintainer** decides. He answers on the
  [Decision Desk](https://claude.ai/artifact/VGMheabbmZe7Punajoi4SP) or in a chat session with an
  agent, and nowhere else grants authority.
- **The coordinator** is the project's own agent. It grooms the charter's issues, posts desk cards,
  reads the answers each time it wakes, records approvals on GitHub, starts worker threads and
  tracks them. It never claims an issue for a thread, never writes a thread's branch and never
  bypasses a claim, a review or the merge queue.
- **A worker thread** is an ordinary peer worker. It claims one issue under `AGENTS.md` and the
  `tether-worker` skill, works it inside the fence and takes it through §Review. Nothing the
  coordinator says relaxes that.

GitHub stays the source of truth for claims, the review queue and merges. The coordinator
dispatches work; GitHub decides who holds it.

## The charter

A sprint works one charter: a goal, a list of issues, a **fence** of path globs, its exit criteria
and its budget (days, the thread plan, metered reviews). Up to four sprints may run at once, one
in each lane of the [sprint map](projects/sprint-map.md), on one Claude account or on more, and no
two of their fences may overlap.

A sprint runs as many worker threads at once as its issues allow. An issue waits only while it
conflicts with a running thread: it depends on an issue that has not merged, or both would edit the
same function or section of a file. The charter's budget states the thread plan: which issues
start at once, and which wait for which. The charter's approval covers that plan.

The fence is the whole set of paths the sprint may edit. A thread that needs a file outside it
stops and tells the coordinator, and the coordinator asks on the desk. It is never an edit first
and a question after. For an issue worked outside a sprint, the issue's own `Scope and non-goals`
is its fence.

A thread stops at a usage limit and does not continue by itself. The coordinator plans again from
what the thread left in its pull request.

## The desk

Each card is a question with an id, a version, the project it belongs to, and the hash or head it
binds:

- **Approve an issue or a charter.** Binds the SHA-256 that
  `<py> .agents/bin/claim.py scope-hash --issue N` prints for each issue, at the moment of asking.
- **Steering.** A choice between options, such as a split, a fence change or a plan.
- **A schema or ADR pull request at its head.** Binds the 40-hex head. These two kinds of change are
  never covered by a charter.
- **Sign-off.** A release, a tag, signing, or a new scientific claim or citation, bound to what it
  signs.
- **Merge.** The pull request, the 40-hex head its clean review read and the squash message. The
  answer is the go-ahead, and the agent then joins by the workflow dispatch, as
  `docs/maintainers/merge-queue.md` describes. The maintainer may still join by comment, by hand.

Up to four sprints may use the desk at once, one in each lane, from one Claude account or from
more. A card carries its sprint as its project, and a coordinator changes only the cards of its own
sprint.

Changing a question after it is posted gives it a new version, and an answer to the old version
binds nothing. **No agent writes an answer**, on its own account or on anyone's behalf. An answer
that matches its card at every bound field is the maintainer's decision, and acting on it is not a
judgement about the channel. One that does not match is not refused for ever: post a new card.

## Whose answer it is

Each answer records the viewer id of whoever gave it (`answeredBy`). The maintainer's id is the
one the desk gives the account that owns it, the maintainer's own; a session on that account reads
it as its own id (`db_whoami`). On another account, the coordinator confirms the id once in a chat
session with the maintainer, by naming the id on an answer the maintainer confirms giving, and keeps
it in the project's notes for its threads.

Before acting on an answer, an agent checks that it carries that id. An answer with any other id
binds nothing, whatever it says: the agent does not act on it and tells the maintainer, who can
answer the card again.

The check catches a mistaken or foreign answer; it does not prove who answered. Which accounts may
write `answers` is the desk's own setting. Where that setting lets an agent's account write, and on
the maintainer's own account, whose agents share the maintainer's id, the rule that no agent writes
an answer is what keeps every answer the maintainer's.

## From an answer to a claim

`claim.py` checks an approval marker on the issue, and that check does not change. After the
maintainer approves an issue or a charter on the desk, the coordinator, through `bioedca`:

1. reads each issue's current hash with
   `<py> .agents/bin/claim.py scope-hash --issue N`;
2. posts the marker it prints on the issue, but only where that hash equals the bound one, with a
   line citing the desk answer (question id and time);
3. sets `status:ready` and removes `status:backlog`.

An issue whose title or body changed since the card was asked gets no marker. That is a binding
mismatch, and the coordinator asks again at the new hash.

## Withdrawing a marker

A marker stands on the answer it cites. When the maintainer takes that answer back, by answering a
newer version of its card or a later card about the same issue differently, or in a chat session,
or when it turns out not to bind ([Whose answer it is](#whose-answer-it-is)), the coordinator
withdraws the marker through `bioedca`:

1. Remove `status:ready` and set `status:backlog`. `claim.py` refuses a claim on an issue that is
   not `status:ready`, so no new claim succeeds from then on.
2. Edit each comment on the issue whose marker rests on that answer: replace the marker with a line
   naming the answer that superseded it (question id, version and time). Keep the comment, so the
   approval and its withdrawal both stay on record. `claim.py` admits on any maintainer marker
   that binds the current hash, so a marker left in place would admit the issue again as soon as
   the label came back.
3. If the issue is claimed, tell the thread that holds it. Its claim no longer rests on an
   approval: it stops writing, takes its pull request out of the merge queue if it is queued, says
   why on the pull request, and releases its claim as the `tether-worker` skill says. The pull
   request stays open, as a draft, until the maintainer decides.
4. If the superseding answer approves the issue at a new hash, post the new marker as above.

## Merging

An approved charter authorizes merging each pull request that closes one of its issues, stays
inside the fence and clears §Review at the head being merged. Three kinds still need their own desk
card at the head: a §5 schema change, a new ADR, and the human sign-offs in §Review. Outside a
charter, merge authority is per pull request, as before.

**A charter merge names its answer.** The merge queue binds the reviewed head and nothing else, so
the authority for a join is written down on GitHub before the join is made:

- The coordinator records a charter's approval in a comment on the charter issue, through
  `bioedca`: the answer's question id, version, time and viewer id (for an answer given in a chat
  session, the session and the time), the charter's bound hash and each issue's.
- The record of a join in the pull request names its authority: a link to that comment, the issue
  the pull request closes, and the charter's hash as
  `<py> .agents/bin/claim.py scope-hash --issue <charter>` reads it just before the join, which
  must equal the bound one. Where a merge card was answered for the head, the record also names
  that card's id, version and answer time. Outside a charter, it names the merge answer alone.

**A change to the charter.** The approval binds the charter's hash, so an edit to its title or
body, its issue list and fence included, ends the standing authority it gave. A charter changes only
on a desk answer that binds the hash of the new body, as an issue's variant does, and that answer
is the new version's approval. Before the edit is made, the coordinator sees that each pull request
queued under the charter that the new version would not cover leaves the queue (a `leave`): one
whose issue leaves the list, or that changes a path the new fence does not hold. It joins again
only under an authority that covers it. A queued pull request the new version still covers stays.
A `leave` that lands after the queue has taken the request changes nothing, so the coordinator
confirms with the request refs that the pull request is out (`docs/maintainers/merge-queue.md`),
and tells the maintainer if one merged anyway.

**The end of a charter.** Its standing authority ends when the charter issue closes. Before closing
it, the coordinator confirms that no pull request that joined under it is still queued: each has
merged or left the queue. After that, a pull request of a returned issue merges only under a merge
answer of its own.

## Follow-ups

A sprint settles its own follow-ups before it ends, so that no later session has to place them.

- **Every follow-up is an issue.** A thread that defers a finding files its issue, as `AGENTS.md`
  §Review asks, and tells the coordinator. Before the sprint report, the coordinator files an
  issue for each finding that a thread only noted, or says in the report why it is dropped.
- **Every follow-up issue gets one of three places before the charter closes:**
    - **this sprint**, when it fits the fence and the budget: it joins the charter by a change
      to the charter ([Merging](#merging)) and is approved like any other issue;
    - **a later sprint**, chosen by the files it needs and the hot spot that sprint holds: it
      goes on that sprint's row of the [sprint map](projects/sprint-map.md);
    - **outside the waves**, with the reason: after `v1.0.0`, parked on a named blocker, or a
      tracker.
- **One desk card carries the placements.** The coordinator opens one issue for the change to the
  sprint map, which lists each follow-up with its proposed place, and posts one card that asks
  for its approval at its hash ([The desk](#the-desk)). The answer authorizes that change.
- **One change to the sprint map ends the sprint.** The pull request that marks the sprint done
  also adds the placements. A thread works that issue. It is outside the charter, so its pull
  request merges under a merge answer of its own.
- **The charter does not close before that.** Every follow-up issue is in the charter or has its
  place on the sprint map on `main`, and the sprint report lists each with its place.

A follow-up that declares "maintainer decision required" is placed like the others. The
coordinator of the sprint that receives it asks its question.

A thread still solves its claimed item and takes no follow-up into its own pull request.

## The review dashboard

`review-dashboard.yml` rewrites one pinned issue, titled `Review dashboard`, through
`review_dashboard.py` beside the other agent tools. It shows the CodeRabbit queue in turn
order with each pull request's project, the pace, allowance and next slot as `cr_next_free.py`
reads them, Tether's Greptile credits and limit as `greptile_usage.py` counts them (recounted once
an hour), the CodeRabbit account's credit balances, and the open charters. It is a view and decides
nothing: the scripts it reads stay the answer, and a line that says unreadable is unknown, never
zero.

- **A charter is found by its marker.** An open issue that `bioedca` opened and whose body holds
  the line `<!-- tether-sprint-charter -->` is a charter, and every `#N` in its body is one of its
  issues. A queued pull request's project is the charter listing an issue it closes.
- **It refreshes when what it shows changes** (#1695): after a comment on a pull request (a
  review request or result, a queue join or its reply) and after each `merge-queue` run, at most
  once every 10 minutes, since a run started by an event reads nothing inside the interval. The
  30-minute schedule stays as the fallback, though GitHub has started it about once a day. A
  submitted review alone shows on the next of these. To refresh now, run the workflow by hand.
- **No runner waits out the interval** (#1910). A run inside it, or within 10 minutes of a failed
  write, ends at once and hands off to a job that names the environment
  `review-dashboard-interval`. The maintainer set that environment's wait timer to 10 minutes, with
  no reviewers, no protection rule and no branch restriction (Settings, Environments); GitHub holds
  the wait with no runner and does not bill it. The run after the timer rewrites, unless a rewrite
  has landed since the hand-off. Every run joins one queue (`queue: max`), so none replaces
  another and the last event of a burst is still shown. A failed write leaves its time in the
  Actions cache for the next run. Without the timer, the run after the hand-off sleeps out what is
  left of the interval, as before. To see the wait at work, run the workflow by hand with
  `hand_off` ticked: it hands off at once, and its rewrite follows about 10 minutes later.
- **CodeRabbit credits need the `CODERABBIT_API_KEY` Actions secret**, set by the maintainer from
  a key whose role can read Subscription and Billing. Without it the line says the secret is
  missing. A refusal shows CodeRabbit's own short code and nothing else from its answer.
  `HTTP 401` means CodeRabbit did not accept the key itself. `HTTP 403, code NOT_ADMIN` or
  `code FORBIDDEN`, or a section `unavailable` with `forbidden`, means the key owner's role cannot
  read Subscription and Billing, which an Admin role can. `not_supported` means the plan has no
  such balance. Any other code is shown as CodeRabbit gave it.
- **The maintainer's Greptile budget is copied here** (#1800). He sets it, and resets it whenever
  he likes, as two repository variables (Settings, Secrets and variables, Actions, Variables):
  `GREPTILE_BUDGET`, a number of credits, and `GREPTILE_BUDGET_SINCE`, the time the count starts,
  such as `2026-12-07T23:07Z`. Once set, `greptile_usage.py` counts Tether's Greptile credits
  since that time against it, in place of the cycle's share and grant, and `--tier` asks a paid
  tier only while it covers one; with none set, every gate review is `lite` (ADR-0175). A cloud
  session's proxy refuses the variables API, so the script there reads the copy this issue
  carries, as fresh as its last rewrite; run the workflow by hand to pass a change on at once.
- To see the body without writing it: `<py> .agents/bin/review_dashboard.py --dry-run`.
