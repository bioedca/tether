<!-- Draft of the closing comment of #1886. Run 3 is still to be measured. -->

**Measured: no full collector pass over 2 s lands inside a test any more, so no file changes.** The probe recorded every pass of the garbage collector in three full runs of the macOS leg, as `ci.yml` runs it on `main` at d919b3c (six pytest processes).

| run | tests | passes over 2 s inside a test | longest pass inside a test | full passes between tests | their total time | longest between tests |
| --- | --- | --- | --- | --- | --- | --- |
| [1](https://github.com/bioedca/tether/actions/runs/51434075345/job/158934248578) | 14,123 | 0 | 0.34 s | 874 | 376 s | 9.3 s |
| [2](https://github.com/bioedca/tether/actions/runs/51466886540/job/159045969376) | 14,123 | 0 | 0.39 s | 846 | 376 s | 9.9 s |
| 3 | | | | | | |

Before #2118 and ADR-0176, the probe of PR 1856 found 129 passes over 1 s in one run, 382 s in all, and the longest took 39.7 s in the setup of a test.

**What holds the objects.** Closed application windows. At the end of the six processes of run 1, 89 to 291 `TetherShell` windows are still alive. In five of the six, 63 to 76 % of the objects can be reached from them, and each further window goes with about 8,600 to 10,400 more objects. In process 2 it is 24 %: on a Linux run of the same process, most of the heap was parsed syntax trees that appear with the documentation tests. #2095 carries the fix for the windows.

**How it was measured.** The probe is a pytest plugin on a throwaway commit of `agent/issue-1886`, which is never merged. No file under `tests/` or `src/` differs from `main`. A pass counts as inside a test when it starts between the start of the test's setup and the end of its teardown. The passes that `tests/conftest.py` asks for run after that and count as between tests. A control with a pass inside a test was recorded as inside.

No time limit or tolerance changed, no test is skipped, and the time of the macOS job does not change, because no file changes.
