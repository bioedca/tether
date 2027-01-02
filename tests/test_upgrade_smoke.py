# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The wait and the read of the hand-off check in the upgrade smoke (issues #2639, #2772).

``handoff()`` of ``packaging/scripts/upgrade_smoke.sh`` starts the update helper, waits for its
result line and then closes the Tether that the helper started again. That Tether removes the
result file when it shows the report, so the line must be read before it can. The real helper
and the real installers run only in ``packaging.yml``.

Each test runs the function as the script has it, in the bash of the test leg, with stand-ins
for everything it calls. ``sleep`` is one of them: it moves a clock and waits for nothing, and
the result file appears and goes at times of that clock. So no test depends on the speed of
the runner.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "packaging" / "scripts" / "upgrade_smoke.sh"

# The clock counts tenths of a second. The result file is there from `written` until `removed`.
_STAND_INS = r"""
set -euo pipefail
clock=0 prefix=prefix installer_arg=installer version=1.0.0
result=result.txt result_u=result.txt

tick() {
  clock=$((clock + 1))
  if [ "$clock" = "$written" ]; then printf 'updated 1.0.0 \r\n' > "$result_u"; fi
  if [ "$clock" = "$removed" ]; then rm -f "$result_u"; fi
}
sleep() {
  local tenths
  case "$1" in
    *.[0-9]) tenths=$((${1%.*} * 10 + ${1#*.})) ;;
    *) tenths=$(($1 * 10)) ;;
  esac
  while [ "$tenths" -gt 0 ]; do tick; tenths=$((tenths - 1)); done
}
start_helper() {
  trap 'echo "$clock" > clock.txt' EXIT
  echo "helper started"
}
py=start_helper
taskkill() { echo "$clock" >> closed.txt; }
pkill() { echo "$clock" >> closed.txt; }
"""


def _handoff_source() -> str:
    """The text of ``handoff()`` as the script defines it."""
    found = re.findall(
        r"^handoff\(\) \{\n.*?^\}\n", _SCRIPT.read_text(encoding="utf-8"), re.DOTALL | re.MULTILINE
    )
    assert len(found) == 1, f"{_SCRIPT.name} must define handoff() once"
    return found[0]


def _run_handoff(
    folder: Path, runner_os: str, *, written: int, removed: int, read: str = ""
) -> subprocess.CompletedProcess[str]:
    """Run ``line="$(handoff 5)"`` as the script does, and print the line.

    *read* is a stand-in for ``tr``, which reads the result file. Without one, ``tr`` is the
    real program.
    """
    bash = shutil.which("bash")
    if bash is None:
        if sys.platform.startswith("linux"):
            pytest.fail("bash is not on PATH; the hand-off tests must not go vacuous")
        pytest.skip("bash is not on PATH on this platform")
    settings = f"RUNNER_OS={runner_os} written={written} removed={removed}\n"
    call = 'line="$(handoff 5)"\nprintf "%s\\n" "$line"\n'
    script = folder / "run.sh"
    # LF line endings on every OS: bash reads a CR as part of the command word.
    script.write_text(
        settings + _STAND_INS + read + _handoff_source() + call, encoding="utf-8", newline="\n"
    )
    return subprocess.run(
        [bash, script.name],
        cwd=folder,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


@pytest.mark.parametrize("runner_os", ["Linux", "macOS", "Windows"])
@pytest.mark.parametrize("written", [1, 26, 49, 50, 603])
def test_the_result_line_is_read_before_tether_removes_it(
    tmp_path: Path, runner_os: str, written: int
) -> None:
    # Tether removed the file 2.5 s after its start in the trial of #2639.
    done = _run_handoff(tmp_path, runner_os, written=written, removed=written + 25)
    assert done.returncode == 0, done.stderr
    assert done.stdout == "updated 1.0.0 \n"
    # The restarted Tether still gets its 10 s before it is closed.
    closed = [int(at) for at in (tmp_path / "closed.txt").read_text().split()]
    assert closed
    assert min(closed) >= written + 100


def test_a_helper_that_writes_nothing_fails_after_40_minutes(tmp_path: Path) -> None:
    done = _run_handoff(tmp_path, "Linux", written=-1, removed=-1)
    assert done.returncode != 0
    assert done.stdout == ""
    assert "the update helper wrote no result in 40 minutes" in done.stderr
    assert int((tmp_path / "clock.txt").read_text()) == 40 * 60 * 10
    assert not (tmp_path / "closed.txt").exists()


def test_a_result_that_goes_before_the_read_ends_the_wait(tmp_path: Path) -> None:
    read = 'tr() { rm -f "$result_u"; return 1; }\n'
    done = _run_handoff(tmp_path, "Linux", written=26, removed=-1, read=read)
    assert done.returncode != 0
    assert done.stdout == ""
    assert "the update result was removed before it was read" in done.stderr
    assert "wrote no result" not in done.stderr
    assert int((tmp_path / "clock.txt").read_text()) <= 26 + 10


@pytest.mark.parametrize("held", [1, 300])
def test_a_read_that_fails_while_the_file_is_there_is_tried_again(
    tmp_path: Path, held: int
) -> None:
    # Another program holds the file for a time, as on Windows.
    read = f'tr() {{ [ "$clock" -ge {26 + held} ] || return 1; command tr "$@"; }}\n'
    done = _run_handoff(tmp_path, "Windows", written=26, removed=-1, read=read)
    assert done.returncode == 0, done.stderr
    assert done.stdout == "updated 1.0.0 \n"


def test_a_result_that_can_never_be_read_ends_the_wait_after_60_s(tmp_path: Path) -> None:
    done = _run_handoff(tmp_path, "Windows", written=26, removed=-1, read="tr() { return 1; }\n")
    assert done.returncode != 0
    assert done.stdout == ""
    assert "the update result is there, but it could not be read in 60 s" in done.stderr
    assert int((tmp_path / "clock.txt").read_text()) <= 26 + 610
