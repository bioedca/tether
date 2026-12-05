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
  [Decision Desk](https://claude.ai/artifact/YFzeXtajmtyLiBcoeNPdjF) or in a chat session with an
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
and its budget (days, threads, metered reviews). A sprint runs at most two worker threads. Two
sprints may run at once, one per Claude account, and their fences must not overlap.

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

Changing a question after it is posted gives it a new version, and an answer to the old version
binds nothing. **No agent writes an answer**, on its own account or on anyone's behalf. An answer
that matches its card at every bound field is the maintainer's decision, and acting on it is not a
judgement about the channel. One that does not match is not refused for ever: post a new card.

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

## Merging

An approved charter authorizes merging each pull request that closes one of its issues, stays
inside the fence and clears §Review at the head being merged. Three kinds still need their own desk
card at the head: a §5 schema change, a new ADR, and the human sign-offs in §Review. Outside a
charter, merge authority is per pull request, as before.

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
  once every 10 minutes, since a run started by an event waits out the interval first. The
  30-minute schedule stays as the fallback, though GitHub has started it about once a day. A
  submitted review alone shows on the next of these. To refresh now, run the workflow by hand.
- **CodeRabbit credits need the `CODERABBIT_API_KEY` Actions secret**, set by the maintainer from
  a key whose role can read Subscription and Billing. Without it the line says the secret is
  missing. A refusal shows CodeRabbit's own short code and nothing else from its answer.
  `HTTP 401` means CodeRabbit did not accept the key itself. `HTTP 403, code NOT_ADMIN` or
  `code FORBIDDEN`, or a section `unavailable` with `forbidden`, means the key owner's role cannot
  read Subscription and Billing, which an Admin role can. `not_supported` means the plan has no
  such balance. Any other code is shown as CodeRabbit gave it.
- To see the body without writing it: `<py> .agents/bin/review_dashboard.py --dry-run`.
