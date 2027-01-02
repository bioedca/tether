# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""**Help → Open sample data** (#665): the movie the installer ships, its copy and the window.

The installer is not built here. A made-up installation folder stands in for it: the movie
of ``docs/tutorial/data/`` in ``<prefix>/sample``, where ``packaging/construct.yaml`` puts it.
``packaging/scripts/install_smoke.sh`` makes the same checks on an installer that was built.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from tether.gui import sample_data
from tether.gui.sample_data import SAMPLE_NAME, SampleDataError, place_sample

pytest.importorskip("h5py")

_ROOT = Path(__file__).resolve().parents[1]
MOVIE = _ROOT / "docs" / "tutorial" / "data" / "tutorial_movie.tif"
RECIPE = _ROOT / "packaging" / "construct.yaml"
SMOKE = _ROOT / "packaging" / "scripts" / "install_smoke.sh"

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


@pytest.fixture
def installed(tmp_path, monkeypatch) -> Path:
    """A made-up installation folder that holds the sample movie; this process runs from it."""
    prefix = tmp_path / "Tether app"
    env = prefix / "envs" / "tether"
    env.mkdir(parents=True)
    (prefix / "sample").mkdir()
    shutil.copyfile(MOVIE, prefix / "sample" / SAMPLE_NAME)
    monkeypatch.setattr(sys, "prefix", str(env))
    return prefix


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


# --- the movie that the installer ships -----------------------------------------------------


def test_the_checksum_and_the_size_are_the_ones_of_the_documentation_copy() -> None:
    digest = hashlib.sha256(MOVIE.read_bytes()).hexdigest()
    assert digest == sample_data.SAMPLE_SHA256
    assert MOVIE.stat().st_size == sample_data.SAMPLE_SIZE
    text = MOVIE.with_suffix(".txt").read_text(encoding="utf-8")
    assert digest in text and "GPL-3.0-or-later" in text and "make_tutorial_movie.py" in text


def test_the_recipe_puts_the_documentation_copy_where_the_application_looks() -> None:
    recipe = RECIPE.read_text(encoding="utf-8")
    extra = recipe.split("\nextra_files:", 1)[1].split("\nlicense_file:", 1)[0]
    # No selector after an entry: every platform gets both files.
    entries = dict(re.findall(r"^\s*- (\.\./\S+): (\S+)$", extra, flags=re.M))
    folder = sample_data.SAMPLE_DIR
    shipped = {(RECIPE.parent / src).resolve(): dest for src, dest in entries.items()}
    assert shipped == {
        MOVIE.resolve(): f"{folder}/{SAMPLE_NAME}",
        MOVIE.with_suffix(".txt").resolve(): f"{folder}/{Path(SAMPLE_NAME).stem}.txt",
    }


def test_the_install_smoke_checks_the_movie_on_every_platform() -> None:
    text = SMOKE.read_text(encoding="utf-8")
    calls = re.findall(r"^\s*check_sample_movie \"(.+)\"$", text, flags=re.M)
    assert calls == ["$prefix\\\\envs\\\\tether\\\\python.exe", "$prefix/envs/tether/bin/python"]


def test_the_check_of_the_install_smoke_passes_and_fails_as_it_must(installed, capsys) -> None:
    """Run the smoke's own Python line on the made-up installation, then on two bad ones."""
    text = SMOKE.read_text(encoding="utf-8")
    line = re.search(r"^check_sample_movie\(\) \{\n  \"\$1\" -c '(.+)' \\$", text, flags=re.M)
    code = compile(line.group(1), "install_smoke", "exec")
    movie = installed / "sample" / SAMPLE_NAME
    shutil.copyfile(MOVIE.with_suffix(".txt"), movie.with_suffix(".txt"))

    def run() -> None:
        argv, sys.argv = sys.argv, ["-c", str(MOVIE)]
        try:
            exec(code, {})
        finally:
            sys.argv = argv

    run()
    assert "sample movie OK" in capsys.readouterr().out
    movie.write_bytes(MOVIE.read_bytes()[:-1])
    with pytest.raises(AssertionError, match="not the one of the documentation"):
        run()
    movie.unlink()
    with pytest.raises(AssertionError, match="no bundled sample movie"):
        run()


def test_a_copy_that_no_installer_made_has_no_sample(tmp_path, monkeypatch) -> None:
    env = tmp_path / "envs" / "tether"
    env.mkdir(parents=True)
    monkeypatch.setattr(sys, "prefix", str(env))
    assert sample_data.bundled_sample() is None
    with pytest.raises(SampleDataError, match="no sample movie"):
        place_sample(tmp_path / "user")
    assert not (tmp_path / "user").exists()


# --- the copy -------------------------------------------------------------------------------


def test_the_copy_goes_into_a_new_folder_and_the_installation_stays_as_it_was(
    installed, tmp_path
) -> None:
    before = _tree(installed)
    folder = sample_data.default_folder(tmp_path / "Documents")
    placed = place_sample(folder)
    assert folder.name == "Tether sample"
    assert placed.path == folder.resolve() / SAMPLE_NAME
    assert (placed.copied, placed.renamed) == (True, False)
    assert _tree(folder) == {SAMPLE_NAME: MOVIE.read_bytes()}
    assert _tree(installed) == before


def test_the_same_movie_in_the_folder_is_used_and_not_written_again(installed, tmp_path) -> None:
    first = place_sample(tmp_path / "user")
    os.utime(first.path, ns=(1_000_000_000, 1_000_000_000))
    again = place_sample(tmp_path / "user")
    assert (again.path, again.copied) == (first.path, False)
    assert first.path.stat().st_mtime_ns == 1_000_000_000
    assert len(_tree(tmp_path / "user")) == 1


def test_another_file_of_the_same_name_is_kept_and_the_copy_gets_a_number(
    installed, tmp_path
) -> None:
    user = tmp_path / "user"
    user.mkdir()
    mine = b"x" * MOVIE.stat().st_size  # the same size, so only the bytes tell them apart
    (user / SAMPLE_NAME).write_bytes(mine)
    (user / "tutorial_movie (2).tif").mkdir()  # a folder has that name too
    placed = place_sample(user)
    assert placed.path.name == "tutorial_movie (3).tif"
    assert placed.copied and placed.renamed
    assert (user / SAMPLE_NAME).read_bytes() == mine
    assert placed.path.read_bytes() == MOVIE.read_bytes()
    # The next time, that numbered copy is the one that opens.
    again = place_sample(user)
    assert (again.path, again.copied) == (placed.path, False)


def test_a_file_made_meanwhile_is_not_replaced(installed, tmp_path, monkeypatch) -> None:
    """Another program makes the file between the look at the folder and the write."""
    user = tmp_path / "user"
    write = sample_data._write_new

    def raced(path: Path, data: bytes) -> bool:
        if path.name == SAMPLE_NAME:
            path.write_bytes(b"mine")
        return write(path, data)

    monkeypatch.setattr(sample_data, "_write_new", raced)
    placed = place_sample(user)
    assert (user / SAMPLE_NAME).read_bytes() == b"mine"
    assert placed.path.name == "tutorial_movie (2).tif"


def test_a_write_that_fails_leaves_no_part_of_the_movie(installed, tmp_path, monkeypatch) -> None:
    """The disk is full at the last bytes, so the close, which writes them again, fails too."""
    real = Path.open

    class FullDisk(io.FileIO):
        def write(self, data):
            if self.tell() > 0:
                raise OSError(28, "No space left on device")
            return super().write(bytes(data)[:100])

    def full_disk(self, mode="r", *args, **kwargs):
        if mode != "xb":
            return real(self, mode, *args, **kwargs)
        # The movie fits into the buffer, so its bytes go to the disk with the flush.
        return io.BufferedWriter(FullDisk(self, "xb"), buffer_size=1 << 20)

    monkeypatch.setattr(Path, "open", full_disk)
    user = tmp_path / "user"
    with pytest.raises(SampleDataError, match="No space left on device"):
        place_sample(user)
    assert list(user.iterdir()) == []
    # With room again, the copy has the movie's own name.
    monkeypatch.undo()
    assert place_sample(user, installed / "sample" / SAMPLE_NAME).path.name == SAMPLE_NAME


@pytest.mark.parametrize("inside", ["", "sample", "envs/tether/new/folder"])
def test_nothing_is_written_into_the_installation_folder(installed, inside) -> None:
    before = _tree(installed)
    with pytest.raises(SampleDataError, match="installation folder"):
        place_sample(installed / inside)
    assert _tree(installed) == before
    assert not (installed / "envs" / "tether" / "new").exists()


def test_a_link_into_the_installation_folder_is_refused_too(installed, tmp_path) -> None:
    link = tmp_path / "link"
    try:
        link.symlink_to(installed, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot make a link")
    with pytest.raises(SampleDataError, match="installation folder"):
        place_sample(link / "user")


_NEXT_STEP = "Install Tether again, or download the movie from the tutorial"


def test_a_damaged_movie_is_not_copied(installed, tmp_path) -> None:
    movie = installed / "sample" / SAMPLE_NAME
    movie.write_bytes(b"damaged")
    with pytest.raises(SampleDataError) as caught:
        place_sample(tmp_path / "user")
    # The path is last: a narrow status bar cuts the end of a line.
    assert str(caught.value) == (
        f"the sample movie of this installation is damaged. {_NEXT_STEP} ({movie})"
    )
    assert not (tmp_path / "user").exists()


def test_a_movie_that_cannot_be_read_is_not_blamed_on_the_folder(
    installed, tmp_path, monkeypatch
) -> None:
    movie = installed / "sample" / SAMPLE_NAME

    def refused(self):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "read_bytes", refused)
    with pytest.raises(SampleDataError) as caught:
        place_sample(tmp_path / "user")
    assert str(caught.value) == (
        "the sample movie of this installation cannot be read (Permission denied). "
        f"{_NEXT_STEP} ({movie})"
    )
    assert not (tmp_path / "user").exists()


def test_a_folder_that_cannot_be_made_gives_the_reason(installed, tmp_path) -> None:
    (tmp_path / "file").write_text("not a folder", encoding="utf-8")
    with pytest.raises(SampleDataError, match="cannot use the folder"):
        place_sample(tmp_path / "file")
    assert (tmp_path / "file").read_text(encoding="utf-8") == "not a folder"


# --- the window -----------------------------------------------------------------------------


@pytest.fixture
def make_shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    made = []

    def make():
        made.append(TetherShell())
        qtbot.addWidget(made[-1].window)
        return made[-1]

    yield make
    for shell in made:
        shell.close()


def _help_action(shell):
    found = [
        a for a in shell.help_menu.actions() if a.text().replace("&", "") == "Open sample data"
    ]
    return found[0] if found else None


@pytest.mark.gui
@_needs_qt
def test_the_window_offers_the_action_only_where_there_is_a_sample(
    installed, make_shell, monkeypatch, tmp_path
) -> None:
    with_sample = make_shell()
    assert _help_action(with_sample) is not None
    assert with_sample.start_page.sample_button is not None
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    without = make_shell()
    assert _help_action(without) is None
    assert without.start_page.sample_button is None


@pytest.mark.gui
@_needs_qt
def test_help_open_sample_data_ends_with_the_movie_ready_to_extract(
    installed, make_shell, tmp_path, monkeypatch, qtbot
) -> None:
    before = _tree(installed)
    folder = tmp_path / "Documents" / "Tether sample"
    asked = []
    monkeypatch.setattr(sample_data, "_ask_folder", lambda _w, docs: asked.append(docs) or folder)
    monkeypatch.setattr("tether.gui.shell._documents_folder", lambda: tmp_path / "Documents")
    shell = make_shell()
    _help_action(shell).trigger()

    movie = folder.resolve() / SAMPLE_NAME
    page = shell.extraction
    assert asked == [tmp_path / "Documents"]
    assert shell.section == "prepare"
    assert page.views.currentIndex() == 0
    assert page.new_choice.isChecked()
    assert shell.status_message == f"Open sample data: copied to {movie}"
    qtbot.waitUntil(lambda: not page.summary_busy, timeout=30_000)
    assert page.summary_label.text().startswith("tutorial_movie.tif: 24 frames, 80 × 40 px")
    # It extracts nothing by itself: the movie is the one new file.
    assert not page.busy
    assert _tree(folder) == {SAMPLE_NAME: MOVIE.read_bytes()}
    assert _tree(installed) == before

    # The start page's entry is the same action. The movie is there now, so it does not ask.
    shell.set_section("curate")
    shell.start_page.sample_button.click()
    assert len(asked) == 1
    assert shell.section == "prepare"
    assert shell.status_message == f"Open sample data: opened {movie}, which was there already"


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("difference", [-1, 0, 1])
def test_another_movie_of_that_name_is_read_before_the_question_only_at_the_same_size(
    installed, make_shell, tmp_path, monkeypatch, difference
) -> None:
    """A large movie of the user would hold up the window while its bytes are read (#2642)."""
    folder = tmp_path / "Documents" / "Tether sample"
    folder.mkdir(parents=True)
    mine = folder / SAMPLE_NAME
    mine.write_bytes(b"x" * (MOVIE.stat().st_size + difference))
    read, at_question = [], []

    def watched(name):
        real = getattr(Path, name)

        def call(self, *args, **kwargs):
            read.append(self)
            return real(self, *args, **kwargs)

        return call

    monkeypatch.setattr("tether.gui.shell._documents_folder", lambda: tmp_path / "Documents")
    monkeypatch.setattr(sample_data, "_ask_folder", lambda *_args: at_question.append(mine in read))
    shell = make_shell()
    with monkeypatch.context() as patched:
        for name in ("open", "read_bytes"):
            patched.setattr(Path, name, watched(name))
        assert shell.open_sample_data() is False
    # One question, and by then the file was read only if its size could not tell it apart.
    assert at_question == [difference == 0]


@pytest.mark.gui
@_needs_qt
def test_the_movie_and_the_project_choice_are_in_view_on_a_scrolled_page(
    installed, make_shell, tmp_path, qapp
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    shell = make_shell()
    page = shell.extraction
    page.widget.resize(900, 500)
    page.widget.grab()  # lays the page out with no window on the screen
    [scroll] = [
        area
        for area in page.widget.findChildren(QtWidgets.QScrollArea)
        if area.parent() is page.widget
    ]

    def in_view(widget) -> bool:
        corner = widget.mapTo(scroll.viewport(), QtCore.QPoint(0, 0))
        return scroll.viewport().rect().contains(QtCore.QRect(corner, widget.size()))

    chooser = next(
        field
        for field in page.widget.findChildren(QtWidgets.QLineEdit)
        if field.accessibleName() == "Movie file"
    )
    bar = scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert not in_view(chooser)
    assert not in_view(page.new_choice)

    assert shell.open_sample_data(tmp_path / "user") is True
    assert in_view(chooser)
    assert in_view(page.new_choice)


@pytest.mark.gui
@_needs_qt
def test_each_refusal_says_why_and_changes_nothing(
    installed, make_shell, tmp_path, monkeypatch
) -> None:
    from tether.gui.messages import Level

    shell = make_shell()
    monkeypatch.setattr("tether.gui.shell._documents_folder", lambda: tmp_path / "Documents")
    monkeypatch.setattr(sample_data, "_ask_folder", lambda *_args: None)
    assert shell.open_sample_data() is False
    assert shell.status_message == "Open sample data: no folder chosen"

    assert shell.open_sample_data(installed / "user") is False
    assert shell.messages.sticky.level is Level.ERROR
    assert "is in the installation folder of Tether" in shell.messages.sticky.text
    assert shell.section == "curate"

    with monkeypatch.context() as patched:
        patched.setattr(type(shell.extraction), "busy", property(lambda _self: True))
        assert shell.open_sample_data(tmp_path / "user") is False
    assert "wait for the running preview or extraction" in shell.messages.sticky.text
    assert not (tmp_path / "user").exists()


@pytest.mark.gui
@_needs_qt
def test_a_numbered_copy_is_named_in_the_status_bar(installed, make_shell, tmp_path) -> None:
    user = tmp_path / "user"
    user.mkdir()
    (user / SAMPLE_NAME).write_bytes(b"mine")
    shell = make_shell()
    assert shell.open_sample_data(user) is True
    copy = user.resolve() / "tutorial_movie (2).tif"
    assert shell.status_message == (
        f"Open sample data: another {SAMPLE_NAME} is in that folder, so the copy is {copy}"
    )


@pytest.mark.gui
@_needs_qt
def test_the_question_names_the_folder_and_copies_by_default(qapp, qtbot, tmp_path) -> None:
    from pyqtgraph.Qt import QtCore

    box, copy, other = sample_data.sample_question(None, tmp_path / "<b>Tether sample</b>")
    qtbot.addWidget(box)
    assert str(tmp_path / "<b>Tether sample</b>") in box.informativeText()
    assert box.textFormat() == QtCore.Qt.TextFormat.PlainText
    assert box.defaultButton() is copy
    assert (copy.text(), other.text()) == ("Copy and open", "Another folder…")
    assert box.escapeButton() is not None and box.escapeButton() not in (copy, other)
