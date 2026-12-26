<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0179 — A correction report names its project and the factors of its decision

- **Status:** accepted
- **Date:** 2026-12-24
- **Deciders:** bioedca (Decision Desk card `b4-1879-report-binding`, choice `fields`, 2026-12-23;
  card `b4-fence-1879-adr-page` added this record and the page's patch to the fence of Sprint B4;
  the record itself is approved on its own card at the pull request's head)
- **PRD anchor:** §7.2 (FR-CORRECT, the correction states), §7.13 (FR-WORKFLOW, approvals)
- **Milestone:** M16
- **Issue:** [#1879](https://github.com/bioedca/tether/issues/1879); relates to
  [ADR-0102](0102-a-batch-run-stops-at-an-approval-step-or-applies-a-recipe-policy.md) (the report
  as the evidence of an approval),
  [ADR-0126](0126-jobs-and-stale-marks-are-stored-in-the-project.md) (records under `/settings`)
  and [#934](https://github.com/bioedca/tether/issues/934) (the identity of a project in an
  analysis set)

## Context and problem statement

A confirmation of a bleedthrough factor and an approval of the correction factors each record a
report of their review page as the evidence. The approval keeps the name and the SHA-256 of the
report's JSON file and of its images ([ADR-0102](0102-a-batch-run-stops-at-an-approval-step-or-applies-a-recipe-policy.md) §4).

`tether correct bleedthrough --report` and `tether correct approve --report` take a report that is
already there. Version 1 of the report held the file name of the project, the page and the
numbers of the page. So nothing could tell that a given report was of this project and this
decision, and Tether recorded any readable JSON file. For a bleedthrough factor the gap was wider.
The report is written before the factor is stored, so even a correct report did not hold the
factor that it was the evidence of.

What must a report hold, so that Tether can refuse the report of another project, page or
decision?

## Decision drivers

- An approval records only a report of the same project, page and factors (#1879).
- The approvals table does not change, and a stored approval stays valid.
- The same project gives the same report files, whoever writes them. A report holds no time and
  no person's name (#930, #656).
- The `.tether` format has no identifier of its own for a project.

## Considered options

1. **Compare the given report with the one that Tether would write now.** It needs no change of
   format. The maintainer did not choose it.
2. **Remove `--report`,** so that each decision writes its own report. The maintainer did not
   choose it.
3. **Give the report two new fields, the project and the decision** (chosen).

## Decision outcome

Option 3. `report_version` is `2`, and each report of the three pages has two new fields.

### `project_identity`

An object with `of` and `sha256`. In a project with movies, `of` is `movies`, and `sha256` is the
SHA-256 of the sorted list of each `movie_id` with the checksum of its file. In a project with no
movie, `of` is `molecules`, and the list holds each `molecule_id` with its `molecule_key`. The list
is written as canonical JSON (sorted keys, no spaces, UTF-8). This is the rule by which an
analysis set knows a linked project (#934).

So a renamed or moved project keeps its identity, and so does a copy. A copy is accepted because
the factors must be equal too. A movie added after the report changes the identity, and Tether
then refuses the report. The `project` field still holds the file name, for a reader. Tether does
not compare it.

### `decision`

An object, or `null` for a report that is the evidence of no decision.

| Page | `step` | `factors` | When it is `null` |
|---|---|---|---|
| Bleedthrough | `alpha.confirm` | One entry: `condition_id`, `alpha`, `source`, `reference`. | No factor was given to the writer of the report. |
| Gamma | `gamma.approve` | One entry for each condition: `condition_id`, then `alpha` and `gamma`, each with its source and its manual values. | The factors cannot be approved now. |
| Blocked | none | none | Always. |

The gamma decision also has `factors_sha256`. It is the SHA-256 of the factors document that the
approval would freeze: the factors of each molecule, the record of each condition and the active
trace generation of each movie. The correction version stores the same value. So a report names
the exact version that it is the evidence of.

A bleedthrough report cannot find its factor in the project, so the writer of the report gives it.
**Confirm factor** and `tether correct bleedthrough` give the factor that they are about to store.
`tether correct report PROJECT bleedthrough` takes it from `--condition`, `--alpha`, `--source` and
`--reference`, all four together.

### The check

`--report` is refused with exit code `2`, before any write to the project, unless all of these
hold:

- `report_version` is `2`.
- `report` is the page of the decision.
- `project_identity` equals the identity of this project.
- `decision` equals the decision, number for number, with no tolerance.
- No image beside the report is a symbolic link. An approval keeps only the names of its files, and
  the name of a link does not lead back from the real image. If the report itself is a symbolic
  link, the approval takes the file that the link leads to.

Tether makes the comparison in the hold of the writer lock that stores the decision, so no other
writer can change the factors in between. If a confirmation stores nothing, because the factor is
confirmed already with these values, there is no decision, and Tether ignores the report as before.

A report of version 1 names no project identity and no decision, so it is refused as a given
report. An approval that a project already stores keeps its report of version 1 and stays valid:
no reader of an approval opens the report.

### What the check does not do

It is a guard against a wrong file, not a signature. A person who edits a report can make it pass.
The images beside the JSON file are not compared. The approval stores their SHA-256, as before.

## Consequences

- A script that gives a report to `--report` must write it again with this version. For a
  bleedthrough factor, it must also name the factor when it writes the report.
- The JSON form of `tether correct show` prints the reports, so it has the two new fields too.
- A later change of these fields, or of the rule of the identity, needs a new `report_version`.
- The approvals table and `SCHEMA_VERSION` do not change.
