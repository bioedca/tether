<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0175 — Greptile reviews are free at lite, and the changed files and the budget decide a paid tier

- **Status:** accepted; amends [ADR-0142](0142-greptile-is-the-metered-gate-for-code-and-codex-closes-docs-and-tests.md)
  (the one standard review, the budget and the no-credit fallback), [ADR-0069](0069-one-metered-review-then-the-codex-close.md)
  (the cap now counts paid tiers only) and
  [ADR-0163](0163-sprint-projects-run-with-a-coordinator-and-the-maintainer-decides-on-the-decision-desk.md)
  (the seat of 50 credits a cycle is replaced by the maintainer's budget); their other decisions
  govern unchanged
- **Date:** 2026-12-22
- **Deciders:** bioedca
- **PRD anchor:** §12 (development & version-control protocol)
- **Milestone:** none (cross-cutting; the review lane was built in M11)

## Context and problem statement

Greptile changed how it bills. Until now a completed review was one credit, and `AGENTS.md` §Review
gave a code pull request one of them (ADR-0142). Greptile now has review tiers, and the seat is on
its Core plan. These were read on 2026-12-22, from Greptile's pages and the maintainer's dashboard:

- A review runs at a tier: `lite`, `base` (1 credit), `plus` (3) or `apex` (10). A TREX run is 3
  credits more. On Core a `lite` review is unlimited, and every other tier draws on prepaid credits.
- The dashboard reads "Default review tier: Lite reviews. Core includes unlimited Lite reviews by
  default. Create review tier rules to route specific pull requests to Base, Plus, or Apex using
  credits."
- A seat signed in with ChatGPT pays 80% less for eligible credit costs.

So most of what a review costs is now a choice made per review. This record decides who makes that
choice, from what, and within what budget.

Two facts of Greptile's tiers shape the answer
([Review tiers](https://www.greptile.com/docs/code-review/review-tiers), read 2026-12-22):

- **The tier that runs is the highest one any setting names.** Greptile takes the highest of the
  dashboard's default, the repository's `.greptile/config.json`, each `.greptile/` directory the
  pull request touches, the first tier rule that matches, and the tier the request names. A request
  "can raise the tier above the configured one. It cannot lower it."
- **A tier named in the request applies to that review only.** "Reviews started by later pushes go
  back to the configured tier."

## Decision drivers

- The maintainer buys no credits beyond his plan, so a paid review is asked only where the change
  calls for it, and the rule must stop on its own when the credits are used.
- A `lite` review is free, so a pull request may take several before its gate review.
- Only the maintainer asks `apex`.
- Two workers must reach the same tier from the pull request's changed files alone, as they reach
  its kind (ADR-0142).
- A setting that spends credits without a request must not be possible to add by accident.

## The maintainer's decisions

He gave them in a chat session on 2026-12-22, in his own words for 1 to 4 and as his choice between
options for 5 to 7.

1. **Most reviews are `lite`.** "Routing to Lite most reviews and escalate to Base or Plus as the
   changes demand."
2. **No credits beyond the plan.** "I don't plan on buying any extra credits beyond what the plan
   gives, so keep that in mind when making the rules."
3. **`apex` is his alone.** "Only I can trigger Apex manually, so it never gets triggered
   automatically by an agent."
4. **`lite` may repeat.** "Since Lite reviews are unlimited, they can be used multiple times per PR
   for example, before a final review."
5. **The route to a paid tier lives in this repository and is asked per review**, not in a Greptile
   tier rule.
6. **The prices count the sign-in discount**, and the plan will change: "I'm on a free month of
   Core, then I'll switch to Pro, only add $50 of credits each month."
7. **This change is authorized in that chat session**, with no separate issue. The agent layer takes
   a capability change only from the maintainer (ADR-0064), and this is his instruction.

## Considered options

1. **Greptile tier rules by file path**, set in the dashboard or as `effort` in a `.greptile/`
   directory. Not chosen: such a rule is a floor under *every* review of a matching pull request,
   so its `lite` reviews would stop being free, which decision 4 rules out. Greptile also cannot
   see what is left of the budget (decision 2).
2. **Greptile tier rules by label.** A worker would add a label before the gate review and remove
   it after. Not chosen: a label left on makes each later review a paid one.
3. **A route in this repository, asked in the request** (chosen). The default tier stays `lite`. A
   script reads the changed files and the budget and prints the tier, and the worker names it in
   the comment that starts the gate review. That request raises the tier for the one review.

## Decision outcome

### 1. Greptile's own settings

- The dashboard's default review tier is `lite`, with **no review tier rules**. Where Auto is
  offered, its deepest tier is `plus`.
- `.greptile/config.json` sets no `effort`, here or in any subdirectory, and keeps
  `skipReview: "AUTOMATIC"`, so no review starts unasked. `tests/test_greptile_config.py` asserts
  both, and that auto-approval is off.
- The same file now carries five scoped `rules` for the invariants `AGENTS.md` names (the frozen
  references, the additive-only HDF5 schema, the single-writer lock, the three dependency stacks and
  the registered tunables). They cost nothing and apply at every tier.

### 2. The tier the changed files call for

`<py> .agents/bin/greptile_usage.py --tier <PR>` prints it. It reads GitHub's list of changed files,
a renamed file by both names, with each file's added and deleted lines. A docs-only or test-only
pull request, as `--kind` reads it, is `lite` whatever its paths: a Markdown file inside a directory
the table names asks for nothing paid. For any other pull request the first test that holds decides:

| Tier | Changed files |
| --- | --- |
| `plus` | Any file under `schema/` (the frozen references, tolerances and schema manifest), `src/tether/io/schema.py` (the HDF5 skeleton), or the writer lock (`lock.py`, `lock_takeovers.py` and `_guarded_publish.py` under `src/tether/project/`) |
| `plus` | 150 changed lines or more in the scientific packages: `analysis`, `fret`, `idealize`, `imaging` and `ml` under `src/tether/` |
| `base` | Any other change in those packages |
| `base` | `AGENTS.md` at any depth, or `CLAUDE.md` |
| `base` | `.agents/`, `.claude/`, `.greptile/`, `conda-lock.yml`, `environment.yml`, `pyproject.toml`, `sidecar/`, `deep/`, the release and merge-queue workflows, `scripts/merge_queue.py` or `scripts/dump_schema.py` |
| `base` | 80 changed lines or more under `src/tether/project/` and `src/tether/io/` |
| `lite` | Everything else, and every docs-only or test-only pull request |

The table is the constants `PLUS_PATHS`, `SCIENCE_PATHS`, `BASE_PATHS`, `STORE_PATHS` and the two
line counts in the script, and `tests/test_greptile_usage.py` runs worked examples of each row. It
follows what `.greptile/config.json` already tells the reviewer this repository is least able to
recover from: a silently wrong scientific number, a schema change that is not additive, and a defect
in the writer lock.

[`docs/PRD.md`](https://github.com/bioedca/tether/blob/main/docs/PRD.md) is not in the table. A
change to it still makes a pull request code (ADR-0142, decision 5), and its Greptile review is
`lite` unless another file calls for more.

**The numbers are fitted to one month of this repository.** The 420 pull requests merged from
2026-11-22 to 2026-12-22 route as 307 `lite` (73%), 94 `base` and 19 `plus`. At the discounted
prices below that is 30.2 credits a month. The seat held 40.8 credits on 2026-12-22 (the
maintainer, in the same session), and he plans to add 50 a month (decision 6).

### 3. The budget steps the tier down

- **Prices.** `base` is 1 credit, `plus` 3 and `apex` 10; with the 80% discount the script counts
  0.20, 0.60 and 2.00 (`TIER_CREDITS`, `DISCOUNT_PERCENT`). If the seat is not signed in with
  ChatGPT, `DISCOUNT_PERCENT` must be 0, or the count reads five times too low. A TREX run is
  counted at 3, without the discount.
- **The budget is the maintainer's** (#1800): the repository variables `GREPTILE_BUDGET` and
  `GREPTILE_BUDGET_SINCE`, which a cloud session reads from the `Review dashboard` issue. **With no
  budget set, `--tier` prints `lite` for every pull request.** The seat's 50 credits a cycle and the
  one-time grant (ADR-0142, ADR-0163) belong to the plan before this one and decide nothing here.
- **What is left decides.** `plus` is asked while it is covered; if not, `base`; if not, `lite`. A
  pull request that calls for `base` takes it only while more than a fifth of the budget would be
  left afterwards (`PLUS_RESERVE_PERCENT`), so the last fifth is kept for `plus`.
- **One paid review for each pull request** (ADR-0069). Once a pull request has a comment that asks
  for a paid tier, `--tier` prints `lite` for it.
- **Unknown is not `lite`.** If the files, the comments or a set budget cannot be read, `--tier`
  exits 2 and prints no tier, and the worker runs it again.

### 4. The lane

- **Codex first, as before**, on the green diff.
- **A `lite` review is unmetered and uncapped**, as Codex is. A worker may ask one at any point,
  on a draft too, and more than once.
- **The gate of a code pull request is one Greptile review of the final head at the tier `--tier`
  prints**, asked with the comment it prints. A clean one's summary comment is the gate, as in
  ADR-0142. After findings, the Codex close applies as before (ADR-0065); a clean `lite` review of
  the final head closes the gate too, because `lite` is uncapped.
- **A docs-only or test-only pull request is unchanged**: a clean posted Codex review of the final
  head is its gate (ADR-0142, decision 1). A `lite` review of it is allowed and not required.
- **With no credit for a paid tier, the gate review is `lite`**, and the pull request records what
  `--tier` printed. CodeRabbit is the fallback only when Greptile refuses a `lite` review as well
  (ADR-0142, decision 4, which this narrows).

The last two points and the place of the product requirements document in section 2 were the
author's reading of decisions 1 to 4. The maintainer was asked about the three in the same chat
session and kept them as written.

### 5. `apex` and TREX

No agent asks for an `apex` review or a TREX run (decision 3; ADR-0142 already ruled out TREX).
`--tier` never prints `apex`, no step-down reaches it, and `ROUTED_TIERS` and the request texts in
`ASK` hold no such tier; a test asserts each. Greptile cannot tell the maintainer from an agent,
since both act as `bioedca`, so this is a rule of the contract and not a setting.

### 6. The count

From `TIERED_SINCE` (2026-12-23 00:00 UTC) the script counts a budget by the paid tiers asked for:
each comment that names `base`, `plus` or `apex` on the line of Greptile's handle is counted at that
tier's price, whether or not the review completed. A review asked at no tier is `lite` and counts
nothing. Before `TIERED_SINCE` every review is one credit, as it was counted then, so a budget whose
start is earlier does not lose what it had used. A pull request reviewed on both sides of that
instant reads its later free reviews as credits too: a clean review's only trace is the counter in
Greptile's summary comment, which does not date them, so the counter is read whole, high and so the
safe way. The maintainer sets the budget again once this merges, which starts a count under the new
prices alone: `GREPTILE_BUDGET` to the credits Greptile's usage page shows, as a whole number, and
`GREPTILE_BUDGET_SINCE` to the instant he read them, at or after `TIERED_SINCE`. He reads them while
no paid review is running: Greptile charges a review when it completes and the script counts it
from the time of its request, so one asked before that instant and finished after it would be in
neither number. Until this merges the script on `main` still counts every review as one credit, so
the budget stays as it is.

The count of a cycle (`--cycle`, or no budget) is unchanged and still reads every review as one
credit. It describes the plan before this one.

### 7. When the plan changes to Pro

On Pro a `lite` review costs 0.25 credits, 0.05 with the discount, and runs "through Auto mode
only" ([pricing](https://www.greptile.com/pricing), read 2026-12-22), so it can be neither free nor
set as the default tier. In Auto mode Greptile picks the tier of each review, and a request can
raise its choice but not lower it. This record is written for Core. Before the seat moves to Pro the maintainer
decides again: whether the default becomes Auto with `plus` as its deepest tier, how many `lite`
reviews a pull request may take, and what a review asked at no tier is counted at. Until that
decision merges, a seat on Pro should be read as having no free tier.

### Consequences

- Good: three pull requests in four take a free gate review, and the paid ones go where a wrong
  merge costs most.
- Good: a worker can ask Greptile early and often at no cost, before the gate review.
- Good: spending stops by itself. No budget, or none left, is `lite`.
- Trade-off: a `lite` review is the gate of most code pull requests, and Greptile does not document
  how its depth differs from `base`.
- Trade-off: the tier table is fitted to one month. If the mix of pull requests changes, the line
  counts need another fit, and the budget steps tiers down in the meantime.
- Trade-off: nothing enforces the route or the `apex` rule. They are conventions a worker keeps,
  and the request comments in the merged history are auditable.
- Not verified here: Greptile documents the tier request for `base`, `plus` and `apex`, and its
  documentation does not mention `lite` at all. That a request raises a `lite` default for one
  review follows from the pages quoted above; the first routed pull request confirms it on the
  review's summary, which shows the tier of a `plus` review, and on Greptile's usage page. The
  maintainer had the gate review of this record's own pull request asked at `base` to check it,
  and that pull request records what the review and the usage page showed.

## More information

- Greptile, read 2026-12-22: [Review tiers](https://www.greptile.com/docs/code-review/review-tiers),
  [Billing](https://www.greptile.com/docs/account/billing-seats),
  [.greptile/ file reference](https://www.greptile.com/docs/code-review/greptile-config-reference)
  and [pricing](https://www.greptile.com/pricing).
- [ADR-0064](0064-the-agent-layer-coordinates-writers-not-reviews.md) — the agent layer is
  feature-complete; this capability change is the maintainer's instruction.
- [ADR-0065](0065-a-spent-metered-cap-closes-on-the-unmetered-provider.md) — the Codex close, which
  follows a Greptile review with findings at any tier.
- [ADR-0069](0069-one-metered-review-then-the-codex-close.md) — one review per metered provider,
  which for Greptile now means one paid review.
- [ADR-0099](0099-load-bearing-pull-requests-take-one-greptile-review.md) — the Greptile summary
  comment as a completed review, which stays.
- [ADR-0142](0142-greptile-is-the-metered-gate-for-code-and-codex-closes-docs-and-tests.md) — which
  pull requests are code, and the gates this record changes the price of.
- The rule itself: `AGENTS.md` §Review. Working copies: `CONTRIBUTING.md`, the PRD §12, the
  pull-request template, `docs/agents/sprints.md`, `.greptile/README.md` and the worker skill.
