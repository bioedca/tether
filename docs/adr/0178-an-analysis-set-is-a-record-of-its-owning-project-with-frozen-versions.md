<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0178 — An analysis set is a record of its owning project, with frozen versions

- **Status:** accepted
- **Date:** 2026-12-23
- **Deciders:** bioedca (the plan of [#890](https://github.com/bioedca/tether/issues/890): the
  default molecule filter is card B2, option B; Decision Desk card `b4-fence-934-adr-0178` added
  this record to the fence of Sprint B4; the record itself is approved on its own card at the pull
  request's head)
- **PRD anchor:** §7.7 (analysis sets), §7.13 (FR-WORKFLOW-6)
- **Milestone:** M17
- **Issue:** [#934](https://github.com/bioedca/tether/issues/934); relates to
  [ADR-0068](0068-a-project-holds-one-experiment.md) (a condition can span projects),
  [ADR-0103](0103-the-project-dependency-graph-and-the-stale-rules.md) (the stale rules),
  [ADR-0109](0109-one-selection-argument-and-one-return-shape-on-the-population-functions.md) (the
  selection argument) and [ADR-0171](0171-finish-curation-record.md) (the undecided molecules)

## Context and problem statement

A result needs a fixed input: which molecules, on which frames, with which corrections. Today a
population function takes a list of keys from one project, and nothing stores the list. PRD §7.7
asks for named analysis sets. A set has members from one or more projects, and an analysis runs on
a frozen version of it.

A project holds one experiment (ADR-0068), so a set usually spans projects. Where is the set
stored, how does it refer to the other projects, when does a new version exist, and what does a
version say about replicates?

## Decision drivers

- Note 02 of diagram G05: a set is stored in an owning project.
- Another project is read read-only and without its lock, and an offline file is never fetched
  (ADR-0077).
- No later action changes a version, and an older Tether reads the project as before.
- Two projects never pool unless the user says so (ADR-0068, ADR-0124).
- The number of replicates is never made larger than it is.

## Considered options

1. **A file of its own for each set.** The set is in no project, so it needs its own lock, format
   version, backup and place in a deposit package.
2. **A copy of the set in each member project.** It needs the lock of each project, and the copies
   can disagree.
3. **Additive records in one owning project** (chosen).

## Decision outcome

Option 3.

### Where a set is stored

The owner is the project that the set is made in. It can be a member, and it does not have to be.
Its `/settings` container holds three new children, each created on first use. They add no field to
the frozen skeleton, so `SCHEMA_VERSION` does not change (ADR-0126).

- `analysis_sets` is append-only. Each save of a set adds a revision, and the last one is the set
  as it is now. To remove a member is to save a revision without it. No project data changes.
- `analysis_set_versions` is append-only. Each row is one frozen version: a JSON document and its
  SHA-256, which a read checks.
- `analysis_set_projects` holds one record for each other project.

### How a set refers to another project

The owner gives each other project a reference, `prj-<uuid>`. The set and its versions hold only the
reference. The link record holds the path, relative to the folder of the owner, and an identity
checksum. When a project moves, the user links the new path to the same reference. The set and the
versions do not change.

The checksum decides whether a file is the same project. It is the SHA-256 of the `movie_id` and the
file checksum of each movie that the project had when it was linked. A project with no movie uses
its `molecule_id` and `molecule_key` values. The SHA-256 of the whole project file is not used,
because each label or window edit changes it. A movie that is added later does not change the
identity. The checksum is checked each time a linked project is read, so another file at the old
path is refused too.

Two references never name one file. A link to a file that has a reference returns that reference, and
a moved project is not linked to a file that has another one.

Two copies of one project have the same identity. That is accepted: a version compares its frozen
content with the file before it is used (below), so a copy that differs is found there.

### What a freeze stores, and when it is refused

The molecule filter is applied at the freeze. The default takes each molecule that is not rejected,
without the undecided ones that a finished curation leaves out (ADR-0171). The version stores how
many members the filter left out.

The filter reads the label and the movie of each molecule, not of each key. A `molecule_key` is not
unique (PRD §7.10), and a selection names keys (ADR-0109). So an analysis takes each molecule of a
key, the rejected ones too when the caller asks for them. A version must be exactly what an analysis
takes, and two rules follow. A freeze is refused when the filter takes one molecule of a key and
leaves out another one. A series is refused as a selection when a molecule of another series has one
of its keys.

A version holds the trace id, the key, the condition, the group and the analyzed frames of each
molecule. It holds the trace generation, the frame time and the replicates of each movie, and the
correction version and the review snapshot of each project.

A set has one mode. A freeze is refused, with the names, for:

- a corrected set with a project that is not `ANALYSIS_READY`, or with a molecule that has only
  apparent E. An apparent-E set is not refused for either reason;
- a kinetic set whose movies have more than one frame time. An unknown frame time differs from a
  known one, as in the plot builder (ADR-0124). A set is kinetic unless the user says that no time
  or rate is read from it;
- a filter that takes one molecule of a key and leaves out another one. The user accepts that one, or
  takes the key out of the set;
- a project that is missing, offline or not the linked one, a member that its project does not
  hold, or a set with no molecule.

A molecule that is in the set two times is reported with both places, before the freeze and in the
version. It does not stop the freeze, because #934 asks for a report. The user removes one of the
two.

### The version rule

A freeze makes the next version when the frozen content differs from the latest one. A set that did
not change keeps its version, and a new name alone is not a change. An edit of the set makes no
version by itself, so the user can save a set that is not complete.

The new version sets the stale marks of ADR-0103 on each fit and each result made from an earlier
version (edges 23 and 24). They stay readable. The version is one instance of the node
`analysis_set_version`, `<set_id>/v<n>`. The readiness of a project reads a later version of a set
as the replacement of an earlier one, so the marks of the earlier one stop counting when the fit or
the result is made again from the later version. One more record made from the earlier version
replaces nothing.

The mark is only a cache, as ADR-0103 says. An edit in another project cannot write to the owner.
So a version compares its frozen content with each project when it is used. The population
functions read the windows and labels that the project has now. When those differ from the frozen
ones, the version is refused as their selection, and the message says what changed. The user then
freezes a new version. Without this check a result would name a version that it was not made from.

### Conditions

A condition in no group stays separate in each project, also when two projects have the same
`condition_id`. ADR-0068 lets a feature join projects only on confirmed condition keys, and the
store does not record that a key was confirmed. A named group lists the conditions it joins, by
project. The user makes the group, and that is the confirmation.

### Replicates

Each movie is one technical replicate, named by the SHA-256 of the movie file. So one movie that was
extracted into two projects is one replicate. Traces that were imported with no movie have no
technical replicate, because nobody can say which movie they came from. A biological replicate is
stored only when the user gave it, and it is never taken from a file name or a date.

### Consequences

- Good: a result can name one version, and the version names every trace, window and factor.
- Good: the population functions do not change. A version is a `MoleculeSelection` (ADR-0109).
- Bad: a version stops being usable as a selection after an edit of a member. Its stored content
  still says what was analyzed, and the correction versions make the old E again (#929).
- Bad: a freeze copies the owner once, as the other staged writes do, so it takes longer for a large
  project.
- Neutral: when only the scope, the groups or the replicates change, the fits of the earlier version
  are marked too, although their molecules are the same.
- Neutral: the set editor (#935), the replicate editor (#945) and the command line (#944) use these
  records. The stage "analysis sets" of `tether status` stays "not available" until #935 gives the
  user a way to make a set.

## Amendment, 2026-12-24 — result snapshots (#943)

PRD §7.7 also asks for a snapshot of each exported result. This amendment says how it is stored. It
changes no rule above.

**Where it is stored.** The project that owns the analysis set gets two more children of
`/settings`, each created on first use. `SCHEMA_VERSION` does not change. `result_snapshots` is
append-only. Each row is one snapshot: a JSON document and its SHA-256, which a read checks.
`result_snapshot_tables` holds the data tables of each snapshot, compressed. No service function
changes or removes a snapshot.

**What it holds.** The version of the analysis set, with its SHA-256. The molecules that were read
for each series. Each fit that the figure drew, by its model name and the hash of its inputs. The
plot recipe, the display settings and the footer. The name, the size and the SHA-256 of each file.
The person, the time and the Tether version. The snapshot does not hold the folder of the files,
because that path is private and changes when the files move.

**The fits are a list.** A figure draws one fit today. A later figure can draw one fit for each
condition, and the list then has more entries with no change of the format.

**Id and version.** The version is a counter of the project that is never reused (ADR-0103). The id
is made from the id of the set and the plot recipe. So a second export of the same recipe on the
same set has the same id and the next version, and a reader can find the later version of a result.

**A result needs a frozen version.** The export with a snapshot is refused when a series is not from
a frozen version, or when the series are from two versions. It is also refused when the figure draws
another E than the set is analyzed in. The plain figure export stays as it was, and it writes no
snapshot.

**The files and the snapshot go together.** When the snapshot cannot be stored, the export puts back
the files that were there before.

**The stale rule.** A snapshot records the set version and its fits as its inputs. A new version of
the set marks it (edge 24 of ADR-0103), and it stays readable. A snapshot that is made from an
earlier version is marked when it is made. The readiness of a project reads only a later version of
the same id as the replacement of a stale snapshot. So one new figure never hides that another
figure is out of date.

**A copy of some molecules.** A subset export keeps each snapshot. It copies the data tables of a
snapshot only when the subset has every molecule that the figure read. Otherwise the copy would hold
values of molecules that the person left out. The project itself keeps all its tables.

**Consequences.**

- Good: a result stays readable, with its numbers, when its files are gone.
- Bad: each export copies the owner once and adds its tables to it, so the project grows with each
  export.
- Neutral: the command line (#944) gives the user the list of the snapshots. The stage "results" of
  `tether status` stays "not available" until then.

## Amendment, 2027-01-01 — each series has its own label (#2632)

A figure takes a series of a version by its label, and a result snapshot names it by its label. A
condition group could have the label of a condition that is not in it. Then `tether plot --set` could
draw the wrong one of the two. So a freeze is now also refused for a set in which two series would
have the same label. The refusal names the label and the repair.

A version that was frozen before stays as it is, and it stays readable. `tether plot --set` refuses a
label of two series in such a version.

## More information

- `src/tether/project/analysis_sets.py` and `tests/test_analysis_sets.py`.
- `src/tether/project/snapshots.py`, `src/tether/services/snapshots.py` and `tests/test_snapshots.py`.
- [`docs/reference/tether-format.md`](../reference/tether-format.md#analysis-sets) lists the fields.
