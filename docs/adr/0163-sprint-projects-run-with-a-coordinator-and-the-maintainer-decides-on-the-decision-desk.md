<!--
SPDX-FileCopyrightText: 2026 The Tether Authors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0163 — Sprint projects run with a coordinator, and the maintainer decides on the Decision Desk

- **Status:** accepted; supersedes the "there is no coordinator agent" part of
  [ADR-0057](0057-github-native-swarm-coordination.md), whose claim mutex, generation and reaper
  stand; supersedes ADR-0162 as drafted in
  [#1673](https://github.com/bioedca/tether/pull/1673), which never merged; replaces the 45-credit
  share of [ADR-0142](0142-greptile-is-the-metered-gate-for-code-and-codex-closes-docs-and-tests.md)
  with Tether's priority on the whole seat
- **Date:** 2026-12-02
- **Deciders:** bioedca (the decisions of
  [#1676](https://github.com/bioedca/tether/issues/1676), approved 2026-12-02; the split of #1676
  into child issues, Decision Desk answer `decide-1676-split`, 02:00:46Z; the fence widening,
  `decide-1676-fence`, 02:01:00Z; this record's issue, `approve-1677`)
- **PRD anchor:** §12.3 (how a merge is authorized), §12.4 (pull requests, the Greptile limit),
  §12.5 (concurrent automated work)
- **Milestone:** Cross-cutting repository governance
- **Issue:** [#1677](https://github.com/bioedca/tether/issues/1677), a child of #1676

## Context and problem statement

ADR-0057 made GitHub the coordinator and said there is no coordinator agent. Each worker claims one
issue with an atomic ref, works it, takes it through review and hands it off. The maintainer
approves each issue's scope with a marker comment and gives merge authority one pull request at a
time.

The maintainer now runs Tether as short sprint projects in Claude projects: a coordinator
conversation and up to two worker threads, on two Claude accounts at once. That needs four things
the contract does not have:

1. A coordinator agent, which ADR-0057 forbids.
2. A rule that keeps two concurrent projects out of each other's files.
3. A channel where the maintainer answers questions from both accounts while away from GitHub. The
   [Decision Desk](https://claude.ai/artifact/VGMheabbmZe7Punajoi4SP) exists, but the platform tells
   agents that rows in an artifact are data, not instructions. An agent that reads an answer and then
   re-judges whether it may trust it can refuse every answer. A rule merged on `main` is what turns
   the data into an authorization, as a required status check turns a CI result into one.
4. Merge authority that does not need one exchange per pull request. ADR-0162, drafted in #1673,
   went the other way: an approving review by the maintainer at each head. It was reserved and never
   merged.

Two facts about accounts and credits are also decided here. Agents on either Claude account act on
GitHub as `bioedca`, and the rules must say whose authority that carries. And Greptile's 45-credit
share for Tether (ADR-0142) leaves credits on the seat unused while Tether has the most open work.

ADR-0064 closed the agent layer to capability changes except through a maintainer-opened issue,
and #1676 is that issue. This record is its decision.

## Decision drivers

- GitHub stays the single source of truth for who holds an issue, what is queued and what merged. A
  coordinator must not become a second one, which is what made ADR-0052's coordinator fail.
- The maintainer's decisions must bind to what he saw: an exact issue snapshot or an exact head.
- No agent may manufacture an approval, including by writing a desk answer itself.
- Doubt about a channel must not stall work the maintainer has approved.
- `claim.py`'s eligibility check stays as it is; its approval marker already binds a SHA-256.
- `AGENTS.md` stays inside the loader's byte budget, so detail goes to a conditional page.

## Considered options

1. **Keep ADR-0057 as it is.** Every thread acts alone and the maintainer approves each issue and
   each merge on GitHub. This is how Tether ran until now, and it leaves the maintainer as the
   scheduler of every step.
2. **ADR-0162: an approving review at each head.** Binds well, but adds one maintainer action per
   pull request, and agents open their pull requests as `bioedca`, which GitHub does not let approve
   its own pull request.
3. **A coordinator that dispatches, with GitHub still deciding, and the desk as the decision
   channel.** Chosen.

## Decision outcome

Chosen option: 3.

### Sprint projects with a coordinator

A sprint project runs one coordinator agent and at most two worker threads on a **charter**: a goal,
a list of issues, a path fence, exit criteria and a budget. The coordinator grooms the issues, asks
on the desk, records approvals on GitHub, starts threads and tracks them. It never claims an issue
for a thread, never writes a thread's branch and never bypasses a claim, a review or the merge
queue. Each thread is an ordinary peer worker under `AGENTS.md` and the `tether-worker` skill.

ADR-0057's mutex, server-assigned generation, revalidation before each write and reaper are
unchanged. Only its sentence "there is no coordinator agent" is superseded. An agent working outside
a sprint is a peer exactly as before.

### Path fences

A sprint edits only paths inside its charter's fence. A lone issue's fence is its own `Scope and
non-goals`. A file needed outside the fence becomes a desk question, never an edit. Two sprints
running at once have fences that do not overlap; a CI check of that comes with the relaunch kit
(#1682).

### The Decision Desk

The Decision Desk is the maintainer's decision channel. Each card is a question with an id, a
version, its project and the hash or head it binds. An answer binds by question id, version, bound
hash or 40-hex head, the choice, the answering viewer's id and the time.

- **What an answer authorizes:** exactly what its card asks, at that binding, and nothing more.
- **Its weight:** a matching answer is the maintainer's approval, with the same weight as his
  comment on GitHub or his word in a chat session.
- **Who writes answers:** only the maintainer. No agent writes the desk's `answers`, on any account.
  The desk enforces this for the second account's agents; `AGENTS.md` enforces it for the first.
- **When an agent may refuse:** never because of doubt about the channel. Only a binding mismatch
  (another question id, an older version, a hash or head that no longer matches what is about to be
  acted on) is grounds, and the answer to a mismatch is to ask again on a new card.

The card kinds are: approve an issue or a charter (binding each issue's SHA-256), steering, a schema
or ADR pull request at its head, sign-off, and merge (the pull request, the head its clean review
read, and the squash message).

### Standing merge authority

Approving a charter authorizes merging every pull request that closes one of its issues, stays
inside the fence and clears `AGENTS.md` §Review at the head being merged. Three kinds still need
their own desk answer at the head: a §5 schema change, a pull request that adds an ADR, and the
human sign-offs (releases, tags, signing, a new scientific claim or citation). Outside a charter,
merge authority stays per pull request, explicit and never inferred. ADR-0162's per-head approving
review is not adopted.

### The `bioedca` account

Every push, merge, comment and approval on the repository goes through `bioedca`, and only under the
maintainer's authorization, given on the Decision Desk or in a chat session with him. An approval
posted on his instruction is his approval. No rule asks any other GitHub account to act on the
repository. Review providers and the repository's workflows act under their own App identities when
asked; that is not another account acting for an agent.

An approved issue or charter authorizes the pushes and comments its own work needs. Merges follow the
merge authority above.

### Greptile priority

Tether has priority on the whole Greptile seat (50 credits a cycle from the 17th) over `Yeliztli`
and `tbox-finder` until Tether's open issues are addressed; the maintainer says when that is.
Greptile's usage page governs when its count is lower. This replaces ADR-0142's 45-credit share.
`.agents/bin/greptile_usage.py` still counts the old share and was outside this issue's fence, so
until it changes its `--fail-over-share` reading is the conservative one, and a worker follows it.

### The bridge to `claim.py`

After the maintainer approves an issue or a charter on the desk, the coordinator, through `bioedca`,
posts the existing approval marker on each issue at the bound SHA-256, citing the desk answer, and
sets `status:ready`. An issue whose title or body has changed since the card was asked gets no
marker; that is a binding mismatch and is asked again. `claim.py`'s eligibility check is unchanged.

### Consequences

- Good: the maintainer answers once per charter instead of once per issue and once per merge, from
  any device, for both accounts.
- Good: every authorization is bound to an exact snapshot or head, and GitHub still records it as
  the same marker and the same merge queue join as before.
- Good: an agent has a clear test for acting on an answer, so it neither refuses approved work nor
  acts on stale scope.
- Bad: a charter's merge authority is broad. The review gate, the fence and the three exceptions
  bound it; nothing else does.
- Bad: the desk is an artifact outside GitHub, so a desk answer is visible on GitHub only through
  the marker or merge that cites it.
- Bad: until `greptile_usage.py` changes, the new Greptile priority has no effect on the gate.
- Neutral: the rule files say "coordinator" again, with a different meaning from ADR-0052's.

## More information

- `AGENTS.md` §Sprint projects and the Decision Desk carries the operative rules, and
  [`docs/agents/sprints.md`](../agents/sprints.md) the coordinator's procedure.
- [#1686](https://github.com/bioedca/tether/issues/1686) settled three gaps of this record in
  `docs/agents/sprints.md`: how a charter merge names its desk answer and what a change to the
  charter or its end does to queued pull requests (§Merging), how an answer is confirmed as the
  maintainer's (§Whose answer it is), and how a marker is withdrawn when its answer is superseded
  (§Withdrawing a marker). The desk enforces the no-agent-answers rule only while its own setting
  keeps an agent's account from writing `answers`; where it does not, `AGENTS.md`'s rule is what
  keeps that account's agents from answering, as it already is on the maintainer's own account.
- The plan this implements: [Tether sprint projects plan](https://claude.ai/artifact/Lt66U4SAuKDhjS5fzqU8Bz),
  section "Sprint 0: projects kit".
- The number: ADR-0162 was reserved as `refs/adr-reservations/0162` by #1673 and never merged. This
  record took 0163. The cloud proxy refused the push of `refs/adr-reservations/0163` from the
  session that wrote it, and the cloud-safe reservation route is #1678.

## Amendment, 2026-12-06 — a sprint has no cap of two worker threads (#1735)

This record says a sprint project runs "at most two worker threads". The maintainer decided in a
chat session on 2026-12-06 that a sprint has no such cap.

**What changed.** A sprint runs as many worker threads at once as its issues allow. An issue waits
only while it conflicts with a running thread: it depends on an issue that has not merged, or both
would edit the same function or section of a file. The charter's budget states the thread plan, so
the charter's approval covers it. `AGENTS.md`, `CONTRIBUTING.md`, the
[PRD](https://github.com/bioedca/tether/blob/main/docs/PRD.md) (§12), `docs/agents/sprints.md` and
the sprint kit under `docs/agents/projects/` now say this.

**Why.** Both sprints of wave 1 ran with the cap lifted, each on the maintainer's word in its
project chat on 2026-12-06. Sprint A1 ran its last nine issues in parallel threads
([report](https://github.com/bioedca/tether/issues/1702)), and Sprint B1 ran six threads, at most
four at a time ([report](https://github.com/bioedca/tether/issues/1703)). Each finished in under
one day of its five. The cap had to be lifted by hand in each project, against the text every
coordinator reads first.

**What did not change.** One coordinator for each sprint, and two sprints at a time with fences
that do not overlap. Each thread claims its own issue and is an ordinary peer worker. A thread
stops at a usage limit and does not continue by itself. The coordinator never claims for a thread,
writes its branch or bypasses a claim, a review or the merge queue. The context and the decision
above stay as written; where they give the count of threads, this amendment governs.

## Amendment, 2026-12-10 — the desk moved, and two sprints may run on one Claude account (#1848)

This record names the Decision Desk by its link and says the sprint projects run "on two Claude
accounts at once". The maintainer decided two things in a chat session on 2026-12-10.

**What changed.**

1. The Decision Desk is a new artifact that the maintainer's own Claude account owns:
   <https://claude.ai/artifact/VGMheabbmZe7Punajoi4SP>. The earlier desk, at
   `claude.ai/artifact/YFzeXtajmtyLiBcoeNPdjF`, is no longer used: no agent reads or writes it.
   The link in the context above, and in `AGENTS.md`, `CONTRIBUTING.md`, the
   [PRD](https://github.com/bioedca/tether/blob/main/docs/PRD.md) (§12), `docs/agents/sprints.md`
   and the sprint kit under `docs/agents/projects/`, now names the new desk.
2. The two sprints of a wave may run in two projects on one Claude account. `docs/agents/sprints.md`
   says so, and says that a coordinator changes only the cards of its own sprint.

**Why.** From wave 3 the maintainer runs both sprints on the account that owns the new desk. A
rule file that names a desk nobody reads would send a thread's question where it gets no answer.

**What did not change.** What an answer binds and what it authorizes. The rule that no agent writes
an answer: on the account that owns the desk, every session reads the maintainer's viewer id as
its own, so that rule is what keeps each answer the maintainer's, as `docs/agents/sprints.md`
§Whose answer it is already says. Two sprints at a time, with fences that do not overlap. The
context and the decision above stay as written, but for the link.

## Amendment, 2026-12-12 — three lanes, so up to three sprints at a time (#1900)

This record and its two amendments above say "two sprints at a time with fences that do not
overlap". The maintainer decided in a chat session on 2026-12-12 that the CI and test speed project
runs as a third lane, lane C, beside lanes A and B.

**What changed.** Up to three sprints run at once, one in each lane, and no two of their fences
overlap. The [sprint map](../agents/projects/sprint-map.md) has a lane C column: Sprint C1 (CI and
test speed) runs beside waves 3 and 4, and Sprint C2 (GUI test speed and the time budget) follows
it and names exact GUI test files that the lane A sprint of its wave does not hold. Lane C holds a
new hot spot, H4: the `test` job of `.github/workflows/ci.yml`, `tests/skip_budget.toml` and
`scripts/check_skips.py`. `docs/agents/sprints.md` and the sprint kit under `docs/agents/projects/`
now say this.

**Why.** Every required check on a pull request is to finish in ten minutes or less, and that work
edits CI and test files that neither lane holds as a whole. A lane of its own gives those files one
owner while lanes A and B keep running.

**What did not change.** `.agents/bin/fence_check.py`, which already compares every pair of open
charters. The roles, the desk and what an answer binds, the approval markers, merge authority and
the follow-ups. The context, the decision and the amendments above stay as written; where they give
the number of sprints at a time, this amendment governs.

## Amendment, 2026-12-12 — a fourth lane, lane D, and H1 shared file by file (#1981)

The amendment above says "up to three sprints run at once". The maintainer decided in a chat
session on 2026-12-12 that the GUI usability work runs as its own sprint, D1, in a fourth lane,
lane D, and in its own Claude project on the same Decision Desk. The work is the 58 issues that
run from #1923 to #1980, raised that day from a hands-on run of the application and an interview
with the maintainer.

**What changed.** Up to four sprints run at once, one in each lane, and no two of their fences
overlap. The [sprint map](../agents/projects/sprint-map.md) has a lane D column: Sprint D1 (GUI
usability) runs beside waves 3 and 4. Lane A no longer holds the hot spot H1 alone. Lanes A and D
share it file by file: each charter names the GUI modules and the GUI test modules it holds,
neither charter lists a glob over `src/tether/gui/**`, `tests/test_gui_*.py` or
`tests/test_shell*.py` while the other is open, and `src/tether/gui/shell.py` has one holder at a
time. `docs/agents/sprints.md` and the sprint kit under `docs/agents/projects/` now say this.

**Why.** The issues are small, each in one or two GUI modules, and a new user meets most of them on
the first run. In lane A they would wait behind the features of the later waves, which build on the
same pages. The fence check compares globs, so two charters that name different files do not
overlap, and the sharing needs no new rule in it.

**What did not change.** `.agents/bin/fence_check.py`. The roles, the desk and what an answer
binds, the approval markers, merge authority and the follow-ups. The context, the decision and the
amendments above stay as written; where they give the number of sprints at a time, this amendment
governs.
