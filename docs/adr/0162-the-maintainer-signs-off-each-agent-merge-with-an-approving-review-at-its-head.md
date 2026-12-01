<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0162 — The maintainer signs off each agent merge with an approving review at its head

- **Status:** accepted
- **Date:** 2026-12-01
- **Deciders:** bioedca
- **PRD anchor:** §12.1 (identity), §12.3 (branch protection and how a merge is bound)
- **Milestone:** none (cross-cutting)
- **Issue:** [#1672](https://github.com/bioedca/tether/issues/1672)

## Context and problem statement

`AGENTS.md` lets an agent merge only under explicit per-PR authority from the maintainer. GitHub
did not enforce that. The `main-baseline` ruleset required zero approvals, and the authority lived
outside GitHub: an answer the maintainer gave in chat, relayed by a coordinator session. PR #1459
merged on 2026-11-26 with only `COMMENTED` reviews.

A plain "require one approval" cannot fix this alone. Every agent pushed, commented and merged as
the maintainer's own account, `bioedca`, and posted the `tether-agent-ready` approval markers as
that account too. GitHub could not tell the maintainer's sign-off from an agent's action. And a
pull request's author cannot approve it.

How does each agent merge get a sign-off that is bound to the exact head that merges, dies on a
new push, and comes from an identity that is not the agents'?

## Decision drivers

- The sign-off names the head that merges, and a later push voids it.
- The sign-off identity is one the agents cannot act as.
- GitHub, not an agent's discipline, refuses a merge without it.
- The maintainer signs off in GitHub, in one step, on a phone if need be.
- It is free, and it works on a repository that a user owns, not an organization.

## Considered options

The options memo on #1672 (2026-12-01) set out four. Each finding below was read on
docs.github.com on 2026-12-01.

1. **A machine account for the agents, and the maintainer's approving review as the sign-off.**
2. **A GitHub App for the agents, and the same review.** Its tokens last one hour. The commits it
   pushes over git are unsigned, and "unsigned commits on the head branch can block a squash
   merge" (*Available rules for rulesets*). So every agent lane would have to commit through the
   API.
3. **Agents stay `bioedca`, and the maintainer signs `pr=N sha=…` with a hardware key.** A workflow
   verifies the signature and the queue's App posts a required status. It holds only while the
   key is hardware-backed, and the agents keep the maintainer's admin token.
4. **Required reviewers on a workflow environment.** With "prevent self-review" on, "users who
   initiate a deployment cannot approve the deployment job" (*Reviewing deployments*), so the
   maintainer could not approve a run that an agent started as `bioedca`; with it off, an agent
   could approve as the maintainer. An approval is also per job, not bound to the head.

## Decision outcome

Chosen option: **1**, by the maintainer on 2026-12-01 (#1672). The machine account is
`bioedcam`.

- **The agent identity.** Every agent lane, the cloud sessions included, acts as one machine
  account: a write collaborator, with a classic token and its own SSH signing key. No lane holds
  `bioedca` credentials. GitHub allows "no more than one free machine account in addition to your
  free Personal Account", used only for automated tasks (*GitHub Terms of Service*). Fine-grained
  tokens cannot contribute where the user is only a collaborator, so the token is classic
  (*Managing your personal access tokens*). On a personal repository a collaborator has write
  access and no more (*Permission levels for a personal account repository*), so the agents can no
  longer edit or switch off the ruleset.
- **The sign-off.** An approving review by the repository owner, `bioedca`, given on GitHub.
  "Pull request authors cannot approve their own pull requests" (*Approving a pull request with
  required reviews*); once the agents author the pull requests, the maintainer's approval counts.
- **The ruleset.** `main-baseline` requires one approving review, dismisses stale approvals, and
  requires approval of the most recent reviewable push: "someone other than the last person to
  push" (*Available rules for rulesets*). It also requires the status `merge-queue` with the
  queue's App as its only source, as ADR-0159 decided.
- **The binding to the head is the queue's.** GitHub dismisses an approval when "the diff changes",
  not on every push (*Available rules for rulesets*). So `scripts/merge_queue.py` checks the head
  itself. A join, and every reconcile pass before its merge, need the owner's latest submitted
  review to be `APPROVED` with `commit_id` equal to the pinned head. Any later review of the
  owner's, a comment included, replaces it. That is stricter than GitHub's own count on purpose: a
  false refusal costs one click, a false pass costs the sign-off. A request whose approval is gone
  is removed with the reason `no-signoff`, and a rejoin needs the maintainer's approval of the head
  it names. The queue merges with `sha` pinned to that head, so a push after the check fails safe.
- **The switch.** The check is on unless the repository variable `MERGE_QUEUE_SIGNOFF` is `off`.
  The maintainer sets it to `off` before this record merges, because until the agents act as
  `bioedcam` every agent pull request is authored by `bioedca`, who cannot approve it. The
  maintainer deletes the variable when the agents have moved and the ruleset requires the
  approval. Any value but `on` or `off` fails the run.
- **The approval markers.** `claim.py` already counts only a `tether-agent-ready` marker posted by
  `bioedca`. Once no agent acts as `bioedca`, only the maintainer can post one that counts.
- **A lane still logged in as the maintainer fails loudly.** `claim.py claim` reads the login its
  token acts as, after the eligibility verdict and before the mutex, and refuses with exit 2 when
  that login is the owner. A login it cannot read is an error too, never a pass.

### Consequences

- Good: an agent pull request merges only with the maintainer's approval of its exact head, given
  in GitHub and recorded on the pull request. The queue refuses it otherwise, and the required
  `merge-queue` status refuses a merge outside the queue.
- Good: the agents lose the admin token, so they cannot edit the ruleset, the variable or the
  queue's App.
- Good: the approval markers and the merge sign-off are fixed by the same move.
- Bad: the guarantee is only as strong as the credential hygiene. The agents on the maintainer's
  workstation run as the maintainer's operating-system user; if `bioedca` stays logged in where
  they can read it, they can approve as the maintainer. `claim.py` catches only the lane that
  claims as the owner.
- Bad: `bioedcam` can approve a pull request that `bioedca` authored, and GitHub's single
  approval would accept it. The queue's check, which counts only the owner's review, and the
  required `merge-queue` status close that route, so both must be in force.
- Bad: a pull request that the queue removed no longer returns without the maintainer, as
  ADR-0135 and ADR-0159 had it. Its new head needs a new approval before the rejoin, because an
  approval of the old head signs off a diff that no longer merges.
- Bad: each review provider (Codex, Greptile, CodeRabbit) must answer a request made by
  `bioedcam`. Seats and connections tied to `bioedca` may not. That is checked before the switch.
- Bad: how a cloud session acts as `bioedcam` is through the claude.ai GitHub connection. That
  was not verified when this record was written.
- Open: who GitHub records as the author of the squash commit on `main` once the pull request's
  author is `bioedcam`. §12.1's single commit identity then holds for the maintainer's own
  commits, not for an agent's; the test pull request shows what lands.
- Follow-up: `tests/test_merge_queue.py` covers the sign-off rule, a refused join, a withdrawn
  approval and the switch; `tests/test_merge_queue_workflow.py` pins the variable and its default;
  `tests/test_claim.py` covers the refusal to claim as the owner.

## More information

- ADR-0159 (every merge goes through the queue, and the `merge-queue` status), ADR-0135 (the
  queue), ADR-0065 (the merge is bound to the reviewed head), ADR-0064 (the agent layer is
  feature-complete; the maintainer confirmed on 2026-12-01 that #1672 counts as maintainer-opened).
- The maintainer's setup steps are in `docs/maintainers/merge-queue.md`, "The sign-off".
- Sources, all read on docs.github.com on 2026-12-01: *Available rules for rulesets*; *Approving
  a pull request with required reviews*; *Reviewing deployments*; *Deployments and environments*;
  *GitHub Terms of Service*; *Managing a merge queue*; *About commit signature verification*;
  *Managing your personal access tokens*; *Permission levels for a personal account repository*.
