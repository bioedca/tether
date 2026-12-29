# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
r"""What the application remembers between launches on this computer (#628, ADR-0122).

The desktop application keeps twelve things from one session to the next:

* **Recent projects** — the last ten projects opened, newest first, for
  **File → Open recent**.
* **Resume** — per project, the ``molecule_key`` that was selected when the project was last
  closed, so that reopening it selects that molecule again.
* **Layout** — the window geometry and the dock positions, as Qt's own opaque
  ``saveGeometry``/``saveState`` bytes.
* **Curator name** — the name written into new labels. Unset means the operating-system
  user name, which [`default_labeler`][tether.project.labels.default_labeler] writes, as
  before.
* **Reopen at launch** — whether a launch with no project named opens the newest recent
  project, in the section of its next step (#1159). Unset means on.
* **Movie locations** — where a project's movie was found again on this computer
  (**Locate movie…**, #638), by the movie's SHA-256 checksum, so the project file itself is
  never rewritten to point at it.
* **Theme** — the **View → Theme** mode: ``system``, ``light``, ``dark`` or the name of a
  palette theme (#1923, #1936). Unset means ``system``.
* **Advance after accept or reject** — whether a stored accept or reject selects the next
  listed molecule (#631, #1923). Unset means on.
* **Detail level** — how much detail the window shows, ``simple`` or ``expert`` (#1923).
  Unset means ``simple``. Each page that follows it has its own issue.
* **Sidecar interpreter** — the Python of the sidecar environment, chosen with **Locate…**
  in the **Idealize project** dialog (#1971). Unset means the usual search: the environment
  variable, then the installer's ``envs/sidecar`` folder.
* **Save folders** — the default work folder set in Preferences, and the folder last chosen in
  the save dialog of each kind of file, so that a save dialog starts there and not in the
  folder of a raw movie ([`DialogFolders`][], #1945).
* **Molecule table columns** — the columns that the molecule table shows, and the widths of
  its columns ([`molecule_columns`][], #1928). Unset means the default columns and widths.

**The Preferences window.** [`PreferencesDialog`][] (**Edit → Preferences…**) shows the
curator name, reopen at launch, theme, advance after accept or reject and detail level, with the
trace colors and the update-check answer of ``settings.json``, and changes each through the
shell's own setter. A small picture under the theme chooser shows the theme that the list
points at, before it is chosen (#1936). Its **Show first-use hints again** button turns the
hints back on (#1938). [`DetailLevel`][] holds the session's detail level and emits one
``changed`` signal per change, so a page can follow it with no restart. Both are Qt
classes, built on first use: importing this module still loads no Qt.

**Not in the project file.** None of it is written into a ``.tether``: it describes this
computer and this user, not the data. A project shared with a collaborator carries none of it.

**Not in ``settings.json``.** ADR-0095 keeps the update-check consent file to its one
answer, with no path and no user name in it, so that it can never grow into a preferences
framework. This module writes a second file, ``preferences.json``, in the **same per-user
folder** as [`settings_path`][tether.gui.app_settings.settings_path]:

============  ==========================================================================
Windows       ``%LOCALAPPDATA%\MondragonLab\Tether\preferences.json``
macOS         ``~/Library/Application Support/MondragonLab/Tether/preferences.json``
Linux         ``$XDG_CONFIG_HOME/tether/preferences.json`` (``~/.config/tether/`` by default)
============  ==========================================================================

The environment variable ``TETHER_PREFERENCES_FILE``, when it holds an absolute path, names
another file instead. The test suite uses it so that no test touches the real folder; a lab
that runs Tether from a shared account can use it to give each person their own file.

**The format.** One JSON object: ``schema`` (the integer 1), ``recent_projects`` (a list of
absolute paths), ``resume`` (an object from a project identity to a ``molecule_key``),
``layout`` (an object with base64 ``geometry`` and ``state``, the
``section_hidden`` and ``docks`` names, ``side_widths``, an object from a section id
to an object from a side to an integer width in pixels, and ``dock_heights``, an object
from a section id to an object from the name of a dock to an integer height in pixels),
``curator_name`` (a string),
``reopen_last_project`` (a boolean), ``theme`` (one of [`THEME_MODES`][]),
``advance_after_curation`` (a boolean), ``detail_level`` (``simple`` or ``expert``),
``movie_locations`` (an object from a lower-case SHA-256 to an object with an
absolute ``path``, an integer ``file_size`` and a number ``mtime``), ``sidecar_python``
(an absolute path), ``work_folder`` (an absolute path), ``last_folders`` (an object
from a kind of file of [`FOLDER_KINDS`][] to an absolute folder) and ``molecule_columns``
(an object with ``shown``, a list of column keys in table order, and ``widths``, an object
from a column key to an integer from 1 to 4000, the [`MOLECULE_COLUMN_MAX_WIDTH`][], in
pixels; a width not in that form is left out). Each key is checked on its own when read: a
key that is missing or not in that form reads as its default, and the other keys still read.
A file that is not a JSON object of this ``schema`` reads as empty. Reading never raises,
never creates a file and never creates a folder.

**One writer.** Every change goes through ``_update``: read the file, change one key, and
replace the file atomically (a temporary file in the same folder, ``fsync``,
``os.replace``), as [`record_update_consent`][tether.gui.app_settings.record_update_consent]
does. The read and the replace happen under an operating-system lock on an empty file beside
it, ``preferences.json.lock`` (#1171), so two Tether windows that write at the same moment
take turns and neither change is lost. The lock belongs to the open file handle, so the
operating system drops it when an instance exits or crashes; the file it leaves behind blocks
nothing. A write that cannot take the lock within a few seconds fails with `OSError`, like any
other failed write. Reading takes no lock. A key this version does not know is kept, so a
newer version's keys survive a session of this one. A JSON object of another ``schema``, or a
file too large to read, is never replaced: a write refuses with `OSError` and leaves it as it
was.

**The calibration band** (#1958). ``calibration_band`` (a boolean) holds whether the trace
panel shows the calibration window's band ([`calibration_band_shown`][]); unset, or a value
that is not a boolean, reads as shown.

**The trace panel's view options** (#1960). ``trace_hidden_parts`` (a list of names) holds the
optional parts of the trace panel that **View options** hides ([`hidden_trace_parts`][]);
unset, or a value that is not a list of names, reads as nothing hidden. This module does not
know the names: the trace panel ignores one it does not know.

**The first-use hints** (#1938). ``hints_shown`` (a list of section ids) holds the sections
whose first-use hint has shown on this computer ([`hints_shown`][]), so each hint shows once.
[`reset_hints`][] forgets the list, and every hint shows again. A value that is not a list of
strings reads as empty.

**A project's identity** is its resolved absolute path, case-folded on Windows
([`project_identity`][]). The ``.tether`` format has no identifier of its own, and the
inode changes when a project is rewritten, so a path is the stable key that exists. A
project that is moved or renamed opens at its first molecule.

The module imports only the standard library at import time: no Qt, NumPy or HDF5.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import errno
import getpass
import json
import math
import os
import stat
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, NamedTuple

__all__ = [
    "CURATOR_NAME_MAX_LENGTH",
    "DEFAULT_DETAIL_LEVEL",
    "DETAIL_LEVELS",
    "DIALOG_OBJECT_NAME",
    "FOLDER_KINDS",
    "MOLECULE_COLUMN_MAX_WIDTH",
    "PREFERENCES_ENV",
    "PREFERENCES_FILENAME",
    "PREFERENCES_SCHEMA",
    "RECENT_PROJECTS_LIMIT",
    "MOVIE_LOCATIONS_LIMIT",
    "RESUME_LIMIT",
    "StoredColumns",
    "StoredLayout",
    "DialogFolders",
    "StoredMovieLocation",
    "THEME_MODES",
    "DetailLevel",
    "PreferencesDialog",
    "add_recent_project",
    "advance_after_curation",
    "calibration_band_shown",
    "clear_layout",
    "curator_name",
    "detail_level",
    "documents_folder",
    "effective_curator_name",
    "hidden_trace_parts",
    "hints_shown",
    "is_usable_folder",
    "last_folder",
    "login_name",
    "molecule_columns",
    "movie_location",
    "preferences_path",
    "project_identity",
    "recent_projects",
    "record_hint_shown",
    "record_last_folder",
    "record_layout",
    "record_molecule_columns",
    "record_movie_location",
    "record_resume",
    "remove_recent_project",
    "reopen_last_project",
    "reset_hints",
    "resume_molecule",
    "set_advance_after_curation",
    "set_calibration_band_shown",
    "set_hidden_trace_parts",
    "set_curator_name",
    "set_detail_level",
    "set_reopen_last_project",
    "set_sidecar_python",
    "set_theme_mode",
    "set_work_folder",
    "sidecar_python",
    "stored_layout",
    "theme_mode",
    "validate_curator_name",
    "work_folder",
]

PREFERENCES_FILENAME = "preferences.json"
"""The name of the per-user preferences file, beside ``settings.json``."""

PREFERENCES_ENV = "TETHER_PREFERENCES_FILE"
"""An environment variable that, holding an absolute path, names another preferences file."""

PREFERENCES_SCHEMA = 1
"""The ``schema`` value this version writes and reads."""

RECENT_PROJECTS_LIMIT = 10
"""How many projects **File → Open recent** lists."""

RESUME_LIMIT = 50
"""How many projects keep a resume position; the least recently closed one is dropped first."""

MOVIE_LOCATIONS_LIMIT = 200
"""How many movie locations are kept; the least recently located one is dropped first."""

CURATOR_NAME_MAX_LENGTH = 100
"""The longest curator name accepted, in characters."""

THEME_MODES = (
    "system",
    "light",
    "dark",
    "catppuccin-latte",
    "everforest-light",
    "rose-pine-dawn",
    "gruvbox-dark",
    "kanagawa-wave",
    "tokyo-night",
)
"""The **View → Theme** modes ``theme`` may hold: ``tether.gui.theme.MODES`` (a test keeps the
two equal). Named here so this module imports nothing from the GUI at import time."""

DETAIL_LEVELS = ("simple", "expert")
"""The detail levels: **Simple** for the bench, **Expert** for every option and identifier."""

DEFAULT_DETAIL_LEVEL = "simple"
"""The detail level when none is stored."""

DIALOG_OBJECT_NAME = "tetherPreferences"
"""The ``objectName`` of the Preferences window."""

# U+200C ZERO WIDTH NON-JOINER and U+200D ZERO WIDTH JOINER: format characters (Cf) that
# Persian, Hindi and other scripts use inside ordinary names (#1196).
_NAME_JOINERS = frozenset("\u200c\u200d")
_DROP_JOINERS = dict.fromkeys(map(ord, _NAME_JOINERS))

_RECENT = "recent_projects"
_RESUME = "resume"
_LAYOUT = "layout"
_CURATOR = "curator_name"
_REOPEN = "reopen_last_project"
_MOVIES = "movie_locations"
_THEME = "theme"
_ADVANCE = "advance_after_curation"
_DETAIL = "detail_level"
_SIDECAR = "sidecar_python"
_CALIBRATION_BAND = "calibration_band"
_TRACE_HIDDEN_PARTS = "trace_hidden_parts"
# A stored part name longer than this, or more names than this, is not one this module wrote.
_TRACE_PART_MAX_LENGTH = 64
_TRACE_PARTS_MAX = 32
_HINTS = "hints_shown"
_SHA256_HEX = frozenset("0123456789abcdef")

# The file holds up to RESUME_LIMIT paths plus Qt's layout bytes; anything far larger is
# not a file this module wrote, and reads as empty rather than being parsed.
_MAX_BYTES = 256 * 1024

# How long a write waits for another instance's write to finish (#1171). A write holds the
# lock for one small read and one small replace, so a wait this long means a stuck holder.
_LOCK_TIMEOUT_S = 5.0
_LOCK_RETRY_S = 0.02


def preferences_path() -> Path:
    """Return the preferences file. The file and its folder may not exist."""
    override = os.environ.get(PREFERENCES_ENV, "")
    if override and Path(override).is_absolute():
        return Path(override)
    from tether.gui.app_settings import settings_path  # noqa: PLC0415 - stdlib-only module

    return settings_path().with_name(PREFERENCES_FILENAME)


def project_identity(project: str | os.PathLike[str]) -> str:
    """Return the key a project's resume position is stored under: its resolved path.

    Symbolic links are resolved, and on Windows the path is case-folded, so two spellings
    of one file give one key. The file need not exist.
    """
    return os.path.normcase(os.path.realpath(os.fspath(project)))


def validate_curator_name(name: object) -> str:
    """Return ``name`` stripped, or raise `ValueError` if it cannot be a curator name.

    A curator name is written into every new label (``labeler``), so it must be non-empty
    after stripping, at most [`CURATOR_NAME_MAX_LENGTH`][] characters, and free of anything
    that would make a label column unreadable or misleading later. Refused are every
    character in Unicode category ``C`` — control characters (``Cc``, NUL and the line feed
    included), format characters (``Cf``), surrogates (``Cs``), private-use (``Co``) and
    unassigned (``Cn``) code points — and the line and paragraph separators U+2028 and U+2029
    (categories ``Zl`` and ``Zp``).

    The one exception is U+200C ZERO WIDTH NON-JOINER and U+200D ZERO WIDTH JOINER: Persian,
    Hindi and other scripts need them inside ordinary names, so they are accepted, though a
    name made of nothing else is refused as empty. Every other format character stays
    refused, the bidirectional controls U+202A to U+202E and U+2066 to U+2069 among them,
    because they reorder the text shown around them and so can make a label read as a
    different curator than the one stored.
    """
    if not isinstance(name, str):
        raise ValueError(f"a curator name must be text, not {type(name).__name__}")
    stripped = name.strip()
    if not stripped.translate(_DROP_JOINERS).strip():
        raise ValueError("a curator name must not be empty")
    if len(stripped) > CURATOR_NAME_MAX_LENGTH:
        raise ValueError(f"a curator name must be at most {CURATOR_NAME_MAX_LENGTH} characters")
    # U+2028 and U+2029 are line breaks too, in categories Zl and Zp rather than C.
    if any(
        ch not in _NAME_JOINERS and (unicodedata.category(ch)[0] == "C" or ch in "\u2028\u2029")
        for ch in stripped
    ):
        raise ValueError("a curator name must not contain control characters")
    return stripped


def _resolve(preferences_file: Path | None) -> Path:
    return preferences_file if preferences_file is not None else preferences_path()


def _load(path: Path) -> dict[str, Any] | None:
    """Return the file's JSON object whatever its ``schema``, or ``None`` if it has none."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(_MAX_BYTES + 1)
    except OSError:
        return None
    if len(raw) > _MAX_BYTES:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _ours(data: dict[str, Any]) -> bool:
    schema = data.get("schema")
    # An exact int: JSON true and 1.0 compare equal to 1 but are not what this module writes.
    return type(schema) is int and schema == PREFERENCES_SCHEMA


def _read(path: Path) -> dict[str, Any]:
    """Return the stored object, or ``{}`` for anything this module did not write."""
    data = _load(path)
    return data if data is not None and _ours(data) else {}


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # No sort_keys: the order of ``resume`` is its recency, oldest first, and is what
    # record_resume trims by (#628).
    payload = (json.dumps({**data, "schema": PREFERENCES_SCHEMA}, indent=2) + "\n").encode("utf-8")
    # A file the reader would discard as oversized must never replace a good one.
    if len(payload) > _MAX_BYTES:
        raise OSError(f"preferences would exceed {_MAX_BYTES} bytes; the file was left as it was")
    fd, tmp_name = tempfile.mkstemp(prefix=".preferences-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _lock_path(path: Path) -> Path:
    """Return the file whose operating-system lock serializes writes to ``path``."""
    return path.with_name(path.name + ".lock")


def _try_lock(fd: int) -> bool:
    """Take the exclusive lock on ``fd`` without waiting; ``False`` if another holder has it."""
    try:
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415 - Windows only

            # One byte from the start; the region may lie past the end of the empty file.
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # noqa: PLC0415 - POSIX only

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if os.name == "nt" or exc.errno in {errno.EACCES, errno.EAGAIN}:
            return False
        raise
    return True


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Hold the cross-process lock that serializes writes to ``path`` (#1171).

    The lock file must be a regular file. On macOS and Linux it is also opened without following
    a symbolic link and never blocks on open; Windows has no such flags. It is never deleted, so
    every instance locks the same file. The lock is released when the handle closes, which the
    operating system also does for an instance that exits or crashes.
    """
    lock = _lock_path(path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR
    if os.name != "nt":
        flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(lock, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "the preferences lock is not a regular file", str(lock))
        deadline = time.monotonic() + _LOCK_TIMEOUT_S
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"{path.name} is being written by another Tether window; it was left as it was"
                )
            time.sleep(_LOCK_RETRY_S)
        yield
    finally:
        # Closing the handle releases the lock on every platform.
        os.close(fd)


def _update(preferences_file: Path | None, mutate: Callable[[dict[str, Any]], None]) -> Path:
    """Apply ``mutate`` to the stored object and write it back atomically; return the file.

    The read and the replace hold the lock of ``_locked``, so an update from another instance
    is never overwritten by one that read the file before it was written.
    """
    path = _resolve(preferences_file)
    with _locked(path):
        _update_locked(path, mutate)
    return path


def _update_locked(path: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if size > _MAX_BYTES:
        # Too large to read, so it cannot be told from another version's file: keep it.
        raise OSError(
            f"{path.name} is larger than {_MAX_BYTES} bytes and was not read; it was left as it was"
        )
    data = _load(path)
    if data is None:
        # Missing, unreadable or not a JSON object: nothing in it can be kept.
        data = {}
    elif not _ours(data):
        # Another version's format: replacing it would drop every key that version wrote.
        raise OSError(
            f"{path.name} was written in another format (schema {data.get('schema')!r}); "
            "it was left as it was"
        )
    mutate(data)
    _write(path, data)


# --- recent projects -----------------------------------------------------------------


def _recent(data: dict[str, Any]) -> list[str]:
    value = data.get(_RECENT)
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in value:
        if isinstance(item, str) and Path(item).is_absolute() and item not in seen:
            seen.add(item)
            out.append(item)
    return out[:RECENT_PROJECTS_LIMIT]


def recent_projects(preferences_file: Path | None = None) -> list[Path]:
    """Return the recent projects, newest first. A listed file may no longer exist."""
    return [Path(item) for item in _recent(_read(_resolve(preferences_file)))]


def add_recent_project(
    project: str | os.PathLike[str], preferences_file: Path | None = None
) -> list[Path]:
    """Put ``project`` at the top of the recent projects and return the new list."""
    entry = os.path.abspath(os.fspath(project))
    key = project_identity(entry)
    result: list[str] = []

    def mutate(data: dict[str, Any]) -> None:
        kept = [item for item in _recent(data) if project_identity(item) != key]
        result[:] = [entry, *kept][:RECENT_PROJECTS_LIMIT]
        data[_RECENT] = result

    _update(preferences_file, mutate)
    return [Path(item) for item in result]


def remove_recent_project(
    project: str | os.PathLike[str], preferences_file: Path | None = None
) -> list[Path]:
    """Take ``project`` off the recent projects and return the new list."""
    key = project_identity(project)
    result: list[str] = []

    def mutate(data: dict[str, Any]) -> None:
        result[:] = [item for item in _recent(data) if project_identity(item) != key]
        data[_RECENT] = result

    _update(preferences_file, mutate)
    return [Path(item) for item in result]


# --- resume position ------------------------------------------------------------------


def _resume(data: dict[str, Any]) -> dict[str, str]:
    value = data.get(_RESUME)
    if not isinstance(value, dict):
        return {}
    return {k: v for k, v in value.items() if isinstance(k, str) and isinstance(v, str) and v}


def resume_molecule(
    project: str | os.PathLike[str], preferences_file: Path | None = None
) -> str | None:
    """Return the ``molecule_key`` selected when ``project`` was last closed here."""
    return _resume(_read(_resolve(preferences_file))).get(project_identity(project))


def record_resume(
    project: str | os.PathLike[str],
    molecule_key: str | None,
    preferences_file: Path | None = None,
) -> Path:
    """Store ``molecule_key`` as the resume position of ``project``; ``None`` forgets it.

    The most recently recorded project is kept last, and only the last [`RESUME_LIMIT`][]
    projects keep a position.
    """
    key = project_identity(project)

    def mutate(data: dict[str, Any]) -> None:
        positions = _resume(data)
        positions.pop(key, None)
        if molecule_key:
            positions[key] = molecule_key
        data[_RESUME] = dict(list(positions.items())[-RESUME_LIMIT:])

    return _update(preferences_file, mutate)


# --- layout ------------------------------------------------------------------------------


def _decode(value: object) -> bytes | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError):
        return None


class StoredLayout(NamedTuple):
    """The main window's layout as the last session left it."""

    geometry: bytes
    """``QMainWindow.saveGeometry()``: the window's size, position and screen."""
    state: bytes
    """``QMainWindow.saveState()``: where each dock is, and whether it shows."""
    section_hidden: tuple[str, ...]
    """The object names of docks hidden only because their section was not current.

    Qt's state cannot tell such a dock from one the user closed, and the shell (#341) hides
    every dock of a section that is not showing; these docks count as shown on restore.
    """
    docks: tuple[str, ...] = ()
    """The object names of every dock the state places, so a dock that no longer exists
    is found before Qt is given the state (#1933). Empty in a layout stored before it.
    """
    side_widths: dict[str, dict[str, int]] | None = None
    """The width of each side dock area, by section id and by side (#2289).

    Qt's state holds one width for each area, which the sections share. A section that is not
    here was never shown with its docks. ``None`` in a layout stored before it.
    """
    dock_heights: dict[str, dict[str, int]] = {}
    """The height of each dock that shared its side area, by section id and by object name.

    Qt gives other heights to docks built later than the restore of its state (#2145). Empty
    in a layout stored before it.
    """


def stored_layout(preferences_file: Path | None = None) -> StoredLayout | None:
    """Return the stored layout of the main window, or ``None`` when none is stored."""
    value = _read(_resolve(preferences_file)).get(_LAYOUT)
    if not isinstance(value, dict):
        return None
    geometry, state = _decode(value.get("geometry")), _decode(value.get("state"))
    if geometry is None or state is None:
        return None
    return StoredLayout(
        geometry,
        state,
        _names(value.get("section_hidden")),
        _names(value.get("docks")),
        _dock_sizes(value.get("side_widths")),
        _dock_sizes(value.get("dock_heights")) or {},
    )


#: The largest stored width or height, in pixels: the largest that Qt gives a widget.
_DOCK_MAX_SIZE = 16777215


def _dock_sizes(value: object) -> dict[str, dict[str, int]] | None:
    """Return the sizes of ``value`` from 1 to `_DOCK_MAX_SIZE`, or ``None`` for no object."""
    if not isinstance(value, dict):
        return None
    return {
        section: {
            name: size
            for name, size in sizes.items()
            if type(size) is int and 0 < size <= _DOCK_MAX_SIZE
        }
        for section, sizes in value.items()
        if isinstance(sizes, dict)
    }


def _names(value: object) -> tuple[str, ...]:
    return tuple(n for n in value if isinstance(n, str)) if isinstance(value, list) else ()


def record_layout(
    geometry: bytes,
    state: bytes,
    preferences_file: Path | None = None,
    *,
    section_hidden: Iterable[str] = (),
    docks: Iterable[str] = (),
    side_widths: Mapping[str, Mapping[str, int]] | None = None,
    dock_heights: Mapping[str, Mapping[str, int]] | None = None,
) -> Path:
    """Store the main window's ``saveGeometry`` and ``saveState`` bytes.

    ``section_hidden`` names the docks hidden only because their section was not current
    ([`StoredLayout.section_hidden`][]), ``docks`` every dock the state places
    ([`StoredLayout.docks`][]), ``side_widths`` the width of each side dock area in each
    section ([`StoredLayout.side_widths`][]), and ``dock_heights`` the height of each dock that
    shared its area ([`StoredLayout.dock_heights`][]).
    """
    encoded: dict[str, Any] = {
        "geometry": base64.b64encode(bytes(geometry)).decode("ascii"),
        "state": base64.b64encode(bytes(state)).decode("ascii"),
        "section_hidden": sorted({str(name) for name in section_hidden}),
        "docks": sorted({str(name) for name in docks}),
    }
    if side_widths is not None:
        encoded["side_widths"] = {section: dict(sides) for section, sides in side_widths.items()}
    if dock_heights is not None:
        encoded["dock_heights"] = {section: dict(docks) for section, docks in dock_heights.items()}

    def mutate(data: dict[str, Any]) -> None:
        data[_LAYOUT] = encoded

    return _update(preferences_file, mutate)


def clear_layout(preferences_file: Path | None = None) -> Path:
    """Forget the stored layout, so the next launch uses the default one."""

    def mutate(data: dict[str, Any]) -> None:
        data.pop(_LAYOUT, None)

    return _update(preferences_file, mutate)


# --- the columns of the molecule table (#1928) ---------------------------------------

#: The key of the molecule table's columns: an object with ``shown`` (the column names the
#: user shows, in table order) and ``widths`` (an object from a column name to its width in
#: pixels). It is checked on its own when read, like every other key.
_MOLECULE_COLUMNS = "molecule_columns"

#: The widest column the file keeps, in pixels: a larger stored width reads as no width.
MOLECULE_COLUMN_MAX_WIDTH = 4000


class StoredColumns(NamedTuple):
    """The molecule table's columns as the user left them (#1928).

    ``shown`` names the columns shown, in table order; ``widths`` maps a column name to its
    width in pixels. A name this version does not know is kept as read, and the molecule
    table ignores it.
    """

    shown: tuple[str, ...]
    widths: dict[str, int]


def molecule_columns(preferences_file: Path | None = None) -> StoredColumns | None:
    """Return the stored columns of the molecule table, or ``None`` when none are stored.

    A ``shown`` that is not a list of names reads as ``None``; a width that is not a whole
    number from 1 to ``MOLECULE_COLUMN_MAX_WIDTH`` is left out.
    """
    value = _read(_resolve(preferences_file)).get(_MOLECULE_COLUMNS)
    if not isinstance(value, dict):
        return None
    shown = value.get("shown")
    if not isinstance(shown, list) or not all(isinstance(n, str) and n for n in shown):
        return None
    raw = value.get("widths")
    widths = {
        name: width
        for name, width in (raw.items() if isinstance(raw, dict) else ())
        if isinstance(name, str)
        and isinstance(width, int)
        and not isinstance(width, bool)
        and 0 < width <= MOLECULE_COLUMN_MAX_WIDTH
    }
    return StoredColumns(tuple(dict.fromkeys(shown)), widths)


def record_molecule_columns(
    shown: Iterable[str],
    widths: dict[str, int],
    preferences_file: Path | None = None,
) -> Path:
    """Store the shown columns of the molecule table, in table order, and their widths.

    Raises `ValueError` for an empty column name or a width outside 1 to
    ``MOLECULE_COLUMN_MAX_WIDTH``.
    """
    names = [str(name) for name in dict.fromkeys(shown)]
    if not all(names):
        raise ValueError("a molecule table column needs a name")
    sizes = {str(name): int(width) for name, width in widths.items()}
    if not all(0 < width <= MOLECULE_COLUMN_MAX_WIDTH for width in sizes.values()):
        raise ValueError(f"a molecule table column is 1 to {MOLECULE_COLUMN_MAX_WIDTH} pixels wide")
    value = {"shown": names, "widths": sizes}

    def mutate(data: dict[str, Any]) -> None:
        data[_MOLECULE_COLUMNS] = value

    return _update(preferences_file, mutate)


# --- curator name ----------------------------------------------------------------------


def curator_name(preferences_file: Path | None = None) -> str | None:
    """Return the stored curator name, or ``None`` when none (or no valid one) is set."""
    value = _read(_resolve(preferences_file)).get(_CURATOR)
    try:
        return validate_curator_name(value)
    except ValueError:
        return None


def login_name() -> str:
    """Return the operating-system login name, or ``"unknown"``, as the project defaults it.

    This is the name a label carries when no curator name is set: the project's own
    [`default_labeler`][tether.project.labels.default_labeler] writes it. It is read here
    only to *show* it, so the GUI does not import the project core for a display string.
    """
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 - an environment without a resolvable login
        return "unknown"
    return user or "unknown"


def effective_curator_name(preferences_file: Path | None = None) -> str:
    """Return the name new labels carry: the stored one, else the OS login name."""
    stored = curator_name(preferences_file)
    return stored if stored is not None else login_name()


def set_curator_name(name: str | None, preferences_file: Path | None = None) -> Path:
    """Store ``name`` as the curator name; ``None`` returns to the operating-system user name.

    Raises `ValueError` (and writes nothing) for a name [`validate_curator_name`][] refuses.
    """
    value = None if name is None else validate_curator_name(name)

    def mutate(data: dict[str, Any]) -> None:
        if value is None:
            data.pop(_CURATOR, None)
        else:
            data[_CURATOR] = value

    return _update(preferences_file, mutate)


# --- the calibration band of the trace panel (#1958) --------------------------------------


def calibration_band_shown(preferences_file: Path | None = None) -> bool:
    """Return whether the trace panel shows the calibration band; on unless turned off.

    A value that is not a boolean reads as the default, shown.
    """
    value = _read(_resolve(preferences_file)).get(_CALIBRATION_BAND)
    return value if isinstance(value, bool) else True


def set_calibration_band_shown(shown: bool, preferences_file: Path | None = None) -> Path:
    """Store whether the trace panel shows the calibration band (the **Calibration band** box)."""
    value = bool(shown)

    def mutate(data: dict[str, Any]) -> None:
        data[_CALIBRATION_BAND] = value

    return _update(preferences_file, mutate)


# --- the first-use hint of each section (#1938) ----------------------------------------


def hints_shown(preferences_file: Path | None = None) -> frozenset[str]:
    """Return the ids of the sections whose first-use hint has shown on this computer.

    A value that is not a list reads as empty, and an item that is not a string is skipped.
    """
    value = _read(_resolve(preferences_file)).get(_HINTS)
    if not isinstance(value, list):
        return frozenset()
    return frozenset(item for item in value if isinstance(item, str))


def record_hint_shown(section_id: str, preferences_file: Path | None = None) -> Path:
    """Add ``section_id`` to the sections whose first-use hint has shown."""
    section = str(section_id)

    def mutate(data: dict[str, Any]) -> None:
        current = data.get(_HINTS)
        kept = (
            [item for item in current if isinstance(item, str)] if isinstance(current, list) else []
        )
        if section not in kept:
            kept.append(section)
        data[_HINTS] = sorted(kept)

    return _update(preferences_file, mutate)


def reset_hints(preferences_file: Path | None = None) -> Path:
    """Forget which first-use hints have shown, so each one shows again."""

    def mutate(data: dict[str, Any]) -> None:
        data.pop(_HINTS, None)

    return _update(preferences_file, mutate)


# --- the view options of the trace panel (#1960) -----------------------------------------


def hidden_trace_parts(preferences_file: Path | None = None) -> frozenset[str]:
    """Return the names of the trace panel's parts that **View options** hides; none if unset.

    A value that is not a list of short names reads as the default, nothing hidden.
    """
    value = _read(_resolve(preferences_file)).get(_TRACE_HIDDEN_PARTS)
    if not isinstance(value, list) or len(value) > _TRACE_PARTS_MAX:
        return frozenset()
    if not all(_is_trace_part_name(name) for name in value):
        return frozenset()
    return frozenset(value)


def _is_trace_part_name(name: object) -> bool:
    return isinstance(name, str) and 0 < len(name) <= _TRACE_PART_MAX_LENGTH


def set_hidden_trace_parts(parts: Iterable[str], preferences_file: Path | None = None) -> Path:
    """Store the names of the trace panel's parts that **View options** hides.

    Raises `ValueError` (and writes nothing) for a name that is not a short, non-empty string.
    """
    given = list(parts)
    if len(given) > _TRACE_PARTS_MAX or not all(_is_trace_part_name(name) for name in given):
        raise ValueError(f"not a list of trace part names: {given!r}")
    names = sorted(set(given))

    def mutate(data: dict[str, Any]) -> None:
        data[_TRACE_HIDDEN_PARTS] = names

    return _update(preferences_file, mutate)


# --- reopen the last project at launch (#1159) -------------------------------------------


def reopen_last_project(preferences_file: Path | None = None) -> bool:
    """Return whether a launch reopens the newest recent project; on unless turned off.

    A value that is not a boolean reads as the default, on.
    """
    value = _read(_resolve(preferences_file)).get(_REOPEN)
    return value if isinstance(value, bool) else True


def set_reopen_last_project(on: bool, preferences_file: Path | None = None) -> Path:
    """Store whether a launch reopens the newest recent project."""
    value = bool(on)

    def mutate(data: dict[str, Any]) -> None:
        data[_REOPEN] = value

    return _update(preferences_file, mutate)


# --- theme, advance after curation and detail level (#1923) -------------------------------


def theme_mode(preferences_file: Path | None = None) -> str | None:
    """Return the stored **View → Theme** mode, or ``None`` when none (or no valid one) is set."""
    value = _read(_resolve(preferences_file)).get(_THEME)
    return value if value in THEME_MODES else None


def set_theme_mode(mode: str, preferences_file: Path | None = None) -> Path:
    """Store the **View → Theme** mode. Raises `ValueError` (and writes nothing) for another."""
    if mode not in THEME_MODES:
        raise ValueError(f"the theme must be one of {THEME_MODES}, not {mode!r}")

    def mutate(data: dict[str, Any]) -> None:
        data[_THEME] = mode

    return _update(preferences_file, mutate)


def advance_after_curation(preferences_file: Path | None = None) -> bool:
    """Return whether a stored accept or reject selects the next molecule; on unless turned off.

    A value that is not a boolean reads as the default, on.
    """
    value = _read(_resolve(preferences_file)).get(_ADVANCE)
    return value if isinstance(value, bool) else True


def set_advance_after_curation(on: bool, preferences_file: Path | None = None) -> Path:
    """Store whether a stored accept or reject selects the next listed molecule."""
    value = bool(on)

    def mutate(data: dict[str, Any]) -> None:
        data[_ADVANCE] = value

    return _update(preferences_file, mutate)


def detail_level(preferences_file: Path | None = None) -> str:
    """Return the stored detail level, ``simple`` or ``expert``; any other value reads as simple."""
    value = _read(_resolve(preferences_file)).get(_DETAIL)
    return value if value in DETAIL_LEVELS else DEFAULT_DETAIL_LEVEL


def set_detail_level(level: str, preferences_file: Path | None = None) -> Path:
    """Store the detail level. Raises `ValueError` (and writes nothing) for another value."""
    if level not in DETAIL_LEVELS:
        raise ValueError(f"the detail level must be one of {DETAIL_LEVELS}, not {level!r}")

    def mutate(data: dict[str, Any]) -> None:
        data[_DETAIL] = level

    return _update(preferences_file, mutate)


# --- movie locations (#638) ---------------------------------------------------------------


class StoredMovieLocation(NamedTuple):
    """Where a movie was found on this computer, and its file's size and modification time."""

    path: Path
    file_size: int
    mtime: float


def _sha256_key(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    key = value.lower()
    return key if len(key) == 64 and set(key) <= _SHA256_HEX else None


def _movie_locations(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    value = data.get(_MOVIES)
    if not isinstance(value, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, entry in value.items():
        if _sha256_key(key) != key or not isinstance(entry, dict):
            continue
        path, size, mtime = entry.get("path"), entry.get("file_size"), entry.get("mtime")
        if (
            isinstance(path, str)
            and Path(path).is_absolute()
            and type(size) is int
            and size >= 0
            and type(mtime) in (int, float)
        ):
            try:
                seconds = float(mtime)  # a JSON integer too large for a float overflows
            except OverflowError:
                continue
            if math.isfinite(seconds):
                out[key] = {"path": path, "file_size": size, "mtime": seconds}
    return out


def movie_location(sha256: str, preferences_file: Path | None = None) -> StoredMovieLocation | None:
    """Return where the movie whose checksum is ``sha256`` was last found here, or ``None``."""
    key = _sha256_key(sha256)
    if key is None:
        return None
    entry = _movie_locations(_read(_resolve(preferences_file))).get(key)
    if entry is None:
        return None
    return StoredMovieLocation(Path(entry["path"]), entry["file_size"], entry["mtime"])


def record_movie_location(
    sha256: str,
    path: str | os.PathLike[str],
    file_size: int,
    mtime: float,
    preferences_file: Path | None = None,
) -> Path:
    """Remember that the movie whose checksum is ``sha256`` is at ``path`` on this computer.

    ``file_size`` and ``mtime`` are the file's signature when its checksum matched. The most
    recently located movie is kept last, and only the last [`MOVIE_LOCATIONS_LIMIT`][] are
    kept. Raises `ValueError` for a value that is not a SHA-256 or a path that is not absolute.
    """
    key = _sha256_key(sha256)
    if key is None:
        raise ValueError("a movie location is stored under the movie's SHA-256 checksum")
    entry = os.fspath(path)
    if not Path(entry).is_absolute():
        raise ValueError("a movie location must be an absolute path")
    value = {"path": entry, "file_size": int(file_size), "mtime": float(mtime)}

    def mutate(data: dict[str, Any]) -> None:
        locations = _movie_locations(data)
        locations.pop(key, None)
        locations[key] = value
        data[_MOVIES] = dict(list(locations.items())[-MOVIE_LOCATIONS_LIMIT:])

    return _update(preferences_file, mutate)


# --- the detail level and the Preferences window (#1923) -----------------------------------
#
# Both are Qt classes, built on first use as tether.gui.update_notice builds its notice, so
# importing this module still loads no Qt.

_classes: dict[str, type] = {}

_TRACE_LABELS = (("safe", "Color-blind safe (default)"), ("classic", "Classic green and red"))
_DETAIL_LABELS = (("simple", "Simple"), ("expert", "Expert"))
_DETAIL_HELP = (
    "Simple shows the options and details most work needs. Expert shows every option, "
    "the full identifiers and the provenance."
)
_UPDATE_ACTION_NAME = "tetherUpdateCheckAction"  # tether.gui.update_notice.ACTION_OBJECT_NAME


def _make_detail_class() -> type:
    from pyqtgraph.Qt import QtCore

    class _DetailLevel(QtCore.QObject):
        """The session's detail level, ``simple`` or ``expert``, and its ``changed`` signal."""

        changed = QtCore.Signal(str)
        """Emitted once with the new level when the level changes, and never otherwise."""

        def __init__(self, level: str = DEFAULT_DETAIL_LEVEL, parent: Any | None = None) -> None:
            super().__init__(parent)
            if level not in DETAIL_LEVELS:
                raise ValueError(f"the detail level must be one of {DETAIL_LEVELS}, not {level!r}")
            self._level = level

        @property
        def level(self) -> str:
            """The current level: ``simple`` or ``expert``."""
            return self._level

        @property
        def expert(self) -> bool:
            """Whether the current level is ``expert``."""
            return self._level == "expert"

        def set_level(self, level: str) -> bool:
            """Make ``level`` current; emit ``changed`` and return ``True`` if it was not.

            Raises `ValueError` for a value that is not a detail level.
            """
            if level not in DETAIL_LEVELS:
                raise ValueError(f"the detail level must be one of {DETAIL_LEVELS}, not {level!r}")
            if level == self._level:
                return False
            self._level = level
            self.changed.emit(level)
            return True

    return _DetailLevel


def DetailLevel(level: str = DEFAULT_DETAIL_LEVEL, parent: Any | None = None) -> Any:  # noqa: N802 - a lazy class constructor
    """Return a ``QObject`` that holds the detail level and emits ``changed(str)`` on a change.

    The shell owns one ([`TetherShell.detail`][tether.gui.shell.TetherShell.detail]); a page
    reads ``level`` (or ``expert``) when it is built and connects ``changed`` to follow a
    change with no restart. Storing the level is the shell's part, not this object's.
    """
    cls = _classes.get("detail")
    if cls is None:
        cls = _classes["detail"] = _make_detail_class()
    return cls(level, parent)


def _make_dialog_class() -> type:  # noqa: C901 - one window, one builder
    from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

    from tether.gui import theme

    class _ThemeBox(QtWidgets.QComboBox):
        """The theme chooser: it also says when its list closes, chosen or not (#1936)."""

        list_closed = QtCore.Signal()

        def showPopup(self) -> None:  # noqa: N802 - Qt override
            # Esc hides the list without a call to hidePopup, so watch the list itself (#2146).
            self.view().window().installEventFilter(self)
            # After Esc, Qt opens the list again at the entry it pointed at last.
            self.view().setCurrentIndex(self.model().index(self.currentIndex(), self.modelColumn()))
            super().showPopup()

        def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 - Qt override
            if event.type() == QtCore.QEvent.Type.Hide and watched is self.view().window():
                self.list_closed.emit()
            return super().eventFilter(watched, event)

    def combo(name: str, items: tuple[tuple[str, str], ...], box: Any | None = None) -> Any:
        box = QtWidgets.QComboBox() if box is None else box
        box.setObjectName(name)
        for value, text in items:
            box.addItem(text, value)
        return box

    def select(box: Any, value: str) -> None:
        blocked = box.blockSignals(True)
        try:
            box.setCurrentIndex(max(0, box.findData(value)))
        finally:
            box.blockSignals(blocked)

    def check(box: Any, on: bool) -> None:
        blocked = box.blockSignals(True)
        try:
            box.setChecked(on)
        finally:
            box.blockSignals(blocked)

    class _PreferencesDialog(QtWidgets.QDialog):
        """**Edit → Preferences…**: every setting of the application in one window."""

        def __init__(self, shell: Any, parent: Any | None = None) -> None:
            super().__init__(parent if parent is not None else shell.window)
            self._shell = shell
            self.setObjectName(DIALOG_OBJECT_NAME)
            self.setWindowTitle("Preferences")
            self.setAccessibleName("Preferences")
            self.setModal(True)

            # Curator name: written into new labels; empty means the login name.
            self.curator = QtWidgets.QLineEdit()
            self.curator.setObjectName("preferences-curator-name")
            self.curator.setMaxLength(CURATOR_NAME_MAX_LENGTH)
            self.curator.setPlaceholderText(f"Your login name, {login_name()}")
            self.curator.setAccessibleName("Curator name")
            self.curator.setToolTip(
                "The name written into new labels. Leave it empty to use your login name."
            )
            self.curator.editingFinished.connect(self._commit_curator)
            self.curator_error = QtWidgets.QLabel()
            self.curator_error.setObjectName("preferences-curator-error")
            self.curator_error.setAccessibleName("Curator name error")
            self.curator_error.setWordWrap(True)
            self.curator_error.hide()
            # The window's size before it grew for that reason, and after (#2335).
            self._grown: tuple[Any, Any] | None = None

            self.reopen = QtWidgets.QCheckBox("Reopen the last project at start")
            self.reopen.setObjectName("preferences-reopen-last")
            self.reopen.setAccessibleName("Reopen the last project at start")
            self.reopen.toggled.connect(self._set_reopen)

            self.theme = combo("preferences-theme", theme.mode_labels(), _ThemeBox())
            self.theme.setAccessibleName("Theme")
            self.theme.currentIndexChanged.connect(
                lambda _i: self._shell.set_theme_mode(self.theme.currentData())
            )
            # The picture follows the entry the open list points at, and goes back to the
            # chosen theme when the list closes. The window changes only on a choice (#1936).
            self.theme_preview = QtWidgets.QLabel()
            self.theme_preview.setObjectName("preferences-theme-preview")
            self.theme_preview.setAccessibleName("Theme preview")
            self.theme_preview.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
            self.theme_preview.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed
            )
            self.theme.highlighted.connect(self._show_theme_preview)
            self.theme.list_closed.connect(self._show_theme_preview)
            # The list closes before a choice counts, and the choice is not always a change of
            # theme: System and Light are the same on a light desktop (#2409).
            self.theme.currentIndexChanged.connect(self._show_theme_preview)
            # The open list covers the space above and below its box, as wide as the box, so
            # the picture stands beside the box (#2146).
            theme_row = QtWidgets.QHBoxLayout()
            theme_row.addWidget(self.theme, 1, QtCore.Qt.AlignmentFlag.AlignTop)
            theme_row.addWidget(self.theme_preview)

            self.trace_colors = combo("preferences-trace-colors", _TRACE_LABELS)
            self.trace_colors.setAccessibleName("Trace colors")
            self.trace_colors.currentIndexChanged.connect(
                lambda _i: self._shell.set_trace_colors(self.trace_colors.currentData())
            )

            self.advance = QtWidgets.QCheckBox("Show the next trace after accept or reject")
            self.advance.setObjectName("preferences-advance")
            self.advance.setAccessibleName("Advance after accept or reject")
            self.advance.toggled.connect(self._shell.set_advance_after_curation)

            self.detail = combo("preferences-detail-level", _DETAIL_LABELS)
            self.detail.setAccessibleName("Detail level")
            self.detail.setToolTip(_DETAIL_HELP)
            self.detail.currentIndexChanged.connect(
                lambda _i: self._shell.set_detail_level(self.detail.currentData())
            )
            detail_help = QtWidgets.QLabel(_DETAIL_HELP)
            detail_help.setWordWrap(True)

            self.update_check = QtWidgets.QCheckBox("Check for new releases at startup")
            self.update_check.setObjectName("preferences-update-check")
            self.update_check.setAccessibleName("Check for new releases at startup")
            self.update_check.toggled.connect(self._set_update_check)

            # Where a save dialog starts with no project open and no folder remembered for its
            # kind of file (#1945); empty means the documents folder.
            self.work_folder = QtWidgets.QLineEdit()
            self.work_folder.setObjectName("preferences-work-folder")
            self.work_folder.setReadOnly(True)
            self.work_folder.setAccessibleName("Default work folder")
            self.work_folder.setToolTip(
                "Where Extract…, the channel map and the other save dialogs start when no "
                "project is open and you have not saved that kind of file before."
            )
            self.work_folder_choose = QtWidgets.QPushButton("C&hoose…")
            self.work_folder_choose.setObjectName("preferences-work-folder-choose")
            self.work_folder_choose.setAccessibleName("Choose the default work folder")
            self.work_folder_choose.setAutoDefault(False)
            self.work_folder_choose.clicked.connect(self._choose_work_folder)
            self.work_folder_reset = QtWidgets.QPushButton("&Use Documents")
            self.work_folder_reset.setObjectName("preferences-work-folder-reset")
            self.work_folder_reset.setAccessibleName("Use the documents folder")
            self.work_folder_reset.setAutoDefault(False)
            self.work_folder_reset.clicked.connect(lambda: self._set_work_folder(None))
            work_row = QtWidgets.QHBoxLayout()
            work_row.addWidget(self.work_folder, 1)
            work_row.addWidget(self.work_folder_choose)
            work_row.addWidget(self.work_folder_reset)

            self.shortcuts = QtWidgets.QPushButton("Edit keyboard shortcuts…")
            self.shortcuts.setObjectName("preferences-shortcuts")
            self.shortcuts.setAccessibleName("Edit keyboard shortcuts")
            self.shortcuts.setAutoDefault(False)
            self.shortcuts.clicked.connect(self._edit_shortcuts)

            # The first-use hint of each section shows once on this computer (#1938).
            self.hints = QtWidgets.QPushButton("Show first-use hints again")
            self.hints.setObjectName("preferences-show-hints")
            self.hints.setAccessibleName("Show first-use hints again")
            self.hints.setToolTip(
                "Show the first-use hint of each section again, starting with this one."
            )
            self.hints.setAutoDefault(False)
            self.hints.clicked.connect(self._show_hints_again)

            form = QtWidgets.QFormLayout()
            for text, field in (
                ("&Curator name:", self.curator),
                ("&Theme:", self.theme),
                ("T&race colors:", self.trace_colors),
                ("&Detail level:", self.detail),
            ):
                label = QtWidgets.QLabel(text)
                label.setBuddy(field)
                form.addRow(label, theme_row if field is self.theme else field)
                if field is self.curator:
                    form.addRow("", self.curator_error)
                elif field is self.detail:
                    form.addRow("", detail_help)
            work_label = QtWidgets.QLabel("Default &work folder:")
            work_label.setBuddy(self.work_folder_choose)
            form.addRow(work_label, work_row)
            for box in (self.reopen, self.advance, self.update_check):
                form.addRow("", box)
            form.addRow("", self.shortcuts)
            form.addRow("", self.hints)

            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(self.reject)
            self.close_button = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Close)
            self.close_button.setAccessibleName("Close")

            layout = QtWidgets.QVBoxLayout(self)
            layout.addLayout(form)
            layout.addWidget(buttons)
            self.setTabOrder(self.curator, self.theme)
            self.setTabOrder(self.theme, self.trace_colors)
            self.setTabOrder(self.trace_colors, self.detail)
            self.setTabOrder(self.detail, self.work_folder)
            self.setTabOrder(self.work_folder, self.work_folder_choose)
            self.setTabOrder(self.work_folder_choose, self.work_folder_reset)
            self.setTabOrder(self.work_folder_reset, self.reopen)
            self.setTabOrder(self.reopen, self.advance)
            self.setTabOrder(self.advance, self.update_check)
            self.setTabOrder(self.update_check, self.shortcuts)
            self.setTabOrder(self.shortcuts, self.hints)
            self.setTabOrder(self.hints, self.close_button)
            self.refresh()

        def refresh(self) -> None:
            """Show the values in effect now; a menu may have changed one since."""
            shell = self._shell
            stored = shell.stored_curator_name
            self.curator.setText(stored or "")
            self._curator_shown = self.curator.text()
            self._show_curator_error(None)
            reopen = shell.reopen_last_action
            check(self.reopen, reopen.isChecked())
            self.reopen.setEnabled(reopen.isEnabled())
            select(self.theme, theme.mode())
            self._show_theme_preview()
            select(self.trace_colors, theme.trace_palette())
            check(self.advance, shell.advance_after_curation)
            select(self.detail, shell.detail_level)
            self._show_work_folder()
            self.hints.setEnabled(bool(getattr(shell, "first_use_hints", False)))
            action = self._update_action()
            check(self.update_check, action is not None and action.isChecked())
            self.update_check.setEnabled(action is not None and action.isEnabled())
            self.update_check.setToolTip(
                "This copy of Tether does not check for updates."
                if action is None
                else action.toolTip()
            )

        def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
            self.refresh()
            theme.unsubscribe(self._on_theme_changed)  # a second show subscribes once
            theme.subscribe(self._on_theme_changed)
            super().showEvent(event)

        def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
            theme.unsubscribe(self._on_theme_changed)
            super().hideEvent(event)

        def _on_theme_changed(self, _active: Any) -> None:
            self._show_theme_preview()

        def _show_theme_preview(self, index: int | None = None) -> None:
            """Draw the theme at ``index`` of the chooser; the chosen one when ``None``."""
            index = self.theme.currentIndex() if index is None else index
            mode, label = self.theme.itemData(index), self.theme.itemText(index)
            name = theme.system_theme_name() if mode == "system" else mode
            self.theme_preview.setPixmap(
                theme.preview_pixmap(
                    theme.theme(name, trace_palette=theme.trace_palette()),
                    label,
                    device_pixel_ratio=self.devicePixelRatioF(),
                )
            )
            self.theme_preview.setAccessibleDescription(f"A sample of the {label} theme")

        def done(self, result: int) -> None:  # noqa: D102 - Qt override
            # Escape closes without a focus change, so commit a name typed but not left yet.
            stored = self._commit_curator()
            super().done(result)
            if not stored:
                # The reason under the field closes with the window. The shell refuses the name
                # for the same reason and holds it in the status bar until Dismiss (#2090).
                self._shell.set_curator_name(self.curator.text())

        def _update_action(self) -> Any | None:
            return self._shell.window.findChild(QtGui.QAction, _UPDATE_ACTION_NAME)

        def _set_reopen(self, on: bool) -> None:
            # A write that fails puts the menu action back to the stored answer; show that too,
            # so the window never shows a setting the next launch will not use.
            self._shell.set_reopen_last_project(on)
            check(self.reopen, self._shell.reopen_last_action.isChecked())

        def _show_work_folder(self) -> None:
            shell = self._shell
            folder = shell.work_folder
            self.work_folder.setText("" if folder is None else str(folder))
            self.work_folder.setPlaceholderText(f"Your documents folder, {shell.documents_folder}")
            remembers = shell.preferences_file is not None
            self.work_folder_choose.setEnabled(remembers)
            self.work_folder_reset.setEnabled(remembers and folder is not None)

        def _choose_work_folder(self) -> None:
            shell = self._shell
            start = shell.work_folder or shell.documents_folder
            chosen = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Default work folder", str(start)
            )
            if chosen:
                self._set_work_folder(chosen)

        def _set_work_folder(self, folder: str | None) -> None:
            self._shell.set_work_folder(folder)
            self._show_work_folder()

        def _edit_shortcuts(self) -> None:
            # This window is modal to the main window, so a sibling editor opened while it
            # shows could not take input: close it first, then open the editor.
            self.accept()
            self._shell.show_keymap_editor()

        def _show_hints_again(self) -> None:
            # The hint shows on the main window, so close this modal window first.
            self.accept()
            self._shell.show_hints_again()

        def _set_update_check(self, on: bool) -> None:
            action = self._update_action()
            if action is not None and action.isEnabled() and action.isChecked() != on:
                # The update notice is the one writer of this answer; it hears toggled.
                action.setChecked(on)
            check(self.update_check, action is not None and action.isChecked())

        def _show_curator_error(self, reason: str | None) -> None:
            """Show ``reason`` under the curator name, or hide it, and fit the window to it.

            Qt does not make an open window higher for a row that appears, so the rows below
            would be cut (#2335). The window goes back to its size before the reason, unless
            the user changed the size since.
            """
            if reason is None and self.curator_error.isHidden():
                return  # before its first show too, when Qt has yet to choose the size
            before = self.size()  # read first: a row that shows can raise the lowest size
            if self._grown is not None and before == self._grown[1]:
                before = self._grown[0]
            self._grown = None
            if reason is not None:
                self.curator_error.setText(reason)
            self.curator_error.setVisible(reason is not None)
            self.layout().activate()  # so that the heights below count this change
            after = before
            if reason is not None:
                after = before.expandedTo(QtCore.QSize(0, self.heightForWidth(before.width())))
            self.resize(after)
            if after != before:
                self._grown = (before, self.size())

        def _commit_curator(self) -> bool:
            """Store a changed name; ``False`` when it is refused, with the reason shown."""
            text = self.curator.text().strip()
            if text == self._curator_shown.strip():
                self._show_curator_error(None)  # a name refused before may have shown it
                return True
            try:
                validate_curator_name(text) if text else None
            except ValueError as exc:
                self._show_curator_error(f"Curator name not changed: {exc}")
                return False
            self._show_curator_error(None)
            if self._shell.set_curator_name(text or None):
                self._curator_shown = text
            return True

    return _PreferencesDialog


def PreferencesDialog(shell: Any, parent: Any | None = None) -> Any:  # noqa: N802 - a lazy class constructor
    """Return the **Edit → Preferences…** window for ``shell``, a `TetherShell`.

    It shows the curator name, whether the last project reopens at start, the theme with a
    picture of it, the trace
    colors, whether accept and reject show the next trace, the detail level, the default work
    folder of the save dialogs (#1945) and the update check, and opens the keyboard-shortcut
    editor. **Show first-use hints again** forgets which section hints have shown and closes
    the window, so the current section's hint shows; it is disabled when the shell shows no
    hints. Each change takes effect at once and is
    stored through the shell's own setter, so it is stored where its menu entry stores it and
    the menu shows the same value. A curator name that is refused changes nothing; the reason
    shows under the field and, when the window closes, in the status bar (#2090). The update
    check is changed through **Help → Check for new
    releases at startup**, the update notice's own action; a copy without that action shows
    the box disabled.
    """
    cls = _classes.get("dialog")
    if cls is None:
        cls = _classes["dialog"] = _make_dialog_class()
    return cls(shell, parent)


# --- the sidecar interpreter (#1971) -------------------------------------------------------


def sidecar_python(preferences_file: Path | None = None) -> Path | None:
    """Return the sidecar interpreter chosen with **Locate…**, or ``None`` when none is stored.

    A value that is not an absolute path reads as ``None``. The file it names may have gone
    since; the caller checks it before using it.
    """
    value = _read(_resolve(preferences_file)).get(_SIDECAR)
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        return None
    return Path(value)


def set_sidecar_python(
    path: str | os.PathLike[str] | None, preferences_file: Path | None = None
) -> Path:
    """Store ``path`` as the sidecar interpreter; ``None`` returns to the usual search.

    Raises `ValueError` (and writes nothing) for a path that is not absolute.
    """
    value = None if path is None else os.fspath(path)
    if value is not None and not Path(value).is_absolute():
        raise ValueError("the sidecar interpreter must be an absolute path")

    def mutate(data: dict[str, Any]) -> None:
        if value is None:
            data.pop(_SIDECAR, None)
        else:
            data[_SIDECAR] = value

    return _update(preferences_file, mutate)


# --- where a save dialog starts (#1945) ---------------------------------------------------

FOLDER_KINDS = ("project", "channel_map", "handoff", "recipe")
"""The kinds of file whose save dialog remembers the folder it was last used in."""

_WORK_FOLDER = "work_folder"
_LAST_FOLDERS = "last_folders"


def documents_folder() -> Path:
    """Return ``~/Documents`` when it is a folder, else the home folder.

    The window passes Qt's own documents location instead, which knows a moved or
    localized documents folder; this is the fallback of code that runs without Qt.
    """
    documents = Path.home() / "Documents"
    return documents if is_usable_folder(documents) else Path.home()


def is_usable_folder(folder: Path) -> bool:
    """Whether ``folder`` is a folder a dialog can start in; a check that fails counts as no.

    A folder whose parent no longer lets this user look inside raises `PermissionError` from
    `Path.is_dir` on Python 3.11 to 3.13. A start folder is only a suggestion, so that reads
    as unusable and the next folder is tried (#1945).
    """
    try:
        return folder.is_dir()
    except OSError:
        return False


def _absolute_folder(value: object) -> Path | None:
    return Path(value) if isinstance(value, str) and value and Path(value).is_absolute() else None


def work_folder(preferences_file: Path | None = None) -> Path | None:
    """Return the default work folder set in Preferences, or ``None`` for the default.

    ``None`` means the documents folder. A value that is not an absolute path reads as unset.
    """
    return _absolute_folder(_read(_resolve(preferences_file)).get(_WORK_FOLDER))


def set_work_folder(
    folder: str | os.PathLike[str] | None, preferences_file: Path | None = None
) -> Path:
    """Store the default work folder; ``None`` returns to the documents folder.

    Raises `ValueError` (and writes nothing) for a path that is not absolute.
    """
    value = None if folder is None else os.fspath(folder)
    if value is not None and not Path(value).is_absolute():
        raise ValueError("the work folder must be an absolute path")

    def mutate(data: dict[str, Any]) -> None:
        if value is None:
            data.pop(_WORK_FOLDER, None)
        else:
            data[_WORK_FOLDER] = value

    return _update(preferences_file, mutate)


def _last_folders(data: dict[str, Any]) -> dict[str, str]:
    value = data.get(_LAST_FOLDERS)
    if not isinstance(value, dict):
        return {}
    return {
        kind: folder
        for kind, folder in value.items()
        if kind in FOLDER_KINDS and _absolute_folder(folder) is not None
    }


def last_folder(kind: str, preferences_file: Path | None = None) -> Path | None:
    """Return the folder last chosen to save a ``kind`` ([`FOLDER_KINDS`][]) file, or ``None``."""
    folder = _last_folders(_read(_resolve(preferences_file))).get(kind)
    return None if folder is None else Path(folder)


def record_last_folder(
    kind: str, saved_file: str | os.PathLike[str], preferences_file: Path | None = None
) -> Path:
    """Remember the folder of ``saved_file`` as the last folder of ``kind``.

    It is the folder chosen in the save dialog, recorded when the dialog returns: a save that
    is then refused or fails still leaves it as the folder the next dialog proposes. Raises
    `ValueError` for a kind not in [`FOLDER_KINDS`][] or a path that is not absolute.
    """
    if kind not in FOLDER_KINDS:
        raise ValueError(f"the kind of file must be one of {FOLDER_KINDS}, got {kind!r}")
    path = os.fspath(saved_file)
    if not Path(path).is_absolute():
        raise ValueError("a saved file must be an absolute path")
    folder = os.path.dirname(path)

    def mutate(data: dict[str, Any]) -> None:
        data[_LAST_FOLDERS] = {**_last_folders(data), kind: folder}

    return _update(preferences_file, mutate)


class DialogFolders:
    """Where each save dialog of the window starts (#1945).

    A save dialog starts in the folder of the open project, if one is open; else in the folder
    last chosen in a save dialog of the same kind of file; else in the default work folder of
    Preferences; else in the documents folder. So a dialog starts in the folder of a raw movie
    only when it is one of those. The suggested file name is the caller's.

    ``preferences_file`` is the file the folders are read from and remembered in; ``None``
    remembers nothing. ``project`` returns the open project's path, or ``None``. ``documents``
    returns the documents folder, [`documents_folder`][] by default. A folder that no longer
    exists, or cannot be examined ([`is_usable_folder`][]), is passed over, and a failed write
    is ignored: a start folder is a convenience, never a reason for a save to fail.
    """

    def __init__(
        self,
        preferences_file: Path | None = None,
        *,
        project: Callable[[], str | os.PathLike[str] | None] = lambda: None,
        documents: Callable[[], Path] = documents_folder,
    ) -> None:
        self._file = preferences_file
        self._project = project
        self._documents = documents

    def start(self, kind: str) -> Path:
        """Return the folder the save dialog of ``kind`` starts in."""
        project = self._project()
        if project is not None:
            return Path(os.path.abspath(os.fspath(project))).parent
        if self._file is not None:
            for folder in (last_folder(kind, self._file), work_folder(self._file)):
                if folder is not None and is_usable_folder(folder):
                    return folder
        return self._documents()

    def suggest(self, kind: str, name: str = "") -> str:
        """Return the path the save dialog of ``kind`` opens at: its start folder and ``name``."""
        start = self.start(kind)
        return str(start / name) if name else str(start)

    def remember(self, kind: str, saved_file: str | os.PathLike[str]) -> None:
        """Remember the folder of ``saved_file`` for the next save dialog of ``kind``."""
        if self._file is None:
            return
        with contextlib.suppress(OSError, ValueError):
            record_last_folder(kind, os.path.abspath(os.fspath(saved_file)), self._file)
