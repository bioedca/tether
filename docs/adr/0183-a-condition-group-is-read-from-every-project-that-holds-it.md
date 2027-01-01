<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0183 — A condition group is read from every project that holds it

- **Status:** accepted
- **Date:** 2027-01-01
- **Deciders:** bioedca
- **PRD anchor:** §7.7 (analysis sets, the plot builder), §9.6
- **Milestone:** M17
- **Issue:** [#2624](https://github.com/bioedca/tether/issues/2624) and its first part
  [#2723](https://github.com/bioedca/tether/issues/2723); relates to
  [ADR-0109](0109-one-selection-argument-and-one-return-shape-on-the-population-functions.md) (the
  selection argument),
  [ADR-0124](0124-the-plot-builder-s-composition-unit-renderer-and-staleness-and-frame-time-policies.md)
  (the plot builder), [ADR-0178](0178-an-analysis-set-is-a-record-of-its-owning-project-with-frozen-versions.md)
  (the set and its versions),
  [ADR-0180](0180-an-interval-resamples-whole-replicates-and-uses-student-s-t.md) (the replicates) and
  [ADR-0181](0181-a-model-scan-is-one-job-for-each-fit-and-its-candidates-are-stored-apart-from-the-models.md)
  (a fit over several projects)

## Context and problem statement

A project holds one experiment (ADR-0068). A condition that was measured on three days is in three
projects, and the user groups it in an analysis set (ADR-0178). But a figure reads one project. It
draws one part of the group, and its footer says how many molecules it left out (#2623).

How does a figure read one group from all its projects, without a change to any number that a figure
of one project shows today?

## Decision drivers

- Two projects never pool unless the user grouped them (ADR-0068, ADR-0178).
- The result is that of the molecules read together. It is never a mean of one result for each
  project.
- A frozen oracle does not change, and a figure of one project stays byte-identical.
- A figure never leaves out a project without a word.
- No field of the project file changes.

## Considered options

1. **Merge the numbers.** Call each population function one time for each project, and join the
   results. Each kind of result needs its own rule, and some have no exact rule: a kernel density, a
   fit of a rate, the boundary of a cloud.
2. **Merge the files.** Write one temporary project with all the molecules. It copies the traces of
   each project for each plot, and it makes molecule ids that no project has.
3. **Merge the reads** (chosen). One object stands for several projects. The module that reads the
   traces and the states for all population functions, `tether.analysis._store`, reads each project
   in turn and returns one list.

## Decision outcome

Option 3.

### The object that is read

`VersionSeries.source(project)` in `tether.project.analysis_sets` returns what a population function
reads for one series of a version. When all molecules of the series are in `project`, it returns
`project` itself, so nothing changes for that series. Otherwise it returns a `PooledProjects`. This
is a `Project` that cannot be written: it has no lock, and each write is refused. Its path is the
path of `project`, and its parts are the projects that hold the molecules, in the order of the
version. Each part is opened read-only, without its lock.

The readers return the molecules of the first part, then those of the next one. All population
functions take the object as their first argument. Only the histogram of each condition changes,
because it looks up the conditions itself: a condition that is in two projects of the group is one
histogram.

Another caller cannot pool by accident. Only a version and its series make the object, and a reader
refuses a plain list of keys for it, because the list does not say which project each key is in.

### What can be one series

A condition group is one series over all its projects. A condition in no group is one series for each
project, as ADR-0178 says. Both are now drawn, also when no molecule is in the project that the
figure is made in.

The whole version is one series (`All molecules`) only when its molecules are in one project, or in
one condition group. Any other whole version over several projects is refused. The message tells the
user to group the conditions in the set or to draw the series of the version. Before, this figure
drew the molecules of one project.

### Names of molecules and movies

Two projects can have the same `molecule_id` or `movie_id`. So an id of another project than the one
of the figure gets the reference of its project in front, such as `prj-…/<id>`. The dependency graph
writes an id of a linked project in the same way (ADR-0178). The ids of the project of the figure
stay as they are.

### Checks over all projects, before anything is drawn

| What | Rule |
|---|---|
| A project that is missing, offline or not the linked one | Refused, with its name and the reason. Tether does not fetch an offline file. |
| Data that changed since the freeze | Refused, for each project that is read (ADR-0178). |
| A `molecule_key` that is in two of the projects | Refused, with the names of the projects, the number of these keys and the first five of them. |
| Apparent or corrected E | One choice for the figure. Corrected E needs each project to be ready for it. A refusal names each project that is not. |
| Frame time | One frame time for the figure. A movie of a linked project has the verified frame time that the version froze. A refusal names each project with its frame times. |
| Fit | One model for the series. Only the active fit of a scan (ADR-0181) has the molecules of several projects, and it is in the project that owns the set. A model that has no molecule of the series in one of the projects is refused, with the names of the model and the project. |

Two models with one name in two projects are two models: their states are not the same states. So
Tether does not join them, and it makes no fit for a figure.

### Replicates

The replicates are those of the version over all projects that are read. A movie that is in two
projects is one technical replicate, because the version knows a movie by its SHA-256 (ADR-0178). The
rules of ADR-0180 do not change. The footer gives the number of projects beside the number of
molecules. When the projects have different correction versions, it gives the version of each one.

A `molecule_key` that is in two of the projects stops the figure, because one molecule must not count
two times. This occurs, for example, when one movie was extracted in both. The message tells the user
to keep each of these keys in one project of the set, and to freeze the set again. Tether cannot tell
a molecule that is there two times from two different molecules that share a key, so both cases stop
the figure. The key comes from the movie file and the position of the molecule. When two extractions
found one molecule at different positions, its keys can differ, and this check does not see it.

### The stored result and the provenance file

The `recipe` of a result snapshot gets one new key, `projects`: the references of all projects that
were read. It is stored only when the figure read another project than its own. The `molecule_ids` of
the other projects have the reference in front. A snapshot without the key read the one project in
`project`, so each older snapshot opens as before and keeps its count of the molecules that it left
out.

The key is in the JSON text of the snapshot. No dataset and no attribute of the `.tether` file
changes, so `SCHEMA_VERSION` stays (ADR-0126). An older Tether that opens the file ignores the key,
and it reports the molecules of the other projects as left out.

The provenance file names each project that was read, with its file name and its number of molecules.

### Consequences

- Good: one place pools, and it is exact for each function that reads through it, also for a later
  one.
- Good: a figure of one project is byte-identical to the one before.
- Bad: a figure of a group needs all its projects on the disk. One project that is offline stops the
  figure.
- Bad: a user who fitted each project by itself cannot draw the states of a group. They make one scan
  over the set first.
- Bad: two different molecules in two projects that share a `molecule_key` stop the figure too, until
  the user takes one of them out of the set.
- Bad: a whole version of ungrouped conditions over several projects was drawn in part before, and is
  now refused.
- Neutral: a region of a plot cannot be selected on a series over several projects, because a stored
  selection names molecules of one project.
- Neutral: this record replaces the sentences of ADR-0124 and ADR-0180 that a plot reads one
  project.
- The tests compare a pooled figure with the same molecules in one project, and check each refusal.

## More information

- Code: `src/tether/analysis/_store.py` (the readers), `src/tether/analysis/histogram.py`
  (`per_condition_apparent_e_histograms`), `src/tether/project/analysis_sets.py`
  (`PooledProjects`, `VersionSeries.source`), `src/tether/services/plots.py` (`compose_plot`),
  `src/tether/services/snapshots.py` (`export_result`).
- The work is in two pull requests: the readers and this record (#2723), then the figure, its stored
  result and its footer (#2624).
