<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0171 — Finish curation is a record of each movie in `/settings/curation_finishes`

- **Status:** accepted
- **Date:** 2026-12-14
- **Deciders:** bioedca (chat session of 2026-12-12: "Explicit 'Finish curation'" and, for the
  undecided molecules, "Ask at finish", as #1927 quotes; Decision Desk card
  `d1-fence-1927-files` added this record to the fence of Sprint D1; the record itself is
  approved on its own card at the pull request's head)
- **PRD anchor:** §7.13 (FR-WORKFLOW-2, FR-WORKFLOW-3), §7.5 (the curation filter)
- **Milestone:** M16
- **Issue:** [#1927](https://github.com/bioedca/tether/issues/1927); relates to
  [ADR-0131](0131-the-correction-states-are-a-transition-log-in-the-project.md) (the correction
  states), [ADR-0102](0102-a-batch-run-stops-at-an-approval-step-or-applies-a-recipe-policy.md) (a person or a
  policy), [#640](https://github.com/bioedca/tether/issues/640) (the ranker's **Finish movie**)
  and [#934](https://github.com/bioedca/tether/issues/934) (the molecule filter of an analysis set)

## Context and problem statement

The readiness of a project ([`tether status`](../cli.md#tether-status), the next-step strip of
the application) names curation as the next step while any molecule is undecided. A curator who
has decided the molecules that matter and leaves the rest undecided has no way to say that
curation is finished for now. The step stays through idealization and through Analyze.

Nothing says what an analysis does with an undecided molecule either. In a hands-on run of
2026-12-12 the idealization of the application fitted the 32 accepted molecules of 65, and the
**All molecules** layer of Analyze drew 57 (the accepted and the undecided). `tether idealize`
with no selection fits every molecule that is not rejected, so it takes the undecided ones too.

The maintainer decided on an explicit **Finish curation** action. When undecided molecules
remain, it shows their count and asks whether to leave them out of idealization and plots or to
keep them. The answer is recorded with the curator and the time, and every plot states it. Where
is that record, what makes it stop being in force, and how does it combine with the other rules
that choose molecules?

## Decision drivers

- An older Tether must read a project with the record as before (#1927, the parity rule).
- The record is reachable from the application, the command line and a recipe, and the three
  write the same rows (FR-WORKFLOW-7).
- A later decision on a molecule returns its movie to curation, with no extra write by the
  writer that made the decision, which may be an older Tether.
- No default of an analysis changes for a project with no record.

## Considered options

1. **Send G03's `finish initial curation` event.** The correction state machine already has the
   event (APPARENT_REVIEW → BLEEDTHROUGH_REQUIRED), and readiness already reads it as a finished
   curation. But it is for the whole project, it records no rule, and G03 has no edge back, so a
   reopen is not possible.
2. **A flag on each `/molecules` row.** It changes a frozen table and an older writer would keep
   the flag after it changed a label.
3. **An append-only dataset `/settings/curation_finishes`, one row for each finish or reopen of
   a movie** (chosen).

## Decision outcome

Option 3.

### The record

`/settings/curation_finishes` is a compound dataset under the frozen `/settings` container,
created on the first finish, as `/settings/review_snapshots` is (ADR-0126). It adds no group and
no field to the frozen skeleton, so `SCHEMA_VERSION` does not change. Each row holds the movie,
the event (`finish` or `reopen`), the undecided rule (`leave_out`, `keep`, or `none` when no
molecule was undecided), the accepted, rejected and undecided counts, the SHA-256 of the movie's
`curation_label` values by `molecule_id`, who did it (`by` is `person` or `policy`, ADR-0102 §4),
the time and the Tether version. The `by` and `actor` columns have the names that an anonymized
export already aliases.

A finish is **in force** while it is the last row of its movie and the movie's labels still have
its SHA-256. An accept, reject or clear of one of the movie's molecules changes the SHA-256, so
the movie returns to curation with no write. A category or tag change does not, because it is no
decision on the molecule. **Reopen curation** appends a `reopen` row. The earlier rows stay.

The scope is the movie, because the curator works one movie at a time and the issue's action is
"for the open movie". The readiness of the project marks curation ready when every movie that
has undecided molecules has a finish in force, and its detail says how many undecided molecules
are left out and how many are kept.

### What the rule changes, and what it does not

The rule is a filter on the default set of molecules, as the **Exclude rejected** filter of
§7.5 is. It applies where a reader takes that default:

- the idealization of the application, which fits the accepted molecules, adds the undecided
  molecules of a movie finished with `keep`;
- `tether idealize`, which fits every molecule that is not rejected (or those of the conditions
  it names), leaves out the undecided molecules of a movie finished with `leave_out`, and its
  report says how many; a `--stale-only` refit keeps the members of the stored model;
- each layer of Analyze is drawn without the undecided molecules that a finish leaves out. The
  rule applies when the layer is drawn, so the layer list, and a saved composition, keep the
  molecules they name.

Each idealization scope line and each Analyze layer that holds such molecules states the rule in
words, for example "accepted only; 25 undecided left out". A project with no record reads and
fits exactly as before. An older Tether ignores the dataset and so fits and draws as it always
did; a label it writes still takes the movie out of its finish, because the SHA-256 is read from
the labels.

### The molecule filter of a recipe (#934)

A caller that passes its own list of keys gets those keys: the rule is not applied twice. The
molecule filter of a frozen analysis-set version (#934) is such a list. When #934 lands, its
default filter, "all molecules that are not rejected" (card B2/B of #890), reads the finishes in
force at the moment a version freezes, and the version stores the counts it left out, so a later
reopen does not change a frozen version.

### The ranker's Finish movie (#640)

**Finish movie** of the Ranker dock stores nothing: it offers to retrain the condition's model on
the labels so far. **Finish curation** stores the record and then makes the same offer, so one
action does both. **Finish movie** stays, for a curator who wants the offer without a finish.

### Consequences

- Good: the next step moves on when the curator says so, and every reader states which rule it
  follows.
- Good: the record survives a later decision honestly, with no write needed to undo it.
- Bad: two curators working the same movie can each finish it with a different rule; the last
  row wins, as for the other append-only records.
- Neutral: a `molecule_key` that an accepted or rejected molecule also holds follows that
  molecule. A selection by key cannot leave out one row of a shared key, so no finish leaves
  such a key out or keeps it.
- Neutral: `finish initial curation` of G03 stays its own event; this record does not send it.
  Readiness still reads that event for a movie with no record. A movie's own record governs
  it, so a reopen returns it to curation after G03's finish too.

## More information

- `src/tether/project/curation_finishes.py` (the record), `src/tether/services/curation_finish.py`
  (`tether finish-curation`, `tether reopen-curation`), `src/tether/project/readiness.py`.
- [`docs/reference/tether-format.md`](../reference/tether-format.md#curation-finishes) lists the
  fields.
