# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""No page puts Tether's launcher folder in front of the reader's ``PATH`` (#585).

Up to rc3, on Linux and macOS, the installer's ``bin`` folder holds the two launchers and also
the installer's own ``python``, ``pip`` and ``conda`` (#492). ``docs/install.md`` step 4 therefore
*appends* the folder, and says why: at the end, the reader's own tools keep working. From the
next release the launchers have a folder of their own, ``launchers`` (ADR-0094), and the pages
name both; the guard covers both names, so the one instruction stays in one form. The
command-line page once *prepended* it (``export PATH="<install-root>/bin:$PATH"`` and two
PowerShell forms), so a reader who followed that page got the bootstrap ``python`` ahead of
their own. The same instruction had been typed twice, and the two copies disagreed.

The fix gives the instruction one home, the optional PATH section of install step 4, and the
command-line page and the README link to step 4 (#591). Step 4 itself opens a terminal where
``tether`` works without the PATH edit (the Windows "Tether Command Prompt", or the launcher's
full path; #666).
This module guards both halves:

* no page under ``docs/`` and no line of ``README.md`` writes a ``PATH`` value in which the
  Tether ``bin`` folder comes before the existing ``PATH`` (``$PATH``, ``${PATH}``,
  ``$env:PATH``, ``%PATH%`` or ``[Environment]::GetEnvironmentVariable("PATH", …)``);
* ``docs/cli.md`` and ``README.md`` carry no ``PATH`` command of their own and link to step 4.

The match is on the *text* of a command, so it is a model of the forms the pages use, not a
shell parser. The self-tests below pin it on the exact lines #585 removed and on the append
forms that must stay legal.

Stdlib only, so it runs on the base 3-OS ``test`` matrix.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
DOCS = _REPO / "docs"
README = _REPO / "README.md"
CLI = DOCS / "cli.md"
INSTALL = DOCS / "install.md"

#: The one home of the PATH instruction: the optional section of install step 4 (#666).
INSTALL_PATH_SECTION = "install.md#optional-put-the-launcher-folder-on-your-path"

#: Tether's launcher folder as the pages spell it: the ``<install-root>`` placeholder, or a
#: concrete install folder named ``tether``/``Tether`` (``$HOME/tether``,
#: ``$env:USERPROFILE\\Tether``, ``C:\\...\\Tether``), followed by ``bin`` (up to rc3) or
#: ``launchers`` (ADR-0094).
_LAUNCHER_DIR = r"(?:<install-root>|[^\s\"';:]*[Tt]ether)[/\\](?:bin|launchers)[/\\]?"

#: The reader's existing PATH, in each shell the pages use.
_EXISTING_PATH = (
    r"(?:\$\{?PATH\}?|\$env:PATH|%PATH%"
    r"|\[Environment\]::GetEnvironmentVariable\(\s*[\"']PATH[\"'])"
)

#: The launcher folder, a list separator (or a fish-style space), optional quote and ``+``,
#: then the existing PATH: the folder is placed first.
_PREPEND = re.compile(
    _LAUNCHER_DIR + r"(?:\s*[:;]\s*[\"']?\s*(?:\+\s*)?|\s+)" + _EXISTING_PATH,
    re.IGNORECASE,
)

#: Any command that sets PATH: a POSIX ``export PATH=``/``PATH=``, a PowerShell
#: ``$env:PATH =`` or a ``SetEnvironmentVariable("PATH"`` call.
_SETS_PATH = re.compile(
    r"(?:\bexport\s+PATH\s*=|^\s*PATH\s*=|\$env:PATH\s*="
    r"|SetEnvironmentVariable\(\s*[\"']PATH[\"'])",
    re.IGNORECASE | re.MULTILINE,
)


def _pages() -> list[Path]:
    return sorted(DOCS.rglob("*.md")) + [README]


def _prepends(text: str) -> list[str]:
    return [m.group(0) for m in _PREPEND.finditer(text)]


@pytest.mark.parametrize(
    "line",
    [
        # The three forms #585 removed from docs/cli.md, verbatim.
        'export PATH="<install-root>/bin:$PATH"',
        '$env:PATH = "<install-root>\\bin;$env:PATH"',
        '    "PATH", "<install-root>\\bin;" + '
        '[Environment]::GetEnvironmentVariable("PATH", "User"), "User")',
        # Other spellings of the same mistake.
        "export PATH=$HOME/tether/bin:${PATH}",
        "set PATH=C:\\Users\\me\\Tether\\bin;%PATH%",
        "set -gx PATH $HOME/Tether/bin $PATH",
        # The launcher folder of ADR-0094, prepended.
        'export PATH="$HOME/tether/launchers:$PATH"',
        '$env:PATH = "$env:USERPROFILE\\Tether\\launchers;$env:PATH"',
    ],
)
def test_prepend_forms_are_caught(line: str) -> None:
    assert _prepends(line), line


@pytest.mark.parametrize(
    "line",
    [
        # The append forms of install step 4 and of the README before #591, which stay legal.
        "echo 'export PATH=\"$PATH:$HOME/tether/bin\"' >> ~/.bashrc",
        "echo 'export PATH=\"$PATH:$HOME/Tether/bin\"' >> ~/.zshrc",
        '  [Environment]::GetEnvironmentVariable("Path", "User") '
        '+ ";$env:USERPROFILE\\Tether\\bin",',
        'export PATH="$PATH:<install-root>/bin"   '
        '# PowerShell: $env:PATH = "$env:PATH;<install-root>\\bin"',
        'export PATH="$PATH:$HOME/tether/launchers"',
        # Someone else's folder first is not this page's business.
        'export PATH="$HOME/miniforge3/bin:$PATH"',
    ],
)
def test_append_forms_are_not_flagged(line: str) -> None:
    assert not _prepends(line), line


@pytest.mark.parametrize("page", _pages(), ids=lambda p: str(p.relative_to(_REPO)))
def test_no_page_prepends_the_launcher_folder(page: Path) -> None:
    found = _prepends(page.read_text(encoding="utf-8"))
    assert not found, (
        f"{page.relative_to(_REPO)} puts Tether's launcher folder before the existing PATH: "
        f"{found}. Append it instead; docs/install.md step 4 says why (#585, #492)."
    )


def test_install_step_4_holds_the_append_instruction() -> None:
    text = INSTALL.read_text(encoding="utf-8")
    step_4 = text.split("## 4. Open a terminal where `tether` works", 1)[1].split("\n## 5.", 1)[0]
    assert "### Optional: put the launcher folder on your PATH" in step_4
    text = step_4.split("### Optional: put the launcher folder on your PATH", 1)[1]
    assert 'export PATH="$PATH:$HOME/tether/bin"' in text
    assert 'export PATH="$PATH:$HOME/Tether/bin"' in text


def test_cli_page_links_to_install_step_4_instead_of_repeating_it() -> None:
    text = CLI.read_text(encoding="utf-8")
    assert not _SETS_PATH.search(text), (
        "docs/cli.md sets PATH itself again; link to install step 4 instead (#585)."
    )
    assert f"]({INSTALL_PATH_SECTION})" in text


def test_the_readme_links_to_install_step_4_instead_of_repeating_it() -> None:
    text = README.read_text(encoding="utf-8")
    assert not _SETS_PATH.search(text), (
        "README.md sets PATH itself again; link to install step 4 instead (#591)."
    )
    assert "](docs/install.md#4-open-a-terminal-where-tether-works)" in text


def test_install_step_4_works_without_a_path_edit_on_every_system() -> None:
    """Step 4 opens a working terminal before, and without, the optional PATH edit (#666).

    On Windows that is the "Tether Command Prompt" shortcut (the next release) or the
    launcher's full path (rc3, which has no shortcut); on macOS and Linux it is one line, the
    launcher's absolute path, in both the rc3 ``bin`` and the ADR-0094 ``launchers`` form.
    """
    text = INSTALL.read_text(encoding="utf-8")
    step_4 = text.split("## 4. Open a terminal where `tether` works", 1)[1]
    before_optional = step_4.split("### Optional: put the launcher folder on your PATH", 1)[0]
    assert "**Tether Command Prompt**" in before_optional
    assert '& "$env:USERPROFILE\\Tether\\bin\\tether.bat" --version' in before_optional
    for line in (
        "~/Tether/bin/tether --version",
        "~/tether/bin/tether --version",
        "~/Tether/launchers/tether --version",
        "~/tether/launchers/tether --version",
    ):
        assert line in before_optional, line
    assert not _SETS_PATH.search(before_optional), "step 4's first route must not edit PATH"
