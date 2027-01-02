<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0182 — A ranker seed waits in the project until a saved model records it

- **Status:** accepted
- **Date:** 2026-12-26
- **Deciders:** bioedca (issue #1992, approved in the Sprint D2 charter
  [#2179](https://github.com/bioedca/tether/issues/2179); the record itself is approved on its
  own Decision Desk card at the pull request's head)
- **PRD anchor:** §7.5 (cross-condition seed), §5 (data model)
- **Milestone:** none (Sprint D2, charter [#2179](https://github.com/bioedca/tether/issues/2179))
- **Issue:** [#1992](https://github.com/bioedca/tether/issues/1992); builds on
  [ADR-0035](0035-portable-model-persistence.md) (the model file),
  [ADR-0036](0036-label-weighting-cold-start-decay.md) (the seed weight),
  [ADR-0121](0121-each-lock-takeover-leaves-a-record-in-the-project.md) and
  [ADR-0126](0126-jobs-and-stale-marks-are-stored-in-the-project.md) (records under `/settings`)

## Context and problem statement

A curator can seed the ranker of a condition from the model of another condition (#644). The seed
writes provisional labels to `/labels`. Then the first model of the condition is fitted on them,
and its manifest keeps the `SeedRecord`: the source file and its SHA-256, the drift verdict, the
override, the curator and the time.

The first fit does not always finish. It is refused when every seed label is an accept, and the
curator can cancel it. The labels then stay in the project, but no model holds the record. Pull
request #1984 kept the record in the memory of the application, so it was lost when the project
closed. A model fitted later trained on the seed labels and did not say so.

Where does the record wait, which fit takes it, and when does it stop waiting?

## Decision drivers

- A model that trains on seed labels names the seed, however many sessions lie between the two.
- A record is in a model once. After that, the model carries it from one retrain to the next.
- A model file that the curator loads keeps its own seed record.
- The schema is additive-only (ADR-0005). An older project opens as before, and an older Tether
  reads a project that has the record.
- HDF5 `r+` is not transactional, so the write order decides what a crash leaves (ADR-0023).

## Considered options

1. **A dataset `/settings/pending_seeds`, with one row for each seed and a state.**
2. **Attributes on `/labels`, or new fields in its rows.** The record is then beside the labels.
3. **A model file with no fit in it**, which holds only the seed record.
4. **A row that is deleted when a model has the record.**

## Decision outcome

Option 1, in `src/tether/project/pending_seeds.py`.

Option 2 changes a frozen table, or puts a record of one condition on a table of all conditions.
Option 3 makes a model file that cannot sort a trace, and an older Tether refuses it as damaged.
Option 4 leaves no trace of a seed that no model on this computer has any more, and a deletion
that is cut short can lose the rows that still wait.

**The row.** `/settings/pending_seeds` is a resizable 1-D compound dataset under the frozen
`/settings` container. The first seed creates it. Each row has the fields of `SeedRecord` except
`project`, and four more: `condition_id` (the condition that was seeded), `state`, `state_utc` and
`app_version`. `project` is not stored, because it is the file that holds the row. So a project
that was moved names its new path.

**The states.** A row starts as `waiting`. When a model with the record has been saved, the row
becomes `recorded`. Each earlier waiting row with the same `condition_id` then becomes `replaced`,
because a model has one seed record and the newest seed counts. An earlier row whose labels a
correction has taken to another condition is not replaced: it still waits. No row is removed.

**The write order.** The row is written first, then the labels. A crash between the two leaves a
row with no labels. It never leaves seed labels whose record is lost. The project's writer lock
is held from the first write to the last, so a takeover comes before both or after both.

**Whose seed it is.** A waiting row counts for a condition while a fit of the condition would
train on one of the seed's labels. That label is the latest provisional label of a molecule that
is in the condition **now**, and it has the timestamp and the seeded condition of the row. The
molecule has feature values, nobody has accepted or rejected it, and it does not wait for a review
after a re-extraction (ADR-0136). A project with no feature table has no fit, so there the test of
the feature values is left out. This rule has six results:

- a row whose labels were never written counts for no condition;
- a seed whose molecules all have a decision counts for no condition, because a fit trains on the
  decisions and not on the seed;
- a seed whose molecules all wait for a review counts for no condition, because a fit leaves them
  out;
- when the Conditions window corrects a condition, the seed goes with its molecules;
- a subset with none of the seeded molecules, or a personal copy with no `/labels`, has no seed
  that waits;
- when two seeded conditions are merged, a fit takes the newest seed that counts, and the other
  one waits.

**Which fit records it.** `read_retrain` gives the waiting seed of the condition to the fit when
the model on disk has no seed record, or when there is no model. That includes a model that
**Load model…** chose: its retrain trains on the seed labels, so it records their seed. When the
loaded model has a seed record of its own, that record stays, and the waiting seed stays in the
project. The **Ranker** dock says that a seed waits, or that the project keeps it.

**When it is settled.** `save_retrain` sets the state after the model is saved. If that write
fails, the model still has the record. A later fit carries it forward from the model, and the
next save sets the state.

**Schema version: no change.** The dataset is absent from a new project, so
`schema/schema_frozen.json` does not change and `scripts/dump_schema.py --check` passes. An older
Tether ignores the dataset. A model that it fits on the seed labels has no seed record, and the
next retrain in a newer Tether adds it.

### Consequences

- Good: the provenance of a seed no longer depends on one session of the application.
- Good: the application has no memory of its own to keep in step. It reads the project.
- Trade-off: a model has one seed record. A model that trains on the labels of two seeds names
  one of them. When the two seeds were of different conditions, the project keeps the other as
  `waiting`.
- Trade-off: a `recorded` row does not wait again. When a condition is corrected after a model has
  the record, the first model of the corrected condition trains on the seed labels and does not
  name the seed ([#2464](https://github.com/bioedca/tether/issues/2464)). The amendment of
  2027-01-02 below ends this limit.
- Trade-off: a row holds a curator's name and the full path of a file. A copy for sharing
  (`curator_alias`, #620) leaves the dataset out, as it does the deposit metadata. The labels stay
  in the copy, with aliases, and a model that is fitted there does not name their seed.
- Trade-off: to find the condition of a waiting seed, Tether reads `/labels` once. A project
  with no waiting seed does not pay for this.

## More information

- Code: `src/tether/project/pending_seeds.py`, `read_retrain` and `save_retrain` in
  `src/tether/services/ranking.py`, `write_seed_held` in `src/tether/services/ranking_seed.py`.
- Tests: `tests/test_project_pending_seeds.py`, `tests/test_services_ranking_seed.py`,
  `tests/test_gui_ranker_seed.py`.
- Docs: [`docs/reference/tether-format.md`](../reference/tether-format.md) and
  [`docs/how-to/curate-traces.md`](../how-to/curate-traces.md).

## Amendment, 2027-01-02 — a recorded seed also counts for the condition that its labels go to (#2464)

A `recorded` row counted for no condition. So when a condition was corrected after its model had
the record, the first model of the corrected condition trained on the seed labels and did not name
the seed. The record was in the model file of the old condition and in the row, and nothing read
the row.

**The rule.** A row in **any** state counts for a condition while a fit of the condition would
train on one of the seed's labels. The test of the labels is the one of "Whose seed it is" above.
`condition_seeds` gives the seeds of each condition in this order:

1. the `waiting` seeds, the newest first;
2. the `recorded` and `replaced` seeds, the newest first.

`read_retrain` takes the first one when the model on disk has no seed record, or when there is no
model. A `waiting` seed is first because no model has its record. So each fit that had a waiting
seed to record before this amendment records the same one.

**A model that trains on more than one project.** A retrain reads the rows of each project that the
model records (ADR-0077). So `read_retrain` looks for the seed in each of these projects whose
provisional labels train, and not only in the open one. A `waiting` seed of any of them comes
first, then a seed of the open project before one of another project. The dock reads the open
project only, so it does not name a seed of another project before the retrain. Tether does not
write to another project, so a seed that waits there is settled when that project is open and the
model is saved.

**What does not change.** The states keep their meaning, and there is no new field. `settle_seed`
does not write a `recorded` row again: when the model of the corrected condition has the record
too, the row stays as it is. The model file of the old condition does not change.

**A corrected condition that has a model with a seed record of its own.** The model keeps its
record, also in each later retrain. The record of the other seed stays in the project, and the
**Ranker** dock says so. This is the rule for a waiting seed, and it now covers a recorded one.

**A model with no seed record that is loaded for the condition.** Its next retrain trains on the
seed labels, so it records the seed. Before this amendment, it did so only while the seed waited.

**What the dock says.** For a seed that a model has recorded, the dock does not say that the seed
is not in a model yet. It says that the seed gave the condition provisional labels, and that
**Retrain model** records it unless the model has a seed record already. That is also true for a
model file that nobody has loaded in this session, because Tether does not open such a file
(ADR-0035).

**A seed with no row.** A seed from a development version before #1992 (merged on 2026-12-27) left
no row. Its labels train as before, and a model of the corrected condition has no seed record. The
record is only in the model file of the old condition. Tether does not search for that file, for
the same reason as above. No released version is affected: v1.0.0-rc3 cannot seed a condition.

**Alternatives.**

- *Set the row back to `waiting` when a condition is corrected.* The correction would then write a
  second dataset, and the row would say that no model has the record, which is false. A project
  that was corrected before this change would stay wrong.
- *Store the condition whose model has the record.* This needs a new field, and the labels already
  say which condition the seed belongs to.
- *Copy the record from the model file of the old condition.* The file can be away, or on another
  computer.

**Consequences.**

- Good: a correction does not hide that a seed trained a model, also in a project that was
  corrected before this change. The next retrain of its model adds the record.
- Trade-off: a model still has one seed record. The dock names one other seed at most.
- Trade-off: a project with any seed now pays for one read of `/labels` when it opens. Before, only
  a project with a waiting seed did.
