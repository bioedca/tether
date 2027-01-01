# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The dataset-sharing guide (``docs/how-to/share-a-dataset.md``, #598) runs and stays true.

The page tells a user which files to deposit, how to see the curator name and the movie paths
that a project file carries, and how to describe and cite the deposit. Its signatures and its
commands are checked by ``tests/test_docs_how_to.py`` and its imports by
``tests/test_docs_examples.py``. This module pins the rest of #598's acceptance criteria, and
those of #959, which added the deposit with the command line before the manual way:

* every Python block of *Deposit by hand* runs, in order and in one namespace, against the
  tutorial project that ``docs/tutorial.md`` builds and curates, and prints what the page says
  it prints. The full project shows the movie path and the curator, and the subset shows the
  curator followed by its alias after replacement;
* the command-line way comes first: its ``tether package`` commands run on that project, its
  metadata example passes the check of #955, its token block keeps the token in the
  credential store (one in memory here), and it tests on the sandbox before it publishes;
* the page keeps the parts the issue asks for: the raw-movie recommendation and its fallback,
  Zenodo and CC BY 4.0 as examples, a README template, a data availability statement and the
  verified Lerner et al. 2021 reference;
* the tutorial states the origin and license of its sample movie;
* the three pages the issue names link to the guide.

Default tier only: no ``large``, ``sidecar`` or ``deep`` marker.
"""

from __future__ import annotations

import contextlib
import io
import re
import shlex
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
PAGE = DOCS / "how-to" / "share-a-dataset.md"
MOVIE = DOCS / "tutorial" / "data" / "tutorial_movie.tif"

# Python-Markdown's fenced_code matches fences at column zero only, so this is what renders.
_FENCE_RE = re.compile(
    r"^(?P<fence>`{3,})(?P<lang>[\w+-]*)[ ]*\n(?P<code>.*?)^(?P=fence)[ ]*$", re.M | re.S
)
#: The tutorial's curation (``tests/test_docs_tutorial.py``): mol-1 rejected, the others kept.
REJECTED_ID = "b4d11875527ee175c9c0e414d154db7a81a9bca669d3573f66cb1184a511a09d"
ACCEPTED_IDS = (
    "463104a0a9ee0dca67d4eb2981655e11d79ac500d70fbb3cdc5c388de7a77392",
    "7336bcd251ba30a5eed2781067a1c4c3025f7d854f1ecf7c109b0859eadf4057",
)
CURATOR = "curator-598"
COMMAND_LINE = "Deposit on Zenodo with the command line"
BY_HAND = "Deposit by hand"


def _text() -> str:
    return PAGE.read_text(encoding="utf-8")


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=\.)\s+", " ".join(text.split()))


def _part(markdown: str, heading: str) -> str:
    """The Markdown under ``heading`` up to the next heading of its level, outside code fences.

    The README template of step 4 holds ``## `` lines inside its fence, so a plain split
    would end the section there.
    """
    marker = heading.split(" ", 1)[0] + " "
    lines, out, inside, fence = markdown.splitlines(), None, False, ""
    for line in lines:
        opener = re.match(r"^(`{3,})", line)
        if opener and (not inside or line.strip() == fence):
            inside, fence = not inside, opener.group(1)
        if out is None:
            out = [] if line == heading else None
            continue
        if not inside and line.startswith(marker) and not opener:
            break
        out.append(line)
    assert out is not None, f"the guide has no heading {heading!r}"
    return "\n".join(out) + "\n"


def _section(title: str) -> str:
    """The Markdown of the ``## title`` section."""
    return _part(_text(), f"## {title}")


def _subsection(title: str) -> str:
    """The Markdown of the ``### title`` part of the command-line way."""
    return _part(_section(COMMAND_LINE), f"### {title}")


def _fences(markdown: str, lang: str) -> list[str]:
    return [m.group("code") for m in _FENCE_RE.finditer(markdown) if m.group("lang") == lang]


def _python_blocks() -> list[str]:
    return _fences(_section(BY_HAND), "python")


def _commands(markdown: str) -> list[str]:
    return [
        line for code in _fences(markdown, "bash") for line in code.splitlines() if line.strip()
    ]


def test_every_python_block_runs_on_the_tutorial_project(tmp_path, monkeypatch, capsys) -> None:
    for module in ("numpy", "scipy", "skimage", "h5py", "tifffile"):
        pytest.importorskip(module)
    from tether.cli import main  # noqa: PLC0415
    from tether.project.labels import accept, reject  # noqa: PLC0415

    (tmp_path / MOVIE.name).write_bytes(MOVIE.read_bytes())
    monkeypatch.chdir(tmp_path)
    assert main(["extract", MOVIE.name, "-o", "tutorial.tether"]) == 0
    capsys.readouterr()
    reject("tutorial.tether", REJECTED_ID, labeler=CURATOR)
    for key in ACCEPTED_IDS:
        accept("tutorial.tether", key, labeler=CURATOR)

    blocks = _python_blocks()
    assert len(blocks) == 3, "the guide must show the aliased replacement export"
    namespace: dict[str, object] = {"__name__": "share_a_dataset"}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        for code in blocks:
            exec(compile(code, str(PAGE), "exec"), namespace)  # noqa: S102
    lines = out.getvalue().splitlines()

    assert lines[0] == "2 molecules in the subset, 2 rows in the table", lines
    curators = f"curators: ['{CURATOR}']"
    # The full project: one movie line with its relative path and checksum, then the curator.
    assert re.fullmatch(r"movie path: tutorial_movie\.tif sha256: [0-9a-f]{64}", lines[1]), lines
    assert lines[2] == curators, lines
    assert lines[3:] == [curators, "curators: ['curator-1']"], lines
    for name in ("accepted.tether", "accepted.csv"):
        assert (tmp_path / "deposit" / name).is_file(), name
        assert (tmp_path / "deposit" / f"{name}.provenance.json").is_file(), name


def test_the_page_lists_the_deposit_files() -> None:
    text = _text()
    for item in (
        "**The project file, or a subset of it.**",
        "**A provenance file beside each export.**",
        "**The molecule table.**",
        "**The figures**",
        "**The raw movies.**",
        "**A `README.md` file**",
    ):
        assert item in text, item


def test_the_page_recommends_depositing_the_movies_with_a_fallback() -> None:
    text = _text()
    assert "Deposit the raw movies with the project." in _sentences(text)
    assert "\n> The raw movies (" in text, "no fallback statement"


def test_zenodo_and_cc_by_are_examples_not_requirements() -> None:
    sentences = _sentences(_text())
    assert "Zenodo is one example." in sentences
    assert "Creative Commons Attribution 4.0 (CC BY 4.0) is one example." in sentences
    assert "Any repository that issues a DOI and any explicit open license will do." in sentences


def test_the_page_has_a_readme_template_and_an_availability_statement() -> None:
    text = _text()
    markdown = [m.group("code") for m in _FENCE_RE.finditer(text) if m.group("lang") == "markdown"]
    assert len(markdown) == 1, "the README template is one markdown block"
    for heading in ("## Sample", "## Instrument and acquisition", "## Analysis", "## Files"):
        assert heading in markdown[0], heading
    assert "Tether version DOI" in markdown[0]
    assert "### 7. Write the data availability statement" in _section(BY_HAND)
    assert "> The single-molecule FRET movies," in text


def test_the_page_names_fair_and_cites_the_verified_reference() -> None:
    text = _text()
    assert "FAIR" in text
    assert "(Lerner et al. 2021)" in text
    assert "https://doi.org/10.7554/eLife.60416" in text


def test_the_tutorial_states_the_origin_and_license_of_the_sample_movie() -> None:
    text = " ".join((DOCS / "tutorial.md").read_text(encoding="utf-8").split())
    assert "scripts/make_tutorial_movie.py" in text
    assert "under the same license as Tether, GPL-3.0-or-later" in text


@pytest.mark.parametrize(
    ("page", "target"),
    [
        ("how-to/export-results.md", "share-a-dataset.md"),
        ("reproducibility.md", "how-to/share-a-dataset.md"),
        ("privacy.md", "how-to/share-a-dataset.md#3-check-what-the-files-reveal"),
        ("privacy.md", "how-to/share-a-dataset.md"),
        ("how-to/share-a-dataset.md", "../privacy.md#a-deposit-on-zenodo"),
    ],
)
def test_the_named_pages_link_to_the_guide(page: str, target: str) -> None:
    assert f"]({target})" in (DOCS / page).read_text(encoding="utf-8"), page


# --- the deposit with the command line (#959) ---------------------------------------------------


def test_the_command_line_way_comes_before_the_manual_way() -> None:
    text = _text()
    first, second = text.index(f"\n## {COMMAND_LINE}\n"), text.index(f"\n## {BY_HAND}\n")
    assert first < second
    # #1854 adds the procedure in the application before both; until then the page names two.
    who = _section("Who this page is for")
    assert who.index("(#deposit-on-zenodo-with-the-command-line)") < who.index("(#deposit-by-hand)")


def test_the_package_commands_run_on_the_tutorial_project(tmp_path, monkeypatch, capsys) -> None:
    for module in ("numpy", "scipy", "skimage", "h5py", "tifffile"):
        pytest.importorskip(module)
    from tether.cli import main  # noqa: PLC0415

    (tmp_path / MOVIE.name).write_bytes(MOVIE.read_bytes())
    monkeypatch.chdir(tmp_path)
    assert main(["extract", MOVIE.name, "-o", "tutorial.tether"]) == 0
    lines = _commands(_subsection("Write the package"))
    assert [shlex.split(line)[:2] for line in lines] == [["tether", "package"]] * 3, lines
    for line in lines:
        capsys.readouterr()
        assert main(shlex.split(line)[1:]) == 0, (line, capsys.readouterr())
    assert (tmp_path / "tutorial-package" / "manifest.json").is_file()


def test_the_deposit_commands_test_on_the_sandbox_before_they_publish() -> None:
    sandbox = _commands(_subsection("Test the deposit on the sandbox"))
    production = _commands(_subsection("Publish on Zenodo"))
    forms = [shlex.split(line)[1:3] for line in sandbox]
    assert forms == [["deposit", "draft"], ["deposit", "upload"], ["deposit", "publish"]]
    assert all("--sandbox" in shlex.split(line) for line in sandbox), sandbox
    assert not any("--sandbox" in shlex.split(line) for line in production), production
    assert [shlex.split(line)[2] for line in production] == ["draft", "upload", "publish", "status"]
    text = _text()
    assert text.index("tether deposit publish") == text.index(sandbox[-1])
    flat = " ".join(_section(COMMAND_LINE).split())
    assert "**A publication cannot be undone.** So make the whole deposit on the test site" in flat
    assert "**This cannot be undone.** Zenodo keeps the record and its files" in flat


def test_the_metadata_example_passes_the_check(tmp_path) -> None:
    from tether.deposit.metadata import check_metadata, read_metadata_file  # noqa: PLC0415

    (example,) = _fences(_subsection("Write the description of the record"), "json")
    path = tmp_path / "metadata.json"
    path.write_text(example, encoding="utf-8")
    record = read_metadata_file(path)
    check = check_metadata(record)
    assert check.ok, check.errors
    assert record.licence and record.access == "open"
    assert all(author.name.count(",") == 1 for author in record.authors)


def test_the_token_block_keeps_and_tests_the_token(monkeypatch, capsys) -> None:
    import getpass  # noqa: PLC0415

    from tether.cli import main  # noqa: PLC0415
    from tether.deposit import token_store  # noqa: PLC0415
    from tether.services import deposit  # noqa: PLC0415

    class Memory:
        def __init__(self) -> None:
            self.entries: dict[tuple[str, str], str] = {}

        def set_password(self, service: str, username: str, password: str) -> None:
            self.entries[(service, username)] = password

    memory = Memory()
    token = "-".join(("tether", "docs", "guide", "959"))
    monkeypatch.setattr(token_store, "_os_store", lambda: ("the test store", memory))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": f"  {token}\n")
    tested: list[str] = []

    class Client:
        def __init__(self, site: str) -> None:
            self.site = site

        def check_token(self) -> None:
            tested.append(self.site)

    monkeypatch.setattr(deposit, "_client", Client)
    (block,) = _fences(_subsection("Keep your Zenodo token"), "bash")
    for line in block.splitlines():
        assert main(line.split()[1:]) == 0, line
    shown = capsys.readouterr()
    assert "the test store" in shown.out and token not in shown.out + shown.err
    assert tested == ["sandbox"]
    assert memory.entries == {(token_store.SERVICES["sandbox"], token_store.ACCOUNT): token}
    for scope in ("`deposit:write`", "`deposit:actions`"):
        assert scope in _subsection("Keep your Zenodo token"), scope
