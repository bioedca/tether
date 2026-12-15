<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0172 — Text-only modules and tests of Linux-runner scripts run on the Linux leg only

- **Status:** accepted
- **Date:** 2026-12-15
- **Deciders:** bioedca
- **PRD anchor:** §12.6 (CI merge gate)
- **Milestone:** none (cross-cutting; Sprint C1, charter #1917)

## Context and problem statement

Each leg of the required `test` matrix runs every module of the default tier, on Linux, macOS
and Windows. Some modules give the same result on every system by construction: they read the
repository's pages as text, or they test a script that only a Linux runner ever starts. They ran
three times. `tests/test_merge_queue.py` alone took 23 s on Linux, 237 s on macOS and 310 s on
Windows (main run 49491447081, 2026-12-15, every leg in one process), because it drives
temporary Git repositories, and starting `git` costs more on those runners. Which modules may
the macOS and Windows legs leave out, and how, so that nothing the tests check is lost (#1905)?

## Decision drivers

- The maintainer decided on 2026-12-12 that a module may run on the Linux leg only when one of
  two rules holds: (1) **text-only** — it only reads files of the repository and runs no product
  code; (2) **Linux-runner code** — it tests a script that runs only on a Linux runner: every
  workflow step that starts it has `runs-on: ubuntu-latest`, and no person or agent runs it on
  another system.
- The list needs the maintainer's approval, module by module, with each module's measured time.
- A module that is not listed runs on all three systems, so a new module does by default.
- The skip budget (#726) must not count a new skip, and no `max_skipped` may rise. `min_collected`
  of the macOS and Windows legs goes down by exactly the tests that moved.
- The three required check names, the marker expression and the pins of
  `tests/test_marker_contract.py` and `tests/test_coverage_floors.py` stay; `tests/conftest.py`
  (Sprint B3) and the listed modules are not edited.

## Considered options

- **A. A committed list read by a deselect step.** `tests/os_scope.toml` names each module, its
  rule and its reason. On macOS and Windows a step runs `scripts/os_scope.py`, which writes
  `--deselect tests/<module>.py::` for each entry; the pytest command ends with those options.
- **B. A skip marker in each listed module** (`skipif(sys.platform != "linux")`).
- **C. `--ignore` of each listed module.**
- **D. A collection hook in `tests/conftest.py`** that reads the list.

## Decision outcome

Chosen: **A**.

- **The list.** `tests/os_scope.toml`: `[[module]]` entries with `path`, `rule` (`text-only` or
  `linux-runner`), `reason`, and for rule 2 the `script` it tests; unique and sorted. The first
  list (desk card `c1-1905-list`) holds 13 `tests/test_docs_*.py` modules under rule 1 and
  `tests/test_merge_queue.py` under rule 2, 449 tests in all.
- **The workflow.** In the `test` job of `ci.yml`, the step `os_scope`, with
  `if: runner.os != 'Linux'`, runs `python scripts/os_scope.py --github-output "$GITHUB_OUTPUT"`.
  The `Run tests` step reads its output into `TEST_OS_SCOPE_OPTIONS`, which the macOS and Windows
  command appends after the report path and the worker options. On Linux the step does not run
  and the variable is empty. pytest's `--deselect` drops each test whose node id starts with
  `tests/<module>.py::`: the module is still collected, its tests are reported as deselected, and
  no skip is written to the JUnit report.
- **How the contract reads the rules** (`tests/test_os_scope.py`, through `scripts/os_scope.py
  --check`):
  - *Text-only*: the module, and every `tests/` helper it imports at any depth, imports nothing
    from `tether`; imports nothing that starts a process or opens a connection (`subprocess`,
    `multiprocessing`, `concurrent.futures`, `pty`, `socket`, `http`, `urllib.request`,
    `ctypes`, and the `os` calls `system`, `popen`, `fork`, `spawn*`, `exec*`, `posix_spawn*`,
    `startfile`), each under whatever name it is imported as; loads no code from a file (`spec_from_file_location`, `exec_module`,
    `load_module`, `SourceFileLoader`, `exec`, `runpy`); and imports no module whose name is decided
    at run time (`import_module`, `__import__` or `importorskip` with a name that is not a
    literal). Reading source as text with `ast` is allowed: it runs none of it.
  - *Linux-runner*: the module names its script; neither the module, its helpers, the script nor
    the scripts beside it that the script imports import `tether`; every workflow or
    composite-action step under `.github/` that names the script is in a job whose `runs-on` is
    `ubuntu-latest`, and at least one is; and no Markdown page (the root pages, `docs/`,
    `.agents/`, `.claude/`, `.github/`) shows a command that runs it. The second half of the rule,
    that no person runs it elsewhere, is otherwise the maintainer's judgement on the list card.
  - `tests/test_marker_contract.py` pins the step, its condition and command, the variable and
    the command line, so neither a module outside the list nor the list on Linux can be
    deselected; `tests/test_os_scope.py` also refuses `--deselect` and `--ignore` in any workflow.
- **The budget.** `min_collected` of `test (macos-latest)` and `test (windows-latest)` goes from
  13241 to 12792. No listed module skips, so no `max_skipped` changes. A later change to the list
  moves `min_collected` by its tests, and needs a desk answer before it merges.

### Consequences

- About 247 s less on each macOS leg, which runs in one process, and about 331 s less test time
  on the Windows leg, which runs in three workers (ADR-0170), so about 1.8 minutes of its wall
  time. The Linux leg does not change.
- A listed module that starts to depend on the operating system is caught only on Linux. The
  contract test is the guard: a new `tether` import, process or file-loaded script in a listed
  module, or a new non-Linux step that starts a rule-2 script, fails it on the Linux leg.
- Windows-specific text handling (encodings, line endings of the checkout) in a listed module's
  own code is no longer exercised on Windows. Such a difference would be a fault of the test, not
  of the product, and the pages it reads are the same bytes on every leg.
- `tests/conftest.py` still runs for every leg; deselecting a module removes only its own tests.
- Five docs modules (`architecture`, `examples`, `nav_audience`, `style_budget`,
  `validation_numbers`) stay on all three legs because `tests/_docs_source.py` imports a module
  named at run time (`python_markdown(name)`); admitting them would need a narrower rule.

## Pros and cons of the rejected options

- **B. A skip marker.** Every skipped test would count against `max_skipped` on two legs and need a
  `[[skip]]` entry, and it would edit the listed modules, which this issue leaves untouched.
- **C. `--ignore`.** The modules would vanish from collection with no trace in the report, and a
  module that failed to import on macOS or Windows would no longer be seen there either.
- **D. A conftest hook.** `tests/conftest.py` is held by Sprint B3, and a hook would also apply to
  every local run, which must keep running every module.

## More information

- #1905; the maintainer's rules of 2026-12-12, and the list approved on desk card `c1-1905-list`
  (version 1, answer "approve", 2026-12-15T19:29:32Z).
- pytest 9.1.1, `--deselect` (prefix match on the node id, `_pytest/main.py`
  `pytest_collection_modifyitems`), read from the installed source.
- ADR-0170 (workers on the Windows leg), the skip budget (#726, `tests/skip_budget.toml`),
  `scripts/compare_test_reports.py` (#1902).
