<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0173 — The run on main reuses the result of a candidate with the same tree, and a release tag needs a full run

- **Status:** accepted
- **Date:** 2026-12-15 (the release-tag rule: desk card `c1-1908-paths`, answer `full-tag`)
- **Deciders:** bioedca
- **PRD anchor:** §12.6 (CI merge gate)
- **Milestone:** none (cross-cutting; Sprint C1, charter #1917)

## Context and problem statement

Each merge ran the full required set three times: on the pull request head, on the merge-queue
candidate `mq/pr-N` (ADR-0135) and again on `main` after the merge. From 2026-12-09 to 2026-12-12
the run on `main` took 94 minutes at the median, and its macOS leg took one of the few macOS
runners that pull requests wait for. When the queue merges a candidate onto the `main` it was
built on, the commit on `main` has the tree of the candidate that passed: the run on `main`
repeats work whose result is known. Of the 60 merges before 2026-12-15, every one landed the
tree of its passed candidate (`scripts/reuse_candidate_result.py` read against the API). The
maintainer accepted on 2026-12-12 that an identical tree may reuse the result (#1908). How is
the identity proved, what happens on doubt, and may a release rest on a reused result?

## Decision drivers

- The proof is mechanical and read from the API, never from a commit message, a label or a
  branch name alone.
- Doubt never passes: anything not proved runs the full set.
- Every required context still reports on the commit of `main`, under its own name, and names
  the run it rests on. The required checks keep their names and number.
- The merge queue (`scripts/merge_queue.py`, `merge-queue.yml`), the runs on the pull request
  head and on the candidate, and the ruleset of `main` do not change.
- A release reads the required checks of its tagged commit (#266); what it accepts is decided
  here, not left to chance.

## Considered options

1. A first job in each required workflow decides from the API; every other job reports and does
   its work only on a full run (chosen).
2. Skip the required jobs on `main` when the tree matches.
3. Trust the queue: rest on the squash commit's `(#N)` or the queue's pending ref.
4. Stop running the required workflows on `main` at all.

## Decision outcome

Option 1. On a push to `main`, `ci.yml` and `schema-guard.yml` start with a job `reuse`, and
`sidecar.yml` with a step of `sidecar / parity` (that job keeps its one `needs`). Each runs
`scripts/reuse_candidate_result.py`, a standard-library script with offline tests. The verdict is
`reuse` only when all of these hold:

1. `GET /commits/<sha>/pulls` links the pushed commit to exactly one pull request whose
   `merge_commit_sha` is that commit; it was merged into `main` by `tether-merge-queue[bot]`
   (type `Bot`).
2. The pushed commit has exactly one parent, the push's `before`: the push added one commit.
3. A commit on which the required workflows ran on `mq/pr-N` (from `GET /actions/runs`) has the
   pushed commit's tree, and its one parent has the tree of the pushed commit's parent. The base
   is compared by tree, because the queue keeps a candidate branch built on the candidate ahead
   when its tree still matches after that one merged.
4. Every context that the active rules of `main` require (without `merge-queue`) concluded
   `success` on that candidate, judged by the release guard's own `evaluate`: the deciding run
   across suites, `commitlint` `skipped` the one exemption, a missing or unfinished run a doubt.
5. The run is attempt 1. A re-run never reuses.

Anything else, including a failed call, a missing field or an error of the script, is `full`.
The script writes its reason to the step summary and never fails the job; if the job fails
anyway, the other jobs run in full (`if: ${{ !cancelled() }}` with empty outputs).

On `reuse`, every required job still runs and reports `success` under its own name. Its steps
skip their work, and one step writes a notice that links the candidate run of the same workflow.
A reused `test` leg runs on `ubuntu-latest`, so it takes no macOS or Windows runner; the check
keeps its name `test (<os>)`. Each reused workflow run also reports a job `reused result`.

**A release tag needs a full run of its own.** `scripts/verify_postmerge_checks.py` refuses a
required context whose deciding run sits in a check suite (a workflow run) holding a `reused
result` run that did not skip, and says to re-run all jobs of that run. A re-run joins the same
suite, and its `reused result` skips, so the refusal clears. A later full run in another suite,
such as the nightly `sidecar` run, decides for its own context as before. The guard only adds
this refusal; it accepts nothing it refused before.

### Consequences

- A queue merge's run on `main` takes a few minutes and no macOS or Windows runner, against a
  median of 94 minutes before, macOS leg included.
- The test reports, the coverage report and the docs site of a reused commit are in the
  candidate run the notice links, not in the run on `main`.
- A semantic conflict between two merged pull requests still shows on `main`: the second
  candidate was built on the first and tested with it, and a candidate built on another base has
  a different parent tree and runs in full.
- Before a tag, the maintainer re-runs the reused workflow runs of the tagged commit
  (`docs/maintainers/merge-queue.md`).
- The decision reads with `GITHUB_TOKEN` only (`actions`, `checks`, `contents`, `pull-requests`:
  read). Nothing new writes, and a candidate run gets nothing its pull request run lacks.

## Pros and cons of the rejected options

- **Skip the jobs on `main`.** A skipped job reports `skipped`, which the release guard and any
  reader take as not run, and a required context would no longer report `success` on `main`.
- **Trust the queue's records.** The squash title `(#N)` is a commit message, and the pending ref
  that records the candidate is deleted after the merge. The issue forbids resting on either.
- **No run on `main`.** Loses the post-merge control of ADR-0057 for direct pushes and any merge
  the queue did not make, and leaves a tagged commit with nothing to read.

## More information

- Issue #1908; charter #1917 (Sprint C1); ADR-0135 (the merge queue), ADR-0159 (every merge goes
  through it), ADR-0057 (post-merge checks as the compensating control), #266 (the release guard).
- Real data: the merge of #2021 (`d4ff4f6d`) has the tree `3ec74e52` of its candidate `c3e3cee7`,
  and the two parents share the tree `53b8792f`.
