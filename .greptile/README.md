<!--
SPDX-FileCopyrightText: 2026 The Tether Authors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Greptile is free at `lite` and metered above it, and this directory stops it firing unasked

`config.json` sets **`"skipReview": "AUTOMATIC"`**, so Greptile never reviews a pull request on its
own. It still reviews when asked:

```text
@greptileai review this draft
```

It sets **no review tier** (`effort`), here or in any subdirectory, so a review runs at the
dashboard's default, `lite`, unless its request names another.

## What a review costs

The seat is on Greptile's Core plan ([pricing](https://www.greptile.com/pricing), read 2026-12-22).
A review runs at a tier:

| Tier | Credits | On this seat |
| --- | --- | --- |
| `lite` | none on Core | unlimited, and the default |
| `base` | 1 | asked per review, for the pull requests the table in ADR-0175 names |
| `plus` | 3 | asked per review, for the ones least able to take a wrong merge |
| `apex` | 10 | **only the maintainer asks it** |

A TREX run is 3 credits more, and no agent asks one. A seat signed in with ChatGPT pays 80% less
for eligible credit costs, and `.agents/bin/greptile_usage.py` counts the prices that way
(`DISCOUNT_PERCENT`). Only completed reviews spend credits, and credits are prepaid: the
maintainer buys none beyond his plan, so the rule has to stop by itself.

## Why the tier is asked in the request and not set here

Greptile runs the **highest** tier that any setting names: the dashboard's default, this file, each
`.greptile/` directory the pull request touches, the first tier rule that matches, and the tier the
request names ([Review tiers](https://www.greptile.com/docs/code-review/review-tiers), read
2026-12-22). A request can raise the tier. It cannot lower it.

So a tier set here, or a tier rule by file path in the dashboard, would be a floor under **every**
review of a matching pull request, and its `lite` reviews would stop being free. A tier named in the
request applies to that one review. That is why the route lives in this repository:

```sh
python3 .agents/bin/greptile_usage.py --tier <PR>
```

It prints the tier of the pull request's gate review (`lite`, `base` or `plus`, never `apex`), the
reason, and the comment that asks for it. It reads the changed files for what they call for, then
the maintainer's budget for what is still covered. With no budget set it prints `lite`. Once a pull
request has asked for a paid tier it prints `lite` for it, because a paid tier is asked once.
ADR-0175 carries the table and the arithmetic.

**Keep the dashboard to match:** default review tier `lite`, no review tier rules, and `plus` as the
deepest tier Auto may pick where Auto is offered. `tests/test_greptile_config.py` asserts the
repository's half: no `effort` in any `.greptile/config.json`, no automatic review, no automatic
approval.

## Two things this cannot do

**It does not cover branches cut before it landed.** Greptile reads configuration from the *source
branch of the PR*, so a branch that predates this directory still auto-fires. **There is no
auto-trigger off switch** — automatic review is suppressed by configuration, not by a toggle, which
is why `skipReview` lives here rather than in a dashboard setting. Such a review runs at the
default tier, so on this plan it is a `lite` review and spends nothing.

**It does not enforce a budget.** Nothing stops a paid review past the budget except not typing the
request, and nothing stops a request that names `apex`. The route above is a convention a worker
keeps; the request comments in the merged history are auditable.

## What a review is asked to look for

`instructions` aims a review at what this repository is least able to recover from — a silently
wrong scientific number, a non-additive HDF5 schema change without an ADR and version bump, a
secret or private path, unlicensed data, a defect in the single-writer project lock — and asks for
one well-evidenced blocking finding over many stylistic ones. `strictness: 2` is the matching dial.

`rules` states five of those invariants one by one, each scoped to the files it governs and given a
severity: the frozen references under `schema/`, the additive-only schema, the single-writer lock,
the three dependency stacks, and the tunables registered in the PRD §11.2. They apply at every tier
and cost nothing, so they are how a free `lite` review is pointed at what matters here.

One instruction earns its length. A PR usually *cites* the frozen oracles under `schema/` rather
than editing them, and reviewing those frozen values from scratch wastes the review — so they are to
be taken as given. But that reverses when a PR **changes** a measured fixture, a reference value or a
tolerance: there the value and its assertion move together, so the test proves nothing about the
value, and the derivation is exactly what needs scrutiny. Weakening a tolerance to make an
implementation pass is the failure this repository most needs caught, and it is invisible to CI by
construction. A pull request that touches `schema/` is also the first row of the `plus` table.

## Precedence

`.greptile/` **overrides** a root `greptile.json`, which is the legacy form — do not add one, it
would be silently ignored. Dashboard settings sit below this directory; organization-enforced rules
sit above it and cannot be overridden here.

## Reading the balance before spending

Greptile publishes no usage figure a worker can read, so the only programmatic reading is counted
from the GitHub side:

```sh
python3 .agents/bin/greptile_usage.py
```

With the maintainer's budget set (`GREPTILE_BUDGET` and `GREPTILE_BUDGET_SINCE`, #1800) it prints
what Tether has used of it and what is left. From 2026-12-23 it counts each comment that asks
Greptile for a paid tier at that tier's price, and a review asked at no tier as a free `lite`
review; before that date it counts every review as one credit, as the plan then billed them.

It is a proxy, not an invoice. It reads **high** where a paid request did not complete, and where
the seat was already on Core before that date. It reads **low** if the seat is not signed in with
ChatGPT while `DISCOUNT_PERCENT` says it is, for a TREX run or a paid tier that an account
rule started, which leave no request, and for a paid review that was still running when the budget
was set again, which is why the maintainer reads the balance while none is. Reconcile against Settings → Usage before treating the
remaining figure as authoritative. What it will not do is read *low by accident* — a pull request it
cannot read makes the answer **unknown** rather than silently small.

The review lane this configuration serves is specified in [`AGENTS.md`](../AGENTS.md) §Review and
decided in [ADR-0175](../docs/adr/0175-greptile-reviews-are-free-at-lite-and-the-changed-files-and-the-budget-decide-a-paid-tier.md),
which amends ADR-0142. In short: Codex reads the green diff first. A `lite` review may be asked at
any point, on a draft too, and more than once. A **code** pull request then takes its gate review
from Greptile at the tier `--tier` prints, and a docs-only or test-only one closes on a clean posted
Codex review alone. A request that produced no review — a throttle, a quota refusal, a failed run —
is not a review. When a gate review left findings and none is outstanding, an unmetered **posted**
Codex review closes the gate — §Review carries the conditions on that, and this page states none of
them. CodeRabbit is the fallback only when Greptile refuses even a `lite` review.

**Which pull requests are code** (ADR-0142): `python3 .agents/bin/greptile_usage.py --kind <PR>`
reads the changed files. A pull request that changes `AGENTS.md`, `CLAUDE.md` or `docs/PRD.md` is
code; one whose files are all Markdown, under `docs/` or under `tests/` is docs/test-only; every
other is code. The Risk line routes nothing.
