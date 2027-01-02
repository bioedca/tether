# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""**Help → Open sample data**: the tutorial movie that the installer ships (#665, NFR-PKG).

The installer puts the movie of the tutorial in ``<prefix>/sample``, so a computer with no
network has data that is known to work. This module finds it ([`bundled_sample`][]), copies it
into a folder of the user ([`place_sample`][]) and opens the copy on the extraction page of
Prepare, ready to extract ([`open_sample_data`][]). It starts no extraction.

The copy never goes into the installation folder and never replaces a file: when the folder
already holds the same movie, that one opens, and when it holds another file of that name, the
copy gets a number. A source checkout or a plain ``pip`` install has no ``<prefix>/sample``, so
there the window does not offer the action; the tutorial links the same file as a download.

The module imports Qt lazily: the installer's smoke check reads [`bundled_sample`][] and
[`SAMPLE_SHA256`][] with no display.
"""

from __future__ import annotations

import hashlib
import itertools
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from tether.services.updater import update_site

if TYPE_CHECKING:
    from collections.abc import Iterator
    from os import PathLike

__all__ = [
    "SAMPLE_DIR",
    "SAMPLE_FOLDER",
    "SAMPLE_NAME",
    "SAMPLE_SHA256",
    "SAMPLE_SIZE",
    "PlacedSample",
    "SampleDataError",
    "bundled_sample",
    "default_folder",
    "open_sample_data",
    "place_sample",
    "sample_question",
]

#: The folder of the movie, relative to the installation prefix (``packaging/construct.yaml``).
SAMPLE_DIR: Final = "sample"
#: The file name of the movie, the one of ``docs/tutorial/data/``.
SAMPLE_NAME: Final = "tutorial_movie.tif"
#: The SHA-256 of the movie: the documentation's copy and the installed copy both have it.
SAMPLE_SHA256: Final = "b8d709273cd14d8df6e4bf40776e4fc8d97bab89125c9dd0735211562af3c19f"
#: The size of the movie in bytes: a file of another size is not the movie.
SAMPLE_SIZE: Final = 157_674
#: The folder that the action proposes, in the user's documents folder.
SAMPLE_FOLDER: Final = "Tether sample"

#: What each message of the action starts with.
_FEATURE: Final = "Open sample data"


class SampleDataError(Exception):
    """The sample movie cannot be copied; the text says why and what to do."""


@dataclass(frozen=True)
class PlacedSample:
    """Where the user's copy of the sample movie is.

    Parameters
    ----------
    path : Path
        The movie in the user's folder.
    copied : bool
        ``False`` when the folder already held the same movie, so nothing was written.
    """

    path: Path
    copied: bool

    @property
    def renamed(self) -> bool:
        """Whether the copy has a number, because another file has the name of the movie."""
        return self.path.name != SAMPLE_NAME


def bundled_sample() -> Path | None:
    """Return the movie that the installer put on this computer, or ``None`` when it has none."""
    candidate = update_site().install_prefix / SAMPLE_DIR / SAMPLE_NAME
    return candidate if candidate.is_file() else None


def default_folder(documents: str | PathLike[str]) -> Path:
    """Return the folder that the action proposes: ``Tether sample`` in ``documents``."""
    return Path(documents) / SAMPLE_FOLDER


def _is_inside(folder: Path, prefix: Path) -> bool:
    """Whether ``folder``, which may not exist yet, is ``prefix`` or in it.

    The folders are compared as files on the disk, so a link or another case of the letters
    does not hide the installation folder.
    """
    return any(
        parent.exists() and os.path.samefile(parent, prefix) for parent in (folder, *folder.parents)
    )


def _candidates() -> Iterator[str]:
    """Yield the names that a copy may have: the movie's own, then the numbered ones."""
    yield SAMPLE_NAME
    name = Path(SAMPLE_NAME)
    for number in itertools.count(2):
        yield f"{name.stem} ({number}){name.suffix}"


def _holds(path: Path, data: bytes) -> bool:
    """Whether ``path`` is a file with exactly ``data``; one that cannot be read counts as no."""
    try:
        return path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data
    except OSError:
        return False


def _write_new(path: Path, data: bytes) -> bool:
    """Write ``data`` as the new file ``path``; return ``False`` when the name is taken."""
    try:
        stream = path.open("xb")
    except FileExistsError:
        return False
    try:
        with stream:  # its end writes what is still in the buffer, so it can fail too
            stream.write(data)
    except OSError:
        path.unlink(missing_ok=True)  # this call made it, and it is not whole
        raise
    return True


def place_sample(
    folder: str | PathLike[str], source: str | PathLike[str] | None = None
) -> PlacedSample:
    """Put the sample movie into ``folder``, which is made when it does not exist.

    No file is replaced. A file that already holds the same movie is used as it is.

    Parameters
    ----------
    folder : str or PathLike
        The folder of the user.
    source : str or PathLike, optional
        The movie in ``<prefix>/sample``; [`bundled_sample`][] by default.

    Returns
    -------
    PlacedSample
        The user's copy.

    Raises
    ------
    SampleDataError
        If this copy of Tether has no sample movie or a damaged one, if ``folder`` is in the
        installation folder, or if the system refuses the read or the write.
    """
    movie = bundled_sample() if source is None else Path(source)
    if movie is None:
        raise SampleDataError(
            "this copy of Tether has no sample movie. The tutorial has it as a download"
        )
    # The path is last, since a narrow status bar cuts the end of a line.
    next_step = f"Install Tether again, or download the movie from the tutorial ({movie})"
    try:
        data = movie.read_bytes()
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise SampleDataError(
            f"the sample movie of this installation cannot be read ({reason}). {next_step}"
        ) from exc
    if hashlib.sha256(data).hexdigest() != SAMPLE_SHA256:
        raise SampleDataError(f"the sample movie of this installation is damaged. {next_step}")
    target = Path(folder)
    try:
        target = target.expanduser().resolve()
        if _is_inside(target, movie.parent.parent):
            raise SampleDataError(
                f"{target} is in the installation folder of Tether. Choose another folder"
            )
        target.mkdir(parents=True, exist_ok=True)
        for name in _candidates():
            path = target / name
            if _holds(path, data):
                return PlacedSample(path, copied=False)
            if not os.path.lexists(path) and _write_new(path, data):
                return PlacedSample(path, copied=True)
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise SampleDataError(f"cannot use the folder {target} ({reason})") from exc
    raise AssertionError("unreachable: the names do not end")  # pragma: no cover


def sample_question(parent: Any, folder: Path) -> tuple[Any, Any, Any]:
    """Return the question box of the action, its **Copy and open** and **Another folder…**.

    The box names ``folder``. **Copy and open** is the default, since it replaces nothing.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle(_FEATURE)
    box.setIcon(QtWidgets.QMessageBox.Icon.Question)
    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)  # a folder name can hold any character
    box.setText("Copy the sample movie into this folder and open it?")
    box.setInformativeText(f"{folder}\n\nTether does not replace a file that is there.")
    role = QtWidgets.QMessageBox.ButtonRole
    copy = box.addButton("Copy and open", role.AcceptRole)
    other = box.addButton("Another folder…", role.ActionRole)
    cancel = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(copy)
    box.setEscapeButton(cancel)
    return box, copy, other


def _ask_folder(parent: Any, documents: Path) -> Path | None:  # pragma: no cover - modal dialogs
    """Ask where the copy goes; ``None`` when the user cancels."""
    from pyqtgraph.Qt import QtWidgets

    folder = default_folder(documents)
    box, copy, other = sample_question(parent, folder)
    box.exec()
    if box.clickedButton() is copy:
        return folder
    if box.clickedButton() is not other:
        return None
    chosen = QtWidgets.QFileDialog.getExistingDirectory(
        parent, "Folder for the sample movie", str(documents)
    )
    return Path(chosen) if chosen else None


def _already_there(documents: Path) -> Path | None:
    """Return the proposed folder when it holds the movie already, so nothing is to be asked.

    The window waits for this, so a file of another size, which can be large, is not read.
    """
    folder = default_folder(documents)
    movie = folder / SAMPLE_NAME
    try:
        if movie.stat().st_size != SAMPLE_SIZE:
            return None
        held = hashlib.sha256(movie.read_bytes()).hexdigest()
    except OSError:
        return None
    return folder if held == SAMPLE_SHA256 else None


def open_sample_data(shell: Any, folder: str | PathLike[str] | None = None) -> bool:
    """Copy the sample movie into a folder of the user and open it in Prepare.

    The movie is then chosen on the extraction page, for a new project, and nothing is
    extracted yet. The status bar says where the copy is, or why there is none.

    Parameters
    ----------
    shell : TetherShell
        The window.
    folder : str or PathLike, optional
        Stands in for the question to the user. Without it, the action asks for the folder,
        unless the proposed one already holds the movie.

    Returns
    -------
    bool
        Whether the movie opened.
    """
    from tether.gui.messages import Level
    from tether.gui.shell import PREPARE_SECTION

    if PREPARE_SECTION not in shell.sections.visible_ids:
        shell._status(f"{_FEATURE} unavailable: the Prepare section is not shown", Level.WARNING)
        return False
    if shell.extraction.busy:
        shell._status(
            f"{_FEATURE} unavailable: wait for the running preview or extraction", Level.WARNING
        )
        return False
    if folder is None:
        documents = shell.documents_folder
        folder = _already_there(documents) or _ask_folder(shell.window, documents)
    if folder is None:
        shell._status(f"{_FEATURE}: no folder chosen")
        return False
    try:
        placed = place_sample(folder)
    except SampleDataError as exc:
        shell._status(f"{_FEATURE} failed: {exc}.", Level.ERROR)
        return False
    shell.set_section(PREPARE_SECTION)
    page = shell.extraction
    page.show_view(0)
    # With a project open, the page would add the movie to it (#352).
    page.new_choice.setChecked(True)
    page.set_movie(placed.path)
    page.show_movie_choice()  # the page keeps its scroll position, so an old result can show
    if not placed.copied:
        what = f"opened {placed.path}, which was there already"
    elif placed.renamed:
        what = f"another {SAMPLE_NAME} is in that folder, so the copy is {placed.path}"
    else:
        what = f"copied to {placed.path}"
    shell._status(f"{_FEATURE}: {what}")
    return True
