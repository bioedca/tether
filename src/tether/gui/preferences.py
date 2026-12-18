# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
r"""What the application remembers between launches on this computer (#628, ADR-0122).

The desktop application keeps eight things from one session to the next:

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
* **Sidecar interpreter** — the Python of the sidecar environment, chosen with **Locate…**
  in the **Idealize project** dialog (#1971). Unset means the usual search: the environment
  variable, then the installer's ``envs/sidecar`` folder.
* **Save folders** — the default work folder set in Preferences, and the folder each kind of
  file was last saved in, so that a save dialog starts there and not in the folder of a raw
  movie ([`DialogFolders`][], #1945).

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
``layout`` (an object with base64 ``geometry`` and ``state``, and the
``section_hidden`` dock names), ``curator_name`` (a string), ``reopen_last_project``
(a boolean) and ``movie_locations`` (an object from a lower-case SHA-256 to an object with an
absolute ``path``, an integer ``file_size`` and a number ``mtime``), ``sidecar_python``
(an absolute path), ``work_folder`` (an absolute path) and ``last_folders`` (an object
from a kind of file of [`FOLDER_KINDS`][] to an absolute folder). Each key is checked on
its own when read: a key that is missing or not in that
form reads as its default, and the other keys still read. A file that is not a JSON object
of this ``schema`` reads as empty. Reading never raises, never creates a file and never
creates a folder.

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

**A project's identity** is its resolved absolute path, case-folded on Windows
([`project_identity`][]). The ``.tether`` format has no identifier of its own, and the
inode changes when a project is rewritten, so a path is the stable key that exists. A
project that is moved or renamed opens at its first molecule.

The module imports only the standard library: no Qt, NumPy or HDF5.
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
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

__all__ = [
    "CURATOR_NAME_MAX_LENGTH",
    "FOLDER_KINDS",
    "PREFERENCES_ENV",
    "PREFERENCES_FILENAME",
    "PREFERENCES_SCHEMA",
    "RECENT_PROJECTS_LIMIT",
    "MOVIE_LOCATIONS_LIMIT",
    "RESUME_LIMIT",
    "StoredLayout",
    "DialogFolders",
    "StoredMovieLocation",
    "add_recent_project",
    "calibration_band_shown",
    "clear_layout",
    "curator_name",
    "documents_folder",
    "effective_curator_name",
    "hidden_trace_parts",
    "last_folder",
    "login_name",
    "movie_location",
    "preferences_path",
    "project_identity",
    "recent_projects",
    "record_last_folder",
    "record_layout",
    "record_movie_location",
    "record_resume",
    "remove_recent_project",
    "reopen_last_project",
    "resume_molecule",
    "set_calibration_band_shown",
    "set_hidden_trace_parts",
    "set_curator_name",
    "set_reopen_last_project",
    "set_sidecar_python",
    "set_work_folder",
    "sidecar_python",
    "stored_layout",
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
_SIDECAR = "sidecar_python"
_CALIBRATION_BAND = "calibration_band"
_TRACE_HIDDEN_PARTS = "trace_hidden_parts"
# A stored part name longer than this, or more names than this, is not one this module wrote.
_TRACE_PART_MAX_LENGTH = 64
_TRACE_PARTS_MAX = 32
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


def stored_layout(preferences_file: Path | None = None) -> StoredLayout | None:
    """Return the stored layout of the main window, or ``None`` when none is stored."""
    value = _read(_resolve(preferences_file)).get(_LAYOUT)
    if not isinstance(value, dict):
        return None
    geometry, state = _decode(value.get("geometry")), _decode(value.get("state"))
    if geometry is None or state is None:
        return None
    return StoredLayout(
        geometry, state, _names(value.get("section_hidden")), _names(value.get("docks"))
    )


def _names(value: object) -> tuple[str, ...]:
    return tuple(n for n in value if isinstance(n, str)) if isinstance(value, list) else ()


def record_layout(
    geometry: bytes,
    state: bytes,
    preferences_file: Path | None = None,
    *,
    section_hidden: Iterable[str] = (),
    docks: Iterable[str] = (),
) -> Path:
    """Store the main window's ``saveGeometry`` and ``saveState`` bytes.

    ``section_hidden`` names the docks hidden only because their section was not current
    ([`StoredLayout.section_hidden`][]), and ``docks`` every dock the state places
    ([`StoredLayout.docks`][]).
    """
    encoded = {
        "geometry": base64.b64encode(bytes(geometry)).decode("ascii"),
        "state": base64.b64encode(bytes(state)).decode("ascii"),
        "section_hidden": sorted({str(name) for name in section_hidden}),
        "docks": sorted({str(name) for name in docks}),
    }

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
    return documents if documents.is_dir() else Path.home()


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
    """Return the folder a file of ``kind`` ([`FOLDER_KINDS`][]) was last saved in, or ``None``."""
    folder = _last_folders(_read(_resolve(preferences_file))).get(kind)
    return None if folder is None else Path(folder)


def record_last_folder(
    kind: str, saved_file: str | os.PathLike[str], preferences_file: Path | None = None
) -> Path:
    """Remember the folder of ``saved_file`` as the last folder of ``kind``.

    Raises `ValueError` for a kind not in [`FOLDER_KINDS`][] or a path that is not absolute.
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
    a file of the same kind was last saved in; else in the default work folder of Preferences;
    else in the documents folder. So a dialog never starts in the folder of a raw movie unless
    the user saved there before. The suggested file name is the caller's.

    ``preferences_file`` is the file the folders are read from and remembered in; ``None``
    remembers nothing. ``project`` returns the open project's path, or ``None``. ``documents``
    returns the documents folder, [`documents_folder`][] by default. A folder that no longer
    exists is passed over, and a failed write is ignored: a start folder is a convenience,
    never a reason for a save to fail.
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
                if folder is not None and folder.is_dir():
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
