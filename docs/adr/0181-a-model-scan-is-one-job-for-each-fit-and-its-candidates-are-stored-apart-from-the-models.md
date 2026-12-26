<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0181 — A model scan is one job for each fit, and its candidates are stored apart from the models

- **Status:** accepted
- **Date:** 2026-12-24
- **Deciders:** bioedca (the plan of [#890](https://github.com/bioedca/tether/issues/890); the
  scope "each condition separately" is Decision Desk card `b4-937-condition-scope`; the record
  itself is approved on its own card at the pull request's head)
- **PRD anchor:** §7.4 (model scan), §11.2 (model scan settings)
- **Milestone:** M17
- **Issue:** [#937](https://github.com/bioedca/tether/issues/937); builds on
  [ADR-0024](0024-idealization-store-layout-staleness-and-nstates.md) (the layout of a model),
  [ADR-0103](0103-the-project-dependency-graph-and-the-stale-rules.md) (the stale rules),
  [ADR-0126](0126-jobs-and-stale-marks-are-stored-in-the-project.md) (jobs) and
  [ADR-0178](0178-an-analysis-set-is-a-record-of-its-owning-project-with-frozen-versions.md) (the
  versions of an analysis set)

## Context and problem statement

A model scan fits one version of an analysis set with several model families and several state
counts K. It can fit the whole version as one shared model, or each condition on its own. PRD §7.4
asks that each fit is one background job and that each candidate is stored. ADR-0024 stores one
model for each name in `/idealization`, and a new fit takes the place of the old one.

Where are the candidates stored, what does a candidate record, and which settings can a scan change?

## Decision drivers

- A scan never replaces a model or a candidate that something else made.
- One failed fit, or a cancel, does not lose the other fits.
- A candidate holds exactly the molecules it was fitted on, by `molecule_id`.
- A version can hold molecules of several projects (ADR-0178).
- An older Tether reads the project as before, and no reader takes a candidate for the model in use.

## Considered options

1. **Store each candidate as a model in `/idealization`.** No new container. But every reader of
   that group then sees up to dozens of models: Curate draws the newest one, and
   `tether idealize --stale-only` fits each one again. The rows of a model are also read against the
   molecules of its own project only, so a candidate of two projects would always read as stale.
2. **A new group at the top of the file.** It is a new part of the frozen skeleton, so each project
   needs a schema migration before its first scan.
3. **One group for each candidate in `/settings`, with the layout of a model** (chosen).

## Decision outcome

Option 3.

### Where a candidate is stored

A candidate is the group `/settings/scan_candidates/<name>`. It is created on first use and adds no
field to the frozen skeleton, so `SCHEMA_VERSION` does not change (ADR-0126). Its datasets are those
of a model of ADR-0024, with the same names and meanings. One dataset is added: `project`, the
project reference of each molecule (`owner`, or the `prj-` reference of ADR-0178).

Its attributes add what the scan knows: the scan and its job, the set and its version, the scope,
the condition, the family, K, the settings, the seed, the score and its type, the iterations and the
run time. The state means, standard deviations and populations of the scan table are stored too.
[`docs/reference/tether-format.md`](../reference/tether-format.md) lists the fields.

The candidate and its recorded inputs are published in one staged copy of the project, or not at
all. The writer refuses a name that exists. It has no option to replace one.

### One job for each fit

The scan stores one job for each fit before the first fit starts. The job names the candidate, and
its request holds everything the fit needs. A fit that fails stops only its own job. A cancel stops
the jobs that did not finish, and the stored candidates stay. A job that failed, was cancelled, was
interrupted or did not start can run again alone, with the same seed. When its candidate is already
stored, the job is completed and nothing is fitted.

The scan stops when the writer lock is lost, because no later fit could be stored.

### Which molecules a fit takes

A fit takes the molecules by the `molecule_id` values that the version froze, never by
`molecule_key`. A key is not unique, so a selection by key can take a molecule of another condition.
The molecules of all movies and all projects of the fitted part go into one fit, also for a set
whose scope is per movie.

The scan takes the latest version of the set. It refuses an earlier version, because each fit of it
would be stale from the start. It also refuses a version whose molecules, windows, traces or
corrections changed after the freeze. Each job checks this again before its fit.

### The condition of a candidate

The scope is `version` (the default) or `condition`. A condition is a condition group of the
version, or a condition in no group in one project, as in ADR-0178. A candidate records the group, or
the project reference and the `condition_id`, and a readable label. The label is for reading only.

A selected condition with no molecule in the version is reported as skipped and gets no job. So are
the molecules that have no condition.

### The name of a candidate

The name is `<condition>_<family>_K<k>`, for example `WT_vbconhmm_K3`. The first part is `all` for
the whole version, the name of a condition group, or the construct of the condition. When two
conditions of a scan have the same construct, the other fields of the condition that differ are
added. Each character that is not a letter, a digit, `_`, `.`, `+` or `-` becomes `-`.

A name that a candidate, a model in `/idealization` or a stored scan job has gets the next free
number, such as `WT_vbconhmm_K3_2`. So a candidate can later be used as a model under its own name.

### The families

A scan offers each family of the sidecar runner that fits a given K: `vbconhmm` (consensus VB-HMM),
`ebhmm` (ebFRET), `vbgmm` (VB Gaussian mixture), `kmeans_vbhmm` (a VB-HMM of each trace, then
K-means) and `vbfret` (a VB-HMM of each trace). For the last two, K is the largest number of states
that one trace can have, as in tMAVEN.

`vbfret` has no states that the molecules share, so ADR-0110 refuses it as a model. A candidate can
hold it: the state means of the candidate are empty, and the state path of each molecule counts the
states of that molecule. The runner keys that choose K themselves are not offered, because a list of
K has no meaning for them.

### The settings

A scan can change these tMAVEN preferences. Each default is the default of the pinned tMAVEN, and a
test compares the two.

| Setting | Default | Families |
|---|---|---|
| `nrestarts` | 5 | all |
| `maxiters` | 100 | all |
| `converge` | 1e-8 | all |
| `clip`, `clip_min`, `clip_max` | on, −1, 2 | all |
| `<model>.prior.beta`, `.a`, `.b`, `.pi` | 0.25, 2.5, 0.01, 1 (`a` is 0.1 for `vbgmm`) | the family that uses the prior |
| `<model>.prior.alpha` | 1 | the HMM families |

`<model>` is `vbconhmm`, `ebhmm`, `vbgmm` or `vbhmm`; the two families that fit each trace use
`vbhmm`. The data type is always FRET and one processor is used. All other preferences keep the
pinned default, and a scan cannot change them. The prior of the state means is not a preference:
tMAVEN takes it from the percentiles of the data.

A candidate stores every setting that acts on its family, with the value that was used. When no seed
is given, the scan draws one and stores it, so each candidate can be fitted again.

### The score

A score is stored with its type, in the words of the maintainer's script `tmaven_state_scan.py`: the
ELBO for `vbconhmm` and `vbgmm`, the ELBO summed over molecules for `ebhmm`, and the sum of the ELBO
of each molecule for the two families that fit each trace. The table gives the difference from the
best score only between fits of one scan, one condition and one family. Which candidate is the
active fit is the decision of [#939](https://github.com/bioedca/tether/issues/939).

### When a candidate is stale

A candidate records the version it was made from as its input (edge 23 of ADR-0103), and the input
hash of each molecule (ADR-0029). It is stale when it has a stale mark, when its set has a later
version, or when the hash of a molecule differs from the one of the molecule now. A project that
cannot be read counts as changed. A stale candidate stays readable. The function that a later step
uses to take a candidate as the active fit refuses a stale one.

### Consequences

- Good: a scan of many fits changes nothing that Curate, `tether idealize` or a plot reads.
- Good: one fit can be tried again after a failure, and it gives the candidate the scan asked for.
- Good: conditions that share a `molecule_key` are fitted apart.
- Bad: a plot cannot read a candidate until #939 selects the active fit.
- Bad: a subset export leaves the candidates behind. A candidate holds the state path of each
  molecule of its fit, also of the molecules that the subset does not export.
- Bad: each stored candidate copies the project file once, as the other staged writes do.
- Neutral: `nrestarts` and the convergence limit apply to `vbgmm` too, but that family runs the
  corrected loop of [ADR-0139](0139-the-vbgmm-key-runs-a-corrected-loop-in-tether.md), so
  its scores differ from those of the script in standalone tMAVEN.

## More information

- `src/tether/project/scan.py`, `src/tether/idealize/scan.py` and `src/tether/services/scan.py`.
- `tests/test_scan.py` and `tests/test_scan_sidecar.py`. The second one runs the maintainer's script
  and the scan on the same public traces with the same settings.
