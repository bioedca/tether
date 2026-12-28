<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0176 — A test command can run as several pytest processes, one after another

- **Status:** accepted
- **Date:** 2026-12-22 (the maintainer asked for this change in a chat session, outside the sprint map)
- **Deciders:** bioedca
- **PRD anchor:** §12.6 (CI merge gate)
- **Milestone:** none (cross-cutting)

## Context and problem statement

On 2026-12-22 the merge queue merged three pull requests in 22 hours. The macOS leg of the
`test` job set that pace. From 2026-12-20 to 2026-12-22 a leg that ran to its end took 132
minutes at the median, against a limit of 150. On 2026-12-22 five legs of merge-queue
candidates were stopped at the limit at 92 to 97 % with no failed test. The account runs at
most five macOS jobs at a time. Five runners finish 2.3 such legs in an hour, and 4.0 legs an
hour arrived that day, so a leg waited up to 294 minutes for a runner. The Linux leg took 44
to 87 minutes against a limit of 90.

The time is not the time of the tests. A closed application window is never freed (#2095), so
one pytest process keeps every window that its tests built. In job 157857204143 the last tenth
of the tests took 64 of 131 minutes, and 73 gaps of more than 20 s between two tests added up
to 72 minutes. The macOS runner has 7 GiB of memory. One audit run of #1903 got a macOS runner
with 14 GiB and ended the whole session in 1,929 s, where runners with 7 GiB took 3,691 s and
4,769 s. No cleanup inside a process gives the memory back. The pull request of #2118 tried
one that delivered the scheduled deletions after each test, and it crashed inside Qt on Linux
and on Windows. Only the end of the process frees it.

How does a leg stay inside the memory of its runner until #2095 is fixed, with the same tests,
the same required checks and no more macOS jobs?

## Decision drivers

- No test, assertion, tolerance or timeout changes, and every test still runs once on each leg.
- The pinned command of the `test` job, its one JUnit report and the names of the required
  checks stay as they are. The skip budget and the coverage floors read what they read before.
- The standing decisions of the maintainer hold. No leg is split into more jobs, because each
  macOS job waits for one of five runners. The macOS and Linux legs get no parallel workers
  before #2089 and #2037 are fixed.
- The change does not wait for the files that another sprint holds (#2095 needs GUI modules).

## Considered options

1. One command runs several pytest processes in turn, each on a part of the test modules
   (chosen).
2. pytest-xdist workers that work one at a time, in shifts (the scheduler that #2118 added for
   the Windows leg).
3. pytest-xdist workers that work at the same time on the macOS and Linux legs (ADR-0170).
4. More jobs for each leg.
5. Free the closed windows (#2095).
6. A longer time limit, or larger runners.

## Decision outcome

Option 1. The step `Run tests` sets `TETHER_PYTEST_PROCESSES` to `6` on the macOS and Linux
legs. The command of the step does not change. `tests/_pytest_processes.py`, a pytest plugin
that `tests/conftest.py` loads, reads the number:

- The `pytest` command becomes a parent that runs no test. It starts six pytest processes, one
  after another, each with the same arguments and `--process-part I/6`.
- A process with that option leaves out the test modules of the other parts. The name of a
  file gives its part: a checksum of one fixed text and the name, modulo six. So every file is
  in exactly one part. A module that a pull request adds, renames or removes changes the part
  of no other module. A test from a file that the option did not leave out, and that belongs
  to another part, is deselected.
- Each process ends before the next one starts, so no process holds what an earlier one built.
- The parent joins the six JUnit reports into the one report that the command names. A test in
  two reports is an error. A process that ended normally with no report is an error.
- The exit status is that of one process: `0` when every process passed, and `1` when a test
  failed. A process that collected no test is passed over. The first process that ended in
  another way decides the status. That is its own status where pytest defines it, and `3`
  where it does not (a signal ended the process, for example).
- A process reads three registries of the application at its end: the projects that a shell
  owns, the guard descriptors of the project locks, and the splash screens. A process that
  ends with an entry in one of them fails the run. The consequences below say why.

The number is six because of the 7 GiB of the macOS runner, of which about 3.5 GiB are free
before pytest starts. On Linux, one process held 5.6 GiB after 898 GUI tests and 10.9 GiB
after 1,429 (#2095), about 8 MiB for each GUI test.

The first run on the runners measured it (pull request head `7bf626d`, 2026-12-22). That run
dealt the sorted modules to the six parts in turn. Its largest part held 27 % of the tests of
the modules named `test_gui_*` and `test_shell*` (417 of 1,543 on the macOS leg):

| Leg | Before, one process | Six processes | Largest process |
|---|---|---|---|
| macOS | 132 minutes at the median | 2,324 s for the tests, 40 minutes for the job | 3.2 GiB |
| Linux, under coverage | 44 to 87 minutes | 2,312 s for the tests, 40 minutes for the job | 4.8 GiB |

The six macOS processes took 475, 449, 301, 383, 490 and 225 s. The largest macOS process was
near the free memory of that runner, and no process was slower for it.

The fixed text of the checksum is `408`. It is the one of 1,000 numbers that spreads those GUI
tests most evenly over six parts: the largest part holds 20 % of them, not 27 %. A larger
number of processes gives the largest part more room and costs a few seconds for each
process. The run prints the largest process after each process, so the margin shows in each
job log.

The merged head `91d7b6b` gives each module its part by its name. Its run on the runners,
which ended on 2026-12-23, measured this:

| Leg | Tests | Job | Largest process |
|---|---|---|---|
| macOS | 2,634 s | 45 minutes | 3.5 GiB |
| Linux, under coverage | 2,474 s | 42 minutes | 5.2 GiB |

The six macOS processes took 767, 320, 535, 242, 324 and 447 s. Every process ended with status
0 on both legs.

The Windows leg does not take this. Its tests run in pytest-xdist workers, nine of them in three
shifts of three (ADR-0170 and its amendment of #2118). ADR-0170 says that the macOS and Linux
legs stay in one process. It means that they get no pytest-xdist workers, and that still holds.

### Consequences

- The memory of a leg is bounded by its largest part, not by the whole leg. A full pass of the
  garbage collector and a change of the theme read one sixth of the windows.
- The tests that run do not change. `tests/test_pytest_processes.py` holds the plugin to one
  run of each test, and `tests/test_marker_contract.py` pins the number and the legs that get
  it. `scripts/check_skips.py` reads the joined report against the same budget.
- The Linux leg still measures coverage. `coverage run` measures each process through the
  subprocess patch of ADR-0170, and `coverage combine` joins the data files as before.
- `tests/conftest.py` loads the plugin only where the file `_pytest_processes.py` is beside it.
  A test that runs pytest on a copy of that conftest alone gets no plugin, as before.
- A fixture of session scope is built once in each process. The percentage that `pytest -v`
  prints starts again in each process, and the report holds six `testsuite` elements.
- The parts hold neither equal numbers of modules nor equal times. Today they hold 74 to 88 of
  the 473 modules. A part can take longer than another.
- The modules that share a process stay the same from one pull request to the next, and in a
  merge-queue candidate that joins several pull requests. A dependence between two modules
  shows in every run or in none.
- `--maxfail` above 1 counts in each process. `-x` stops the run at the first failed process.
- The variable is for a run of the whole suite. `--lf`, `--ff`, `--sw` and `--cache-clear`
  act in each process on its part alone. A file that the command names is read by each
  process, so a skip or an error of the whole file is in the report once for each process. A
  person who stops the run stops the running process before its teardown has ended.
- The run names each failed test again after the last process, because the summary of a
  process is far up in the log.
- A test that passed only because a test of another module ran before it now fails where the
  two are in different processes. Such a dependence is a defect of the test.
- A module follows another module than it did in one process, because each process runs a
  sixth of the modules. The first run showed one such effect. `tests/test_gui_help_links.py` leaves
  the Preferences window open and modal, and three key tests of
  `tests/test_gui_molecule_list.py` failed straight after it. The Windows workers had the same
  effect, and #2119 made `tests/conftest.py` hide a modal window that a test leaves open.
- Some tests assert that a registry of the application is empty, or holds their own entry
  alone (`tests/_gui_harness.py`, `tests/test_lock.py`, `tests/test_gui_splash.py`). In one
  process, such a test also failed for what a test of an earlier module had left open. A
  process of a split run holds one part of the modules, so each process reads those registries
  at its end and fails the run for an entry. This finds what the tests of every module left,
  also of the modules that sort after the last such test. It does not name the test.
- Two mechanisms now end a process to give memory back: this one, and the shifts of the
  Windows workers. Joining them is work for Sprint C2, with the time limits of #2097.
- When #2095 is fixed, the number can go down. The variable set to `1`, or not set, is one
  ordinary process.

## Pros and cons of the rejected options

- **The sorted modules of a folder to the parts in turn.** The first version of this change.
  The parts then hold equal numbers of modules. But the part of a module depends on every
  module that sorts before it. One new module on `main` moved 64 modules to another part. A
  pull request that adds a test module would change which modules share a process, and a
  merge-queue candidate would run a split that no pull request in it ran alone. A test that
  writes a test module into a test folder could also make a later process lose a module.

- **Workers one at a time.** It needs one worker process for each shift from the start, and
  each holds the collected tests while it waits. It runs the macOS tests inside pytest-xdist
  workers, where one theme test took 5 to 23 times as long with three workers at a time
  (#2089). On Linux it runs workers under coverage, where a worker crashed in 2 of 6 runs with
  no known cause (#2037). A process of option 1 runs pytest with no worker, as these two legs
  do today. On Linux, coverage measures it through the same patch as a worker. The Linux leg
  of the first run had no crash, and the coverage floors passed. One run does not rule #2037
  out.
- **Workers at the same time.** The direction of ADR-0170, blocked by #2089 and #2037. Three
  workers on a runner with 7 GiB also hold three sessions at once.
- **More jobs for each leg.** Each macOS job waits for one of five runners, the maintainer
  decided against it on 2026-12-12, and the required checks would change their names.
- **Free the closed windows.** The cause, and still wanted. It changes GUI modules that another
  sprint holds, and the holders are not yet known (#2095).
- **A longer limit or larger runners.** The limit rose from 90 to 150 minutes on 2026-12-16
  (#2069). A leg reached it again the next day, and five legs reached it on 2026-12-22. A
  longer leg also holds one of the five runners for longer. Larger runners are a cost that the maintainer decided against.

## More information

- Issues #2094 (the macOS leg nearly doubled), #2095 (a closed window is never freed), #1886
  (garbage collector passes of 20 to 40 s on macOS), #2089, #2037, #2118, #2097.
- ADR-0170 (workers, and coverage of subprocesses), ADR-0172 (the modules that run on the Linux
  leg only), ADR-0135 (the merge queue).
- The measurements of 2026-12-22 come from the GitHub API and the job logs of that day: 108
  macOS legs, of which 54 ran to a verdict.

## Amendment, 2026-12-25 — the macOS leg runs in workers and not in processes (#2074)

The step `Run tests` sets `TETHER_PYTEST_PROCESSES` on the Linux leg alone. The macOS leg takes
three pytest-xdist workers, as the amendment of ADR-0170 of the same date records.

**Why.** This record kept workers off the macOS leg until #2089 was fixed, and it gave each
process one sixth of the windows because a closed window was never freed. PR #2191 (#2095) frees
the closed windows, and #2089 closed on the measurement after it. With that change the six
processes took 38 minutes for the tests at the median of 27 runs (#2096), and three workers took
22 to 23 minutes in three audit runs. Three workers also fit the memory of the runner now.

**Consequences.**

- The Linux leg does not change. It keeps its six processes until #2037 is fixed (#2075).
- A process of a split run fails when its tests leave a project owner, a lock guard or a splash
  screen open. A worker does not make this check, so only the Linux leg makes it now. A test that
  leaves one of them open on macOS alone is found only by the tests that read those registries, as
  on Windows.

## Amendment, 2026-12-27 — the Linux leg runs in workers, and no leg runs as processes (#2075)

The step `Run tests` does not set `TETHER_PYTEST_PROCESSES` any more. The Linux leg takes three
pytest-xdist workers, as the amendment of ADR-0170 of the same date records.

**Why.** This record kept workers off the Linux leg until #2037 was fixed, and PR #2193 fixed it.
The six processes took 43 minutes for the whole job at the median of 162 merge-queue legs
(2026-12-24 to 2026-12-27, 29 to 63 minutes). They used one of the four cores of the runner.

**Consequences.**

- The variable and `tests/_pytest_processes.py` stay. A person can still split a run on a
  computer with little memory, and the module holds the memory report of each process.
- The check of the three registries moves to the workers, so all three legs make it now. The
  amendment of ADR-0170 says how.
