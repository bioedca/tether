<!--
SPDX-FileCopyrightText: 2026 The Tether Authors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Sprint projects kit

This kit starts and ends a sprint project. It states no rule of its own: `AGENTS.md` §Sprint
projects and the Decision Desk and [`docs/agents/sprints.md`](../sprints.md) govern, and ADR-0163
records why. A coordinator reads both before it uses this page.

`<py>` is your lane's interpreter — `python3` in WSL bash, `python` in native PowerShell.

| File | What it is for |
|---|---|
| [`charter-template.md`](charter-template.md) | The body of a charter issue. |
| [`sprint-map.md`](sprint-map.md) | Which sprints run in which wave, and the hot spots each holds. |
| [`instructions.txt`](instructions.txt) | The text to paste into a new project's instructions. |
| The fence check, `<py> .agents/bin/fence_check.py` | Fails when any two open charters overlap. |

## Roles

The maintainer decides on the [Decision Desk](https://claude.ai/artifact/VGMheabbmZe7Punajoi4SP).
The coordinator is the project's own agent: it grooms, asks on the desk, starts threads and tracks
them. Each worker thread is an ordinary peer worker under `AGENTS.md` and the `tether-worker`
skill. [`sprints.md`](../sprints.md) says what each may and may not do.

Every push, merge, comment and approval on the repository goes through `bioedca`, under the
maintainer's authorization. Nothing in this kit asks any other account to act.

## Fences

A charter's fence is the list of path globs under its `Fence` heading. It is the whole set of
paths the sprint may edit. Up to three sprints run at once, one in each lane, and only when no two
of their fences overlap, so:

- give each sprint the hot spots the [sprint map](sprint-map.md) assigns it, and no other;
- before asking for approval, check the new charter against each open one:

  ```sh
  <py> .agents/bin/fence_check.py
  ```

  It also runs in CI on each charter issue as it is opened or edited, and on every pull request
  that closes a charter's issue, where it fails if the pull request touches another charter's
  fence. Exit `1` is an overlap and `2` something it could not read, a charter with no readable
  fence included.

## Launch a sprint

1. Take the lane's next sprint from the [sprint map](sprint-map.md).
2. Open the charter issue through `bioedca` with the [template](charter-template.md) and fill
   every section. Its marker line is what the dashboard and the fence check find it by.
3. Run the fence check. An overlap is a fence to narrow, or a sprint to move to another wave.
4. Groom each issue in the charter until it is ready to approve.
5. Post an approve-charter card on the desk that binds each issue's hash
   ([`sprints.md`](../sprints.md) §The desk).
6. Create the project on claude.ai: repository `bioedca/tether`, environment `tether`, Opus for the
   coordinator and the threads, and *Continue threads automatically when usage limits reset* off.
   Paste [`instructions.txt`](instructions.txt) into its instructions, with the sprint id, the
   charter issue number and the plan link filled in.
7. Once the maintainer approves, record the approvals on the issues
   ([`sprints.md`](../sprints.md) §From an answer to a claim) and start the threads of the
   charter's thread plan.

## Run it

The threads claim, build and queue for review on their own. The coordinator keeps the desk current,
asks for merges within the charter's authority, and re-plans when a thread stops at a usage limit.
A needed file outside the fence is a desk question, never an edit.

## End a sprint

A sprint ends when every charter issue is merged or returned, which may be early. It places its
follow-ups before the charter closes ([`sprints.md`](../sprints.md) §Follow-ups).

1. Return each unfinished issue to the pool with a note on the issue saying what was done.
2. File the notes: open an issue for each finding that a thread deferred or only noted and that
   has no issue yet, or keep the reason it is dropped for the report.
3. Place the follow-ups: give each follow-up issue that is not in the charter a place, on a later
   sprint's row of the [sprint map](sprint-map.md) or outside the waves with a reason. Open one
   issue for the sprint map change that marks the sprint done and adds these placements, and post
   one desk card that asks for its approval.
4. Merge that sprint map change: a thread works the issue, and its pull request merges under a
   merge answer of its own.
5. Post a sprint report on the charter issue and the desk: what merged, what returned, each
   follow-up with its place, the reviews spent against the budget.
6. Close the charter issue, so the dashboard and the fence check stop counting it.
7. The maintainer archives the project. Archiving stops its threads and scheduled tasks.
