# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Tether PySide6 shell host + curation help/overflow dialogs (PRD §7.3).

[`TetherShell`][] is the minimal ``QMainWindow`` that wires the M2 S2 focus
contract: it hosts the pyqtgraph trace dock ([`tether.gui.trace_dock`][]) plus
the focus surfaces the curation keys must reach past — a molecule list, a movie
switcher, and the **Categories…** button that opens the
[`CategoryEditor`][tether.gui.category_editor.CategoryEditor] of the selected molecule's
condition (§7.6, #633; its name field is a text entry exempt from the keymap) — and
installs the application-level
[`CurationEventFilter`][tether.gui.curation.CurationEventFilter]. An opened project's movies fill
the movie switcher from ``/movies``, and the embedded napari movie panel
([`NapariMoviePanel`][tether.gui.movie_panel.NapariMoviePanel]) shows the chosen one with its
donor and acceptor spots as a dock of Curate and correct (#356). The round-trip between a
trace and its spot ([`tether.gui.roundtrip`][], #357) links the two: selecting a molecule,
or pressing ``Enter``, shows its own movie centred on its donor spot, and clicking a spot
selects its molecule. The trace dock's frame cursor and the movie's displayed frame move
together ([`frame_link`][tether.gui.shell.TetherShell.frame_link], #366) unless the user turns
that off in the Curation menu.

Two companion dialogs complete the §7.3 contract:

* [`OverflowCategoryPicker`][] assigns a category **beyond the first nine**
  (the ``1``–``9`` hotkeys cover only the first nine of the per-condition list),
  returning the chosen integer class.
* [`CheatSheetOverlay`][] renders the shipped, always-current keyboard
  cheat-sheet from the live [`Keymap`][tether.gui.curation.Keymap], with the name of
  the category each number key gives the selected molecule (#633).

The window hosts its **sections** (#341, ADR-0116): the central widget is a
``QStackedWidget`` with one page per section of the
[`SectionRegistry`][tether.gui.sections.SectionRegistry] — Prepare, Curate and
correct, Analyze (Deposit is registered but hidden until #956) — and each dock belongs to
one section and shows only while that section is current. The update notice of
``tether-gui`` puts its bar above that widget, in a central widget that holds both
([`tether.gui.update_notice`][], #1930).
[`TetherShell.set_section`][tether.gui.shell.TetherShell.set_section] switches; a
switch never touches the session lock of ADR-0055.

The user moves between the sections in two ways (#897). **Direct navigation**: the
section bar under the menu bar, **View → Section**, and ``Ctrl+1``, ``Ctrl+2``, ...
(``Cmd`` on macOS) open any visible section at any time. The **guided mode**: the same bar
shows the next step that ``tether status`` gives for the open project, and **Go to** opens
its section. A project made from imported traces opens in Curate and correct. A control
that needs an earlier stage declares it with
[`TetherShell.require`][tether.gui.shell.TetherShell.require] (#898): it is disabled, it
names the missing step, and it offers **Go to this step** ([`tether.gui.requirements`][]).

The menu bar and the curation keymap follow the section too (#342). The menus of each
section are built from its [`MenuSpec`][tether.gui.sections.MenuSpec]s and show only while
the section is current, between the window's own File and Edit menus and its View and Help
menus.
The curation keys act only in a section whose ``keymap_scope`` is
[`CURATION_SCOPE`][tether.gui.curation.CURATION_SCOPE] (Curate and correct): elsewhere the
event filter lets them through to the native widgets, and the cheat-sheet lists no key.

The keymap is the user's (#635): the shell starts with the keymap saved at
``keymap_file`` (``tether-gui`` passes
[`default_keymap_path`][tether.gui.curation.default_keymap_path]), falling back to the
defaults with one status message when that file cannot be used, and
**Help → Edit keyboard shortcuts…** opens the
[`KeymapEditor`][tether.gui.keymap_editor.KeymapEditor], whose Save puts the new keys in
effect at once and writes the file.

The shell also carries the desktop basics (#629): File → Close project and Quit
with the platform's standard keys, a Help menu (documentation, the cheat-sheet, the
log folder, and the About box of [`tether.gui.about`][]), opening a dropped
``.tether`` file, and the [`tether.gui.start_page`][] shown while nothing is loaded.

All three are **composition** wrappers (they *hold* a Qt widget rather than
subclass one) so importing this module costs no Qt, matching the rest of
``tether.gui``. Qt is imported lazily inside ``__init__``.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import os
import re
import struct
from contextlib import suppress
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any

from tether.gui import preferences, sample_data, screens
from tether.gui.curation import (
    CATEGORY_SLOTS,
    CURATION_SCOPE,
    Command,
    CurationAction,
    CurationController,
    CurationEventFilter,
    CurationHandlers,
    Keymap,
    KeymapError,
    action_description,
)
from tether.gui.requirements import PROJECT_OPEN, RequirementGate, set_menu_reason
from tether.gui.sections import (
    DockArea,
    DockSpec,
    MenuSpec,
    SectionRegistry,
    SectionSpec,
    entry_section,
    guided_step,
)
from tether.gui.task_service import TaskService
from tether.gui.undo import (
    CATEGORY,
    CATEGORY_LIST,
    CURATION,
    CURATION_BULK,
    TAGS,
    WINDOW,
    WINDOW_BULK,
    CategoryListState,
    UndoEntry,
    UndoStack,
    WindowState,
)
from tether.services import handoff as handoff_service
from tether.services.curation import (
    ACCEPTED,
    REJECTED,
    UNDECIDED,
    correction_factors,
    curation_snapshot,
    curation_state,
    curation_traces,
    molecule_states,
    overlap_lookup,
    restore_molecule_tags,
    stored_molecule,
    stored_rows,
    summed_bleach_frame,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from datetime import datetime
    from os import PathLike
    from typing import Protocol

    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.analysis.overlap import OverlapInfo
    from tether.gui.category_editor import CategoryEdit, CategoryEditor, CategorySource
    from tether.gui.generation_reconcile import GenerationReconcilePage
    from tether.gui.keymap_editor import KeymapEditor
    from tether.gui.reconcile import ReconcileDecision
    from tether.gui.tasks import BackgroundTask, TaskOutcome
    from tether.gui.trace_dock import TraceView
    from tether.project.core import Project
    from tether.project.generation_reconcile import ConfirmResult
    from tether.project.handoff import AppliedReconcile, HandoffManifest, ReconcileReport
    from tether.services.corrections import CorrectionPassResult
    from tether.services.curation import CurationSnapshot, MoleculeState, StoredMolecule

    #: Runs one whole-project fit, ``idealizer(fit, cancel=token, progress=report)``, on
    #: the worker thread and returns the command's
    #: [`IdealizeResult`][tether.services.idealize.IdealizeResult] (#625). The shell's
    #: "Idealize project…" starts it; `make_store_idealizer` is the store-backed default.
    Idealizer = Callable[..., Any]

    #: Resolve a molecule_key to its static-overlap-view payload — the cached patch
    #: + nearest-neighbour distance + apertures-overlap flag — or ``None`` for an
    #: unknown key. `make_store_overlap` is the store-backed default that
    #: computes it once from ``/molecules`` coordinates + ``/patches`` (§7.3/§5.1).
    OverlapSeam = Callable[[str], OverlapInfo | None]

    class HandoffSeam(Protocol):
        """The store hand-off operations the shell's ``&Process`` menu drives.

        [`make_store_handoff`][] is the store-backed default; a test can inject a
        fake so the menu wiring is exercised without an on-disk ``.tether``.
        """

        def hand_off(
            self, molecule_keys: list[str] | None, out_path: str | PathLike[str]
        ) -> HandoffManifest: ...

        def preview(
            self, smd_path: str | PathLike[str], *, model_path: str | PathLike[str] | None = None
        ) -> ReconcileReport: ...

        def apply(
            self,
            smd_path: str | PathLike[str],
            decision: ReconcileDecision,
            *,
            model_path: str | PathLike[str] | None = None,
            previewed: ReconcileReport | None = None,
        ) -> AppliedReconcile: ...


__all__ = [
    "ANALYZE_SECTION",
    "CURATE_SECTION",
    "DEFERRED_ACTIONS",
    "PREPARE_SECTION",
    "CheatSheetOverlay",
    "OverflowCategoryPicker",
    "UNDECIDED_QUESTION",
    "TetherShell",
    "launch",
    "make_store_handoff",
    "make_store_idealizer",
    "make_store_overlap",
    "undecided_question",
]

_APP_NAME = "Tether"

#: The curation commands the shell does not implement yet (#345). Their keys stay
#: bound, so a press reports ``… unavailable: …`` instead of a success it did not
#: earn, and the cheat sheet marks them ``(unavailable)``. None is left: jump is real
#: since #357 (the trace↔movie round-trip), the category, analysis-window and
#: photobleach keys write the project (#359), and the grid toggles since #364. A command
#: added before its handler goes here.
DEFERRED_ACTIONS: frozenset[CurationAction] = frozenset()

#: How often (ms) the main thread polls the background idealize fit for completion.
_IDEALIZE_POLL_MS = 25

#: Retry a failed nonce-safe session-lock release without waiting for staleness.
_LOCK_RELEASE_RETRY_MS = 1000

#: Upper bound (ms) on one wait before the shell judges a refused lock again (#626).
#: A foreign holder can refresh while the shell waits, so the wait is re-armed. A running
#: holder on this computer has no due time and is judged again at this interval (#1123).
_LOCK_RECOVERY_RECHECK_MAX_MS = 60_000

#: Coalesce rapid curation keystrokes before the Analyze section draws its plot again (#374).
_HISTOGRAM_REFRESH_DEBOUNCE_MS = 250

#: After a write that can change a stage (a curation decision, a fit, a return leg), the
#: guided next step is read again once the writes stop for this long (#897). HDF5 refuses a
#: write's ``r+`` open while this process has the file open to read. So the read runs on the
#: main thread, where a curation key also writes, and while a background task runs, which can
#: write on its worker thread, the timer starts again and nothing is read (#2340). The read
#: took 0.37 s on 2000 molecules of 2000 frames with one fit, so it waits for a pause in the
#: curation rather than following each key.
_READINESS_REFRESH_DEBOUNCE_MS = 1000

#: A whole ``molecule_id``: ``mol-`` and the 32 hexadecimal characters of a UUID.
_MOLECULE_ID = re.compile(r"mol-[0-9a-f]{32}")

#: File filter for the hand-off SMD / model open+save dialogs (tMAVEN uses HDF5).
_SMD_FILTER = "tMAVEN SMD (*.hdf5 *.smd);;All files (*)"

#: Suffixes ``_SMD_FILTER`` lists; a hand-off path carrying neither gets the first.
_SMD_SUFFIXES = (".hdf5", ".smd")

# The start of an absolute path in an error's text: a drive, a network share, a home folder or
# a slash. A slash inside a word, a relative path or a web address starts none.
_ABSOLUTE_PATH = re.compile(
    r"(?<![\w.>/\\])(?:[A-Za-z]:[\\/]|\\\\|~[\w.-]*[\\/]|/[^\s/])|(?<![\w.:/])//\w|\bfile:/"
)

#: File filter for the ``&File → Open project…`` dialog (a ``.tether`` HDF5 store).
_TETHER_FILTER = "Tether project (*.tether);;All files (*)"

#: The ids of the sections the shell registers (#341, ADR-0116), in the order of page 1
#: of the design (#897).
PREPARE_SECTION = "prepare"
CURATE_SECTION = "curate"
ANALYZE_SECTION = "analyze"
DEPOSIT_SECTION = "deposit"

#: Whether the Deposit section shows. It stays hidden until its content lands (#956);
#: this one registry flag controls it (#897).
DEPOSIT_VISIBLE = False

#: The section that shows when the shell opens: its page holds the start page (#629).
_DEFAULT_SECTION = CURATE_SECTION

#: The version of the window layout the shell stores (#1933). A stored layout of another
#: version is not restored, so raise it when a change makes an older layout wrong.
_LAYOUT_VERSION = 1

#: The size of a window with no stored layout (#1930): this share of the available screen
#: in each direction, and at most this width and height in logical pixels.
_FIRST_SCREEN_SHARE = 0.8
_FIRST_SIZE_CAP = (1600, 1000)
#: The rows that the molecule list always has the height for, beside the one that Qt gives a
#: table (#2332). The Browser scrolls where the dock is lower than its controls.
_LIST_ROWS = 2
#: The least height of the Browser, in logical pixels (#2332). It has room for the whole molecule
#: list, and for the whole trace of Factor review, the tab beside it (#2265).
_LEAST_BROWSER = 240
#: How long, in ms after the first window shows, Tether waits to learn which screen it is on
#: (#2290). Sway says it within 0.2 s; a user needs longer to move the window to another one.
_FIRST_SCREEN_MS = 1000
#: The height kept above the start page for the update question of a first start, whose bar
#: is put there after the window has its size ([`tether.gui.update_notice`][]).
_QUESTION_ROOM = 80

#: How many molecules of each group the status line names when an action on several molecules
#: failed part way; the message's details name every one (#1895).
_NAMES_SHOWN = 10

#: The docks built on first use, after the stored layout was restored (#628). A stored
#: layout that places a dock the window lacks and that is not one of these names a dock
#: this version no longer has (#1933).
_LATER_DOCKS = frozenset(
    {"curate-movie", "curate-overlap", "curate-ranker", "curate-similar-traces"}
)

#: ``QWidget.saveGeometry``'s first word (#1933).
_GEOMETRY_MAGIC = 0x1D9D0CB

#: Why a project writer cannot start while the Import dock links a source again (#913).
_RELINK_RUNNING = "a source of the project is being linked again; wait for it to finish"

#: The ``QAction`` property that holds a menu entry's text without its curation key (#1932).
_KEYLESS_TEXT = "keylessText"

#: Why the movie switcher is off while the open project has no movie (#1505), for example a
#: project made from imported traces.
_NO_MOVIE_TEXT = "Not available: the project has no movie."

#: Why corrected E is off with no project open, and while the correction state is unread (#362).
_NO_PROJECT_CORRECTED_TEXT = "corrected E needs an approved correction, and no project is open"
_UNREAD_CORRECTION_STATE_TEXT = (
    "corrected E needs an approved correction, and the correction state could not be read"
)
#: Why the trace panel's corrected E is off while its traces hold the raw layer, on which
#: corrected E is not defined, while their layer is unknown, and while the stored factors
#: could not be read again (#362).
_RAW_LAYER_CORRECTED_TEXT = (
    "corrected E needs the background-subtracted intensities, and these traces hold the raw layer"
)
_UNKNOWN_LAYER_CORRECTED_TEXT = (
    "corrected E needs the background-subtracted intensities, and these traces were not "
    "opened from the project"
)
_UNREAD_FACTORS_CORRECTED_TEXT = (
    "corrected E needs the stored correction factors, and they could not be read"
)
#: The status line of a window that starts, always with no project open: it names no curation
#: key, as there is nothing to accept yet (#1931).
_READY_TEXT = "Ready — no project is open"
#: What **Go to corrections** reports when the corrections stage is done (#933). The plots of
#: the Analyze section read apparent E all the same.
_CORRECTIONS_DONE_TEXT = (
    "The corrections are done. With Corrected E checked, the FRET-efficiency histograms draw "
    "corrected E; the other Analyze plots of E still read apparent E."
)

# Initial acquisition treats the same host/user/PID as one identity. Separate shells
# in one QApplication therefore need an additional process-local ownership boundary
# or they can both become writable before retained-session refresh takes over.
_ProjectOwnerKey = tuple[str, int, int] | tuple[str, str]
_GUI_PROJECT_OWNERS: dict[_ProjectOwnerKey, object] = {}
_GUI_PROJECT_OWNERS_LOCK = Lock()
# A shell whose pass publishes a replacement of its project file holds the canonical path
# here until its claim has moved to the new file (`_rebind_gui_project`). Between the
# replace and that move the new file has no owner key, so a claim of the path must wait.
_GUI_PUBLISHING_PATHS: dict[str, object] = {}


def _canonical_project_path(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _file_identity(path: str | Path) -> tuple[int, int] | None:
    """The canonical [`file_identity`][tether.project.lock.file_identity] of ``path`` (ADR-0112)."""
    from tether.project.lock import file_identity

    return file_identity(path)


def _project_owner_key(path: str | Path) -> _ProjectOwnerKey:
    """Return one process-local identity for paths to the same existing file.

    The identity is the canonical [`file_identity`][tether.project.lock.file_identity]
    (ADR-0112), so the GUI registry and the lock lifecycle agree on what one file is.
    """
    resolved = _canonical_project_path(path)
    identity = _file_identity(resolved)
    if identity is None:
        # Construction/failure paths may not exist yet. Keep the former normalized
        # path behavior as a safe, deterministic fallback without inventing an inode.
        return ("path", resolved)
    return ("file", *identity)


def _claim_gui_project(path: str | Path, token: object) -> _ProjectOwnerKey | None:
    """Claim ``path`` for one shell token, returning its key or ``None`` if busy."""
    canonical = _canonical_project_path(path)
    with _GUI_PROJECT_OWNERS_LOCK:
        # Read the identity under the lock: a pass that replaces the file and moves its
        # claim between this read and the check would leave the old identity free.
        key = _project_owner_key(path)
        owner = _GUI_PROJECT_OWNERS.get(key)
        if owner is not None and owner is not token:
            return None
        publisher = _GUI_PUBLISHING_PATHS.get(canonical)
        if publisher is not None and publisher is not token:
            return None
        _GUI_PROJECT_OWNERS[key] = token
    return key


def _hold_publishing_path(path: str | Path, token: object) -> str:
    """Mark ``path`` as being replaced by ``token``'s shell; return the canonical path."""
    canonical = _canonical_project_path(path)
    with _GUI_PROJECT_OWNERS_LOCK:
        _GUI_PUBLISHING_PATHS[canonical] = token
    return canonical


def _drop_publishing_path(canonical: str, token: object) -> None:
    """End the mark of `_hold_publishing_path` when ``token`` still holds it."""
    with _GUI_PROJECT_OWNERS_LOCK:
        if _GUI_PUBLISHING_PATHS.get(canonical) is token:
            del _GUI_PUBLISHING_PATHS[canonical]


def _release_gui_project(key: _ProjectOwnerKey | None, token: object) -> None:
    """Release a process-local claim only when ``token`` still owns it."""
    if key is None:
        return
    with _GUI_PROJECT_OWNERS_LOCK:
        if _GUI_PROJECT_OWNERS.get(key) is token:
            del _GUI_PROJECT_OWNERS[key]


def _rebind_gui_project(
    key: _ProjectOwnerKey | None, path: str | Path, token: object
) -> _ProjectOwnerKey | None:
    """Move ``token``'s claim from ``key`` to the file now at ``path``; return the key it holds.

    A guarded publish replaces the project file with one atomic ``os.replace``, so the
    file at ``path`` has a new identity and ``key`` names a file that is gone. The lock
    moves its identity record across that replace (ADR-0112); this moves the
    process-local claim the same way. If ``token`` does not hold ``key``, or another
    token holds the new file, the claim stays as it was.
    """
    if key is None:
        return None
    new = _project_owner_key(path)
    with _GUI_PROJECT_OWNERS_LOCK:
        if new == key or _GUI_PROJECT_OWNERS.get(key) is not token:
            return key
        owner = _GUI_PROJECT_OWNERS.get(new)
        if owner is not None and owner is not token:
            return key
        del _GUI_PROJECT_OWNERS[key]
        _GUI_PROJECT_OWNERS[new] = token
    return new


def _probe_project_writable(path: str | Path) -> None:
    """Require the project HDF5 itself to open for update before enabling writes."""
    import h5py

    with h5py.File(path, "r+"):
        pass


def _set_standard_shortcuts(action: Any, standard_key: Any, fallback: str) -> None:
    """Give ``action`` the platform's keys for ``standard_key`` plus ``fallback``.

    Qt's per-platform table leaves gaps: Quit has no key on Windows, and on a generic
    Linux desktop only the dedicated Exit key. ``fallback`` (the common ``Ctrl``
    chord, ``Cmd`` on macOS) is added when the table does not already hold it, so
    every action stays reachable from an ordinary keyboard.
    """
    from pyqtgraph.Qt import QtGui

    keys = list(QtGui.QKeySequence.keyBindings(standard_key))
    extra = QtGui.QKeySequence(fallback)
    if all(key.toString() != extra.toString() for key in keys):
        keys.append(extra)
    action.setShortcuts(keys)


def _redo_keys(platform: str | None = None) -> tuple[str, ...]:
    """The chords of **Edit → Redo** (#632): ``Ctrl+Shift+Z``, and ``Ctrl+Y`` on Windows.

    ``Ctrl`` is ``Cmd`` on macOS, as Qt maps it. ``platform`` defaults to ``sys.platform``.
    """
    import sys

    platform = sys.platform if platform is None else platform
    return ("Ctrl+Shift+Z", "Ctrl+Y") if platform == "win32" else ("Ctrl+Shift+Z",)


def _menu_key_text(text: str, key: str, platform: str | None = None) -> str:
    """The text of a menu entry that shows ``key``, a curation key that is no shortcut (#1932).

    The key stands after a tab, which a menu draws in its shortcut column. On macOS it
    stands in brackets: there Qt makes the text after a tab a key of the native menu, and
    that menu takes the arrow keys and Home before the event filter gets them (§7.3). After a
    text that ends in brackets of its own, it reads ``Assign category 1 (bound), key 1``
    (#2142). ``platform`` defaults to ``sys.platform``.
    """
    import sys

    if not key:
        return text
    platform = sys.platform if platform is None else platform
    if platform != "darwin":
        return f"{text}\t{key}"
    return f"{text}, key {key}" if text.endswith(")") else f"{text} ({key})"


def _read_or_none(read: Callable[[], Any]) -> Any:
    """Return ``read()``, or ``None`` when it fails (#632).

    An unreadable state before an action only means the action cannot be undone, never
    that it is refused.
    """
    try:
        return read()
    except Exception:  # noqa: BLE001 - the action itself still runs and reports
        return None


def _own_row(states: Sequence[MoleculeState], row: int, key: str | None) -> MoleculeState | None:
    """``states[row]`` when that ``/molecules`` row still carries ``key``, else ``None``."""
    return states[row] if 0 <= row < len(states) and states[row].molecule_key == key else None


def _window_state(rows: Sequence[StoredMolecule], row: int) -> WindowState:
    """The [`WindowState`][tether.gui.undo.WindowState] of a molecule's stored rows (#632).

    ``window`` is that of row ``row`` when it is among ``rows``, else of the first row;
    ``whole`` says whether every row has its whole ``frame_range``; ``rows`` holds each
    row's own window. Raises ``KeyError`` when ``rows`` is empty.
    """
    if not rows:
        raise KeyError("no stored row of the molecule")
    selected = next((m for m in rows if m.row == row), rows[0])
    return WindowState(
        window=selected.window,
        whole=all(m.window == m.frame_range for m in rows),
        rows=tuple((m.molecule_id, m.window) for m in rows),
    )


def _bulk_window_states(
    path: str | Path, keys: Sequence[str]
) -> tuple[tuple[str, WindowState], ...]:
    """Each molecule's ``(molecule_key, WindowState)`` for a bulk window entry (#1959).

    One read for all of ``keys``; each state is taken from the molecule's first row. Raises
    ``KeyError`` when a key has no stored row.
    """
    rows: dict[str, list[StoredMolecule]] = {}
    for stored in stored_rows(path, keys):
        rows.setdefault(stored.molecule_key, []).append(stored)
    return tuple((key, _window_state(rows[key], -1)) for key in keys)


def _category_state(rows: Sequence[StoredMolecule]) -> tuple[tuple[str, str], ...]:
    """Each stored row's ``(molecule_id, category)``, the category state an undo writes back.

    Two rows can share a molecule key with different categories, so the state is kept
    row by row (#632). Raises ``KeyError`` when ``rows`` is empty.
    """
    if not rows:
        raise KeyError("no stored row of the molecule")
    return tuple((m.molecule_id, m.category) for m in rows)


def _tag_state(rows: Sequence[StoredMolecule]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Each stored row's ``(molecule_id, tags)``, the tag state an undo writes back (#1939).

    Raises ``KeyError`` when ``rows`` is empty.
    """
    if not rows:
        raise KeyError("no stored row of the molecule")
    return tuple((m.molecule_id, m.tags) for m in rows)


def _category_list_state(
    path: str | Path, condition_id: str, keys: Sequence[str] = ()
) -> CategoryListState:
    """The category list of ``condition_id`` as an undo writes it back (#1939).

    ``keys`` are the molecules a rename writes; the state holds the category of each of
    their rows that is of the condition.
    """
    from tether.services.curation import category_names

    rows: dict[str, list[StoredMolecule]] = {}
    for stored in stored_rows(path, keys) if keys else ():
        if stored.condition_id == condition_id:
            rows.setdefault(stored.molecule_key, []).append(stored)
    return CategoryListState(
        names=tuple(category_names(path, condition_id)),
        rows=tuple((key, _category_state(rows[key])) for key in keys if key in rows),
    )


def _movie_panel_unavailable() -> str | None:
    """Why no napari movie panel can be built in this process, or ``None`` (#356).

    A napari ``Viewer`` needs an OpenGL context for its canvas, and the offscreen Qt
    platform on macOS has none: building one there ends the process, which no ``except``
    can catch. That one combination is refused up front; elsewhere the panel is built
    and a failure is reported by the caller.
    """
    import importlib.util
    import sys

    from pyqtgraph.Qt import QtGui

    if importlib.util.find_spec("napari") is None:
        return "napari is not installed"
    if sys.platform == "darwin" and QtGui.QGuiApplication.platformName() == "offscreen":
        return "the offscreen display platform on macOS has no OpenGL"
    return None


def _movie_place(movie: Any) -> tuple[Any, ...] | None:
    """Where ``movie``'s file is, with its fast signature and the file's identity there.

    A kept reader is of this place (#1563). The identity is the file's device and inode
    now (``_file_identity``, ADR-0112), so a file replaced at the same path is another
    place even when its fast signature matches or none is recorded (#1656). ``None``
    when the identity cannot be read: such a movie is always opened again.
    """
    identity = None if movie.path is None else _file_identity(movie.path)
    return None if identity is None else (movie.path, movie.file_size, movie.mtime, identity)


def _movie_refusal(movie: Any, reader: Any | None, error: Exception) -> str:
    """Why ``movie`` is not shown, as one line for the user (#2197).

    ``reader`` is the open movie that the viewer refused, or ``None`` when the file did not
    open. A refusal of a movie reader of Tether is a ``ValueError`` that names the file and
    then says what is wrong with it, in words for the user: those words are given, without the
    path. The text of any other error is for a developer, and one that names another path can
    hold a private one, so neither is given; the caller writes the error itself to the log
    file.
    """
    import numpy as np

    from tether.services.movies import movie_frames

    path = str(movie.path)
    lines = str(error).strip().splitlines()
    text = lines[0] if lines else ""
    if isinstance(error, OSError) and error.strerror:
        why = error.strerror.replace(path, movie.name)
    elif "is not memory-mappable" in text:
        why = (
            "the file is not an uncompressed TIFF that keeps its frames one after another, or "
            "it is incomplete"
        )
    elif isinstance(error, ValueError) and text.startswith(
        (path, f"movie {movie.name} cannot be opened: ")
    ):
        why = text.removeprefix(f"movie {movie.name} cannot be opened: ")
        why = why.removeprefix(f"{path}: ").replace(path, movie.name)
    else:
        why = ""
    if why and not _ABSOLUTE_PATH.search(why):
        return why
    if reader is None:
        return "Tether cannot read the file, which may be damaged or incomplete"
    with suppress(Exception):
        if not np.isfinite(movie_frames(reader)[0]).all():
            return (
                "its first frame has a value that is not a number or is infinite, so the "
                "viewer cannot set the contrast"
            )
    return "the file opened, but the viewer cannot draw it"


def _new_movie_panel() -> Any:
    """A new headless [`NapariMoviePanel`][tether.gui.movie_panel.NapariMoviePanel] to dock."""
    from tether.gui.movie_panel import NapariMoviePanel

    return NapariMoviePanel(title="Tether — movie", show=False)


def _main_window() -> Any:
    """Return the main window, whose Tab passes over each dock behind another tab (#2140).

    Qt does not hide a dock whose tab is not the selected one. It moves the dock out of the
    window, up and to the left, so Tab went on into the controls that nobody could see. The tab
    bar of a group with fewer than two docks to show goes the same way (#2272).
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    hidden = QtCore.Qt.WidgetAttribute.WA_WState_Hidden
    direct = QtCore.Qt.FindChildOption.FindDirectChildrenOnly

    def out_of_sight(part: Any) -> bool:
        # The test Qt itself makes before it says that a dock became visible or invisible.
        place = part.geometry()
        return not (part.isHidden() or part.isWindow()) and (
            place.right() < 0 or place.bottom() < 0
        )

    class _MainWindow(QtWidgets.QMainWindow):
        def focusNextPrevChild(self, forward: bool) -> bool:  # noqa: N802 - Qt override
            # Qt asks the window for the next control of each widget in it, and its search
            # passes over what is marked as hidden. The mark alone sends no event and moves
            # nothing. To move the focus on from a control out of sight is no way round it:
            # a control can act when it loses the focus, as the movie viewer's fields do.
            parts = [
                *self.findChildren(QtWidgets.QDockWidget),
                *self.findChildren(QtWidgets.QTabBar, options=direct),
            ]
            away = [part for part in parts if out_of_sight(part)]
            for part in away:
                part.setAttribute(hidden, True)
            try:
                return super().focusNextPrevChild(forward)
            finally:
                for part in away:
                    part.setAttribute(hidden, False)

    return _MainWindow()


def _keep_focus_in_sight(area: Any) -> None:
    """Scroll ``area`` to show whole each control in it that takes the focus (#2332).

    Qt scrolls only as Tab goes from one control of the area to the next, and then to the
    current row of a table, not to the table. A click scrolls nothing: the control it is on
    must not move away from the pointer. Nor does a return from another window, when Qt gives
    the focus back to the control that had it: the area stays where the user scrolled it (#2452).
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    app = QtWidgets.QApplication

    class Follower(QtCore.QObject):
        _last: Any = None  # the control of the area with the focus, kept while its window is left

        @QtCore.Slot(QtWidgets.QWidget, QtWidgets.QWidget)
        def follow(self, _old: Any, control: Any) -> None:
            area = self.parent()
            if app.activeWindow() is not area.window():
                return
            if control is not None and not area.widget().isAncestorOf(control):
                control = None
            back, self._last = control is self._last, control
            clicked = app.mouseButtons() != QtCore.Qt.MouseButton.NoButton
            if clicked or back or control is None:
                return
            top = control.mapTo(area.widget(), QtCore.QPoint(0, 0)).y()
            # The top last, for a control that is higher than the area.
            for y in (top + control.height(), top):
                area.ensureVisible(0, y, 0, 0)

    app.instance().focusChanged.connect(Follower(area).follow)


def _step_control(readiness: Any, keymap: Keymap) -> str:
    """The control that does the next step, to follow its text on the section bar (#1935).

    Return ``""`` when the step has no control of its own: a job to wait for or to retry, a
    model scan to run again, or accept and reject with no key. The text for the fits names the
    menu of Curate and correct, whose section the step opens.
    """
    from tether.gui import corrected_review as review
    from tether.gui.keymap_editor import chord_label

    step = readiness.next_step
    if step.stage is None:
        return ""
    stage = readiness.stage(step.stage)
    if step.action != stage.action or stage.state.value == "running":
        return ""
    if step.stage in ("sources", "map", "traces"):
        return "click Extract…"
    if step.stage == "curation":
        keys = []
        for action, verb in ((CurationAction.ACCEPT, "accept"), (CurationAction.REJECT, "reject")):
            chords = sorted(keymap.chords_for(Command(action)), key=lambda c: (c[1], c[0]))
            if chords:
                keys.append(f"{chord_label(*chords[0])} to {verb}")
        return "press " + ", ".join(keys) if keys else ""
    if step.stage == "corrections":
        button = {
            "CALIBRATION_APPROVED": review.APPLY_TEXT,
            "CORRECTED_REVIEW": review.FINISH_TEXT,
            "CALIBRATION_STALE": review.AGAIN_TEXT,
        }.get(readiness.correction_state)
        if button is not None:
            return f"click {button} on {review.TITLE}"
        return "choose Process → Review factors"
    if step.stage == "fits":
        # A stale fit that came from tMAVEN goes back there, not to a fit of the window.
        if step.action.startswith("hand "):
            return "choose Process → Hand to tMAVEN… in Curate and correct"
        # Only candidates of a model scan, all stale: the window has no scan page yet (#940).
        if step.action.startswith("freeze "):
            return ""
        return "choose Process → Idealize project… in Curate and correct"
    return ""


def _local_paths(mime: Any) -> list[Path]:
    """The local files a drag carries (``[]`` for text, remote URLs, or no URLs)."""
    if mime is None or not mime.hasUrls():
        return []
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]


def _guide_page(title: str, text: str) -> Any:
    """A plain page with a heading and one paragraph that says where the tools are.

    The Analyze and Deposit sections show one until their own content lands (#897 and the
    issues it lists); the page never offers an action the shell cannot do.
    """
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui import theme

    page = QtWidgets.QWidget()
    page.setAccessibleName(f"{title} section")
    layout = QtWidgets.QVBoxLayout(page)
    heading = QtWidgets.QLabel(title)
    heading.setFont(theme.heading_font())
    body = QtWidgets.QLabel(text)
    body.setWordWrap(True)
    layout.addWidget(heading)
    layout.addWidget(body)
    layout.addStretch(1)
    layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
    return page


def _quit_application() -> None:  # pragma: no cover - ends the process's event loop
    """Quit the running ``QApplication`` (a seam, so tests can observe File → Quit)."""
    from pyqtgraph.Qt import QtWidgets

    QtWidgets.QApplication.quit()


class OverflowCategoryPicker:
    """Modal picker for assigning a category beyond the ``1``–``9`` hotkeys.

    Given the full ordered per-condition category list, it lists only the entries
    whose integer class exceeds [`CATEGORY_SLOTS`][tether.gui.curation.CATEGORY_SLOTS]
    (index ``>= 9``) and returns the chosen **integer class** (1-based) — the
    correct integer↔category mapping the ``/labels`` writer stores (§7.3). The
    list is the selected molecule's condition's own, as the category editor keeps it
    (#633).
    """

    def __init__(self, categories: list[str], *, parent: QtWidgets.QWidget | None = None) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._categories = list(categories)
        self._overflow_classes: list[int] = [
            cls for cls in range(1, len(self._categories) + 1) if cls > CATEGORY_SLOTS
        ]

        self._dialog = QtWidgets.QDialog(parent)
        self._dialog.setWindowTitle("Assign category")
        layout = QtWidgets.QVBoxLayout(self._dialog)
        layout.addWidget(QtWidgets.QLabel("Categories beyond the 1–9 hotkeys:"))
        self._list = QtWidgets.QListWidget()
        for cls in self._overflow_classes:
            self._list.addItem(f"{cls}: {self._categories[cls - 1]}")
        layout.addWidget(self._list)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._dialog.accept)
        buttons.rejected.connect(self._dialog.reject)
        self._list.itemDoubleClicked.connect(lambda *_: self._dialog.accept())
        layout.addWidget(buttons)

    @property
    def dialog(self) -> QtWidgets.QDialog:
        """The wrapped modal ``QDialog`` listing the overflow categories."""
        return self._dialog

    @property
    def overflow_classes(self) -> list[int]:
        """The integer classes offered (those beyond the first nine)."""
        return list(self._overflow_classes)

    def choose(self, integer_class: int) -> None:
        """Select the row for ``integer_class`` (raises if not an overflow class)."""
        self._list.setCurrentRow(self._overflow_classes.index(integer_class))

    def selected_class(self) -> int | None:
        """The chosen integer class, or ``None`` if nothing is selected."""
        row = self._list.currentRow()
        return self._overflow_classes[row] if 0 <= row < len(self._overflow_classes) else None

    def command(self) -> Command | None:
        """The [`Command`][] for the selection (``ASSIGN_CATEGORY``), or ``None``."""
        cls = self.selected_class()
        return Command(CurationAction.ASSIGN_CATEGORY, cls) if cls is not None else None

    def exec(self) -> int | None:
        """Show modally; return the chosen integer class, or ``None`` if cancelled."""
        from pyqtgraph.Qt import QtWidgets

        accepted = self._dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        return self.selected_class() if accepted else None


class CheatSheetOverlay:
    """The shipped keyboard cheat-sheet, rendered from the live keymap (§7.3).

    A two-column ``Key`` / ``Action`` table populated from
    [`cheatsheet`][tether.gui.curation.Keymap.cheatsheet]; [`refresh`][] re-reads the
    keymap so a rebinding is reflected the next time it is shown. Each action in
    ``unavailable`` (the shell passes [`DEFERRED_ACTIONS`][tether.gui.shell.DEFERRED_ACTIONS]) is
    marked ``(unavailable)``, so the sheet never advertises a key the shell cannot honour.

    ``live`` scopes the sheet to a section (#342): while it returns ``False`` the
    keymap is not active, so the table has no rows and ``inactive_text`` shows in their
    place. The shell passes the same predicate as its event filter, so the sheet lists
    exactly the keys that act in the current section. ``None`` keeps every row.

    ``category_names`` is asked on each refresh for the category each number key
    assigns (#633): the shell passes the list of the selected molecule's condition, so
    the sheet shows ``Assign category 2 (bound)``. ``None``, or a call that returns
    ``None``, keeps the bare class numbers.
    """

    def __init__(
        self,
        keymap: Keymap,
        *,
        parent: QtWidgets.QWidget | None = None,
        unavailable: frozenset[CurationAction] = frozenset(),
        note: str | None = None,
        live: Callable[[], bool] | None = None,
        inactive_text: str = "No keyboard shortcuts act in this section.",
        category_names: Callable[[], Mapping[int, str] | None] | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtWidgets

        self._keymap = keymap
        self._category_names = category_names
        self._unavailable = frozenset(unavailable)
        self._rows: list[tuple[str, str]] = []
        self._note = note
        self._live = live
        self._note_label: Any | None = None
        self._dialog = QtWidgets.QDialog(parent)
        self._dialog.setWindowTitle("Keyboard shortcuts")
        layout = QtWidgets.QVBoxLayout(self._dialog)
        self._table = QtWidgets.QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels(["Key", "Action"])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setTabKeyNavigation(False)  # Tab leaves the table (#2141)
        layout.addWidget(self._table)
        # Shown in place of the rows while the keymap is not active (#342).
        self._inactive_label = QtWidgets.QLabel(inactive_text)
        self._inactive_label.setWordWrap(True)
        layout.addWidget(self._inactive_label)
        if note:
            # A behavior the key rows cannot carry, such as the advance-after-curation
            # preference (#631): shown under the table, never as a key row.
            self._note_label = QtWidgets.QLabel(note)
            self._note_label.setWordWrap(True)
            layout.addWidget(self._note_label)
        self._opened_size: Any | None = None
        self.refresh()

    @property
    def dialog(self) -> QtWidgets.QDialog:
        """The wrapped ``QDialog`` holding the ``Key``/``Action`` cheat-sheet table."""
        return self._dialog

    @property
    def rows(self) -> list[tuple[str, str]]:
        """The ``(key_label, action)`` rows currently displayed."""
        return list(self._rows)

    @property
    def note(self) -> str | None:
        """The text shown under the key table, or ``None`` when there is none."""
        return self._note

    @property
    def live(self) -> bool:
        """Whether the keymap is active now, so the table lists its bindings (#342)."""
        return self._live is None or bool(self._live())

    @property
    def inactive_label(self) -> QtWidgets.QLabel:
        """The text shown in place of the rows while the keymap is not active."""
        return self._inactive_label

    def refresh(self) -> None:
        """Re-read the keymap and repopulate the table (reflects rebindings and the section)."""
        from pyqtgraph.Qt import QtWidgets

        live = self.live
        names = self._category_names() if live and self._category_names is not None else None
        self._rows = (
            self._keymap.cheatsheet(unavailable=self._unavailable, category_names=names)
            if live
            else []
        )
        # The advance note (#631) is about curation, so it shows only with the rows.
        self._inactive_label.setHidden(live)
        if self._note_label is not None:
            self._note_label.setHidden(not live)
        self._table.setRowCount(len(self._rows))
        for row, (key_label, description) in enumerate(self._rows):
            self._table.setItem(row, 0, QtWidgets.QTableWidgetItem(key_label))
            self._table.setItem(row, 1, QtWidgets.QTableWidgetItem(description))
        self._table.resizeColumnsToContents()

    def set_note(self, note: str) -> None:
        """Replace the note line under the rows, such as the advance preference (#1923)."""
        self._note = note
        if self._note_label is not None:
            self._note_label.setText(note)

    def show(self) -> None:
        """Show the sheet with every row in view, or at the size the user gave it (#1970)."""
        from tether.gui.keymap_editor import fit_to_table

        self.refresh()
        if self._opened_size in (None, self._dialog.size()):
            self._opened_size = fit_to_table(self._dialog, self._table)
        self._dialog.show()


def _load_keymap(path: Path | None) -> tuple[Keymap, str | None]:
    """The keymap saved at ``path`` and ``None``, or the defaults and why the file failed.

    No path or no file gives the defaults silently. A file that cannot be used gives the
    defaults and one message; the file is never rewritten here, only by a Save (#635).
    """
    defaults = Keymap.default()
    if path is None:
        return defaults, None
    try:
        path.stat()
        return Keymap.load(path, defaults=defaults), None
    except (FileNotFoundError, NotADirectoryError):
        return defaults, None
    except (OSError, KeymapError) as exc:
        logging.getLogger("tether.gui").warning("keymap file %s not used: %s", path, exc)
        return defaults, (
            f"Keyboard shortcuts: {path} could not be used: {exc}. The default keys are in "
            "effect, and the file was left as it is."
        )


def _read_lock_recovery(path: str | PathLike[str]) -> Any | None:
    """[`lock_recovery`][tether.project.lock.lock_recovery], or ``None`` if unreadable."""
    from tether.project.lock import lock_recovery

    try:
        return lock_recovery(path)
    except OSError:
        return None


def _local_minute(when: datetime) -> str:
    """``when`` to the minute in the time of this computer, with the name of its time zone."""
    with suppress(OverflowError, OSError, ValueError):  # a stamp the platform cannot convert
        when = when.astimezone()
    return when.strftime("%Y-%m-%d %H:%M %Z")


def _lock_refusal_text(
    path: str | PathLike[str], holder: Any, what: str = "write lock unavailable"
) -> str:
    """Why the project at ``path`` cannot be written, naming who holds its lock (#2389).

    ``holder`` is the recovery verdict, or the ``LockedError`` when there is none. Every
    refresh of a lock stamps it again, so its time is when the holder was last active.
    ``what`` opens the sentence with what happened.
    """
    if holder.corrupt:
        detail = "is locked: the lock file is corrupt (unknown owner)"
    elif holder.owner is None:
        detail = "is locked by another writer"
    else:
        owner = holder.owner
        active = _local_minute(owner.acquired_at())
        detail = f"is locked by {owner.user}@{owner.host} (last active {active})"
    return f"{what}: {Path(path).name} {detail}"


def _lock_reason(refusal: str, recovery: Any | None) -> str:
    """The read-only banner text for a refused lock and its recovery verdict (#626)."""
    from tether.project.lock import RecoveryAction

    if recovery is None:
        return refusal
    owner = recovery.owner
    if recovery.action is RecoveryAction.RECOVER:
        hint = "a Tether session of yours on this computer stopped; Recover reopens it writable"
    elif recovery.action is RecoveryAction.TAKE_OVER:
        hint = "the holder is idle past the staleness timeout; Take over… is available"
    elif recovery.holder_running:
        assert owner is not None  # a running holder is a parsed record
        hint = (
            f"a running Tether process on this computer holds it (pid {owner.pid}); "
            "close that window to write here"
        )
    elif recovery.available_at is not None:
        when = _local_minute(recovery.available_at)
        hint = f"a takeover becomes possible at {when}"
        if owner is not None:  # with no readable record, the time is from the file's age
            hint += " if the holder stays idle"
    else:  # pragma: no cover - every NONE verdict carries one of the two facts above
        hint = "no takeover is available"
    return f"{refusal}; {hint}"


class TetherShell:
    """The minimal PySide6 shell hosting the trace dock + the focus contract.

    Constructs headlessly (needs a ``QApplication``; ``pyqtgraph.mkQApp`` /
    ``qtbot`` provide one). Installs the curation event filter on the application
    so the four bare keys reach the controller from any of the child surfaces,
    holds the loaded project's single-writer lock for the GUI session, persists
    accept/reject/un-reject, the category and the analysis window (``0``–``9``,
    ``-``/``=``/``[``/``]``, ``R``, ``P``, #359) for the selected molecule when that
    lock is available,
    falls back to read-only browsing otherwise, reports deferred commands explicitly
    unavailable, and exposes the dialogs. The ``I`` key and **Process → Idealize
    project…** open the whole-project fit ([`show_idealize_dialog`][], #625); the fit
    runs through the injected ``idealizer`` seam ([`make_store_idealizer`][] wires the
    store-backed ``idealize`` command) with progress and cancel, and the step line of the
    selected molecule is drawn on the dock when it ends. When an ``overlap`` seam is wired
    ([`make_store_overlap`][]), a right-hand static overlap dock shows the selected
    molecule's cached patch + nearest-neighbour distance, refreshed on selection
    (§7.3). The trace dock and the Browser belong to the Curate and correct section,
    one of the sections [`set_section`][] switches between (#341); the curation keys and
    the Curation and Process menus act only there (#342). After a stored
    accept or reject the next listed molecule is selected, so one key both decides
    and moves on; ``advance_after_curation=False`` keeps the selection in place
    instead. ``keymap_file`` is where the curation keymap is loaded from at start and
    saved to by the shortcut editor (#635); ``None`` starts with the defaults and saves
    nothing. ``first_use_hints=True`` shows the first-use hint of each section once on this
    computer (#1938, [`tether.gui.help_links`][]); it needs a ``preferences_file``, where the
    shown hints are kept, and ``tether-gui`` turns it on. Use as a context manager or call
    [`close`][].
    """

    def __init__(
        self,
        *,
        categories: list[str] | None = None,
        idealizer: Idealizer | None = None,
        handoff: HandoffSeam | None = None,
        overlap: OverlapSeam | None = None,
        conditions: Project | None = None,
        advance_after_curation: bool | None = None,
        preferences_file: Path | None = None,
        keymap_file: Path | None = None,
        first_use_hints: bool = False,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

        from tether.gui import theme
        from tether.gui.app import install_layout_guard
        from tether.gui.ranker_panel import path_label, scrolled_panel
        from tether.gui.trace_dock import TraceDock

        # Before the first plot: the collector then frees a closed one safely (#2483).
        install_layout_guard()
        # Fusion style, palette, style sheet and heading font for the whole
        # application, following the OS light/dark scheme (#675). Idempotent.
        theme.install()

        # The overflow picker's list while no project molecule is selected. There is no
        # placeholder list: an open project's own list is read for the molecule (#633).
        self._categories = list(categories) if categories else []
        # The last category editor opened (#633), kept for tests and inspection.
        self._category_editor: CategoryEditor | None = None
        self._traces: list[TraceView] = []
        # The /molecules row of each list row. The list shows the rows in file order until
        # the ranker's scores arrive, then in the ranker's order for the pass (#639).
        self._store_rows: list[int] = []
        self._presort_read: Any = None
        self._presort_fit: Any = None
        # Whether the open project had carried labels that wait when its labels were read, and
        # whether the fit came after their confirmation and not at the open (#2651).
        self._labels_waited = False
        self._fit_confirmed = False
        # The gates of the threshold reject (#643): the button and the menu action.
        self._threshold_gates: list[Any] = []
        # The "recommended next" badges (#642): the /molecules rows badged for the movie
        # ``_recommend_movie``, set when that movie opens and kept for its pass.
        self._recommended: tuple[int, ...] = ()
        self._recommend_movie: str | None = None
        self._recommend_gates: list[Any] = []
        self._presort_token = 0
        # The last line of a read of the project that was open already, while that read is the
        # latest. A later line is the result of the action that read it again (#2227).
        self._read_again_line: Any = None
        # Why the ranker and Find similar lack feature values, in plain words, while they do;
        # the Ranker dock then offers Compute now (#1967).
        self._feature_gap: str | None = None
        self._ranker_panel: Any | None = None
        self._ranker_dock: Any | None = None
        # The model of each condition of the open project, with the model file's lock when
        # this session is the condition's owner-curator (#640). The movie the selection is
        # in, and the movie that the retrain line offers to fold in.
        self._model_sessions: dict[str, Any] = {}
        # The SHA-256 of each model file version this program may unpickle: one the user
        # chose with Load model… or one a retrain saved. Kept for this run of the program only.
        self._trusted_models: set[str] = set()
        # The molecules that carry a provisional prior in the open project, of any condition,
        # and the open "Seed from another condition…" dialog (#644).
        self._prior_keys: frozenset[str] = frozenset()
        # The rows whose carried label waits for review, as `_seed_text` last read them.
        self._pending_label_rows: frozenset[int] = frozenset()
        self._seed_dialog: Any | None = None
        # The seed of each condition that waits in the open project for a model to record it
        # (#644, #1992), as the last read found it.
        self._pending_seeds: dict[str, Any] = {}
        self._open_movie: str | None = None
        self._retrain_movie: str | None = None
        # The sessions of model files whose lock could not be released, for the release timer.
        self._unreleased_models: list[Any] = []
        self._ordering_list = False
        # "Find similar" (#641): its dock, its result, and the place in the list that
        # "Back to the list" selects again (the /molecules row and the filter key).
        self._similar_panel: Any | None = None
        self._similar_dock: Any | None = None
        self._similar: Any = None
        self._similar_return: tuple[int, str] | None = None
        self._similar_away = False
        self._current_index = -1
        # "Advance after accept or reject" (#631): a stored accept or reject selects
        # the next listed molecule. On by default; a value passed here wins, else the
        # preferences file carries it (#1923, Edit -> Preferences...).
        if advance_after_curation is None:
            advance_after_curation = preferences_file is None or preferences.advance_after_curation(
                preferences_file
            )
        self._advance_after_curation = bool(advance_after_curation)
        # The writable project behind Space/Backspace/Delete. It is set only by a
        # successful load_project call: synthetic/demo traces and a bare shell must
        # never acquire an accidental persistence target.
        self._curation_project: Project | None = None
        # Lifecycle handle for the acquired sidecar nonce. It remains populated
        # after a refresh I/O failure even though write seams fail closed, so retry
        # and close can still release exactly the nonce this shell acquired.
        self._session_project: Project | None = None
        # A newly acquired project can also need teardown if switching fails while
        # releasing the prior session. Retain that second nonce and process-local
        # claim independently until rollback release succeeds.
        self._rollback_session_project: Project | None = None
        self._rollback_claimed_project_key: _ProjectOwnerKey | None = None
        self._session_release_lock = Lock()
        # The sidecar lock identifies a process, so two shells in this process would
        # otherwise refresh the same identity and both become writable. This opaque
        # token owns at most one existing project file identity (including hard-link
        # aliases) in the local registry.
        self._project_owner_token = object()
        self._claimed_project_key: _ProjectOwnerKey | None = None
        # Why the loaded project is browse-only. Kept separately from
        # _curation_project so a blocked writer gets an actionable status instead
        # of the bare-shell "load a writable project" message.
        self._curation_read_only_reason: str | None = None
        # The undo and redo lists of this session's curation actions (#632). They belong
        # to the open project and are emptied when it closes, another opens, or it
        # becomes read-only; they are never written to the project file.
        self._undo = UndoStack()
        # What the read-only banner may offer for a lock the open could not take
        # (#626): one-click Recover, typed Take over, or nothing yet.
        self._lock_recovery: Any | None = None
        # The open's refusal text, kept so a timed re-check can rebuild the banner.
        self._lock_refusal: str | None = None
        # The locked project whose personal copy this session writes (#637), or None.
        self._personal_copy_of: Path | None = None
        # A lock a recovery took whose reopen then failed and whose release has not
        # yet succeeded: ``(project path, taken LockInfo)``. The release-retry timer
        # keeps trying its exact nonce, as it does for a rollback session.
        self._recovered_lock: tuple[Path, Any] | None = None
        # The whole-project fit seam (#625): idealizer(fit, cancel=, progress=) -> result.
        # None (the synthetic/no-project default) makes "Idealize project…" report that
        # a project must be loaded; make_store_idealizer(project) wires the real command.
        self._idealizer = idealizer
        # The jobs of the session (#1926): every named background task, running and finished,
        # for the Jobs indicator and panel of the status bar. Made first, so each task
        # service and page built below can record into it. Each job records the project open
        # when it starts, whose section its Go to result opens (#2063).
        from tether.gui.tasks import JobLog

        self._jobs = JobLog(project=lambda: self._project_path, identity=_file_identity)
        # The open "Idealize project…" dialog, retained while it shows, or None.
        self._idealize_dialog: Any | None = None
        # The extraction into the open project that runs now: closing the window cancels it.
        self._extraction_write: BackgroundTask | None = None
        # Whether Analyze's **Idealize now…** opened it: its plot then reads the new model.
        self._idealize_for_plot = False
        # The open "Threshold-reject…" dialog (#643), retained while it shows, or None.
        self._threshold_dialog: Any | None = None
        # The standalone-tMAVEN hand-off seam (export + return-leg import). None (no
        # project) makes the &Process menu report that a project must be loaded;
        # make_store_handoff(project) wires the real tether.project.handoff pipeline.
        self._handoff = handoff
        # The page of the Analyze section (#374): the plot registry, the layer list and
        # the Matplotlib preview. load_project points it at the open project; it imports
        # Matplotlib only when it first draws a figure, so the default shell stays light.
        from tether.gui.analysis_section import AnalysisSection

        self._analysis_section = AnalysisSection(
            status=lambda text: self._status(text),
            # The apparent-E warning's action (#933). The lambda defers: the sections
            # are built after this page.
            go_to_corrections=lambda: self.go_to_corrections(),
            # The offer of a plot whose molecules lack a fit (#1978).
            idealize_now=lambda: self.idealize_for_plot(),
            # The molecules behind a part of a plot, and the way back (#662).
            open_molecule=lambda molecule_id: self.open_molecule(molecule_id),
            back_to_plot=lambda: self.set_section(ANALYZE_SECTION),
            # The result snapshot that the export of a frozen version stores (#935).
            write_unavailable=lambda: self._correction_write_unavailable(),
            run_write=lambda *args, **kwargs: self.run_correction_write(*args, **kwargs),
            curator=lambda: self.curator_name,
        )
        # The static overlap-view seam: molecule_key -> patch + NN distance. None (no
        # project) leaves the dock unbuilt; make_store_overlap(project) wires the real
        # per-molecule neighbour report. The dock is built lazily on the first
        # selection with an overlap seam so the default shell stays light, and it is
        # refreshed from _on_list_row_changed as the curator moves between molecules.
        self._overlap_seam = overlap
        self._overlap_dock: Any | None = None
        self._overlap_dock_widget: Any | None = None
        # The line that last tied each molecule name to its key in the message log (#1934):
        # the status bar names a molecule as the list does, and the log keeps its key.
        self._logged_keys: dict[str, tuple[str, Any]] = {}
        # The embedded napari movie panel (#356, PRD §7.3). It is built when an opened
        # project has a movie whose file can be opened, docked in Curate and correct, and
        # torn down with the project, so a bare shell never builds a napari Viewer. The
        # shell's movie switcher, not the panel's own, chooses the movie: the shell owns
        # the switcher (it is a focus surface of the curation keys), and the panel's
        # ``switcher`` property is never built. ``_movie_rows`` maps a switcher row to the
        # panel's index of that movie; a movie that cannot be shown has no entry.
        self._movie_panel: Any | None = None
        self._movie_dock_widget: Any | None = None
        # The /molecules row the project opened on, until the user goes to another row or to its
        # spot: its movie shows whole, and a sort of the list leaves the view as it is (#2145).
        self._opened_on: int | None = None
        self._movie_readers: list[Any] = []
        # The reader of each shown movie by ``movie_id``, with the place it was opened from,
        # so a rebuild of the panel keeps the readers of the movies whose place did not
        # change (#1563); and the movies whose open failed although their file is there, so
        # the next ``refresh_movies`` opens them again.
        self._movie_reader_of: dict[str, tuple[tuple[Any, ...] | None, Any]] = {}
        self._movie_open_failed: set[str] = set()
        # The refusals already said for the open project, so a movie that fails again each time
        # Curate is shown does not repeat its warning (#2197).
        self._movie_refusals_said: set[tuple[Path | None, str, str]] = set()
        self._project_movies: list[Any] = []
        self._movie_rows: dict[int, int] = {}
        self._movie_aperture_radius: float | None = None
        # Movies found again on this computer (#638), by checksum, for this session; with a
        # preferences file they are remembered there too.
        self._movie_locations: dict[str, Any] = {}
        # The trace↔movie round-trip (#357, PRD §7.3): a RoundTripNavigator over the
        # panel, rebuilt with the molecule list. ``_roundtrip_rows`` maps a navigator
        # molecule index to its list row and ``_roundtrip_site_of_row`` the reverse; a
        # molecule with no spot in a shown movie has no entry. ``_roundtrip_error`` says
        # why there is no navigator when building one failed. ``_selecting_from_movie``
        # is set while a canvas click selects a row, so that selection does not move
        # the camera the user just clicked in.
        self._roundtrip: Any | None = None
        self._roundtrip_rows: list[int] = []
        self._roundtrip_site_of_row: dict[int, int] = {}
        self._roundtrip_error: str | None = None
        self._selecting_from_movie = False
        # Synchronized scrubbing (#366): a FrameLink between the trace dock's frame
        # cursor and the movie panel's frame, built with the round-trip. Whether it is
        # on is Curate and correct's own state (its Curation menu toggles it), kept for
        # this window only: it is not a preference and does not outlive the shell.
        self._frame_link: Any | None = None
        self._frame_link_enabled = True
        # The condition-validation seam: the .tether Project whose provisional
        # per-molecule condition_ids the &Process menu's Conditions confirms/corrects (§7.6).
        # None (no project) makes the menu report that a project must be loaded; a real
        # Project wires ConditionValidationDialog over the headless re-key core (§5.1).
        self._conditions = conditions
        # The currently open modal wrapper, retained so timer-detected lock loss can
        # reject it before its stale Project handle reaches another write action.
        self._active_conditions_dialog: Any | None = None
        # The summary of the last correction pass (#360), shown non-modal, or None.
        self._correction_summary: Any | None = None
        # The total correction failure the open project records (#361), as last read, the
        # (project, failure) the user declined, and the open manual α and γ dialog.
        self._correction_failure: Any | None = None
        # The Factor review dock of Curate and correct (#930), built with the sections.
        self._factor_review: Any | None = None
        # The pages in the docks of Analyze (#935): each reads the project again, with its
        # ``refresh``, when the readiness is read again, and turns its controls off and on, with
        # its ``sync_controls``, when a task starts or ends.
        self._analysis_pages: list[Any] = []
        self._failure_declined: tuple[Path, str] | None = None
        self._manual_factor_dialog: Any | None = None
        # A fit abandoned by shell close remains a writer until its Future settles.
        # Keep that Future separate from the visible idealization state so the
        # nonce-safe release timer waits for the writer and retries teardown errors.
        self._session_release_future: Any | None = None
        # What this computer remembers between launches (#628, ADR-0122): recent
        # projects, the molecule selected at close, the layout and the curator name.
        # None (a bare or test shell) remembers nothing; tether-gui passes the per-user
        # file of tether.gui.preferences. Nothing of it is written into a project.
        self._preferences_file = preferences_file
        # The curator name set for new labels, or None: then the project writes the
        # operating-system user, exactly as before #628.
        self._curator_name: str | None = (
            None if preferences_file is None else preferences.curator_name(preferences_file)
        )
        # How much detail the window shows, Simple or Expert (#1923): one object with the
        # level and its changed signal, which each page that follows it reads (``detail``).
        self._detail = preferences.DetailLevel(
            preferences.DEFAULT_DETAIL_LEVEL
            if preferences_file is None
            else preferences.detail_level(preferences_file)
        )
        # The level at the start: the Extraction page takes its first size from it (#2260).
        self._first_level = self._detail.level
        # The Curate movie viewer follows the level too (#1949).
        self._detail.changed.connect(self._level_movie_panel)
        # So do the plot list of Analyze, which shows each plot's code at the Expert level
        # (#1974), and the settings of its plots (#1975).
        self._analysis_section.set_detail_level(self._detail.level)
        self._detail.changed.connect(self._analysis_section.set_detail_level)
        self._preferences_dialog: Any | None = None

        self._window = _main_window()
        self._window.setWindowTitle(_APP_NAME)
        # Refresh a writable GUI session well before the canonical 30-minute
        # staleness boundary. Retained refresh preserves the acquisition nonce and
        # refuses a vanished/replaced sidecar, keeping long fits bound to one epoch.
        from tether.project.lock import DEFAULT_STALENESS_TIMEOUT_S

        self._lock_refresh_timer = QtCore.QTimer()
        self._lock_refresh_timer.setInterval(max(1000, int(DEFAULT_STALENESS_TIMEOUT_S * 1000 / 3)))
        self._lock_refresh_timer.timeout.connect(self._refresh_project_lock)
        self._lock_release_timer = QtCore.QTimer()
        self._lock_release_timer.setInterval(_LOCK_RELEASE_RETRY_MS)
        self._lock_release_timer.timeout.connect(self._retry_session_release)
        # Judge a refused lock again once it can become stale (#626), so the banner
        # offers Take over without a reopen.
        self._lock_recovery_timer = QtCore.QTimer()
        self._lock_recovery_timer.setSingleShot(True)
        self._lock_recovery_timer.timeout.connect(self._recheck_lock_recovery)
        self._analysis_refresh_timer = QtCore.QTimer()
        self._analysis_refresh_timer.setSingleShot(True)
        self._analysis_refresh_timer.setInterval(_HISTOGRAM_REFRESH_DEBOUNCE_MS)
        self._analysis_refresh_timer.timeout.connect(self._run_queued_analysis_refresh)
        self._readiness_refresh_timer = QtCore.QTimer()
        self._readiness_refresh_timer.setSingleShot(True)
        self._readiness_refresh_timer.setInterval(_READINESS_REFRESH_DEBOUNCE_MS)
        self._readiness_refresh_timer.timeout.connect(self._run_queued_readiness_refresh)
        # Fits the docks of the section once the running step is done (#1954). A timer of its
        # own: one of `QTimer.singleShot` keeps a window closed before it alive.
        self._fit_timer = QtCore.QTimer()
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._fit_shown_section)
        # The screen and the size chosen for a window with no stored layout, until it is known
        # on which screen the window shows (#2290); `None` when there is nothing to correct.
        self._first_choice: tuple[Any, QtCore.QSize] | None = None
        self._first_screen_timer = QtCore.QTimer()
        self._first_screen_timer.setSingleShot(True)
        self._first_screen_timer.setInterval(_FIRST_SCREEN_MS)
        self._first_screen_timer.timeout.connect(self._keep_first_size)
        self._states_refresh_due = False
        # Reads of the project that wait until no background task runs (`_read_when_free`).
        self._held_reads: list[Callable[[], object]] = []
        # Why the shown molecule has no idealized path, or None; and what the status bar says
        # of it beside another message, None while the project stores no model (#2132).
        self._no_path_reason: str | None = None
        self._no_path_note: str | None = None
        # The state counts of each model a fit wrote this session (#1972): the project they
        # belong to, and per model name, oldest first, each fitted molecule key's count.
        self._fitted_state_counts: tuple[Any, dict[str, dict[str, int]]] = (None, {})

        # Central surface: the pyqtgraph trace dock, behind the start page that shows
        # while no project is open and no molecules are loaded (#629).
        from tether.gui.start_page import StartPage

        self._trace_dock = TraceDock()
        # The path of the project load_project opened, or None (no project open).
        self._project_path: Path | None = None
        # Where each save dialog starts: the open project's folder, else the last folder of
        # that kind of file, else the work folder of Preferences (#1945).
        self._folders = preferences.DialogFolders(
            self._preferences_file,
            project=lambda: self._project_path,
            documents=_documents_folder,
        )
        # The readiness of each stage of the open project (#896), read on each open.
        self._readiness: Any | None = None
        # The controls that declare a stage as their requirement (#898), in the order made.
        self._requirement_gates: list[RequirementGate] = []
        # Prepare's page and its Import dock's page, both None until `_build_prepare`; and
        # whether they still wait to read the open project, as a task has its file (#2260).
        self._extraction: Any | None = None
        self._import_page: Any | None = None
        self._prepare_waits = False
        # The corrected review page of Curate and correct and the gate of its Finish review
        # (#931), made when the section's docks are built.
        self._review_page: Any | None = None
        self._finish_review_gate: RequirementGate | None = None
        self._apply_version_gate: RequirementGate | None = None
        # The gates of Mark stale and Calculate again (#1840).
        self._calibration_changed_gate: RequirementGate | None = None
        self._calculate_again_gate: RequirementGate | None = None
        # The intensity_quantity that open used, so a lock recovery reopens the same
        # trace layer rather than load_project's default (#1097).
        self._intensity_quantity = "corrected"
        # True after the stored α and γ could not be read again: the trace panel's corrected
        # E stays off until a read succeeds, rather than drawing factors it cannot check (#362).
        self._corrections_unread = False
        # The /traces layer the shown traces were read from: load_project's, set after its
        # traces. None for views handed to set_molecules, whose layer the shell cannot know,
        # and while an open has set the new project but not yet its traces. Only traces on
        # the "corrected" layer take factors or draw corrected E (#362).
        self._traces_layer: str | None = None
        # Every way in (#1929). Only an installed copy has the sample movie (#665): any other
        # gives the page no such action, so it shows no dead control.
        has_sample = sample_data.bundled_sample() is not None
        self._start_page = StartPage(
            on_open=lambda: self._open_project_dialog(),
            on_tutorial=self.open_tutorial,
            on_new_from_movie=lambda: self.new_project_from_movie(),
            on_import=lambda: self.import_deeplasi_bundle(),
            on_open_recent=lambda path: self.load_project(path),
            recent_projects=lambda: self.recent_projects(),
            on_sample_data=(lambda: self.open_sample_data()) if has_sample else None,
        )
        # The page of the Curate and correct section: the start page while nothing is
        # loaded, else the trace dock. The section stack itself is built further down.
        self._curate_stack = QtWidgets.QStackedWidget()
        self._curate_stack.addWidget(self._start_page.widget)
        self._curate_stack.addWidget(self._trace_dock.widget)
        # A .tether file dropped anywhere on the window opens it (#629).
        self._window.setAcceptDrops(True)

        # Left browser panel: movie switcher + molecule list + the entry point of the
        # category editor (#633), whose name field is the text entry exempt from the keymap.
        # It scrolls, so its controls do not hold the window higher than a small screen (#2332).
        panel, vbox = scrolled_panel()
        panel.setAccessibleName("Browser")
        panel.setMinimumHeight(_LEAST_BROWSER)
        # No invented movie id: the box lists the open project's /movies rows (#356),
        # stays empty, and is disabled while no project is open (#1031). Its gate says why
        # (#1505), below.
        self._movie_switcher = QtWidgets.QComboBox()
        self._movie_switcher.setAccessibleName("Movie")
        self._movie_switcher.setEnabled(False)
        self._movie_switcher.currentIndexChanged.connect(self._on_movie_switched)
        # Each row's curation state, the progress counts and the filter (#630), in a table
        # whose columns the user picks and sorts without changing the stored order (#1928).
        from tether.gui.molecule_list import MoleculeListView

        self._molecule_view = MoleculeListView(
            movie_name=self._movie_name,
            on_filter_changed=self._on_molecule_filter_changed,
            on_order_changed=self._on_molecule_order_changed,
            on_go_to=self.go_to_molecule,
            stored_columns=(
                None if preferences_file is None else preferences.molecule_columns(preferences_file)
            ),
            on_columns_changed=self._remember_molecule_columns,
            on_finish=lambda: self.finish_curation(),
        )
        self._molecule_list = self._molecule_view.table
        rows = _LIST_ROWS * self._molecule_list.verticalHeader().defaultSectionSize()
        self._molecule_list.setMinimumHeight(self._molecule_list.minimumSizeHint().height() + rows)
        self._molecule_list.currentRowChanged.connect(self._on_list_row_changed)
        # The ranker's pre-sort (#639): "File order" shows the rows in extraction order for
        # this pass, and keeps the scores. It is off, and disabled, until the scores arrive.
        self._file_order_box = QtWidgets.QCheckBox("File order")
        self._file_order_box.setAccessibleName("Show the molecules in file order")
        self._file_order_box.setToolTip(
            "Show the molecules in the order they were extracted, not in the ranker's "
            "order. The scores stay on the rows."
        )
        self._file_order_box.toggled.connect(self._on_file_order_toggled)
        self._categories_button = QtWidgets.QPushButton("Categories…")
        self._categories_button.setAccessibleName("Edit the categories")
        self._categories_button.setToolTip(
            "Add, rename, remove or reorder the categories of the selected molecule's "
            "condition. Keys 1 to 9 give its first nine categories."
        )
        self._categories_button.clicked.connect(lambda: self.show_category_editor())
        self._unreject_button = QtWidgets.QPushButton("Un-reject selected")
        self._unreject_button.setToolTip(
            "Reverse a rejected trace to uncurated and append the reversal to /labels"
        )
        # The opt-in threshold reject (#643, PRD §7.5): never automatic. Its gate keeps it
        # off, and says why, until the ranker's scores arrive.
        self._threshold_button = QtWidgets.QPushButton("Threshold-reject…")
        self._threshold_button.setAccessibleName("Threshold-reject the movie's low scores")
        self._threshold_button.clicked.connect(lambda: self.show_threshold_reject())
        # "Leave rejected molecules out of analysis" (#643, PRD §7.5): on by default. Its boxes
        # are in the layer panel of Analyze and in "Idealize project…" (#1962).
        self._exclude_rejected = True
        # Its text names a path and a computer, which must not hold the window wide (#2144).
        self._read_only_banner = path_label()
        self._read_only_banner.setAccessibleName("Read-only project warning")
        # The theme's style sheet draws it in the "caution" state token.
        self._read_only_banner.setProperty("tetherRole", "caution")
        self._read_only_banner.hide()
        # OneDrive/SharePoint sync-conflict siblings of the open project (PRD §5.4,
        # detect-and-surface): a non-blocking warning, never a dialog or a refusal.
        # File names are shown as written: a name holding "<b>" must not become markup.
        self._conflict_copy_banner = path_label()
        self._conflict_copy_banner.setAccessibleName("Sync-conflict copy warning")
        self._conflict_copy_banner.setProperty("tetherRole", "caution")
        self._conflict_copy_banner.hide()
        # The total-correction-failure banner (#361, PRD §7.2): a non-blocking warning with
        # its two recovery actions, never a dialog. It is a widget of its own in the same
        # column as the read-only banner, so both can show at once and never overlap.
        self._failure_banner = QtWidgets.QWidget()
        self._failure_banner.setObjectName("correction-failure-banner")
        failure_column = QtWidgets.QVBoxLayout(self._failure_banner)
        failure_column.setContentsMargins(0, 0, 0, 0)
        self._failure_text = QtWidgets.QLabel()
        self._failure_text.setWordWrap(True)
        self._failure_text.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._failure_text.setProperty("tetherRole", "caution")
        failure_column.addWidget(self._failure_text)
        self._donor_only_button = QtWidgets.QPushButton("Load a donor-only sample…")
        self._donor_only_button.setAccessibleName("Load a donor-only sample")
        self._donor_only_button.setToolTip(
            "Add the movies of a donor-only sample to the Import list of Prepare. Each "
            "file name needs Cy3_only set off by underscores or spaces, as in "
            "WCBN_Cy3_only_001.tif. Extract it with donor-anchored colocalization."
        )
        self._donor_only_button.clicked.connect(lambda: self.load_donor_only_sample())
        self._manual_factor_button = QtWidgets.QPushButton("Enter α and γ…")
        self._manual_factor_button.setAccessibleName("Enter a manual α and γ")
        self._manual_factor_button.setToolTip(
            "Enter a leakage factor α and a γ for one condition, with their source. Its "
            "molecules are then corrected and marked manual."
        )
        self._manual_factor_button.clicked.connect(lambda: self.show_manual_factor_dialog())
        self._keep_apparent_button = QtWidgets.QPushButton("Keep apparent E")
        self._keep_apparent_button.setAccessibleName("Keep apparent E and hide the banner")
        self._keep_apparent_button.setToolTip(
            "Decline both: the project stays in apparent E as it is, and nothing is written."
        )
        self._keep_apparent_button.clicked.connect(lambda: self.keep_apparent_e())
        failure_actions = QtWidgets.QHBoxLayout()
        failure_actions.addWidget(self._donor_only_button)
        failure_actions.addWidget(self._manual_factor_button)
        failure_actions.addWidget(self._keep_apparent_button)
        failure_actions.addStretch(1)
        failure_column.addLayout(failure_actions)
        self._failure_banner.hide()
        # Off without a writable, idle session or with nothing to recover from (G03).
        self._manual_factor_gate = self.require(
            self._manual_factor_button, PROJECT_OPEN, rule=self._manual_factors_unavailable
        )
        # The banner's lock actions (#626), shown only when the lock allows one.
        self._recover_button = QtWidgets.QPushButton("Recover")
        self._recover_button.setAccessibleName("Recover the project lock")
        self._recover_button.setToolTip(
            "A Tether session of yours on this computer stopped without releasing the "
            "lock. Take the lock and reopen the project writable."
        )
        self._recover_button.clicked.connect(lambda: self.recover_project_lock())
        self._recover_button.hide()
        self._take_over_button = QtWidgets.QPushButton("Take over…")
        self._take_over_button.setAccessibleName("Take over the project lock")
        self._take_over_button.setToolTip(
            "The lock holder has been idle past the staleness timeout. Take the lock "
            "after a typed confirmation; the holder's unsaved work can be lost."
        )
        self._take_over_button.clicked.connect(lambda: self.take_over_project_lock())
        self._take_over_button.hide()
        # Shown with every read-only banner (#637, PRD §7.10): curation is never blocked
        # while another curator holds the lock.
        self._own_copy_button = QtWidgets.QPushButton("Curate into my own copy…")
        self._own_copy_button.setAccessibleName("Curate into my own copy")
        self._own_copy_button.setToolTip(
            "Make a personal copy of this project and curate in it. The project itself is "
            "only read. Its owner merges your labels back with File, Merge labels from."
        )
        self._own_copy_button.clicked.connect(lambda: self.curate_into_own_copy())
        self._own_copy_button.hide()
        # Section titles use the heading font (Red Hat Display, else the system font).
        self._section_titles = [QtWidgets.QLabel(t) for t in ("Movie", "Molecules", "Categories")]
        for title in self._section_titles:
            title.setFont(theme.heading_font())
        movie_title, molecules_title, category_title = self._section_titles
        vbox.addWidget(movie_title)
        vbox.addWidget(self._movie_switcher)
        # Off with no project open, and off while the project has no movie (#1505).
        self._movie_gate = self.require(
            self._movie_switcher,
            PROJECT_OPEN,
            rule=lambda: None if self._project_movies else _NO_MOVIE_TEXT,
        )
        # Add selection and Remove of the Analyze page name the missing project too.
        self._analysis_section.gate_buttons(self.require)
        # The apparent/corrected E choice (#362): off with no project open, and off until the
        # correction state allows the corrected view. One choice drives both views.
        self._trace_dock.gate_efficiency(self.require)
        # The seconds axis names the missing project or verified frame time (#2625).
        self._trace_dock.gate_time_axis(
            self.require, lambda key: any(m.movie_id == key for m in self._project_movies)
        )
        self._analysis_section.gate_efficiency(self.require)
        self._trace_dock.connect_efficiency(self._analysis_section.set_efficiency)
        self._analysis_section.connect_efficiency(self._trace_dock.set_efficiency)
        # A click on the box of Analyze, or an opened composition (#1894), makes the choice.
        self._analysis_section.connect_include_rejected(
            lambda include: self.set_exclude_rejected(not include)
        )
        # The mouse edits of the analysis window (#1956): stored as the window keys store.
        self._trace_dock.connect_window_edge(self._set_window_edge)
        # The calibration band's view option (#1958): as stored, and each click stored.
        self._follow_calibration_band_preference()
        # The trace panel's View options (#1960): as stored, and each click stored.
        self._follow_trace_parts_preference()
        vbox.addWidget(self._read_only_banner)
        lock_actions = QtWidgets.QHBoxLayout()
        lock_actions.addWidget(self._recover_button)
        lock_actions.addWidget(self._take_over_button)
        lock_actions.addWidget(self._own_copy_button)
        lock_actions.addStretch(1)
        vbox.addLayout(lock_actions)
        vbox.addWidget(self._conflict_copy_banner)
        vbox.addWidget(self._failure_banner)
        vbox.addWidget(molecules_title)
        # The counts, with **Finish curation** beside them (#1927).
        vbox.addWidget(self._molecule_view.progress_row)
        self.require(self._molecule_view.finish_button, "traces")
        vbox.addWidget(self._molecule_view.filter_box)
        self.require(self._molecule_view.filter_box, "traces")
        vbox.addWidget(self._file_order_box)
        # Its gate keeps it off, and says why, until the ranker's scores arrive.
        self._file_order_gate = self.require(
            self._file_order_box, "traces", rule=self._file_order_unavailable
        )
        vbox.addWidget(self._molecule_view.toolbar)
        self.require(self._molecule_view.go_to_field, "traces")
        # On only while a column sorts the table; its gate says why it is off (#1928).
        self._ranker_order_gate = self.require(
            self._molecule_view.ranker_order_button, "traces", rule=self._ranker_order_unavailable
        )
        vbox.addWidget(self._molecule_view.order_bar)
        vbox.addWidget(self._molecule_list, stretch=1)
        vbox.addWidget(category_title)
        vbox.addWidget(self._categories_button)
        self.require(self._categories_button, "traces")
        vbox.addWidget(self._unreject_button)
        vbox.addWidget(self._threshold_button)
        self._threshold_gates.append(
            self.require(self._threshold_button, "traces", rule=self._threshold_reject_unavailable)
        )
        # The list comes before the filter box in the focus chain, so a window that
        # takes focus (the browser floated, the app activated) never gives it to the box
        # first: the box keeps its own keys, and the curation keys must act there at once.
        # The box is one Tab after the list.
        QtWidgets.QWidget.setTabOrder(self._molecule_list, self._molecule_view.filter_box)
        self._browser_panel = panel
        _keep_focus_in_sight(panel)

        # The sections (#341, ADR-0116): the central widget of the one QMainWindow is a
        # QStackedWidget with one page per registered section, and each dock belongs to
        # one section and shows only while that section is current. A section switch
        # changes only which page and which docks show; it never touches the session lock.
        # The reconciliation page of a new trace generation (#923), while it is open.
        self._generation_page: GenerationReconcilePage | None = None
        self._sections = self._build_sections()
        self._section_stack = QtWidgets.QStackedWidget()
        self._section_pages: dict[str, Any] = {}
        self._shown_sections = self._sections.visible_sections()
        self._section_docks: dict[str, list[Any]] = {s.id: [] for s in self._shown_sections}
        # Whether a dock of a section that is not current shows again when its section does;
        # kept so a dock the user closed stays closed across a switch.
        self._dock_restore: dict[Any, bool] = {}
        # The docks that show nothing without a project, set once they are built below, and
        # whether they are hidden for that reason now (#1931).
        self._project_docks: tuple[Any, ...] = ()
        self._project_docks_held = False
        # Each dock's default area, so View -> Reset layout can return a dock built after
        # the default layout was captured to its default place too (#628).
        self._dock_default_area: dict[Any, Any] = {}
        # The docks the stored layout names as hidden only by their section; a dock built
        # after the restore reads it too (#628).
        self._stored_section_hidden: set[str] = set()
        # The docks that the default layout has closed (#935), by object name.
        self._docks_that_start_closed: set[str] = set()
        # Every dock the restored layout places, so a launch that never builds one keeps
        # it in the layout it stores (#1933).
        self._stored_docks: set[str] = set()
        # The width of each side dock area of each section that has shown with its docks: what
        # their controls need (#1933), or what the user made of it. Qt keeps one width for each
        # dock area, which the sections share, so a section that shows again gets its own back,
        # on the next launch too (#2289).
        self._section_widths: dict[str, dict[Any, int]] = {}
        # The height of each dock of a side area that several docks share, by object name, as
        # the section last showed it. Qt divides the height anew each time docks come back
        # (#2145).
        self._section_heights: dict[str, dict[str, int]] = {}
        # The sections that have their widths now, and those whose widths a stored layout
        # gave: a dock built later leaves these as the user had them.
        self._fitted_sections: set[str] = set()
        self._stored_sections: set[str] = set()
        self._section: str = _DEFAULT_SECTION
        # The menu entries that a curation key runs too, each with its command (#1932): their
        # texts show the current key.
        self._key_actions: list[tuple[Any, Command]] = []
        # The menus of each section (#342), filled when the menu bar is built below.
        self._section_menus: dict[str, list[Any]] = {s.id: [] for s in self._shown_sections}
        # The help (#1938): the ? of each section on the section bar, filled with the View
        # menu; the first-use hint that shows, if any; and whether hints show at all.
        self._section_help: dict[str, Any] = {}
        self._hint_card: Any | None = None
        self._first_use_hints = bool(first_use_hints)
        dock_widgets: dict[tuple[str, str], Any] = {}
        for spec in self._shown_sections:
            # Prepare starts empty: its docks take their places in the layout now, and
            # `_build_prepare` fills them and the page when they are first needed (#2260).
            later = spec.id == PREPARE_SECTION
            page = QtWidgets.QWidget() if later else spec.central(self)
            self._section_stack.addWidget(page)
            self._section_pages[spec.id] = page
            for dock in spec.docks:
                content = QtWidgets.QWidget() if later else dock.factory(self)
                dock_widgets[spec.id, dock.id] = self._attach_section_dock(
                    spec.id, dock.title, content, dock.area, starts_open=dock.starts_open
                )
        self._window.setCentralWidget(self._section_stack)
        # The section bar (#897): the sections for the mouse, then the guided next step.
        # It is built here so the default layout kept below holds it; the actions are
        # added with the View menu.
        self._section_bar = self._window.addToolBar("Sections")
        self._section_bar.setObjectName("sections-toolbar")
        self._section_bar.setMovable(False)
        # The bar is the way to the sections, so the window's dock menu cannot hide it.
        self._section_bar.toggleViewAction().setVisible(False)
        self._browser_dock = dock_widgets[_DEFAULT_SECTION, "browser"]
        # The Factor review dock (#930) shares the Browser's place as a tab: it takes no room
        # of its own beside the trace view, and the Browser shows first.
        self._factor_review_dock = dock_widgets[CURATE_SECTION, "factor-review"]
        self._window.tabifyDockWidget(self._browser_dock, self._factor_review_dock)
        self._browser_dock.raise_()
        # The docks built later (Movie, Overlap, Ranker, Similar) exist only while a project
        # is open, so only the ones built here need hiding without one (#1931).
        self._project_docks = tuple(self._section_docks[CURATE_SECTION])
        self._show_section(_DEFAULT_SECTION)
        # Build the window-wide Messages dock before saving the default layout (#627).
        from tether.gui.messages import Level, MessageCenter, MessagesPanel

        self._messages = MessageCenter(self._window, main_controls=self._main_controls)
        self._messages_panel = MessagesPanel(self._messages)
        self._messages_dock = QtWidgets.QDockWidget("Messages", self._window)
        self._messages_dock.setObjectName("messages")
        self._messages_dock.setWidget(self._messages_panel.widget)
        self._messages_dock.toggleViewAction().setText("&Messages")
        self._window.addDockWidget(
            getattr(QtCore.Qt.DockWidgetArea, DockArea.BOTTOM.qt_name), self._messages_dock
        )
        self._messages_dock.hide()
        self._give_dock_help(self._messages_dock)
        # Each dialog of the window gets its ? and F1 when it first shows (#1938); the first
        # show of the window shows the hint of its section.
        from tether.gui.help_links import HelpWatcher

        # The figure of Analyze: the notices of the page are above it, so the hint starts at
        # its top and covers none of them (#2211). It moves when a notice shows or wraps.
        self._analysis_figure = self._analysis_section.widget.findChild(QtWidgets.QStackedWidget)
        self._help_watcher = HelpWatcher(
            self._window,
            self.open_help,
            shown=lambda: self._show_hint(self._section),
            pages=(self._section_stack, self._analysis_figure),
            page_moved=self._place_hint,
        )
        # The default layout, kept before a stored one is restored, for View -> Reset
        # layout (#628). A window never shown reports Qt's placeholder size, and adjustSize
        # gives it a real one, so the docks have sizes to keep. The size a fresh launch shows
        # is set at the end, once the section bar and the status bar are filled (#1930).
        self._window.adjustSize()
        self._default_state = self._window.saveState(_LAYOUT_VERSION)
        self._default_docks = set(self._dock_default_area)

        # Curation controller + keymap + the application-level event filter.
        self._controller = CurationController(self._build_handlers())
        self._unreject_button.clicked.connect(
            lambda: self._controller.dispatch(Command(CurationAction.UNREJECT))
        )
        # The trace dock's Set reason (#1496) writes through the label reject command. Its
        # controls need an open project, and a gate says what else they are waiting for.
        self._trace_dock.reject_reason.connect_apply(self._on_reject_reason_chosen)
        self._trace_dock.reject_reason.gate(self.require)
        # The tag row (#634) writes through the tag service functions; its field needs an
        # open project, and a gate says what else it waits for.
        self._trace_dock.tags.connect_add(self._on_tag_added)
        self._trace_dock.tags.connect_remove(self._on_tag_removed)
        self._trace_dock.tags.gate(self.require)
        # The saved keymap (#635): tether-gui passes default_keymap_path(); a bare or test
        # shell passes nothing and starts with the defaults. A file that cannot be used
        # gives the defaults and one message, and stays as it is on disk.
        self._keymap_file = keymap_file
        self._keymap, self._keymap_error = _load_keymap(keymap_file)
        self._keymap_editor: Any | None = None
        self._event_filter = CurationEventFilter(
            self._controller,
            self._keymap,
            focus_dock=self._trace_dock.widget,
            scope_window=self._window,
            scope_widgets=(self._browser_dock,),
            # The curation keys act only in a section with the curation scope (#342).
            scope_active=self._curation_keys_active,
        )
        self._event_filter.install()
        self._closed = False

        # A host may reuse QApplication or disable quit-on-last-window. Observe the
        # exposed QMainWindow's Close event directly so its session lock and the
        # application-wide shortcut filter never outlive the visible shell.
        outer = self

        drag_events = (QtCore.QEvent.Type.DragEnter, QtCore.QEvent.Type.DragMove)
        # A window may get only the second one: see `_shown_screen`.
        screen_events = (
            QtCore.QEvent.Type.ScreenChangeInternal,
            QtCore.QEvent.Type.DevicePixelRatioChange,
        )

        class _WindowCloseFilter(QtCore.QObject):
            def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802
                event_type = event.type()
                if event_type == QtCore.QEvent.Type.Close:
                    outer._close(close_window=False)
                elif event_type in screen_events:
                    # Once Qt is done with the change.
                    QtCore.QTimer.singleShot(0, outer._follow_first_screen)
                elif event_type in drag_events and _local_paths(event.mimeData()):
                    # Accept any local file so the drop arrives and a wrong type gets
                    # its one refusal message (rather than a silent no-entry cursor).
                    event.acceptProposedAction()
                    return True
                elif event_type == QtCore.QEvent.Type.Drop:
                    paths = _local_paths(event.mimeData())
                    if paths:
                        event.acceptProposedAction()
                        outer.open_dropped(paths)
                        return True
                return False

        self._window_close_filter = _WindowCloseFilter(self._window)
        self._window.installEventFilter(self._window_close_filter)

        # QApplication teardown is the second lifecycle route (for hosts that
        # quit without first sending the main window a Close event).
        self._app = QtWidgets.QApplication.instance()
        self._app.aboutToQuit.connect(self.close)

        # File menu: open a produced/extracted .tether live in this shell for
        # curation + the project fit — the store<->shell hookup (§7.8, FR-LEGACY;
        # the general capability the M7 Deep-LASI wizard hands off into).
        # Open / Close project / Quit carry the platform's standard keys (#629); every
        # one has a modifier, so none shadows a bare curation key (§7.3).
        std = QtGui.QKeySequence.StandardKey
        self._file_menu = self._window.menuBar().addMenu("&File")
        # The two ways into a project that the start page offers too (#1932): a movie, which
        # goes to Prepare, and the import wizard.
        self._act_new_project = self._file_menu.addAction("Ne&w project from a movie…")
        self._act_new_project.triggered.connect(lambda: self.new_project_from_movie())
        self._act_open_project = self._file_menu.addAction("&Open project…")
        _set_standard_shortcuts(self._act_open_project, std.Open, "Ctrl+O")
        self._act_open_project.triggered.connect(self._open_project_dialog)
        self._act_close_project = self._file_menu.addAction("&Close project")
        _set_standard_shortcuts(self._act_close_project, std.Close, "Ctrl+W")
        self._act_close_project.triggered.connect(self.close_project)
        self._act_close_project.setEnabled(False)
        # File -> Open recent (#628): the last projects opened on this computer, newest
        # first; one whose file is missing shows disabled, with its path.
        self._recent_menu = QtWidgets.QMenu("O&pen recent", self._window)
        self._file_menu.insertMenu(self._act_close_project, self._recent_menu)
        self._recent_menu.aboutToShow.connect(self._sync_recent_menu)
        self._sync_recent_menu()
        self._act_import_analysis = self._file_menu.addAction("&Import existing analysis…")
        self._act_import_analysis.triggered.connect(lambda: self.import_deeplasi_bundle())
        # Save as recipe (#899): the requests of the open project's completed jobs, as a
        # recipe file that `tether run` runs again on a new copy of the inputs.
        self._act_save_recipe = self._file_menu.addAction("Save as &recipe…")
        self._act_save_recipe.triggered.connect(self._save_recipe_dialog)
        self._act_save_recipe.setEnabled(False)
        # Merge the labels of personal copies back (#637); on only for a writable session.
        self._act_merge_labels = self._file_menu.addAction("&Merge labels from…")
        self._act_merge_labels.triggered.connect(lambda: self.merge_labels_from())
        self._act_merge_labels.setEnabled(False)
        # File -> Export (#621): the three project exports, from the open project.
        self._build_export_menu()
        self._file_menu.addSeparator()
        # The name written into new labels (#628). Shown in the status bar too, so a
        # user on a shared computer sees whose labels they are writing.
        self._act_curator_name = self._file_menu.addAction("Curator &name…")
        self._act_curator_name.triggered.connect(self._curator_name_dialog)
        # Whether a launch reopens the last project, in the section of its next step
        # (#1159). The answer lives in the preferences file, never in a project.
        self._act_reopen_last = self._file_menu.addAction("Reopen &last project at start")
        self._act_reopen_last.setCheckable(True)
        self._act_reopen_last.setChecked(
            preferences_file is not None and preferences.reopen_last_project(preferences_file)
        )
        self._act_reopen_last.setEnabled(preferences_file is not None)
        self._act_reopen_last.toggled.connect(self.set_reopen_last_project)
        self._file_menu.addSeparator()
        self._act_quit = self._file_menu.addAction("&Quit")
        _set_standard_shortcuts(self._act_quit, std.Quit, "Ctrl+Q")
        self._act_quit.setMenuRole(QtGui.QAction.MenuRole.QuitRole)
        self._act_quit.triggered.connect(self.quit)

        # Edit menu (#632): undo and redo of the curation actions of this session. Each
        # chord has a modifier, so neither shadows a bare curation key (§7.3). A focused
        # text field keeps Ctrl+Z for its own text, as Qt gives it the shortcut first.
        self._edit_menu = self._window.menuBar().addMenu("&Edit")
        self._act_undo = self._edit_menu.addAction("&Undo")
        self._act_undo.setShortcuts([QtGui.QKeySequence("Ctrl+Z")])
        self._act_undo.triggered.connect(self.undo)
        self._act_redo = self._edit_menu.addAction("&Redo")
        self._act_redo.setShortcuts([QtGui.QKeySequence(key) for key in _redo_keys()])
        self._act_redo.triggered.connect(self.redo)
        self._sync_undo_actions()
        # Edit -> Preferences... (#1923): every setting in one window. On macOS Qt moves it
        # to the application menu by its role; the menu entries of each setting stay.
        self._edit_menu.addSeparator()
        self._act_preferences = self._edit_menu.addAction("&Preferences…")
        self._act_preferences.setObjectName("preferences")
        self._act_preferences.setMenuRole(QtGui.QAction.MenuRole.PreferencesRole)
        _set_standard_shortcuts(self._act_preferences, std.Preferences, "Ctrl+,")
        self._act_preferences.triggered.connect(self.show_preferences)

        # The shipped cheat-sheet: it lists the keys that act in the current section (#342).
        self._cheatsheet = CheatSheetOverlay(
            self._keymap,
            parent=self._window,
            unavailable=DEFERRED_ACTIONS,
            note=self._advance_note(),
            live=self._curation_keys_active,
            category_names=self.category_names,
            inactive_text=(
                "The curation keys act only in the "
                f"{self._sections.get(CURATE_SECTION).title} section. To use them, choose "
                f"View → Section → {self._sections.get(CURATE_SECTION).title}."
            ),
        )

        # The menus of the sections (#342): built from each section's MenuSpec, in the
        # order of the registry, between the window's own File and Edit menus and its View and Help
        # menus. A section's menus show only while that section is current.
        menu_bar = self._window.menuBar()
        for spec in self._shown_sections:
            for menu_spec in spec.menus:
                section_menu = menu_bar.addMenu(menu_spec.title)
                section_menu.setObjectName(f"{spec.id}-{menu_spec.id}-menu")
                if menu_spec.populate is not None:
                    menu_spec.populate(self, section_menu)
                self._section_menus[spec.id].append(section_menu)
        self._sync_section_menus()

        # View menu: View -> Theme -> System / Light / Dark (#675) and the palette themes
        # (#1936). The choice is kept in the preferences file (#1923) and create_shell
        # applies it at the next start.
        self._view_menu = self._window.menuBar().addMenu("&View")
        self._theme_menu = self._view_menu.addMenu("&Theme")
        self._theme_group = QtGui.QActionGroup(self._window)
        self._theme_actions: dict[str, Any] = {}
        for value, label in theme.mode_labels():
            brand = value not in theme.PALETTE_THEMES
            if value == next(iter(theme.PALETTE_THEMES)):
                self._theme_menu.addSeparator()
            action = self._theme_menu.addAction(f"&{label}" if brand else label)
            action.setCheckable(True)
            action.setData(value)
            self._theme_group.addAction(action)
            action.triggered.connect(lambda _checked=False, v=value: self.set_theme_mode(v))
            self._theme_actions[value] = action
        self._theme_menu.aboutToShow.connect(self._sync_theme_menu)
        self._sync_theme_menu()
        # View -> Section: one checkable item per visible section (#341), with Ctrl+1,
        # Ctrl+2, ... in the order of the registry. The same actions are the buttons of
        # the section bar, so the mouse and the keyboard open each section the same way
        # (direct navigation, #897). Then the guided next step.
        self._section_menu = self._view_menu.addMenu("&Section")
        self._section_group = QtGui.QActionGroup(self._window)
        self._section_actions: dict[str, Any] = {}
        for number, spec in enumerate(self._shown_sections, start=1):
            action = self._section_menu.addAction(spec.title)
            action.setCheckable(True)
            action.setData(spec.id)
            if number <= 9:
                action.setShortcut(QtGui.QKeySequence(f"Ctrl+{number}"))
            self._section_group.addAction(action)
            action.triggered.connect(lambda _checked=False, s=spec.id: self.set_section(s))
            self._section_actions[spec.id] = action
            self._section_bar.addAction(action)
        self._section_actions[self._section].setChecked(True)
        self._section_menu.addSeparator()
        self._act_next_step = self._section_menu.addAction("Go to the next step")
        self._act_next_step.setObjectName("next-step")
        self._act_next_step.triggered.connect(self.go_to_next_step)
        self._section_bar.addSeparator()
        from tether.gui.tags import elided_label

        self._next_step_label = elided_label("Next step…")
        self._next_step_label.setObjectName("next-step-label")
        self._section_bar.addWidget(self._next_step_label)
        self._section_bar.addAction(self._act_next_step)
        # Qt gives the buttons of a tool bar no focus: let Tab stop on them (#1937). A click
        # still leaves the focus where it was, so the curation keys act on after it.
        for action in (*self._section_actions.values(), self._act_next_step):
            button = self._section_bar.widgetForAction(action)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
            theme.show_focus(button)
        # The ? of each section (#1938): it shows while its section shows.
        from tether.gui import help_links

        for spec in self._shown_sections:
            topic = help_links.SECTION_TOPICS.get(spec.id)
            if topic is not None:
                button = help_links.help_button(topic, self.open_help)
                self._section_help[spec.id] = self._section_bar.addWidget(button)
        self._sync_section_help()
        self._sync_guided()
        self._view_menu.addAction(self._messages_dock.toggleViewAction())
        # View -> Reset layout (#628): the default window size and dock positions, and
        # the stored layout forgotten, so the next launch starts from the default too.
        self._view_menu.addSeparator()
        self._act_reset_layout = self._view_menu.addAction("&Reset layout")
        self._act_reset_layout.triggered.connect(self.reset_layout)

        # View -> Trace colors (#636): the colour-blind-safe set is the default; the
        # classic green and red set is the option. The choice is kept in the settings
        # store (ADR-0123) and create_shell applies it at the next start.
        self._trace_colors_menu = self._view_menu.addMenu("Trace &colors")
        self._trace_colors_group = QtGui.QActionGroup(self._window)
        self._trace_colors_actions: dict[str, Any] = {}
        for value, label in (
            ("safe", "Color-blind &safe (default)"),
            ("classic", "&Classic green and red"),
        ):
            action = self._trace_colors_menu.addAction(label)
            action.setCheckable(True)
            action.setData(value)
            self._trace_colors_group.addAction(action)
            action.triggered.connect(lambda _checked=False, v=value: self.set_trace_colors(v))
            self._trace_colors_actions[value] = action
        self._trace_colors_menu.aboutToShow.connect(self._sync_trace_colors_menu)
        self._sync_trace_colors_menu()

        # Help menu (#629): the installed version's documentation, the shortcut
        # cheat-sheet and the shortcut editor (#635), the log folder once a log
        # exists, and the About box with the build a bug report needs.
        self._help_menu = self._window.menuBar().addMenu("&Help")
        # F1 opens the guide of what has the focus (#1938); Documentation opens the start.
        self._act_page_help = self._help_menu.addAction("Help for this &page")
        _set_standard_shortcuts(self._act_page_help, std.HelpContents, "F1")
        self._act_page_help.triggered.connect(self.open_page_help)
        self._act_documentation = self._help_menu.addAction("&Documentation")
        self._act_documentation.triggered.connect(self.open_documentation)
        if has_sample:
            self._act_sample_data = self._help_menu.addAction("Open sa&mple data")
            self._act_sample_data.triggered.connect(lambda _checked=False: self.open_sample_data())
        self._act_shortcuts = self._help_menu.addAction("Keyboard &shortcuts…")
        self._act_shortcuts.triggered.connect(self.show_cheatsheet)
        self._act_edit_shortcuts = self._help_menu.addAction("&Edit keyboard shortcuts…")
        self._act_edit_shortcuts.triggered.connect(self.show_keymap_editor)
        self._act_log_folder = self._help_menu.addAction("Open &log folder")
        self._act_log_folder.triggered.connect(self.open_log_folder)
        self._help_menu.aboutToShow.connect(self._sync_help_menu)
        self._help_menu.addSeparator()
        self._act_about = self._help_menu.addAction("&About Tether")
        self._act_about.setMenuRole(QtGui.QAction.MenuRole.AboutRole)
        self._act_about.triggered.connect(self.show_about)
        self._about: Any | None = None
        self._sync_help_menu()
        # Each menu action is named after its attribute: _act_hand_off is "hand-off" (#1932).
        for name, action in vars(self).items():
            if name.startswith("_act_") and not action.objectName():
                action.setObjectName(name.removeprefix("_act_").replace("_", "-"))

        # Interface icons (#677): each menu item that has an icon in the brand kit
        # shows it beside its text (never instead of it), in the active theme.
        # Every other menu item keeps text only; later shell work (#341) adds more.
        self._menu_icons: list[tuple[Any, str]] = [
            (self._act_open_project, "project"),
            (self._act_assign_category, "curate"),
            (self._act_hand_off, "hand-off"),
            (self._act_import, "import"),
            (self._act_import_deeplasi, "import"),
            (self._act_validate_conditions, "conditions"),
        ]
        self._apply_menu_icons(theme.current())
        theme.subscribe(self._apply_menu_icons)

        # Busy indicator (#677): the wavefront mark and the task name, at the right
        # of the status bar, while a background task runs (the task service, #343);
        # a task that reports progress, such as the project fit, shows its percentage.
        from tether.gui.indicators import BusyIndicator

        self._busy_indicator = BusyIndicator()
        self._window.statusBar().addPermanentWidget(self._busy_indicator)
        # The fit runs on the background-task service (#343): one worker thread (the
        # sidecar can block for a cold-JIT first run), polled by a main-thread QTimer so
        # the GUI stays live and the overlay draw + status update happen on the main
        # thread. The service sets the wait cursor and drives the busy indicator.
        self._tasks = TaskService(
            poll_ms=_IDEALIZE_POLL_MS, indicator=self._busy_indicator, jobs=self._jobs
        )
        # Locate / download a movie (#638) reads files only, never the project's lock, so it
        # has a worker of its own: a long checksum read never holds up a curation write. It
        # has an indicator of its own too, beside the fit's, so two tasks that overlap each
        # keep their name, progress and Cancel until their own end (#1463).
        self._movie_indicator = BusyIndicator()
        self._window.statusBar().addPermanentWidget(self._movie_indicator)
        self._movie_tasks = TaskService(
            poll_ms=_IDEALIZE_POLL_MS, indicator=self._movie_indicator, jobs=self._jobs
        )
        # The ranker's fit (#639) opens no project file, so it has a worker of its own too:
        # it never holds up a curation write or the project fit.
        self._rank_indicator = BusyIndicator()
        self._window.statusBar().addPermanentWidget(self._rank_indicator)
        self._rank_tasks = TaskService(
            poll_ms=_IDEALIZE_POLL_MS, indicator=self._rank_indicator, jobs=self._jobs
        )
        self._curator_label = QtWidgets.QLabel()
        self._curator_label.setAccessibleName("Curator name")
        self._window.statusBar().addPermanentWidget(self._curator_label)
        # Which locked project a personal copy is of (#637); hidden for any other session.
        self._personal_copy_label = QtWidgets.QLabel()
        self._personal_copy_label.setAccessibleName("Personal copy")
        self._personal_copy_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._personal_copy_label.hide()
        self._window.statusBar().addPermanentWidget(self._personal_copy_label)
        self._sync_curator_label()
        # The Jobs indicator (#1926), at the right of the status bar: it counts the jobs of
        # the session and opens their panel. The first line a job's outcome posts is its
        # result line; a job whose outcome posts none gets one line from the panel.
        from tether.gui.jobs_panel import JobsIndicator, JobsPanel

        self._jobs_panel = JobsPanel(
            self._jobs, self._window, open_section=self.set_section, post=self._status
        )
        self._jobs_indicator = JobsIndicator(self._jobs, self._jobs_panel)
        self._window.statusBar().addPermanentWidget(self._jobs_indicator)
        self._messages.subscribe(lambda message: self._jobs.note_line(message.text))

        # No project is open yet, so the project docks hide now (#1931): shown, they would hold
        # the window larger than the size it is given below.
        self._sync_start_page()
        self._window.layout().activate()
        # The size of a window with no stored layout (#1930). What the section bar and the
        # start page need is read once, now, so View -> Reset layout gives the same size later
        # on the same screen, whatever is open.
        self._first_need = self._read_first_need()
        self._curate_need = self._read_curate_need()
        self._give_first_geometry()
        # The stored layout, last: every dock built at startup exists by now (#628).
        self._restore_layout()

        # The one message of an unusable keymap file (#635), else the ready line. It names no
        # curation key, since no project is open yet and there is nothing to accept (#1931).
        startup_level = Level.WARNING if self._keymap_error is not None else Level.INFO
        self._messages.post(self._keymap_error or _READY_TEXT, startup_level)

    # --- accessors -----------------------------------------------------------

    @property
    def window(self) -> QtWidgets.QMainWindow:
        """The wrapped ``QMainWindow`` hosting the docks, menu bar, and status bar."""
        return self._window

    @property
    def channel_map(self) -> Any:
        """The Calibration menu's actions.

        A [`ChannelMapActions`][tether.gui.calibration.ChannelMapActions] (#353).
        """
        return self._channel_map

    @property
    def trace_dock(self) -> Any:
        """The `TraceDock` on the page of the Curate and correct section."""
        return self._trace_dock

    # --- sections (#341, ADR-0116) -----------------------------------------

    @property
    def sections(self) -> SectionRegistry:
        """The [`SectionRegistry`][tether.gui.sections.SectionRegistry] the shell hosts."""
        return self._sections

    @property
    def section_stack(self) -> QtWidgets.QStackedWidget:
        """The central widget of the window: one page per registered section, in order.

        Reading it builds the page of Prepare, if no switch has yet (#2260).
        """
        self._build_prepare()
        return self._section_stack

    @property
    def section(self) -> str:
        """The id of the section that shows now."""
        return self._section

    @property
    def section_actions(self) -> dict[str, Any]:
        """The checkable **View → Section** actions, by section id."""
        return dict(self._section_actions)

    def section_page(self, section_id: str) -> QtWidgets.QWidget:
        """The page of ``section_id`` in [`section_stack`][]; raise `KeyError` if unknown."""
        self._visible_section(section_id)
        if section_id == PREPARE_SECTION:
            self._build_prepare()
        return self._section_pages[section_id]

    def section_docks(self, section_id: str) -> list[QtWidgets.QDockWidget]:
        """The docks attached to ``section_id`` now, lazily built ones included."""
        self._visible_section(section_id)
        return list(self._section_docks[section_id])

    def _visible_section(self, section_id: str) -> None:
        """Raise `KeyError` unless ``section_id`` is a section the shell shows (#897)."""
        if not self._sections.get(section_id).visible:
            raise KeyError(f"the section {section_id!r} is not shown in this version")

    @property
    def section_bar(self) -> QtWidgets.QToolBar:
        """The section bar: a button per visible section, then the guided next step (#897)."""
        return self._section_bar

    @property
    def next_step_action(self) -> Any:
        """The **Go to** action of the guided mode: it opens the section of the next step.

        It is hidden while it would lead nowhere: in that section, or with none to open (#1935).
        """
        return self._act_next_step

    @property
    def next_step_text(self) -> str:
        """The next step on the section bar, whole: the text of ``tether status``.

        In the section of the step, the control to use follows it (#1935).
        """
        return self._next_step_label.text()

    def go_to_next_step(self) -> str | None:
        """Read the readiness again and open the section of its next step (the guided mode).

        Return the id of the section that shows after, or ``None`` when the next step has no
        section the shell shows (no project, every stage ready, or a hidden section).
        """
        self.refresh_readiness()
        step = guided_step(self._readiness, self._sections)
        if step is None or step.section is None:
            return None
        self.set_section(step.section)
        return step.section

    def go_to_corrections(self) -> str:
        """Open Curate and correct, where the corrections are made (#933).

        This is **Go to corrections** on the Analyze section's apparent-E warning. It reads
        the readiness record again, so a correction made since the last read counts. The
        status bar then names the next step of the corrections stage, when one is left,
        which is the step ``tether status`` gives once the stages before it are done. When
        the corrections are done, it says so. Return the id of the section that shows.
        """
        readiness = self.refresh_readiness()
        self.set_section(CURATE_SECTION)
        if readiness is None:
            return CURATE_SECTION
        try:
            stage = readiness.stage("corrections")
        except (AttributeError, KeyError):
            return CURATE_SECTION
        if stage.action:
            self._status(f"Next correction step: {stage.action}")
        elif stage.state.done:
            self._status(_CORRECTIONS_DONE_TEXT)
        return CURATE_SECTION

    def require(
        self, control: Any, stage: str, *, rule: Callable[[], str | None] | None = None
    ) -> RequirementGate:
        """Disable ``control`` until the stage ``stage`` of the readiness record is done (#898).

        ``control`` is a ``QWidget`` or a ``QAction`` of a section; ``stage`` is a key of
        [`REQUIREMENTS`][tether.gui.requirements.REQUIREMENTS], or
        [`PROJECT_OPEN`][tether.gui.requirements.PROJECT_OPEN] for a control that needs only
        an open project (#1505); an open project whose readiness could not be read still meets
        it. ``rule`` is the control's own rule, read once the stage is done (see
        [`RequirementGate`][tether.gui.requirements.RequirementGate]). The returned
        gate owns the enabled state, the tooltip and the accessible description of the
        control, and its **Go to this step** opens the section of the stage. It follows each
        read of the readiness.
        """
        gate = RequirementGate(
            control,
            stage,
            go_to=self.set_section,
            section_title=self._shown_section_title,
            rule=rule,
            project_open=lambda: self._project_path is not None,
        )
        self._requirement_gates.append(gate)
        gate.update(self._readiness)
        return gate

    @property
    def requirement_gates(self) -> tuple[RequirementGate, ...]:
        """The gates that [`require`][] made, in the order made (#898)."""
        return tuple(self._requirement_gates)

    def _shown_section_title(self, section_id: str) -> str | None:
        """The title of a section the shell shows, or ``None`` for a hidden or unknown one."""
        if section_id not in self._sections or not self._sections.get(section_id).visible:
            return None
        return self._sections.get(section_id).title

    def _sync_guided(self) -> None:
        """Show the next step of the readiness record on the section bar (#897).

        The gated controls (#898) follow the same record, and so does the banner of a
        total correction failure (#361).
        """
        self.sync_correction_failure_banner()
        # A background write may hold the file open in this process: the dock reads it
        # again when that task settles (run_correction_write) or at the next readiness read.
        tasks = getattr(self, "_tasks", None)
        if self._factor_review is not None and (tasks is None or not tasks.busy):
            self._factor_review.refresh()
        if tasks is None or not tasks.busy:
            for page in self._analysis_pages:
                page.refresh()
        self._sync_review_page()
        for gate in self._requirement_gates:
            gate.update(self._readiness)
        self._sync_next_step()

    def _sync_next_step(self) -> None:
        """Show the next step, and **Go to** only while another section shows (#1935)."""
        step = guided_step(self._readiness, self._sections)
        text = "open or import a project" if step is None else step.action
        goes = step is not None and step.section not in (None, self._section)
        if step is not None and step.section == self._section:
            control = _step_control(self._readiness, self._keymap)
            text += f" — {control}" if control else ""
        self._next_step_label.setText(f"Next step: {text}")
        self._next_step_label.setToolTip(self._next_step_label.text())
        self._act_next_step.setText(f"Go to {step.title}" if goes else "Go to the next step")
        self._act_next_step.setVisible(goes)
        self._act_next_step.setEnabled(goes)

    def set_section(self, section_id: str) -> None:
        """Show the section ``section_id``: its page, its docks, and no other section's docks.

        A switch changes only what shows. It does not acquire, refresh or release the session
        lock, and it does not change which write controls are enabled (ADR-0055 governs both,
        unchanged). An unknown or hidden id raises `KeyError` and changes nothing.
        """
        self._visible_section(section_id)
        if section_id == self._section:
            return
        self._show_section(section_id)
        self._section_actions[section_id].setChecked(True)
        self._sync_next_step()
        # An open cheat-sheet follows the section, so it never lists keys that do not act.
        self._cheatsheet.refresh()

    def section_menus(self, section_id: str) -> list[QtWidgets.QMenu]:
        """The menu-bar menus of ``section_id``, in the order of its `MenuSpec`s (#342).

        They show on the menu bar only while ``section_id`` is current; File, View and Help
        are the window's own menus and are in no section's list. Raise `KeyError` if unknown.
        """
        self._visible_section(section_id)
        return list(self._section_menus[section_id])

    @property
    def keymap_active(self) -> bool:
        """Whether the curation keys act now: the current section has the curation scope (#342).

        While it is ``False`` a curation key keeps its native meaning and never reaches the
        [`controller`][], and the cheat-sheet lists no key.
        """
        return self._curation_keys_active()

    def _curation_keys_active(self) -> bool:
        """The section predicate of the event filter and the cheat-sheet (#342)."""
        return self._sections.get(self._section).keymap_scope == CURATION_SCOPE

    def _sync_section_menus(self) -> None:
        """Show the menus of the current section on the menu bar and hide every other one."""
        for section_id, menus in self._section_menus.items():
            for menu in menus:
                menu.menuAction().setVisible(section_id == self._section)

    def _show_section(self, section_id: str) -> None:
        """Make ``section_id`` current: its page in the stack, its docks shown, others hidden.

        The show/hide item of each other section's dock is hidden too, so the window's dock
        menu (a right click on the menu bar) cannot show a dock outside its section.
        """
        if section_id == PREPARE_SECTION:
            self._build_prepare()
        self._keep_dock_sizes()
        for other, docks in self._section_docks.items():
            if other == section_id:
                continue
            for dock_widget in docks:
                if dock_widget not in self._dock_restore:
                    self._dock_restore[dock_widget] = not dock_widget.isHidden()
                dock_widget.hide()
                dock_widget.toggleViewAction().setVisible(False)
        for dock_widget in self._section_docks[section_id]:
            if self._held(dock_widget):
                continue  # it shows once a project opens (#1931)
            dock_widget.toggleViewAction().setVisible(True)
            if self._dock_restore.pop(dock_widget, True):
                dock_widget.show()
        self._section_stack.setCurrentWidget(self._section_pages[section_id])
        self._section = section_id
        self._sync_section_menus()
        if section_id == "analyze":
            # A fit made in another section may have added a model: read the choices again.
            # This draw replaces a redraw queued by a curation burst, which would otherwise
            # land later and put its summary over a newer status message (#1973).
            self._analysis_refresh_timer.stop()
            self._analysis_section.refresh()
        elif section_id == CURATE_SECTION:
            # A movie linked again in Prepare's Import dock is shown from its new place (#1515).
            self.refresh_movies()
        self._fit_section_docks(section_id)
        self._sync_section_help()
        self._show_hint(section_id)

    def _held(self, dock_widget: Any) -> bool:
        """Whether ``dock_widget`` is hidden now because nothing is loaded (#1931)."""
        return self._project_docks_held and dock_widget in self._project_docks

    def _holds(self, section_id: str) -> bool:
        """Whether the docks of ``section_id`` are hidden now for want of a project (#1931)."""
        return self._project_docks_held and section_id == CURATE_SECTION

    def _hold_project_docks(self, hold: bool) -> None:
        """Hide the docks that need a project while the start page shows (#1931).

        A held dock keeps its answer in ``_dock_restore``, as a dock of another section does,
        so the stored layout still says whether the user had it open. Releasing the docks
        puts them back as the stored or default layout has them, and they get their widths
        once the project has built the docks beside them.
        """
        if hold == self._project_docks_held:
            return
        self._project_docks_held = hold
        if hold:
            for dock_widget in self._project_docks:
                if dock_widget not in self._dock_restore:
                    self._dock_restore[dock_widget] = not dock_widget.isHidden()
                dock_widget.hide()
                dock_widget.toggleViewAction().setVisible(False)
            return
        if self._section != CURATE_SECTION:
            return
        for dock_widget in self._project_docks:
            dock_widget.toggleViewAction().setVisible(True)
            if self._dock_restore.pop(dock_widget, True):
                dock_widget.show()
        self._fit_again(CURATE_SECTION)

    def _attach_section_dock(
        self,
        section_id: str,
        title: str,
        widget: Any,
        area: DockArea,
        *,
        starts_open: bool = True,
    ) -> QtWidgets.QDockWidget:
        """Dock ``widget`` into the window as a dock of ``section_id``.

        The dock shows at once when ``section_id`` is current; otherwise it stays hidden
        until that section shows. One that does not start open stays closed until the user
        opens it, or until a stored layout has it open (#935).
        """
        from pyqtgraph.Qt import QtCore, QtWidgets

        dock_widget = QtWidgets.QDockWidget(title, self._window)
        dock_widget.setObjectName(f"{section_id}-{title.lower().replace(' ', '-')}")
        dock_widget.setWidget(widget)
        self._give_dock_help(dock_widget)
        default_area = getattr(QtCore.Qt.DockWidgetArea, area.qt_name)
        self._dock_default_area[dock_widget] = default_area
        if section_id == self._section:
            self._keep_dock_sizes()
        # A dock built after the stored layout was restored takes its stored place (#628);
        # a dock the layout does not know goes to its default area. Restore first:
        # addDockWidget drops the stored placeholder of a dock with the same name.
        # A restored dock keeps its stored visibility, so one the user closed stays closed,
        # unless the layout names it as hidden only by its section.
        restored = self._window.restoreDockWidget(dock_widget)
        if not restored:
            self._window.addDockWidget(default_area, dock_widget)
        if not starts_open:
            self._docks_that_start_closed.add(dock_widget.objectName())
        shown = dock_widget.objectName() in self._stored_section_hidden or (
            not dock_widget.isHidden() if restored else starts_open
        )
        self._section_docks[section_id].append(dock_widget)
        if section_id == self._section:
            dock_widget.setVisible(shown)
        else:
            self._dock_restore[dock_widget] = shown
            dock_widget.hide()
            dock_widget.toggleViewAction().setVisible(False)
        if not restored and section_id not in self._stored_sections:
            # A dock new to the default layout widens its area as a first start does.
            self._section_widths.pop(section_id, None)
        self._fit_again(section_id)
        return dock_widget

    def _fit_again(self, section_id: str) -> None:
        """Have the docks of ``section_id`` get their widths once the running step is done.

        An open project builds several docks and then fills them, so they are fitted once,
        after it (#1954). A window that is not shown has no sizes to fit; `show` fits it.
        """
        self._fitted_sections.discard(section_id)
        if self._window.isVisible():
            self._fit_timer.start(0)

    def _detach_section_dock(self, dock_widget: Any) -> None:
        """Remove a lazily-built dock from the window and from its section.

        Its answer is kept, so the dock built for the next project shows again unless the
        user closed it, whichever section was current when this one went (#1931).
        """
        shown = self._dock_restore.pop(dock_widget, not dock_widget.isHidden())
        if shown:
            self._stored_section_hidden.add(dock_widget.objectName())
        else:
            self._stored_section_hidden.discard(dock_widget.objectName())
        self._dock_default_area.pop(dock_widget, None)
        for docks in self._section_docks.values():
            if dock_widget in docks:
                docks.remove(dock_widget)
        # Last: it can draw the dock's widget, and an error of that draw comes back here (#2196).
        self._window.removeDockWidget(dock_widget)

    def _build_sections(self) -> SectionRegistry:
        """The sections this shell hosts, in the order of page 1 of the design (#897).

        Each factory returns a widget the shell already owns or a plain guide page, so the
        registry adds no second owner of any widget. Prepare and Analyze write to the open
        project in later work (#352 publishes an extraction into it; analysis results are
        stamped into it), so each declares ``writes_project=True``, as Curate and correct does.

        Each section also declares its menus (#342): Import and Calibration (#353) in
        Prepare; Curation and Process (#1932) in Curate and correct; Idealize in Analyze
        (#1978), for the plots that read a fit, and Panels (#935), which opens its docks. Its
        plots are chosen on its page, the plot builder (#374). Only Curate and correct
        declares the curation keymap scope, so the curation keys act only there.
        """
        browser_panel = self._browser_panel
        return SectionRegistry(
            [
                SectionSpec(
                    id=PREPARE_SECTION,
                    title="Prepare",
                    order=1,
                    central=lambda _host: self._build_extraction_page(),
                    writes_project=True,
                    docks=(
                        DockSpec(
                            id="import",
                            title="Import",
                            area=DockArea.LEFT,
                            factory=lambda _host: self._build_import_page(),
                        ),
                    ),
                    menus=(
                        MenuSpec(
                            id="import",
                            title="&Import",
                            populate=lambda _host, menu: self._populate_import_menu(menu),
                        ),
                        MenuSpec(
                            id="calibration",
                            title="Ca&libration",
                            populate=lambda _host, menu: self._populate_calibration_menu(menu),
                        ),
                    ),
                ),
                SectionSpec(
                    id=CURATE_SECTION,
                    title="Curate and correct",
                    order=2,
                    central=lambda _host: self._curate_stack,
                    writes_project=True,
                    docks=(
                        DockSpec(
                            id="browser",
                            title="Browser",
                            area=DockArea.LEFT,
                            factory=lambda _host: browser_panel,
                        ),
                        DockSpec(
                            id="factor-review",
                            title="Factor review",
                            area=DockArea.LEFT,
                            factory=lambda _host: self._build_factor_review(),
                        ),
                        DockSpec(
                            id="corrected-review",
                            title="Corrected review",
                            # On the left, in the width the Browser already takes: a dock
                            # of its own on the right widened the smallest window (#931).
                            area=DockArea.LEFT,
                            factory=lambda _host: self._build_corrected_review_page(),
                        ),
                    ),
                    menus=(
                        MenuSpec(
                            id="curation",
                            title="&Curation",
                            populate=lambda _host, menu: self._populate_curation_menu(menu),
                        ),
                        MenuSpec(
                            id="process",
                            title="&Process",
                            populate=lambda _host, menu: self._populate_process_menu(menu),
                        ),
                    ),
                    keymap_scope=CURATION_SCOPE,
                ),
                SectionSpec(
                    id=ANALYZE_SECTION,
                    title="Analyze",
                    order=3,
                    central=lambda _host: self._analysis_section.widget,
                    writes_project=True,
                    docks=(
                        DockSpec(
                            id="analysis-set",
                            title="Analysis set",
                            area=DockArea.LEFT,
                            factory=lambda _host: self._build_analysis_set_editor(),
                            starts_open=False,
                        ),
                    ),
                    menus=(
                        MenuSpec(
                            id="idealize",
                            title="I&dealize",
                            populate=lambda _host, menu: self._populate_analyze_idealize_menu(menu),
                        ),
                        MenuSpec(
                            id="panels",
                            title="&Panels",
                            populate=lambda _host, menu: self._populate_panels_menu(menu),
                        ),
                    ),
                ),
                SectionSpec(
                    id=DEPOSIT_SECTION,
                    title="Deposit",
                    order=4,
                    central=lambda _host: _guide_page("Deposit", "Deposit is not available yet."),
                    writes_project=True,
                    visible=DEPOSIT_VISIBLE,
                ),
            ]
        )

    def _build_corrected_review_page(self) -> Any:
        """Curate and correct's corrected review page: **Apply version**, **Finish review**.

        Each button needs extracted traces and then its rule: [`_apply_version_unavailable`][],
        [`_finish_review_unavailable`][] or [`_correction_event_unavailable`][], a busy or
        read-only session, the correction states of its line of
        [`STATE_REQUIREMENTS`][tether.gui.requirements.STATE_REQUIREMENTS] (#1966), or the
        refusal of the open project (#1796, #931, #1840).
        """
        from tether.gui.corrected_review import CorrectedReviewPage
        from tether.services.correction_events import (
            calculate_again_refusal,
            calibration_changed_refusal,
        )

        page = CorrectedReviewPage(
            apply=self.apply_correction_version,
            finish=self.finish_review,
            changed=self.calibration_changed,
            again=self.calculate_again,
        )
        self._review_page = page
        self._apply_version_gate = self.require(
            page.apply_button, "traces", rule=self._apply_version_unavailable
        )
        self._finish_review_gate = self.require(
            page.finish_button, "traces", rule=self._finish_review_unavailable
        )
        self._calibration_changed_gate = self.require(
            page.changed_button,
            "traces",
            rule=lambda: self._correction_event_unavailable(
                calibration_changed_refusal, "calibration-changed"
            ),
        )
        self._calculate_again_gate = self.require(
            page.again_button,
            "traces",
            rule=lambda: self._correction_event_unavailable(
                calculate_again_refusal, "calculate-again"
            ),
        )
        self._sync_review_page()
        return page.widget

    @property
    def review_page(self) -> Any | None:
        """The [`CorrectedReviewPage`][tether.gui.corrected_review.CorrectedReviewPage] (#931)."""
        return self._review_page

    def _sync_review_page(self) -> None:
        """Show where the review of the open project stands on its page (a read, no lock).

        In CALIBRATION_APPROVED it also shows the warning of a stale approved version beside
        **Apply version** ([`stale_warning`][tether.gui.corrected_review.stale_warning], #1796),
        and in CORRECTED_REVIEW the warning of a stale dependency of the review
        ([`review_stale_warning`][tether.gui.corrected_review.review_stale_warning], #1840).
        """
        from tether.gui.corrected_review import review_stale_warning, stale_warning
        from tether.services.correction_events import review_stale_dependency
        from tether.services.correction_versions import approved_version_stale_marks
        from tether.services.review import review_status

        page = self._review_page
        if page is None:
            return
        # A background task (a project fit, a correction pass) may hold the file open, here
        # or in the sidecar: the page keeps what it shows and reads again at the next
        # readiness read, as the Factor review dock does.
        tasks = getattr(self, "_tasks", None)
        if tasks is not None and tasks.busy:
            return
        status = None
        warning = None
        if self._project_path is not None:
            try:
                status = review_status(self._project_path)
                if status.state == "CALIBRATION_APPROVED":
                    warning = stale_warning(approved_version_stale_marks(self._project_path))
                elif status.state == "CORRECTED_REVIEW":
                    warning = review_stale_warning(review_stale_dependency(self._project_path))
            except Exception:  # noqa: BLE001 - a store that cannot be read shows no status
                status = None
        page.show_status(status)
        page.show_stale(warning)

    def _finish_review_unavailable(self) -> str | None:
        """Why **Finish review** is off: the session, or what the review still needs (#898)."""
        from tether.services.review import finish_review_refusal

        return self._correction_event_unavailable(finish_review_refusal, "finish-review")

    def _apply_version_unavailable(self) -> str | None:
        """Why **Apply version** is off: the session, or the refusal (#898).

        A stale approved version is not a refusal: the page warns beside the button (#1796).
        """
        from tether.services.correction_versions import apply_refusal

        return self._correction_event_unavailable(apply_refusal, "apply-correction-version")

    def _correction_event_unavailable(
        self, refusal: Callable[[Path], str | None], control: str | None = None
    ) -> str | None:
        """Why a correction control is off: the session, the correction state, or ``refusal``.

        ``control`` is the control's key in
        [`STATE_REQUIREMENTS`][tether.gui.requirements.STATE_REQUIREMENTS], or ``None`` for
        none: outside its states the reason says what it needs and what to do next (#1966).
        ``refusal`` is the rule of the control's command (#1840, #898), read with no lock.
        """
        from tether.gui.corrected_review import refusal_words
        from tether.gui.requirements import state_requirement_reason
        from tether.services.corrections import correction_state_name

        reason = self._correction_write_unavailable()
        if reason is not None:
            return f"Not available: {reason}."
        project = self._curation_project
        if project is None:  # pragma: no cover - the write check above names it
            return "Not available: load a writable project first."
        try:
            if control is not None:
                state = state_requirement_reason(control, correction_state_name(project.path))
                if state is not None:
                    return state
            why = refusal_words(refusal(project.path))
        except Exception as exc:  # noqa: BLE001 - a store that cannot be read refuses
            why = f"the project could not be read: {exc}"
        return None if why is None else f"Not available: {why}."

    def calibration_changed(self) -> bool:
        """Send *calibration evidence changes*; return whether the event was stored.

        It is [`send_calibration_changed`][
        tether.services.correction_events.send_calibration_changed] by the curator
        ([`curator_name`][]): the project goes from CORRECTED_REVIEW to CALIBRATION_STALE
        while a version the review depends on is stale (#1840).
        """
        from tether.services.correction_events import (
            calibration_changed_refusal,
            send_calibration_changed,
        )

        def send(project: Project, guard: Callable[[], None]) -> str:
            result = send_calibration_changed(project, by=self.curator_name, write_guard=guard)
            return (
                f"Calibration evidence changes sent ({result.reason}); the corrections are "
                "out of date. Click Calculate again next"
            )

        return self._send_correction_event("Mark stale", calibration_changed_refusal, send)

    def calculate_again(self) -> bool:
        """Send *calculate again*; return whether the event was stored.

        It is [`recalculate`][tether.services.correction_events.recalculate] by the curator
        ([`curator_name`][]): the project goes from CALIBRATION_STALE to GAMMA_REVIEW, or to
        BLEEDTHROUGH_REQUIRED while a bleedthrough factor is missing (#1840).
        """
        from tether.gui.corrected_review import state_words
        from tether.services.correction_events import calculate_again_refusal, recalculate

        def send(project: Project, guard: Callable[[], None]) -> str:
            result = recalculate(project, by=self.curator_name, write_guard=guard)
            return f"Calculated again; {state_words(result.state)} ({result.note})"

        return self._send_correction_event("Calculate again", calculate_again_refusal, send)

    def _send_correction_event(
        self,
        what: str,
        refusal: Callable[[Path], str | None],
        send: Callable[[Project, Callable[[], None]], str],
    ) -> bool:
        """Run ``send`` under the session lock, as **Finish review** writes (#1840).

        The event is one small row in the project file, so it runs here and not on the
        background service. A refusal is a status message and writes nothing.
        """
        from tether.gui.corrected_review import refusal_words
        from tether.gui.messages import Level
        from tether.services.base import ServiceError

        if self._curation_project is not None:
            self._refresh_project_lock()
        reason = self._correction_event_unavailable(refusal)
        project = self._curation_project
        nonce = None
        if reason is None and project is not None:
            try:
                nonce = project._assert_held_lock()
            except Exception:  # noqa: BLE001 - fail closed: any doubt about ownership refuses
                self._refresh_project_lock()
                reason = self._curation_read_only_reason or "the session lock is not held"
        if reason is not None or project is None:
            self._status(f"{what} unavailable: {reason}")
            return False

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        try:
            text = send(project, guard)
        except ServiceError as exc:
            self._refresh_project_lock()
            self._status(f"{what} failed: {refusal_words(str(exc))}", Level.ERROR)
            self.refresh_readiness()
            return False
        self.refresh_readiness()
        self._status(text)
        return True

    def apply_correction_version(self) -> bool:
        """Apply the approved correction version; return whether the apply started.

        It is [`apply_correction`][tether.services.correction_versions.apply_correction] by
        the curator ([`curator_name`][]), under the session lock: each molecule takes the
        α and γ the version froze and the project goes to CORRECTED_REVIEW (G03 *apply
        correction version*, #929). The apply publishes a replacement of the project file,
        so it runs as [`run_correction_write`][] runs a background write: the window's claim
        of the project moves to the new file. A refusal is a status message and writes
        nothing. A stale approved version is applied all the same, as G03 allows; the
        status says that *finish review* will refuse it (#1796).
        """
        from tether.gui.messages import Level
        from tether.services.correction_versions import (
            apply_correction,
            approved_version_stale_marks,
        )

        if self._curation_project is not None:
            self._refresh_project_lock()
        reason = self._apply_version_unavailable()
        if reason is not None:
            self._status(f"Apply correction version unavailable: {reason}")
            return False
        curator = self.curator_name

        def work(project: Project, guard: Callable[[], None]) -> Any:
            applied = apply_correction(project, by=curator, write_guard=guard)
            try:
                stale = bool(approved_version_stale_marks(project.path))
            except Exception:  # noqa: BLE001 - the apply is done; an unread mark adds no note
                stale = False
            return applied, stale

        def done(result: Any) -> None:
            applied, stale = result
            note = "; its evidence is stale, so Finish review will refuse it" if stale else ""
            self._status(
                f"Correction version {applied.version} applied to {applied.n_corrected} "
                f"molecules; the traces in corrected E wait for your review{note}",
                Level.WARNING if stale else Level.INFO,
            )

        return self.run_correction_write("Apply correction version", work, done)

    def finish_review(self) -> bool:
        """Finish the review of the open project; return whether the snapshot was stored.

        It is [`finish_corrected_review`][tether.services.review.finish_corrected_review] by
        the curator ([`curator_name`][]), under the session lock: a review snapshot is
        stored and the project goes to ANALYSIS_READY (G03 *finish review*, #931). The write
        is two small rows in the project file, so it runs here and not on the background
        service. A refusal is a status message and writes nothing.
        """
        from tether.gui.corrected_review import refusal_words
        from tether.gui.messages import Level
        from tether.services.base import ServiceError
        from tether.services.review import finish_corrected_review

        if self._curation_project is not None:
            self._refresh_project_lock()
        reason = self._finish_review_unavailable()
        project = self._curation_project
        nonce = None
        if reason is None and project is not None:
            try:
                nonce = project._assert_held_lock()
            except Exception:  # noqa: BLE001 - fail closed: any doubt about ownership refuses
                self._refresh_project_lock()
                reason = self._curation_read_only_reason or "the session lock is not held"
        if reason is not None or project is None:
            self._status(f"Finish review unavailable: {reason}")
            return False

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        try:
            snapshot = finish_corrected_review(project, by=self.curator_name, write_guard=guard)
        except ServiceError as exc:
            self._refresh_project_lock()
            self._status(f"Finish review failed: {refusal_words(str(exc))}", Level.ERROR)
            self.refresh_readiness()
            return False
        self.refresh_readiness()
        self._status(
            f"Review finished: snapshot {snapshot.snapshot} of correction version "
            f"{snapshot.correction_version}; corrected analysis is allowed"
        )
        return True

    def _build_prepare(self) -> None:
        """Fill the page and the Import dock of Prepare, unless they are filled (#2260).

        The window opens in Curate and correct, so it starts without them. The first switch
        to Prepare builds both, and so does the first read of either from code.
        """
        if self._extraction is not None:
            return
        spec = self._sections.get(PREPARE_SECTION)
        page = spec.central(self)
        # Tab goes along the controls in the order in which they come into the window. So the
        # contents of the dock come first, then its title bar once more, and then the page: the
        # order is the one of a window that is built whole.
        for dock_widget, dock in zip(self._section_docks[PREPARE_SECTION], spec.docks, strict=True):
            empty, title_bar = dock_widget.widget(), dock_widget.titleBarWidget()
            dock_widget.setWidget(dock.factory(self))
            empty.deleteLater()
            title_bar.setParent(None)
            dock_widget.setTitleBarWidget(title_bar)
        empty = self._section_pages[PREPARE_SECTION]
        self._section_pages[PREPARE_SECTION] = page
        self._section_stack.insertWidget(self._section_stack.indexOf(empty), page)
        self._section_stack.removeWidget(empty)
        empty.deleteLater()
        if self._project_path is None or not self._project_in_use():
            self._show_project_in_prepare()
            return
        self._prepare_waits = True
        self._sync_extraction_project()
        if self._curation_project is not None:
            # Chosen now and not at the end of the task: a change of the choice there would
            # send the movie elsewhere than the page said.
            self._extraction.add_choice.setChecked(True)
        self._status(f"Prepare shows {self._project_path.name} once the running task ends")

    def _show_project_in_prepare(self) -> None:
        """Give the two pages of Prepare the open project, if they are built. Both read it."""
        if self._import_page is None:
            return
        self._prepare_waits = False
        self._import_page.set_project(self._project_path, self._curation_project)
        self._sync_extraction_project()

    def _build_extraction_page(self) -> Any:
        """Prepare's page: one movie, its options, the stage preview and a run (#350)."""
        from tether.gui import theme
        from tether.gui.extraction import ExtractionSection

        # The two columns of the page keep the widths that the first level gives them. So the
        # page is made at the level the window started with, wherever the level is now (#2260).
        detail = preferences.DetailLevel(self._first_level)
        self._extraction = ExtractionSection(
            status=self._status,
            open_project=self.load_project,
            window=self._window,
            jobs=self._jobs,
            section=PREPARE_SECTION,
            folders=self._folders,
            # The options form shows the Simple or the Expert level and follows it (#1946).
            detail=detail,
            # Open in Curate opens the new project in Curate (#1950).
            open_in_curate=self.open_in_curate,
            # The low-confidence dialog offers the mapping page (#351, #917).
            open_mapping=lambda: self._channel_map.open_mapping(),
            # Add to the open project writes under the session lock (#352).
            publish=self.publish_extraction,
            # The queue offers the single movies of the Import dock (#645).
            import_movies=lambda: [
                entry.donor.path for entry in self._import_page.entries if not entry.is_pair
            ],
        )
        self._extraction.gate_destination(self.require)
        theme.show_checked(self._extraction.widget)
        self._detail.changed.connect(detail.set_level)
        detail.set_level(self._detail.level)
        return self._extraction.widget

    def _sync_extraction_project(self) -> None:
        """Tell the extraction page which project is open and why it takes no movie now (#352).

        Pages that were built while a task had the project file read it here, at its end.
        """
        if self._extraction is None:
            return
        if self._prepare_waits and (self._project_path is None or not self._project_in_use()):
            new = self._extraction.new_choice.isChecked()
            self._show_project_in_prepare()
            if new:  # chosen while the page waited, so it stays
                self._extraction.new_choice.setChecked(True)
            return
        self._extraction.set_project(
            self._project_path,
            # It reads the file of a project that it can write.
            writable=self._curation_project is not None and not self._prepare_waits,
            refusal=self._correction_write_unavailable(),
        )

    def publish_extraction(
        self,
        label: str,
        work: Callable[..., Any],
        done: Callable[[TaskOutcome], str],
    ) -> BackgroundTask | None:
        """Run one write of the extraction page into the open project; return its task.

        ``work(guard, cancel=token, progress=report)`` runs on the background-task service
        (#343) with **Cancel** and its progress (#354), so every other project write is frozen
        until it ends, and ``guard`` asserts the exact nonce of the session lock held now: a
        lock lost during the run refuses the publish (#352). ``done(outcome)``
        then shows the outcome on the page and returns its line. After a write that succeeded
        the project is read again, as [`load_project`][] reads it, so the molecule list and
        the plots show the grown project; a movie extracted again also opens the
        reconciliation of its new generation (#923). A refusal is a status message, and
        returns ``None``.
        """
        from tether.gui.extraction import publish_level
        from tether.gui.tasks import TaskState

        writable = self._writable_project(label)
        if writable is None:
            return None
        project, nonce = writable

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        def finished(outcome: TaskOutcome) -> None:
            self._extraction_write = None
            line = done(outcome)
            # A lost lock turns the window read-only here. After a write that succeeded, the
            # project is then opened anew below, so the window still shows the grown file.
            self._refresh_project_lock()
            if outcome.state is not TaskState.DONE:
                return
            shown = self._messages.latest
            if shown is None or shown.text != line:  # the page gave its line already (#2514)
                self._status(line, publish_level(outcome.value))
            quantity = self._intensity_quantity
            with self._messages.behind_the_line():
                loaded = self.load_project(project.path, intensity_quantity=quantity)
                if loaded is not None and outcome.value.reconciliation is not None:
                    self.show_generation_reconcile()
            if loaded is None:
                self._messages.show_newest()  # why the project could not be read again

        started = self._start_replacing_write(
            label,
            project,
            lambda **observers: work(guard, **observers),
            finished,
            go_to=CURATE_SECTION,
            cancellable=True,
        )
        if started:
            self._extraction_write = self._tasks.active
        return self._extraction_write if started else None

    def open_in_curate(self, path: str | PathLike[str]) -> Project | None:
        """Open the ``.tether`` at ``path`` and show it in Curate, first molecule selected.

        The extraction page's **Open in Curate** calls this (#1950). It opens the project as
        [`load_project`][] does and, when that succeeds, shows the Curate section with the
        first row of the molecule list current. A failed open changes no section and returns
        ``None``, as [`load_project`][] does.
        """
        project = self.load_project(path)
        if project is None:
            return None
        self.set_section(CURATE_SECTION)
        if self._traces and self._molecule_list.currentRow() != 0:
            self._molecule_list.setCurrentRow(0)
        return project

    def _build_import_page(self) -> Any:
        """Prepare's Import dock (#913): add movies, pair them, set the layout, repair."""
        from pyqtgraph.Qt import QtCore

        from tether.gui import theme
        from tether.gui.import_page import ImportPage

        def use_movie(path: Path, layout_texts: dict[str, str], frame_time: float | None) -> None:
            self._extraction.set_movie(path, frame_time=frame_time)
            for name, text in layout_texts.items():
                self._extraction.set_field(name, text)

        def status(text: str) -> None:
            self._status(text)
            # The dock gives a line just before a link again starts, and one when it ended. The
            # Ranker dock then shows whether a model can be written (#1897).
            QtCore.QTimer.singleShot(0, self._window, self._sync_ranker_controls)

        self._import_page = ImportPage(
            status=status,
            window=self._window,
            use_movie=use_movie,
            write_blocked=self._idealization_blocks_write,
            frame_time_changed=self._refresh_frame_times,
            relinked=self.refresh_movies,
        )
        # The frame-time table gives each movie's id at the Expert level (#1944, #2201).
        self._import_page.set_detail_level(self._detail.level)
        self._detail.changed.connect(self._import_page.set_detail_level)
        theme.show_checked(self._import_page.widget)
        return self._import_page.widget

    def _refresh_frame_times(self) -> None:
        """Give the loaded traces each movie's frame time again, after a change (#1517).

        The Import dock calls this after it gives or confirms a frame time. Each trace
        takes its movie's verified value (``_movie_frame_times``); the shown trace keeps
        its idealization overlay and window, only its time scale changes.
        """
        from dataclasses import replace

        if self._project_path is None or not self._traces:
            return
        frame_times = _movie_frame_times(self._project_path)
        for i, trace in enumerate(self._traces):
            if trace.movie_id is None:
                continue
            frame_time = frame_times.get(trace.movie_id)
            if frame_time == trace.frame_time:
                continue
            self._traces[i] = replace(trace, frame_time=frame_time)
            shown = self._trace_dock.trace
            if (
                i == self._current_index
                and shown is not None
                and shown.molecule_key == trace.molecule_key
            ):
                self._trace_dock.set_frame_time(frame_time)

    @property
    def import_page(self) -> Any:
        """Prepare's Import dock: an [`ImportPage`][tether.gui.import_page.ImportPage] (#913)."""
        self._build_prepare()
        return self._import_page

    @property
    def extraction(self) -> Any:
        """Prepare's extraction page.

        An [`ExtractionSection`][tether.gui.extraction.ExtractionSection] (#350).
        """
        self._build_prepare()
        return self._extraction

    # --- the menus of the sections (#342) --------------------------------------

    def _populate_import_menu(self, menu: Any) -> None:
        """Prepare's Import menu (FR-LEGACY): the M7 Deep-LASI re-analysis entry point.

        It imports a folder of Deep-LASI acquisition files (movie + .tdat/.mat/.txt/SMD)
        into round-trip or analysis-only .tether projects through the wizard (§7.8). It is
        named for what it does (#629).
        """
        self._legacy_menu = menu
        self._act_import_deeplasi = menu.addAction("&Deep-LASI bundle…")
        self._act_import_deeplasi.triggered.connect(self._import_deeplasi_dialog)

    def _populate_calibration_menu(self, menu: Any) -> None:
        """Prepare's Calibration menu (#353): make, choose and apply a channel map file.

        Make a channel map from a bead video or image, or choose a saved one, and extract
        a later movie with it. Each action is a service command (map, extract), run on a
        background worker of its own so the window stays live. The first entry opens the
        mapping page, which accepts a map in the open project under its session lock and gives
        it to the extraction page (#917).
        """
        from tether.gui.calibration import ChannelMapActions
        from tether.gui.messages import Level

        self._channel_map = ChannelMapActions(
            status=self._status,
            open_project=self.load_project,
            window=self._window,
            warning=lambda message: self._status(message, Level.WARNING),
            folders=self._folders,
            project_path=lambda: self._project_path,
            run_write=self.run_correction_write,
            curator=lambda: self.curator_name,
            use_map=lambda source, path: self.extraction.set_registration(source, path),
        )
        self._calibration_menu = menu
        self._act_make_map = menu.addAction("&Make channel map…")
        self._act_make_map.triggered.connect(self._channel_map.make_map_dialog)
        self._act_choose_map = menu.addAction("&Choose channel map…")
        self._act_choose_map.triggered.connect(self._channel_map.choose_map_dialog)
        self._act_extract_with_map = menu.addAction("&Extract a movie with the channel map…")
        self._act_extract_with_map.triggered.connect(self._channel_map.extract_with_map_dialog)

    def _add_key_action(
        self,
        menu: Any,
        text: str,
        action: CurationAction,
        arg: int | None = None,
        *,
        go_to_step: bool = False,
    ) -> Any:
        """Add an entry that dispatches a curation command, as the command's key does (#1932).

        The entry needs traces, and its tooltip says so. With ``go_to_step``, **Go to this
        step** follows it. Only the last entry of a submenu asks for that (#2130): the item
        would come again after each of these entries, and in the Curation menu itself another
        entry of each group has it.
        """
        command = Command(action, arg)
        entry = menu.addAction(text)
        entry.triggered.connect(lambda: self._controller.dispatch(command))
        self._key_actions.append((entry, command))
        gate = self.require(entry, "traces")
        if not go_to_step:
            menu.removeAction(gate.go_action)
        return entry

    def _sync_menu_keys(self) -> None:
        """Show the current key of each curation command beside its menu entry (#1932).

        The key is only text (`_menu_key_text`). It is no ``QAction`` shortcut: that one would
        take the key before the event filter does, in a text field too (§7.3). A command with
        more than one key shows the first.
        """
        from tether.gui.keymap_editor import chord_label

        for entry, command in self._key_actions:
            text = entry.property(_KEYLESS_TEXT)
            if text is None:
                text = entry.text()
                entry.setProperty(_KEYLESS_TEXT, text)
            chords = sorted(self._keymap.chords_for(command), key=lambda c: (c[1], c[0]))
            entry.setText(_menu_key_text(text, chord_label(*chords[0]) if chords else ""))

    def _sync_category_menu(self) -> None:
        """Name the category that each entry assigns to the selected molecule (#1932)."""
        names = self.category_names()
        for entry, command in self._category_entries:
            text = action_description(command, names).replace("&", "&&")
            entry.setProperty(_KEYLESS_TEXT, text)
        self._sync_menu_keys()

    def _populate_curation_menu(self, menu: Any) -> None:
        """Curate and correct's Curation menu, in groups (#1932).

        The groups are: decide, navigate, analysis window, view, movie and finish. Each
        command of the keymap has an entry that shows its key; the project fit's is in the
        Process menu.
        """
        # Decide.
        self._act_accept = self._add_key_action(menu, "&Accept", CurationAction.ACCEPT)
        self._act_reject = self._add_key_action(menu, "Re&ject", CurationAction.REJECT)
        self._act_clear_decision = self._add_key_action(
            menu, "Clear decision (un-reject)", CurationAction.UNREJECT
        )
        self._category_menu = menu.addMenu("Assign category")
        self._category_entries: list[tuple[Any, Command]] = []
        for slot in range(1, CATEGORY_SLOTS + 1):
            command = Command(CurationAction.ASSIGN_CATEGORY, slot)
            entry = self._add_key_action(
                self._category_menu, action_description(command), command.action, slot
            )
            entry.setObjectName(f"assign-category-{slot}")
            self._category_entries.append((entry, command))
        self._category_menu.aboutToShow.connect(self._sync_category_menu)
        self._category_menu.addSeparator()
        self._act_clear_category = self._add_key_action(
            self._category_menu,
            "&Clear category",
            CurationAction.CLEAR_CATEGORY,
            go_to_step=True,
        )
        self._act_assign_category = menu.addAction("Assign category (&overflow)…")
        self._act_assign_category.triggered.connect(self.show_overflow_picker)
        # Categories…, the next entry, offers the one "Go to this step" of the two (#2143).
        menu.removeAction(self.require(self._act_assign_category, "traces").go_action)
        self._act_edit_categories = menu.addAction("&Categories…")
        self._act_edit_categories.triggered.connect(lambda: self.show_category_editor())
        self.require(self._act_edit_categories, "traces")
        # The opt-in threshold reject (#643): the dialog of the selected molecule's movie.
        self._act_threshold_reject = menu.addAction("&Threshold-reject…")
        self._act_threshold_reject.triggered.connect(lambda: self.show_threshold_reject())
        self._threshold_gates.append(
            self.require(
                self._act_threshold_reject, "traces", rule=self._threshold_reject_unavailable
            )
        )
        # Navigate. No entry of this group reorders the list (§7.5).
        menu.addSeparator()
        self._act_next = self._add_key_action(menu, "Ne&xt trace", CurationAction.NEXT)
        self._act_previous = self._add_key_action(menu, "Previous trac&e", CurationAction.PREV)
        # A navigation action (#630): it selects a row. Its key is the curation key U (the
        # keymap's, so it acts only in this section).
        self._act_next_undecided = menu.addAction("Next &undecided molecule")
        self._act_next_undecided.triggered.connect(self.select_next_undecided)
        self.require(self._act_next_undecided, "traces")
        # The active-learning cue (#642): it selects a badged row. Its key is N.
        self._act_go_recommended = menu.addAction("Go to &recommended")
        self._act_go_recommended.triggered.connect(self.select_next_recommended)
        self._recommend_gates.append(
            self.require(self._act_go_recommended, "traces", rule=self._recommend_unavailable)
        )
        # A search beside the list (#641). Its key is the curation key F.
        self._act_find_similar = menu.addAction("Find &similar traces")
        self._act_find_similar.triggered.connect(lambda: self.find_similar())
        self.require(self._act_find_similar, "traces")
        self._act_jump = self._add_key_action(menu, "Jump to movie spot", CurationAction.JUMP)
        # The analysis window.
        menu.addSeparator()
        self._act_photobleach = self._add_key_action(
            menu, "Mark photo&bleach", CurationAction.PHOTOBLEACH
        )
        # The P key over the selected molecule's movie (#1959): one service command, one undo.
        self._act_mark_photobleach = menu.addAction("Mar&k photobleach for all molecules")
        self._act_mark_photobleach.triggered.connect(lambda: self.mark_photobleach_all())
        self._act_mark_photobleach.setStatusTip(
            "End the analysis window of each molecule of the movie at its photobleach, as P "
            "does; windows you set are kept"
        )
        self.require(self._act_mark_photobleach, "traces")
        self._act_reset_window = self._add_key_action(
            menu, "Reset analysis &window", CurationAction.RESET_WINDOW
        )
        window_menu = menu.addMenu("Move a&nalysis window")
        moves = [action for action in CurationAction if action.value.startswith("window_")]
        for action in moves:
            entry = self._add_key_action(
                window_menu,
                action_description(Command(action)),
                action,
                go_to_step=action is moves[-1],
            )
            entry.setObjectName(action.value.replace("_", "-"))
        # The view of the traces.
        menu.addSeparator()
        # The way back from a zoom or a pan of the trace plots (#1957). Its key is the
        # curation key Home; the trace panel has a Reset view button too.
        self._act_reset_view = menu.addAction("Reset trace &view")
        self._act_reset_view.triggered.connect(self._trace_dock.reset_view)
        self.require(self._act_reset_view, "traces")
        # The idealized path and its state markers (#1972): a view, on by default. Its key
        # is the curation key S, which toggles this action, so the two never disagree.
        self._act_show_idealized = menu.addAction("Show ideali&zed path")
        self._act_show_idealized.setCheckable(True)
        self._act_show_idealized.setChecked(self._trace_dock.idealization_shown)
        self._act_show_idealized.toggled.connect(self._set_idealized_shown)
        self.require(self._act_show_idealized, "traces")
        self._act_grid = self._add_key_action(menu, "Show or hide t&he grid", CurationAction.GRID)
        # The movie.
        menu.addSeparator()
        # Synchronized scrubbing (#366): on unless the user turns it off here.
        self._act_link_frames = menu.addAction("&Link trace and movie frames")
        self._act_link_frames.setCheckable(True)
        self._act_link_frames.setChecked(self._frame_link_enabled)
        self._act_link_frames.setStatusTip(
            "Move the movie with the trace's frame cursor, and the cursor with the movie"
        )
        self._act_link_frames.toggled.connect(self.set_frame_link_enabled)
        # A movie that is missing or not on this disk (#638): find it, or download it.
        self._act_locate_movie = menu.addAction("Locate &movie…")
        self._act_locate_movie.triggered.connect(self._locate_movie_dialog)
        self._act_locate_movie_folder = menu.addAction("Locate movie &folder…")
        self._act_locate_movie_folder.triggered.connect(self._locate_movie_folder_dialog)
        self._act_download_movie = menu.addAction("&Download and open movie…")
        self._act_download_movie.triggered.connect(self._download_movie_dialog)
        for entry in (
            self._act_locate_movie,
            self._act_locate_movie_folder,
            self._act_download_movie,
        ):
            self.require(entry, PROJECT_OPEN)  # they act on the project's movies (#2143)
        # Finish curation (#1927, ADR-0171): the open movie's curation is finished for now,
        # with a rule for its undecided molecules; Reopen curation returns it to curation.
        menu.addSeparator()
        self._act_finish_curation = menu.addAction("F&inish curation…")
        self._act_finish_curation.triggered.connect(lambda: self.finish_curation())
        self.require(self._act_finish_curation, "traces")
        self._act_reopen_curation = menu.addAction("Reo&pen curation")
        self._act_reopen_curation.triggered.connect(lambda: self.reopen_curation())
        self.require(self._act_reopen_curation, "traces")
        self._act_reconcile_generation = menu.addAction("Reconcile trace &generations…")
        self._act_reconcile_generation.triggered.connect(self.show_generation_reconcile)
        # The donor half and the acceptor half of a movie were exchanged (#1953).
        self._act_swapped_halves = menu.addAction("The halves are swapped…")
        self._act_swapped_halves.triggered.connect(lambda: self.correct_swapped_halves())
        self.require(self._act_swapped_halves, "traces")
        # The entries above that keep their own slot show the key of their command too.
        self._key_actions += [
            (self._act_next_undecided, Command(CurationAction.NEXT_UNDECIDED)),
            (self._act_go_recommended, Command(CurationAction.NEXT_RECOMMENDED)),
            (self._act_find_similar, Command(CurationAction.FIND_SIMILAR)),
            (self._act_reset_view, Command(CurationAction.RESET_VIEW)),
            (self._act_show_idealized, Command(CurationAction.TOGGLE_IDEALIZED)),
        ]
        self._sync_menu_keys()

    def _populate_process_menu(self, menu: Any) -> None:
        """Curate and correct's Process menu (#1932): the steps on the project's traces.

        One group each: the conditions, the corrections, the project fit and the tMAVEN
        round trip.
        """
        self._populate_conditions_menu(menu)
        menu.addSeparator()
        self._populate_corrections_menu(menu)
        menu.addSeparator()
        self._populate_idealize_menu(menu)
        menu.addSeparator()
        self._populate_handoff_menu(menu)

    def _populate_handoff_menu(self, menu: Any) -> None:
        """The hand-off entries of the Process menu: the standalone-tMAVEN round trip (§7.4).

        It exports the selection as an SMD, and re-imports a returning SMD (+ optional
        model) through the per-trace reconcile prompt.
        """
        self._handoff_menu = menu
        self._act_hand_off = menu.addAction("Hand to &tMAVEN…")
        self._act_hand_off.triggered.connect(self._hand_off_dialog)
        self._act_import = menu.addAction("&Import return leg…")
        self._act_import.triggered.connect(self._import_dialog)

    def _populate_conditions_menu(self, menu: Any) -> None:
        """The conditions entry of the Process menu: the M4 annotation step (§5.1/§7.6).

        It confirms or corrects the provisional per-molecule condition_id, with the
        transactional re-key and the human-confirmed merge.
        """
        self._conditions_menu = menu
        self._act_validate_conditions = menu.addAction("&Conditions…")
        self._act_validate_conditions.triggered.connect(self._validate_conditions_dialog)

    def _populate_corrections_menu(self, menu: Any) -> None:
        """The corrections entries of the Process menu: run the correction pass (#360, §7.2).

        The action is enabled from the project's correction state (G03), read each time
        the menu opens; a disabled action says why in its tooltip.
        """
        # A QMenu shows no action tooltip unless asked to, and the tooltip holds the reason.
        menu.setToolTipsVisible(True)
        self._corrections_menu = menu
        self._act_correction_pass = menu.addAction("&Run correction pass…")
        self._act_correction_pass.triggered.connect(self._correction_pass_dialog)
        self._correction_pass_gate = self._require_correction_pass()
        # The review pages of the correction states (#930), a tab beside the Browser.
        self._act_factor_review = menu.addAction("Review &factors")
        self._act_factor_review.triggered.connect(lambda: self.show_factor_review())
        self.require(self._act_factor_review, PROJECT_OPEN)  # its dock needs one (#1931)
        menu.aboutToShow.connect(self.sync_correction_controls)

    def _populate_idealize_menu(self, menu: Any) -> None:
        """The idealization entry of the Process menu: the whole-project fit (#625, §7.4).

        Its one action opens the "Idealize project…" dialog, as the ``I`` key does; the
        key is the curation keymap's, so the action carries no shortcut of its own.
        """
        self._idealize_menu = menu
        self._act_idealize_project = menu.addAction("Idealize &project…")
        self._act_idealize_project.triggered.connect(self.show_idealize_dialog)
        # A fit needs extracted traces; a busy or read-only window says why on the status
        # line when the action is chosen, as the I key does.
        self.require(self._act_idealize_project, "traces")
        self._key_actions.append((self._act_idealize_project, Command(CurationAction.IDEALIZE)))
        self._sync_menu_keys()

    def _populate_analyze_idealize_menu(self, menu: Any) -> None:
        """Analyze's Idealize menu (#1978): Curate and correct's whole-project fit, from here.

        An action of its own that opens the same dialog: the ``I`` key acts in Curate and
        correct only, so nothing that entry shows about its key can show here.
        """
        self._act_analyze_idealize = menu.addAction("Idealize &project…")
        self._act_analyze_idealize.triggered.connect(self.show_idealize_dialog)
        self.require(self._act_analyze_idealize, "traces")

    def _populate_panels_menu(self, menu: Any) -> None:
        """Analyze's Panels menu (#935): one entry for each dock of the section.

        Each dock starts closed, so that the plot has the whole page. An entry opens its dock
        beside or below the plot, in front of the docks that share its place.
        """
        for dock_widget in self._section_docks[ANALYZE_SECTION]:
            action = menu.addAction(dock_widget.windowTitle())
            name = dock_widget.objectName()
            action.triggered.connect(lambda _checked=False, name=name: self.show_panel(name))
            self.require(action, PROJECT_OPEN)

    def show_panel(self, name: str) -> None:
        """Show the dock of Analyze with the object name ``name``, with the keyboard in it (#935).

        It gets the width that it had before, or the width that its controls need. Raise
        `KeyError` when Analyze has no such dock.
        """
        from pyqtgraph.Qt import QtCore

        docks = {dock.objectName(): dock for dock in self._section_docks[ANALYZE_SECTION]}
        dock_widget = docks[name]
        self.set_section(ANALYZE_SECTION)
        if dock_widget.isHidden():
            self._keep_dock_sizes()
            dock_widget.show()
            area = self._window.dockWidgetArea(dock_widget)
            if area in self._side_areas().values():
                widths = self._section_widths.setdefault(ANALYZE_SECTION, {})
                widths.setdefault(area, self._dock_width_need(dock_widget))
            self._fit_again(ANALYZE_SECTION)
        dock_widget.raise_()
        dock_widget.activateWindow()  # a floating dock is a window of its own
        dock_widget.widget().setFocus(QtCore.Qt.FocusReason.ShortcutFocusReason)

    @property
    def idealize_project_action(self) -> Any:
        """The **Process → Idealize project…** action."""
        return self._act_idealize_project

    @property
    def molecule_list(self) -> Any:
        """The browser-panel molecule table whose current row is the selected molecule.

        A [`MoleculeTable`][tether.gui.molecule_list.MoleculeTable] (#1928): its
        ``currentRow`` is a list row, whatever order a column sort shows.
        """
        return self._molecule_list

    @property
    def movie_switcher(self) -> QtWidgets.QComboBox:
        """The browser-panel ``QComboBox`` of the open project's movies (#356).

        One item per ``/movies`` row, in table order, labelled with the movie's file name;
        the item data is the ``movie_id``. A movie that cannot be shown is listed disabled,
        with the reason. Choosing a movie shows it in the [`movie_panel`][]. It is a
        keymap-reachable focus surface of the curation keys.
        """
        return self._movie_switcher

    @property
    def movie_panel(self) -> Any | None:
        """The embedded [`NapariMoviePanel`][tether.gui.movie_panel.NapariMoviePanel], or ``None``.

        ``None`` while no project is open, for an analysis-only project, and for a project
        none of whose movies can be opened here (#356).
        """
        return self._movie_panel

    @property
    def movie_dock(self) -> QtWidgets.QDockWidget | None:
        """The Curate and correct dock holding the movie panel's window, or ``None``."""
        return self._movie_dock_widget

    @property
    def browser_dock(self) -> QtWidgets.QDockWidget:
        """The Browser dock, including when the curator floats it."""
        return self._browser_dock

    @property
    def unreject_button(self) -> QtWidgets.QPushButton:
        """The visible one-click control that reverses the selected sticky reject."""
        return self._unreject_button

    @property
    def view_menu(self) -> QtWidgets.QMenu:
        """The ``&View`` menu: ``&Theme`` (System and the named themes) and ``Trace &colors``."""
        return self._view_menu

    @property
    def theme_actions(self) -> dict[str, Any]:
        """The checkable **View → Theme** actions, by mode (``tether.gui.theme.MODES``)."""
        return dict(self._theme_actions)

    @property
    def trace_colors_actions(self) -> dict[str, Any]:
        """The checkable **View → Trace colors** actions, by palette (``safe``/``classic``)."""
        return dict(self._trace_colors_actions)

    def set_theme_mode(self, mode: str) -> bool:
        """Show the window in the theme ``mode`` now and keep it for later starts (#1923).

        ``mode`` is one of ``tether.gui.theme.MODES``, as **View → Theme** offers. The window
        changes at once; if the preferences file cannot be written, the choice still holds for
        this session and the messages say it was not kept. Return whether it was stored.
        """
        from tether.gui import theme

        theme.set_mode(mode)
        self._sync_theme_menu()
        return self._remember(lambda: preferences.set_theme_mode(mode, self._preferences_file))

    def set_trace_colors(self, name: str) -> None:
        """Draw the traces in the palette ``name`` now and keep the choice for later starts.

        The plots change at once. If the settings store cannot be written, the choice
        still holds for this session and the status bar says it was not kept.
        """
        from tether.gui import app_settings, theme

        theme.set_trace_palette(name)
        self._sync_trace_colors_menu()
        try:
            app_settings.record_trace_colors(name)
        except OSError as exc:
            self._status(f"Trace colors changed for this session only; not saved: {exc}")

    @property
    def section_titles(self) -> list[QtWidgets.QLabel]:
        """The browser panel's section-title labels (drawn in the heading font)."""
        return list(self._section_titles)

    @property
    def menu_icons(self) -> list[tuple[Any, str]]:
        """The menu actions that show an interface icon, each with its icon name."""
        return list(self._menu_icons)

    @property
    def busy_indicator(self) -> Any:
        """The status-bar `BusyIndicator` of the window's background tasks, such as the fit."""
        return self._busy_indicator

    @property
    def movie_indicator(self) -> Any:
        """The status-bar `BusyIndicator` of a movie locate or download (#638, #1463)."""
        return self._movie_indicator

    @property
    def jobs(self) -> Any:
        """The [`JobLog`][tether.gui.tasks.JobLog] of the session's named tasks (#1926)."""
        return self._jobs

    @property
    def jobs_indicator(self) -> Any:
        """The **Jobs** button: `JobsIndicator` of [`tether.gui.jobs_panel`][]."""
        return self._jobs_indicator

    @property
    def jobs_panel(self) -> Any:
        """The **Jobs** panel, a `JobsPanel` of [`tether.gui.jobs_panel`][] (#1926)."""
        return self._jobs_panel

    def _apply_menu_icons(self, active: Any) -> None:
        """Set each menu icon for ``active``; called again after each change of theme."""
        from tether.gui import theme

        for action, name in self._menu_icons:
            action.setIcon(theme.icon(name, active))
            # Qt hides menu icons where the platform asks (the Cocoa theme does on every
            # macOS before Tahoe); these icons are meant to show on every OS.
            action.setIconVisibleInMenu(True)

    def _sync_theme_menu(self) -> None:
        from tether.gui import theme

        self._theme_actions[theme.mode()].setChecked(True)

    def _sync_trace_colors_menu(self) -> None:
        from tether.gui import theme

        self._trace_colors_actions[theme.trace_palette()].setChecked(True)

    @property
    def read_only_banner(self) -> QtWidgets.QLabel:
        """The persistent Browser warning shown while the loaded project is browse-only."""
        return self._read_only_banner

    @property
    def conflict_copy_banner(self) -> QtWidgets.QLabel:
        """The Browser warning naming possible sync-conflict copies of the open project.

        [`load_project`][] fills it from
        [`conflict_copy_warning`][tether.services.notices.conflict_copy_warning] and hides
        it when the project's directory holds none; closing the project clears it. It only
        reports: Tether never reconciles, deletes or merges a conflict copy (§5.4).
        """
        return self._conflict_copy_banner

    @property
    def recover_button(self) -> QtWidgets.QPushButton:
        """The banner's one-click **Recover** action, shown only after a crash (#626)."""
        return self._recover_button

    @property
    def take_over_button(self) -> QtWidgets.QPushButton:
        """The banner's **Take over…** action, shown only for a stale foreign lock (#626)."""
        return self._take_over_button

    @property
    def lock_recovery(self) -> Any | None:
        """The [`LockRecovery`][tether.project.lock.LockRecovery] verdict the banner shows.

        ``None`` when the project is writable, nothing is open, or browse-only for a
        reason other than a lock this shell could not take.
        """
        return self._lock_recovery

    @property
    def controller(self) -> CurationController:
        """The `CurationController` each command is routed to."""
        return self._controller

    @property
    def keymap(self) -> Keymap:
        """The live [`Keymap`][tether.gui.curation.Keymap] resolving key chords to commands."""
        return self._keymap

    @property
    def keymap_file(self) -> Path | None:
        """The file the keymap is loaded from and saved to, or ``None`` (#635)."""
        return self._keymap_file

    @property
    def keymap_error(self) -> str | None:
        """Why the keymap file could not be used at start, or ``None`` (#635)."""
        return self._keymap_error

    @property
    def event_filter(self) -> CurationEventFilter:
        """The application-level [`CurationEventFilter`][] this shell installs (§7.3)."""
        return self._event_filter

    @property
    def cheatsheet(self) -> CheatSheetOverlay:
        """The [`CheatSheetOverlay`][] this shell shows for ``Keyboard shortcuts…``."""
        return self._cheatsheet

    @property
    def status_message(self) -> str:
        """The message that the status bar shows (#627).

        The bar elides it when it is too long (#1925). A warning or an error that another
        line covers stays held until the user dismisses it, and
        [`messages`][tether.gui.shell.TetherShell.messages] has both.
        """
        latest = self._messages.latest
        return "" if latest is None else latest.text

    @property
    def messages(self) -> Any:
        """The [`MessageCenter`][tether.gui.messages.MessageCenter] of the window (#627)."""
        return self._messages

    def _main_controls(self) -> Iterator[Any]:
        """The controls to try for the focus when the one that had it is gone (#2504).

        The molecule list is first in Curate and correct. The controls of the section's page
        that Tab reaches follow.
        """
        from pyqtgraph.Qt import QtCore, QtWidgets

        if self._section == CURATE_SECTION:
            yield self._molecule_list
        # Not along ``nextInFocusChain``: PySide makes the control that it returns a child of
        # the one before, so the wrapper of the window can die with some other control.
        for control in self._section_pages[self._section].findChildren(QtWidgets.QWidget):
            if control.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus:
                yield control

    @property
    def messages_panel(self) -> Any:
        """The [`MessagesPanel`][tether.gui.messages.MessagesPanel] in the Messages dock."""
        return self._messages_panel

    @property
    def messages_dock(self) -> QtWidgets.QDockWidget:
        """The Messages dock (**View → Messages**), hidden by default."""
        return self._messages_dock

    # --- molecules -----------------------------------------------------------

    def set_molecules(
        self, traces: list[TraceView], states: Sequence[MoleculeState] | None = None
    ) -> None:
        """Populate the molecule list + dock from ``traces`` (select the first).

        ``states`` are the rows' curation states as
        [`molecule_states`][tether.services.curation.molecule_states] reads them, in the
        same order; each row shows its own (#630). A state whose ``molecule_key`` is not the
        trace's is not shown. The filter goes back to all molecules.

        With a [`movie_panel`][] shown, this also rebuilds the trace↔movie round-trip over
        the new list (#357), so the first selection already moves the movie to its spot.

        The shell cannot know which layer views handed in here hold, so with a project open
        the trace panel's corrected E stays off for them, and they take no stored factor,
        until [`load_project`][] reads the project's own traces (#362).
        """
        from tether.gui.molecule_list import FILTER_ALL

        self._traces = list(traces)
        self._opened_on = None
        self._store_rows = list(range(len(self._traces)))
        self._reset_presort()
        self._forget_similar()
        self._traces_layer = None
        self._sync_corrected_view()
        given = list(states or ())
        matched = [
            given[i] if i < len(given) and given[i].molecule_key == trace.molecule_key else None
            for i, trace in enumerate(self._traces)
        ]
        self._molecule_view.set_filter(FILTER_ALL)
        self._molecule_view.set_stored_order_name("file order")
        self._molecule_view.populate(
            [self._row_name(i, trace) for i, trace in enumerate(self._traces)],
            matched,
            traces=self._traces,
        )
        self._molecule_view.sync_header(-1)
        self._sync_tag_completions()
        self._wire_roundtrip()
        if self._traces:
            self._molecule_list.setCurrentRow(0)
        else:
            self._current_index = -1
            self._trace_dock.clear()
        self._sync_start_page()

    @staticmethod
    def _row_name(store_row: int, trace: TraceView) -> str:
        """The name the list shows for ``trace``: its own, else ``mol-<store_row>``.

        ``store_row`` is the trace's ``/molecules`` row, not its list row: the two differ
        when the list is in the ranker's order (#2134).
        """
        return trace.name or f"mol-{store_row}"

    def molecule_name(self, key: str, row: int | None = None) -> str:
        """The name the molecule list shows for the molecule ``key`` (#1934).

        The status bar, the **Edit** menu's undo and redo entries and the Overlap dock
        name a molecule by this name, never by its 64-hex key. One molecule can have
        several list rows (two frame ranges), each with a name of its own, so ``row`` (a
        list row) gives the name of that row when it shows ``key``; otherwise the first
        row that shows ``key`` gives it. A key that no row shows is returned as it is.
        """
        traces = self._traces
        if row is not None and 0 <= row < len(traces) and traces[row].molecule_key == key:
            return self._row_name(self._store_row(row), traces[row])
        for each, trace in enumerate(traces):
            if trace.molecule_key == key:
                return self._row_name(self._store_row(each), trace)
        return key

    def _logged_name(self, key: str, row: int | None = None) -> str:
        """[`molecule_name`][] for a message, with the full key kept in the message log.

        When a name stands for ``key`` and the Messages panel holds no line that says so,
        the log gets one, ``Molecule mol-4 has the key …``, so a support request can still
        quote the key (#1934); later messages about it carry the name alone. The panel
        keeps only its latest messages, so the line is written again once it has left.
        """
        name = self.molecule_name(key, row)
        if name == key:
            return name
        logged = self._logged_keys.get(name)
        if logged is not None and logged[0] == key:
            line = logged[1]
            if any(message is line for message in reversed(self._messages.history)):
                return name
        line = self._messages.post(f"Molecule {name} has the key {key}")
        self._logged_keys[name] = (key, line)
        return name

    @property
    def molecule_view(self) -> Any:
        """The [`MoleculeListView`][tether.gui.molecule_list.MoleculeListView] (#630)."""
        return self._molecule_view

    # --- the ranker's pre-sort and the Ranker dock (#639) ---------------------

    def _store_row(self, row: int) -> int:
        """The ``/molecules`` row of list row ``row``: the list can show the ranker's order."""
        rows = self._store_rows
        return rows[row] if 0 <= row < len(rows) else row

    def _list_row(self, store_row: int) -> int:
        """The list row that shows ``/molecules`` row ``store_row``; ``-1`` when none does."""
        try:
            return self._store_rows.index(store_row)
        except ValueError:
            return -1

    @property
    def list_store_rows(self) -> tuple[int, ...]:
        """The ``/molecules`` row of each list row, in list order (#639)."""
        return tuple(self._store_rows)

    @property
    def ranker_busy(self) -> bool:
        """Whether the ranker's model is being fitted on its worker (#639)."""
        return self._rank_tasks.busy

    @property
    def ranker_panel(self) -> Any | None:
        """The [`RankerPanel`][tether.gui.ranker_panel.RankerPanel], once a project opened."""
        return self._ranker_panel

    @property
    def file_order_box(self) -> QtWidgets.QCheckBox:
        """The "File order" check box above the molecule list (#639)."""
        return self._file_order_box

    def _reset_presort(self) -> None:
        """Forget the scores of the previous list: a new list starts in file order."""
        self._presort_token += 1
        self._rank_tasks.abandon()
        self._feature_gap = None
        self._presort_read = None
        self._presort_fit = None
        self._labels_waited = self._fit_confirmed = False
        self._read_again_line = None
        self._pending_label_rows = frozenset()
        self._recommended = ()
        self._recommend_movie = None
        for gate in self._recommend_gates:
            gate.recheck()
        self._close_model_sessions()
        self._open_movie = None
        self._retrain_movie = None
        # A threshold-reject dialog shows the scores of the list that is gone (#643).
        if self._threshold_dialog is not None:
            self._threshold_dialog.dialog.close()
            self._threshold_dialog = None
        self._close_seed_dialog()
        self._prior_keys = frozenset()
        box = self._file_order_box
        box.blockSignals(True)
        box.setChecked(False)
        box.blockSignals(False)
        self._file_order_gate.recheck()
        for gate in self._threshold_gates:
            gate.recheck()
        if self._ranker_panel is not None:
            self._ranker_panel.set_model("No model loaded: no project is open.")
            self._ranker_panel.set_offer("")
            self._ranker_panel.set_missing(None)
            self._ranker_panel.clear()
            self._show_condition_model(-1)

    def _ensure_ranker_dock(self) -> None:
        """Build the Ranker dock of Curate and correct, at the right, the first time."""
        if self._ranker_panel is not None:
            return
        from tether.gui.ranker_panel import RankerPanel

        self._ranker_panel = RankerPanel()
        self._ranker_panel.button("load").clicked.connect(self._load_model_dialog)
        self._ranker_panel.button("finish").clicked.connect(self.finish_movie)
        self._ranker_panel.button("retrain").clicked.connect(self.retrain_model)
        self._ranker_panel.button("seed").clicked.connect(self._seed_model_dialog)
        self._ranker_panel.button("compute").clicked.connect(lambda: self.compute_feature_values())
        self._ranker_dock = self._attach_section_dock(
            CURATE_SECTION, "Ranker", self._ranker_panel.widget, DockArea.RIGHT
        )
        self._sync_compute_now()

    def _sync_compute_now(self) -> None:
        """Turn **Compute now** of both docks off in a read-only project, which takes no value.

        Its tooltip says why, as those of the other actions that write do (#2651).
        """
        from tether.gui.ranker_panel import compute_unavailable

        reason = compute_unavailable(self._curation_read_only_reason)
        if self._ranker_panel is not None:
            self._ranker_panel.set_actions({"compute": reason})
        if self._similar_panel is not None:
            self._similar_panel.set_compute_unavailable(reason)

    def _set_ranker_model(self, text: Any, level: Any = None) -> None:
        """Show the state of the ranker in its dock and in the status area.

        ``text`` is a line, or the [`RefusalMessage`][tether.gui.messages.RefusalMessage] of a
        ranker with no model (#1924).
        """
        from tether.gui.messages import Level, Place, RefusalMessage, show_refusal

        if isinstance(text, RefusalMessage):
            if self._ranker_panel is not None:
                self._ranker_panel.set_model(text.text)
            show_refusal(
                text, Place.BANNER, self._window, level=level or Level.INFO, source="Ranker"
            )
            return
        if self._ranker_panel is not None:
            self._ranker_panel.set_model(text)
        self._status(f"Ranker: {text}", level or Level.INFO)

    def _feature_gap_text(self, path: Path, needs_values: bool = False) -> str | None:
        """Why molecules lack feature values, in plain words, else ``None`` (#1967).

        Some molecules have no row in the feature cache, or ``needs_values``: the ranking
        service found values that must be computed again. The text names no Python function.
        """
        from tether.services.feature_values import feature_coverage

        try:
            coverage = feature_coverage(path)
        except Exception:  # noqa: BLE001 - the ranker's own read reports an unreadable project
            coverage = None
        if coverage is not None and not coverage.complete:
            return coverage.describe()
        if needs_values:
            return "the feature values must be computed again"
        return None

    def _show_feature_gap(self, path: Path, needs_values: bool) -> None:
        """Show in the Ranker dock which molecules lack feature values, with Compute now."""
        gap = self._feature_gap = self._feature_gap_text(path, needs_values)
        if self._ranker_panel is not None:
            self._ranker_panel.set_missing(gap)

    @property
    def feature_values_busy(self) -> bool:
        """Whether **Compute now** is computing the feature values (#1967)."""
        task = self._tasks.active
        return task is not None and task.context == ("feature-values", self._project_path)

    def compute_feature_values(self) -> bool:
        """Compute the feature values of the open project (**Compute now**, #1967).

        The values are those of the ``compute-feature-values`` service command
        ([`compute_feature_values`][tether.services.feature_values.compute_feature_values]),
        written into the open project under the session lock: the write guard asserts the
        exact lock nonce held when the job started. The job runs on the background-task
        service with its progress and **Cancel**; a cancel writes nothing. When it ends, the
        ranker reads the values and fits again, and the Similar traces search that is open
        runs again. Returns whether the job started; a refusal is a status message.
        """
        from tether.gui.tasks import TaskCancelled
        from tether.services.feature_values import FeatureValuesStopped, compute_feature_values

        verb = "Compute feature values"
        if self._curation_project is not None:
            self._refresh_project_lock()
        reason = self._correction_write_unavailable()
        if reason is None and self._tasks.busy:
            reason = "a background task is running; wait for it to finish"
        project = self._curation_project
        if reason is None and project is not None:
            try:
                nonce = project._assert_held_lock()
            except Exception:  # noqa: BLE001 - fail closed: any doubt about ownership refuses
                self._refresh_project_lock()
                reason = self._curation_read_only_reason or "the session lock is not held"
        if reason is not None or project is None:
            self._status(f"{verb} unavailable: {reason}")
            return False

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        def task(*, cancel: Any, progress: Any) -> Any:
            try:
                return compute_feature_values(
                    project,
                    write_guard=guard,
                    stop=lambda: cancel.cancelled,
                    progress=progress.report,
                )
            except FeatureValuesStopped:
                raise TaskCancelled from None

        self._status("Computing the feature values…")
        started = self._tasks.start(
            task,
            context=("feature-values", project.path),
            label="Computing feature values",
            on_finished=self._finish_feature_values,
            cancellable=True,
            reports_progress=True,
        )
        self._sync_project_write_controls()
        return started is not None

    def _finish_feature_values(self, outcome: TaskOutcome) -> None:
        """Apply finished feature values on the main thread: rank and search again."""
        from tether.gui.messages import Level
        from tether.gui.tasks import TaskState

        verb = "Compute feature values"
        self._sync_project_write_controls()
        if self._curation_project is None:
            self._retry_session_release()
        if outcome.state is TaskState.CANCELLED:
            self._status(f"{verb}: cancelled, nothing was written")
            return
        if outcome.state is not TaskState.DONE:
            # A lost lock is one way to fail: the refresh turns the window read-only then.
            self._refresh_project_lock()
            self._status(f"{verb} failed: {outcome.error}", Level.ERROR)
            return
        path = self._project_path
        if path is None or outcome.context[1] != path:
            return  # the project the values are for is no longer open
        result = outcome.value
        self._reset_presort()
        self._start_presort(path)
        self._read_again_line = self._messages.latest  # the lines below are the result
        noun = "molecule" if result.n_computed == 1 else "molecules"
        done = f"Computed the feature values of {result.n_computed} {noun}"
        similar, dock = self._similar, self._similar_dock
        if similar is not None and dock is not None:
            # A search that had a result is old too: it leaves out the molecules that had no
            # values, and its distances are standardized against the old table (#2068).
            hidden = dock.isHidden()  # by another section, or by the curator
            name, _state, _category = self._similar_cells(similar.row)
            if self._run_similar(path, similar.row, similar.scope, name) is None:
                self.close_similar()
                if dock in self._dock_restore:  # closed in Curate and correct too, on return
                    self._dock_restore[dock] = False
                self._status(
                    f"{done}, but the Similar traces search could not run again, so it is closed",
                    Level.WARNING,
                )
                return
            if hidden:
                dock.setVisible(False)
        self._status(done)

    def _start_presort(self, path: Path) -> None:
        """Read the feature values, then fit the ranker on a worker (PRD §7.5, #639).

        The read is here, on the thread that writes the project, and it is closed before the
        fit starts: the fit opens no file, so a curation write is never refused while it
        runs. With no model to fit, the list stays in file order and the status says why.
        """
        from tether.gui.messages import Level
        from tether.services.ranking import read_presort

        self._ensure_ranker_dock()
        try:
            read = read_presort(path)
        except Exception as exc:  # noqa: BLE001 - the project is open; only its ranking is not
            self._set_ranker_model(
                f"No model loaded: the ranker could not read the project: {exc}", Level.WARNING
            )
            return
        self._presort_read = read
        self._show_feature_gap(path, read.needs_values)
        self._open_model_sessions(path, read)
        row = self._molecule_list.currentRow()
        self._open_movie = self._traces[row].movie_id if 0 <= row < len(self._traces) else None
        self._show_ranker_row(row)
        if read.inputs is None:
            self._apply_presort(None, read.reason)
            return
        self._labels_waited = read.inputs.training.n_waiting > 0
        self._fit_presort_read(read)

    def _fit_presort_read(self, read: Any) -> None:
        """Fit the ranker on ``read`` on its worker; the list sorts when the scores arrive."""
        from tether.services.ranking import fit_presort

        assert self._ranker_panel is not None
        self._ranker_panel.set_model(
            "Fitting the ranker's model. The list is in file order until the scores arrive."
        )
        self._rank_tasks.start(
            fit_presort,
            read,
            context=self._presort_token,
            label="Ranking traces",
            # The sort selects the molecule again, which reads its stored path (#2340).
            on_finished=lambda end: self._read_when_free(lambda: self._on_presort_finished(end)),
        )
        self._sync_ranker_controls()  # the ranker is busy now

    def _follow_confirmation(self, *, sort: bool = False) -> None:
        """Make the text of the Ranker dock right again after a label of the project changed.

        Only for a project that opened with carried labels that wait, and that has no scores:
        its text counts those labels (#2651). A confirmation on the reconciliation page gives
        ``sort``: when no label waits any more and the labels can train, the ranker fits and
        the list sorts once. An accept or a reject in the trace view confirms a carried label
        too, but there the order of the pass stays and the text says what to do.
        """
        from tether.services.ranking import read_presort

        path, panel = self._project_path, self._ranker_panel
        if not self._labels_waited or self._presort_fit is not None:
            return
        if path is None or panel is None or self._project_in_use():
            return
        active = self._rank_tasks.active
        fitting = active is not None and active.context == self._presort_token
        if fitting and self._presort_read.inputs.refusal is None:
            return  # the scores arrive
        try:
            read = read_presort(path)
        except Exception as exc:  # noqa: BLE001 - the project is open; only this read failed
            panel.set_model(f"No model loaded: the ranker could not read the project: {exc}")
            return
        self._presort_read = read
        self._show_feature_gap(path, read.needs_values)
        if fitting:  # its answer would be a refusal of the labels from before
            self._presort_token += 1
            self._rank_tasks.abandon()
        reason, n_waiting = read.reason, 0
        if read.inputs is not None:
            reason, n_waiting = read.inputs.refusal, read.inputs.training.n_waiting
        if reason is None:
            if sort and n_waiting == 0 and not self._rank_tasks.busy:
                self._fit_confirmed = True
                self._fit_presort_read(read)
                return
            reason = "the labels of this project can train the ranker now"
            if n_waiting:
                labels = "carried label waits" if n_waiting == 1 else "carried labels wait"
                reason += f", and {n_waiting} {labels} for confirmation"
            reason += ". Press Retrain model to sort the next movies, or open the project again"
        if fitting:  # the first sort by the loaded models of the conditions still waits
            with self._messages.behind_the_line():
                self._apply_presort(None, reason)
            self._sync_ranker_controls()  # the ranker is free again
        else:
            text = self._no_model_text(reason, read.detail)
            panel.set_model(text if isinstance(text, str) else text.text)
        self._show_condition_model(self._molecule_list.currentRow())

    def _no_model_text(self, reason: str | None, detail: str | None) -> Any:
        """The state of a ranker with no model: a line, or a refusal when values are missing."""
        from tether.gui.ranker_panel import values_refusal

        if self._feature_gap is None:
            return f"No model loaded: {reason}. The list is in file order."
        what = "No model loaded: the list is in file order"
        read_only = self._curation_read_only_reason is not None
        return values_refusal(what, self._feature_gap, detail, read_only=read_only)

    def _on_presort_finished(self, outcome: TaskOutcome) -> None:
        """Sort the list once by the scores, unless the list changed since the fit started.

        After an action that read the open project again, such as an added movie, the status
        bar keeps the result of that action, and the ranker's lines go to the Messages panel
        and the Ranker dock only (#2227, #2514).
        """
        if outcome.context != self._presort_token:
            return  # a fit for a list that is gone
        opened = self._read_again_line
        result_shown = opened is not None and self._messages.latest is not opened
        with self._messages.behind_the_line(result_shown):
            self._use_presort(outcome)

    def _use_presort(self, outcome: TaskOutcome) -> None:
        """Sort the list by the scores of an ended fit, or say why it gave none."""
        from tether.gui.messages import Level
        from tether.gui.tasks import TaskState

        if outcome.state is not TaskState.DONE:
            self._apply_presort(None, f"the fit failed: {outcome.error}", Level.WARNING)
        else:
            fit = outcome.value
            self._apply_presort(fit if fit.reason is None else None, fit.reason)
        self._sync_ranker_controls()  # the ranker is free again, also when it gave no scores
        if self._retrain_movie is not None:
            # The offer made during the fit says "busy", and can name an old condition (#1892).
            self._offer_retrain(self._retrain_movie)

    def _apply_presort(self, fit: Any, reason: str | None, level: Any = None) -> None:
        """Sort the list once by the project's fit and by each condition's loaded model.

        A condition whose model loaded (#640) is scored by that model; the other molecules
        by the fit of the project at open (#639), when there is one.
        """
        from tether.services.ranking import combined_fit, model_scores
        from tether.services.ranking_reject import condition_model_identity

        read = self._presort_read
        scores: dict[int, float] = {}
        models: dict[int, str] = {}  # the model behind each score, for a threshold reject
        for session in self._model_sessions.values():
            if session.model is None:
                continue
            try:
                own = model_scores(session.model, read)
            except ValueError as exc:
                session.problem = f"it cannot score this project: {exc}"
                continue
            scores.update(own)
            models.update(dict.fromkeys(own, condition_model_identity(session.model)))
        if fit is None and not scores:
            self._set_ranker_model(self._no_model_text(reason, read.detail), level)
            return
        self._presort_fit = combined_fit(read, fit, scores, models)
        self._file_order_gate.recheck()
        for gate in self._threshold_gates:
            gate.recheck()
        self._apply_list_order(self._file_order() if self._file_order_box.isChecked() else None)
        self._badge_recommended(self._open_movie)
        self._set_ranker_model(self._ranking_text())
        self._show_condition_model(self._molecule_list.currentRow())

    def _ranking_text(self) -> str:
        """The first text of the Ranker dock: where the scores of the list come from now.

        It follows the scores, so it is true at opening and after a load or a retrain, which
        leaves the open movie as it was (#2440): a movie with rows that its condition's model
        can score and did not score is named as kept. The scores of a model that its condition
        dropped with its file stay, and the text says that no model is loaded for them (#2455).
        """
        from tether.services.ranking_reject import condition_model_identity

        read, fit = self._presort_read, self._presort_fit
        movies = {row: t.movie_id for row, t in zip(self._store_rows, self._traces, strict=True)}
        used: list[str] = []
        idle: list[str] = []
        others = set(fit.model_by_row.values())  # each model that is not in use now
        kept: dict[str, None] = {}
        for cid, session in self._model_sessions.items():
            model = session.model
            if model is None or tuple(model.feature_names) != tuple(read.feature_names):
                continue  # it cannot score this project
            name = condition_model_identity(model)
            own = [r for r in sorted(read.features_by_row) if read.condition_of_row.get(r) == cid]
            (used if any(fit.model_by_row.get(r) == name for r in own) else idle).append(cid)
            others.discard(name)
            left = (r for r in own if fit.model_by_row.get(r) != name)
            kept.update((movies[r], None) for r in left if r in movies)
        empty = {cid for cid, session in self._model_sessions.items() if session.model is None}
        gone: dict[str, None] = {}  # each condition with scores of a model it does not have now
        earlier = False
        for row in sorted(row for row, name in fit.model_by_row.items() if name in others):
            cid = read.condition_of_row.get(row)
            if cid in empty:
                gone[cid] = None
            else:
                earlier = True
        sources = [f"the model of condition {', '.join(used)}"] if used else []
        if gone:
            of = f"scores of condition {', '.join(gone)}"
            sources.append(f"a model that is no longer loaded ({of})")
        if earlier:
            sources.append("an earlier model")
        parts = [f"Pre-sorted by {' and '.join(sources)}."] if sources else []
        if fit.n_train:
            scores = "" if not sources else " scores the other molecules"
            if fit.score_by_row.keys() <= fit.model_by_row.keys():
                scores = " gives no score now"
            when = (
                "after you confirmed its carried labels"
                if self._fit_confirmed
                else "when it opened"
            )
            parts.append(
                f"Model fitted on the {fit.n_train} labeled molecules of this project "
                f"({fit.n_good} accepted) {when}{scores}."
            )
        parts += [f"The model of condition {cid} that is loaded now gave no score." for cid in idle]
        parts += [
            f"Movie {self._movie_name(movie)} was open, so it keeps its earlier order."
            for movie in kept
        ]
        if self._file_order_box.isChecked() or not fit.score_by_row:
            parts.append("The list is in file order.")
        else:
            scored = {movie for row, movie in movies.items() if row in fit.score_by_row}
            where = (
                "Each movie's traces are"
                if scored == set(movies.values())
                else "In each movie with scores, the traces are"
            )
            parts.append(f"{where} in the ranker's order, best first, for this pass.")
        return " ".join(parts)

    def _file_order_unavailable(self) -> str | None:
        """Why "File order" is off: the list has no scores, so it is in file order already."""
        if self._list_has_scores():
            return None
        return "Not available: the ranker has no scores for this list, so it is in file order."

    def _list_has_scores(self) -> bool:
        """Whether a trace of the list has a score: a model in use can give none (#2527)."""
        return self._presort_fit is not None and bool(self._presort_fit.score_by_row)

    def _file_order(self) -> list[int]:
        return sorted(self._store_rows)

    def _ranked_order(self) -> list[int]:
        """Each movie's rows by the ranker, the movies in file order (presorted_rows)."""
        from tether.services.ranking import presorted_rows

        movie_of = {row: t.movie_id for row, t in zip(self._store_rows, self._traces, strict=True)}
        movies = [movie_of[row] for row in self._file_order()]
        rank = {} if self._presort_fit is None else self._presort_fit.rank_by_row
        return presorted_rows(movies, rank)

    def _apply_list_order(self, order: Sequence[int] | None) -> None:
        """Show the list rows in ``order`` (``/molecules`` rows; ``None``: the ranker's order).

        The selected molecule stays selected and the filter stays as it is. Nothing is
        written, and no row is hidden or dropped: ``order`` is a permutation of the rows.
        """
        if order is None:
            order = self._ranked_order()
        if sorted(order) != self._file_order():
            raise ValueError("a list order must be a permutation of the list's rows")
        current = self._molecule_list.currentRow()
        selected = self._store_row(current) if 0 <= current < len(self._traces) else None
        self._ordering_list = True
        try:
            self._apply_rows(order, selected)
        finally:
            self._ordering_list = False
        self._ensure_current_shown()

    def _apply_rows(self, order: Sequence[int], selected: int | None) -> None:
        view = self._molecule_view
        counts = view.state_counts
        # Joined by the /molecules row, one per molecule: a key can name two rows (§7.10).
        by_store = {
            self._store_rows[i]: (trace, view.state(i), counts[i])
            for i, trace in enumerate(self._traces)
        }
        scores = {} if self._presort_fit is None else self._presort_fit.score_by_row
        self._store_rows = list(order)
        self._traces = [by_store[row][0] for row in order]
        ranked = self._list_has_scores() and not self._file_order_box.isChecked()
        view.set_stored_order_name("ranker order" if ranked else "file order")
        view.populate(
            [self._row_name(row, by_store[row][0]) for row in order],
            [by_store[row][1] for row in order],
            [scores.get(row) for row in order],
            traces=self._traces,
            n_states=[by_store[row][2] for row in order],
        )
        self._show_recommended()
        self._wire_roundtrip()
        if selected is not None:
            self._molecule_list.setCurrentRow(self._list_row(selected))

    def _on_file_order_toggled(self, checked: bool) -> None:
        """Show the rows in file order, or in the ranker's order again; the scores stay."""
        if not self._list_has_scores():
            return
        self._apply_list_order(self._file_order() if checked else None)
        self._status(
            "Ranker: the list is in file order; the scores stay on the rows"
            if checked
            else "Ranker: each movie's traces are in the ranker's order again"
        )
        if self._ranker_panel is not None:
            self._ranker_panel.set_model(self._ranking_text())

    def _show_ranker_row(self, row: int) -> None:
        """Show list row ``row``'s score and feature values in the Ranker dock (no file read).

        The selection and a project switch go on after this call, so it never raises: when the
        dock cannot show the molecule, the dock and a message say so (#1885).
        """
        from tether.gui.messages import Level
        from tether.services.ranking import feature_values

        panel = self._ranker_panel
        if panel is None:
            return
        read = self._presort_read
        if read is None or not 0 <= row < len(self._traces):
            panel.clear()
            return
        store_row = self._store_row(row)
        fit = self._presort_fit
        try:
            vector = read.features_by_row.get(store_row)
            values = None if vector is None else feature_values(read.feature_names, vector)
            panel.show_molecule(None if fit is None else fit.score_by_row.get(store_row), values)
        except Exception as exc:  # noqa: BLE001 - only the dock lacks the molecule
            problem = f"The values of this molecule cannot be shown: {exc}"
            panel.show_problem(problem)
            self._status(f"Ranker: {problem}", Level.WARNING)
        self._show_condition_model(row, selected=True)

    # --- the condition's model: load, retrain, save (#640) --------------------

    @property
    def model_sessions(self) -> dict[str, Any]:
        """The [`ModelSession`][tether.services.ranking.ModelSession] of each condition (#640)."""
        return dict(self._model_sessions)

    def _open_model_sessions(self, path: Path, read: Any) -> None:
        """Load the model of each condition of the project, and take its lock when free."""
        self._close_model_sessions()
        self._add_model_sessions(path, read)

    def _add_model_sessions(self, path: Path, read: Any) -> None:
        """Open the model of each condition of ``read`` that has no session yet."""
        from tether.gui.messages import Level
        from tether.services.ranking import open_model_sessions

        rows = read.condition_of_row
        conditions = list(dict.fromkeys(rows[r] for r in sorted(rows)))
        self._retry_model_releases()  # a lock left behind would refuse a session its own file
        try:
            opened = open_model_sessions(
                path,
                [cid for cid in conditions if cid not in self._model_sessions],
                writable=self._curation_project is not None,
                read_only_reason=self._curation_read_only_reason,
                trusted=self._trusted_models,
            )
        except Exception as exc:  # noqa: BLE001 - the project is open; only its models are not
            self._status(f"Ranker: the condition models cannot be read: {exc}", Level.WARNING)
            return
        self._model_sessions.update(opened)
        for session in opened.values():
            if session.problem is not None:
                self._status(f"Ranker: {session.problem}", Level.WARNING)
        self._read_prior_keys(path)

    def _follow_corrected_conditions(self) -> None:
        """Give each condition that was corrected or merged its own model session (#1892).

        The dock reads the condition of each molecule when the project opens, and the
        Conditions window can change it. A condition with no molecule left loses its session,
        a new one gets its own, and every other session stays as it is. A loaded model sorts
        the molecules that came to its condition, but the open movie keeps its order. With no
        change of a condition, this does nothing.
        """
        from dataclasses import replace

        from tether.gui.messages import Level
        from tether.services.ranking import conditions_by_row

        read, path = self._presort_read, self._project_path
        if self._closed or read is None or path is None:
            return
        try:
            now = conditions_by_row(path)
        except Exception as exc:  # noqa: BLE001 - the project is open; only this read failed
            self._status(f"Ranker: the conditions cannot be read again: {exc}", Level.WARNING)
            return
        before = read.condition_of_row
        if now == before:
            return
        self._presort_read = replace(read, condition_of_row=now)
        held = set(now.values())
        for cid in [cid for cid in self._model_sessions if cid not in held]:
            self._close_model_session(self._model_sessions.pop(cid))
        self._add_model_sessions(path, self._presort_read)
        # The first sort of the list, when it still waits for its fit, scores by these models.
        active = self._rank_tasks.active
        if active is None or active.context != self._presort_token:
            for cid in dict.fromkeys(now[r] for r in sorted(now) if now[r] != before.get(r)):
                self._resort_by_model(cid)
        if self._retrain_movie is not None and active is None:
            self._offer_retrain(self._retrain_movie)  # the offer names the condition
        self._show_condition_model(self._molecule_list.currentRow())

    def _read_prior_keys(self, path: Path) -> None:
        """Read which molecules carry a provisional prior, and which seeds wait (#644, #1992)."""
        from tether.gui.messages import Level
        from tether.services.ranking_seed import prior_keys, waiting_seeds

        try:
            self._prior_keys = prior_keys(path)
        except Exception:  # noqa: BLE001 - the model area then counts no prior in this project
            self._prior_keys = frozenset()
        try:
            self._pending_seeds = waiting_seeds(path)
        except Exception as exc:  # noqa: BLE001 - the project is open; only this read failed
            self._pending_seeds = {}
            self._status(f"Ranker: the waiting seeds cannot be read: {exc}", Level.WARNING)

    def _close_model_sessions(self, *, keep: str | None = None) -> None:
        """Release each model file's lock.

        ``keep`` is why no model can be saved any more; the models then stay for the pre-sort.
        """
        for session in self._model_sessions.values():
            self._close_model_session(session)
            if keep is not None:
                session.unavailable = keep
        if keep is None:
            self._model_sessions = {}

    def _close_model_session(self, session: Any) -> None:
        """Release the lock of one model file; a release that fails is tried again (#1897)."""
        session.close()
        if session.release_pending:
            if session not in self._unreleased_models:
                self._unreleased_models.append(session)
            self._lock_release_timer.start()

    def _retry_model_releases(self) -> bool:
        """Release the model locks whose release failed; return whether no work is left.

        A session in use that waited for such a lock then takes it (#2529). When the file system
        fails at that step, the next run of the timer tries it again (#2580).
        """
        waiting, self._unreleased_models = self._unreleased_models, []
        for session in waiting:
            self._close_model_session(session)
        followed = [session.follow_release() for session in self._model_sessions.values()]
        if any(followed):
            self._show_condition_model(self._molecule_list.currentRow())
            self._sync_ranker_controls()
        waits = any(session.take_pending for session in self._model_sessions.values())
        return not self._unreleased_models and not waits

    def _condition_of_row(self, row: int) -> str | None:
        read = self._presort_read
        if read is None or not 0 <= row < len(self._traces):
            return None
        return read.condition_of_row.get(self._store_row(row))

    def _condition_of_movie(self, movie: str | None) -> str | None:
        for row, trace in enumerate(self._traces):
            if trace.movie_id == movie:
                return self._condition_of_row(row)
        return None

    def _model_actions(self, session: Any) -> dict[str, str | None]:
        """Why each action of the "Ranker model" area cannot run now (``None``: it can)."""
        busy = "the ranker is busy" if self._rank_tasks.busy else None
        if session is None:
            none = "no molecule of a condition is selected"
            return {"load": none, "finish": none, "retrain": none, "seed": none}
        read_only = (
            None
            if self._curation_project is not None
            else self._curation_read_only_reason or "the project is open read-only"
        )
        writing = self._model_write_blocked()
        has_model = (
            f"condition {session.condition_id} has a model; a seed is for a condition with none"
            if session.model is not None
            else None
        )
        return {
            "load": busy or writing,
            "finish": None if self._open_movie is not None else "no movie is open",
            "retrain": busy or read_only or writing or session.unavailable,
            "seed": busy or read_only or writing or has_model or session.unavailable,
        }

    def _retrain_target(self) -> tuple[str | None, str | None, Any]:
        """The movie, the condition and the model session that **Retrain model** acts on.

        The movie is the one the dock offers to retrain, else the open movie. The selected
        molecule can be of another condition: it is in the next movie by then.
        """
        movie = self._retrain_movie or self._open_movie
        cid = self._condition_of_movie(movie)
        return movie, cid, self._model_sessions.get(cid) if cid is not None else None

    def _dock_actions(self, selected: Any) -> tuple[dict[str, str | None], dict[str, str]]:
        """Why each action of the dock is off, and the tooltips that differ (#1897).

        ``selected`` is the model session of the selected molecule's condition, which **Load
        model…** and **Seed from another condition…** act on. **Retrain model** has the state
        of its own target, and its tooltip names that when it is another condition.
        """
        actions = self._model_actions(selected)
        movie, cid, target = self._retrain_target()
        if target is selected:
            return actions, {}
        reason = self._model_actions(target)["retrain"]
        if target is None or movie is None:
            return {**actions, "retrain": reason}, {}
        of = f"condition {cid}, the condition of movie {self._movie_name(movie)}"
        tip = (
            f"Retrain the model of {of}, on the labels so far and save it. The next movies are "
            "sorted by the new model; the movie that is open keeps its order."
        )
        off = None if reason is None else f"for {of}: {reason}"
        return {**actions, "retrain": off}, {"retrain": tip}

    def _sync_ranker_controls(self) -> None:
        """Give the actions of the Ranker dock and its offer the state of now (#1897).

        For a change that is not a selection: another writer of the project starts or ends, the
        ranker starts or ends, or the project's lock is lost. It reads no file.
        """
        panel = self._ranker_panel
        if panel is None or self._closed:
            return
        cid = self._condition_of_row(self._molecule_list.currentRow())
        selected = self._model_sessions.get(cid) if cid is not None else None
        panel.set_actions(*self._dock_actions(selected))
        if panel.standing_offer is not None and self._retrain_movie is not None:
            panel.renew_offer(self._offer_text(self._retrain_movie))

    def _model_write_blocked(self) -> str | None:
        """Why the project cannot take a model write now: another writer owns the file.

        The gate of `_idealization_blocks_write`: a background task can replace the project
        file from a staged copy, so a ``/labels`` weight or a ``/models`` reference written
        meanwhile would be lost.
        """
        if self._linking_again:
            return _RELINK_RUNNING
        return self._running_task_reason()

    def _show_condition_model(self, row: int, *, selected: bool = False) -> None:
        """Show the model of the condition of list row ``row`` and the state of its actions.

        ``selected`` says that the curator selected the row now: a refusal for a model file
        then ends when that file is gone (#2386), and the first text of the dock says that the
        scores of a model that was dropped with the file stay (#2455).

        It never raises, for the same reason as [`_show_ranker_row`][]: when the model cannot
        be shown, the area and a message say so, and every action is off (#1885).
        """
        from tether.gui.messages import Level

        panel = self._ranker_panel
        if panel is None:
            return
        try:
            cid = self._condition_of_row(row)
            session = self._model_sessions.get(cid) if cid is not None else None
            ended = selected and session is not None and session.recheck()
            if ended and self._retrain_movie is not None:  # its offer named the file that is gone
                self._offer_retrain(self._retrain_movie)
            if ended and self._presort_fit is not None:
                panel.set_model(self._ranking_text())
            text = "" if session is None else session.summary()
            seed = self._seed_text(session)
            actions, tips = self._dock_actions(session)
        except Exception as exc:  # noqa: BLE001 - only the dock lacks the model
            text, seed = f"The model of this condition cannot be shown: {exc}", ""
            off = "the model of this condition cannot be shown"
            actions, tips = dict.fromkeys(("load", "finish", "retrain", "seed"), off), {}
            self._status(f"Ranker: {text}", Level.WARNING)
        panel.set_condition_model(f"{text}\n{seed}" if seed else text)
        panel.set_actions(actions, tips)

    def _seed_text(self, session: Any) -> str:
        """The seed lines of the model area: the mark, the weight, a waiting seed (#644, #1992)."""
        from tether.services.ranking_seed import (
            condition_counts,
            pending_rows,
            pending_seed_text,
            seed_summary,
            seed_weight_now,
        )

        model = None if session is None else session.model
        read = self._presort_read
        if session is None:
            return ""
        cid = session.condition_id
        waiting = pending_seed_text(self._pending_seeds.get(cid), model)
        if model is None or model.seed is None or read is None or self._project_path is None:
            return waiting
        # A carried label that waits for review does not train, so it is not counted. The rows
        # last read stand while a background task runs: a retrain can end meanwhile (#2340).
        if not self._project_in_use():
            try:
                self._pending_label_rows = pending_rows(self._project_path)
            except Exception:  # noqa: BLE001 - the area then counts every row, as the list does
                self._pending_label_rows = frozenset()
        n_human, undecided = condition_counts(
            self._molecule_view.states, read.condition_of_row, cid, self._pending_label_rows
        )
        # `undecided` is of the condition now, so a corrected condition counts right (#2463).
        n_seed = sum(1 for key in undecided if key in self._prior_keys)  # one per training row
        weight = seed_weight_now(
            model, self._project_path, open_n_human=n_human, open_n_seed=n_seed
        )
        return "\n".join(filter(None, (seed_summary(model, weight), waiting)))

    def _at_movie(self, movie: str | None) -> None:
        """A selection in another movie ends the movie before it: offer to retrain (#640)."""
        if self._presort_read is None or self._ordering_list:
            return
        previous = self._open_movie
        self._open_movie = movie
        if movie != previous:
            self._badge_recommended(movie)
        if previous is not None and movie != previous:
            self._offer_retrain(previous)

    # --- the active-learning "recommended next" badge (#642) -----------------

    @property
    def recommended_store_rows(self) -> tuple[int, ...]:
        """The ``/molecules`` rows with the "recommended next" badge, most informative first."""
        return self._recommended

    def _recommend_unavailable(self) -> str | None:
        """Why **Go to recommended** is off: no model has scored the list (#642)."""
        if self._list_has_scores():
            return None
        return "Not available: no ranker model has scored this list, so nothing is recommended."

    def _badge_recommended(self, movie: str | None) -> None:
        """Badge the most informative undecided rows of ``movie``, once, as it opens (#642).

        PRD §7.5: the badges are set at the video boundary only. A labeled row keeps its
        badge, shown as done, and the list order never changes.
        """
        from tether.services.ranking import recommended_rows

        read, fit = self._presort_read, self._presort_fit
        self._recommend_movie = movie if fit is not None else None
        self._recommended = ()
        if read is not None and fit is not None and movie is not None:
            view = self._molecule_view
            pairs = zip(self._store_rows, self._traces, strict=True)
            rows = [r for r, t in pairs if t.movie_id == movie]
            decided = [
                self._store_rows[i]
                for i, state in enumerate(view.states)
                if state is not None and state.curation != UNDECIDED
            ]
            self._recommended = recommended_rows(read, fit.score_by_row, rows, decided)
        self._show_recommended()
        for gate in self._recommend_gates:
            gate.recheck()

    def _show_recommended(self) -> None:
        """Show the badges on the list rows of their ``/molecules`` rows."""
        view = self._molecule_view
        view.set_recommended((self._list_row(r) for r in self._recommended), self._recommend_movie)
        view.sync_header(self._molecule_list.currentRow())

    def select_next_recommended(self) -> int | None:
        """Select the next badged, undecided molecule (**Go to recommended**, key ``N``, #642).

        Returns its row. A navigation action: the list order never changes (§7.5). After the
        last row the search goes on from the top. The status says why nothing is selected: no
        model, no badge left, or a filter that hides the badged rows.
        """
        from tether.gui.messages import Level

        reason = self._recommend_unavailable()
        if reason is not None:
            self._status(f"Go to recommended: {reason}", Level.WARNING)
            return None
        view = self._molecule_view
        row, wrapped = view.next_recommended(self._molecule_list.currentRow())
        if row is None:
            hidden = sum(
                1
                for i in view.recommended_rows
                if (state := view.state(i)) is not None
                and state.curation == UNDECIDED
                and not view.shown(i)
            )
            if hidden:
                self._status(f"No recommended molecule is shown; the filter hides {hidden}")
            else:
                self._status(
                    "No recommended molecule is left in this movie; the next movie gets its own"
                )
            return None
        self._molecule_list.setCurrentRow(row)
        if wrapped:
            self._status(f"{self.status_message} (from the top of the list)")
        return row

    def finish_movie(self) -> bool:
        """Say that the open movie is done: the Ranker dock offers to retrain (#640)."""
        movie = self._open_movie
        if movie is None:
            self._status("Finish movie unavailable: no movie is open")
            return False
        self._offer_retrain(movie)
        return True

    # --- Finish curation (#1927, ADR-0171) ------------------------------------------

    def _curation_finish_project(self, feature: str) -> tuple[Any, str, Any] | None:
        """The session project, the open movie and a lock guard for a finish; else ``None``.

        A refusal is a status message: no movie is open, the session is busy or read-only,
        or the session lock is not this window's.
        """
        movie = self._open_movie
        if movie is None:
            self._status(f"{feature} unavailable: no movie is open")
            return None
        if self._curation_project is not None:
            self._refresh_project_lock()
        reason = self._correction_write_unavailable()
        project = self._curation_project
        nonce = None
        if reason is None and project is not None:
            try:
                nonce = project._assert_held_lock()
            except Exception:  # noqa: BLE001 - fail closed: any doubt about ownership refuses
                self._refresh_project_lock()
                reason = self._curation_read_only_reason or "the session lock is not held"
        if reason is not None or project is None:
            self._status(f"{feature} unavailable: {reason}")
            return None

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        return project, movie, guard

    def finish_curation(self, undecided: str | None = None) -> bool:
        """Finish the curation of the open movie; return whether the finish was recorded.

        With undecided molecules left and no ``undecided`` (``"leave_out"`` or ``"keep"``),
        [`ask_undecided`][] asks the question: leave them out of idealization and plots, or
        keep them. The answer is recorded by the curator ([`curator_name`][]) with the time,
        through [`finish_movie_curation`][tether.services.curation_finish.finish_movie_curation]
        under the session lock (#1927). The next-step strip then moves on, and the Ranker
        dock offers to retrain the movie's condition as **Finish movie** does (#640).
        """
        from tether.gui.messages import Level
        from tether.services.base import ServiceError
        from tether.services.curation_finish import finish_movie_curation, movie_curation

        feature = "Finish curation"
        held = self._curation_finish_project(feature)
        if held is None:
            return False
        project, movie, guard = held
        name = self._movie_name(movie)
        try:
            state = movie_curation(project.path).get(movie)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"{feature} failed: the molecules cannot be read: {exc}", Level.ERROR)
            return False
        n_undecided = 0 if state is None else state.n_undecided
        if n_undecided and undecided is None:
            undecided = self.ask_undecided(name, n_undecided)
            if undecided is None:
                self._status(f"{feature} cancelled: the curation of {name} stays open")
                return False
        try:
            finish = finish_movie_curation(
                project, movie, undecided, by=self.curator_name, write_guard=guard
            )
        except ServiceError as exc:
            self._refresh_project_lock()
            self._status(f"{feature} failed: {exc}", Level.ERROR)
            self.refresh_readiness()
            return False
        self.refresh_readiness()
        # A drawn Analyze layer follows the new rule (its population and its words).
        self._queue_analysis_refresh()
        self._refresh_idealize_rule()
        rule = {
            "leave_out": f"; {finish.n_undecided} undecided left out of idealization and plots",
            "keep": f"; {finish.n_undecided} undecided kept in idealization and plots",
        }.get(finish.undecided.value, "")
        self._status(f"Curation of {name} finished by {finish.by.name}{rule}")
        self._offer_retrain(movie)
        return True

    def ask_undecided(self, movie_name: str, n_undecided: int) -> str | None:  # pragma: no cover
        """Ask what happens to ``n_undecided`` molecules; ``"leave_out"``, ``"keep"`` or ``None``.

        The question is [`undecided_question`][]; ``None`` is **Cancel**.
        """
        box, choices = undecided_question(self._window, movie_name, n_undecided)
        box.exec()
        return choices.get(box.clickedButton())

    def reopen_curation(self) -> bool:
        """Return the open movie to curation; return whether the reopen was recorded (#1927)."""
        from tether.gui.messages import Level
        from tether.services.base import RequestRefused, ServiceError
        from tether.services.curation_finish import reopen_movie_curation

        feature = "Reopen curation"
        held = self._curation_finish_project(feature)
        if held is None:
            return False
        project, movie, guard = held
        name = self._movie_name(movie)
        try:
            reopen_movie_curation(project, movie, by=self.curator_name, write_guard=guard)
        except RequestRefused:
            self._status(f"{feature} unavailable: the curation of {name} is not finished")
            return False
        except ServiceError as exc:
            self._refresh_project_lock()
            self._status(f"{feature} failed: {exc}", Level.ERROR)
            return False
        self.refresh_readiness()
        self._queue_analysis_refresh()
        self._refresh_idealize_rule()
        self._status(f"Curation of {name} is open again")
        return True

    def _refresh_idealize_rule(self) -> None:
        """Give an idle "Idealize project…" dialog the curation the project holds now.

        The dialog is modeless, so a finish, a reopen or a label edit can land while it is
        open; its accepted, rejected and kept counts, its scope line and whether it may run
        then follow what the fit reads when it starts (#1927). A dialog whose fit runs keeps
        what it ran on. An unreadable project closes the dialog, as its choices no longer
        describe the fit.
        """
        from tether.gui.idealize_project import accepted_counts
        from tether.services.curation_finish import undecided_rules
        from tether.services.ranking_reject import rejected_counts

        dialog = self._idealize_dialog
        project = self._curation_project
        if dialog is None or dialog.running or project is None:
            return
        conditions = dialog.facts.conditions
        try:
            accepted = accepted_counts(project, conditions)
            rejected = rejected_counts(project, conditions)
            rules = undecided_rules(project, conditions)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the read failure
            self._drop_idealize_choice()
            self._status(f"Idealize project closed: the curation cannot be read: {exc}")
            return
        dialog.set_curation(accepted, rejected, rules)

    def _offer_retrain(self, movie: str) -> None:
        """Offer to retrain the model of the condition of ``movie`` on the labels so far (#640).

        The line never says that the movie is finished: a step to another movie records
        nothing, and only **Finish curation…** makes that record (#2379).
        """
        self._retrain_movie = movie
        text = self._offer_text(movie)
        if self._ranker_panel is not None:
            self._ranker_panel.set_offer("", standing=text)
        self._sync_ranker_controls()  # Retrain model acts on this movie now
        self._status(f"Ranker: {text}")

    def _offer_text(self, movie: str) -> str:
        """The line that offers to retrain for ``movie``, or says why that is not available."""
        cid = self._condition_of_movie(movie)
        session = self._model_sessions.get(cid) if cid else None
        if session is not None:
            reason = self._model_actions(session)["retrain"]
        elif cid:
            reason = "the model of its condition cannot be read"
        else:
            reason = "the movie has no condition"
        offer = (
            f"retrain the model of condition {cid} on the labels so far?"
            if reason is None
            else f"retrain unavailable: {reason}."
        )
        return f"Movie {self._movie_name(movie)}: {offer}"

    def _retrain_refused(self, reason: str, detail: str | None = None) -> None:
        """Say why no retrain starts; ``detail`` is the technical cause, for the log (#2142)."""
        from tether.gui.messages import Level

        text = f"Retrain unavailable: {reason}."
        cid = self._condition_of_row(self._molecule_list.currentRow())
        session = self._model_sessions.get(cid) if cid is not None else None
        if self._ranker_panel is not None:
            # The model area gives the reason for a refused file: the dock says it once (#2386).
            shown = session is not None and session.problem == reason
            self._ranker_panel.set_offer("" if shown else text)
        details = () if detail is None else (detail,)
        self._messages.post(f"Ranker: {text}", Level.WARNING, details=details)
        self._show_condition_model(self._molecule_list.currentRow())

    def retrain_model(self) -> bool:
        """Retrain the condition's model on the labels so far, on the ranker's worker (#640).

        The model of the finished movie's condition (else of the open movie) is read here,
        fitted on the worker with progress and **Cancel**, and saved under its lock when the
        fit ends. Returns whether the retrain started; a refusal says why, for example how
        many labels a first fit still needs.
        """
        from tether.services.ranking import fit_retrain, read_retrain

        movie, cid, session = self._retrain_target()
        reason = (
            "no molecule of a condition is selected"
            if session is None
            else self._model_actions(session)["retrain"]
        )
        if reason is not None:
            self._retrain_refused(reason)
            return False
        read = read_retrain(session, self._curation_project, video_id=movie)
        if read.reason is not None:
            if read.needs_values and self._project_path is not None:
                # An edit since the open, as of an analysis window, can take the values away.
                self._show_feature_gap(self._project_path, True)
            self._retrain_refused(read.reason, read.detail)
            return False
        started = self._rank_tasks.start(
            fit_retrain,
            read,
            context=("retrain", self._presort_token, cid, read.project_nonce),
            label="Retraining the ranker",
            on_finished=self._on_retrain_finished,
            cancellable=True,
            reports_progress=True,
        )
        if started is None:
            self._retrain_refused("the ranker is busy")
            return False
        text = (
            f"Retraining the model of condition {cid} on the labels so far. Cancel leaves "
            "the saved model as it is."
        )
        if self._ranker_panel is not None:
            self._ranker_panel.set_offer(text)
        self._status(f"Ranker: {text}")
        self._show_condition_model(self._molecule_list.currentRow())
        return True

    def _pending_seed(self, cid: str) -> Any | None:
        """The waiting seed of ``cid`` that its next fit records, else ``None`` (#1992)."""
        session = self._model_sessions.get(cid)
        model = None if session is None else session.model
        return self._pending_seeds.get(cid) if model is None or model.seed is None else None

    def cancel_retrain(self) -> bool:
        """Ask a running retrain to stop; the saved model stays as it is."""
        return self._rank_tasks.cancel()

    def _on_retrain_finished(self, outcome: TaskOutcome) -> None:
        """Save a finished retrain, then sort the next movies by it; the open one stays.

        An offer that the dock made while the fit ran stands after it (#1897).
        """
        from tether.gui.messages import Level
        from tether.gui.tasks import TaskState
        from tether.services.ranking import ModelNotRecordedError, save_retrain

        kind, token, cid, nonce = outcome.context
        if token != self._presort_token:
            return  # a retrain for a project that is gone: never saved
        panel = self._ranker_panel
        offered = panel is not None and panel.standing_offer is not None
        if outcome.state is TaskState.DONE and self._curation_project is not None:
            self._refresh_project_lock()  # a lock lost during the fit makes the window read-only
        if self._active_conditions_dialog is not None:  # it can have corrected the condition
            self._follow_corrected_conditions()
        session = self._model_sessions.get(cid)
        level = Level.WARNING
        waiting = self._pending_seed(cid) is not None  # before a save settles it
        kept = (
            " The seed labels stay; Retrain model fits on them and records the seed."
            if waiting
            else ""
        )
        if outcome.state is TaskState.CANCELLED:
            text = f"Retrain cancelled. The saved model is unchanged.{kept}"
            level = Level.INFO
        elif outcome.state is not TaskState.DONE:
            text = f"Retrain failed: {outcome.error}. The saved model is unchanged.{kept}"
        elif self._curation_project is None:
            text = "The retrained model was not saved: the project is open read-only."
        elif session is None:  # the Conditions window corrected it during the fit (#1892)
            text = (
                f"The retrained model was not saved: the project has no molecule of condition "
                f"{cid} now. Retrain the model of the corrected condition."
            )
        elif (writing := self._model_write_blocked()) is not None:
            text = (
                f"The retrained model was not saved: {writing}. The saved model is unchanged; "
                "retrain again when it ends."
            )
        else:
            note = ""
            try:
                save_retrain(session, outcome.value, self._curation_project, project_nonce=nonce)
            except ModelNotRecordedError as exc:  # the file is the new model; its record is not
                note = f" The project does not record it: {exc}."
            except Exception as exc:  # noqa: BLE001 - a refused save leaves the file as it was
                text = f"The retrained model was not saved: {exc}. The saved model is unchanged."
            if session.model is outcome.value:
                level = Level.WARNING if note else Level.INFO
                if not offered and self._condition_of_movie(self._retrain_movie) == cid:
                    self._retrain_movie = None
                if waiting and self._project_path is not None:
                    self._read_prior_keys(self._project_path)
                done = (
                    f"seeded from condition {outcome.value.seed.source_condition}"
                    if (kind == "seed" or waiting) and outcome.value.seed is not None
                    else "retrained"
                )
                order = self._resort_by_model(cid)
                text = f"Model of condition {cid} {done} and saved to {session.path}. {order}{note}"
        waits = self._retrain_movie
        if waits is not None and not offered and self._condition_of_movie(waits) == cid:
            waits = None  # the offer that this retrain answered; Retrain model tries it again
        if panel is not None:
            panel.set_offer(text, standing=None if waits is None else self._offer_text(waits))
        self._status(f"Ranker: {text}", level)
        self._show_condition_model(self._molecule_list.currentRow())

    def _resort_by_model(self, cid: str) -> str:
        """Score condition ``cid`` by its model and sort every movie but the open one again.

        Each score keeps the name of the model that gave it, for a threshold reject (#1920).
        The first text of the dock follows the scores; the status bar is for the caller's
        result (#2440). Returns the sentence of that result about the order: a model can give
        no trace a score, for example when its only movie is open (#2527).
        """
        from tether.gui.messages import Level
        from tether.services.ranking import PresortFit, combined_fit, model_scores
        from tether.services.ranking_reject import condition_model_identity

        no_score = "It has given no trace a score yet; the movie that is open keeps its order."
        read = self._presort_read
        session = self._model_sessions.get(cid)
        if read is None or session is None or session.model is None:
            return no_score
        try:
            scores = model_scores(session.model, read)
        except ValueError as exc:
            self._status(f"Ranker: the model cannot score this project: {exc}", Level.WARNING)
            return no_score
        # The open movie is the one the curator was last in, also when a filter has cleared
        # the selection since; every one of its rows keeps its place.
        movie = self._open_movie
        keep = {
            self._store_rows[i]
            for i, t in enumerate(self._traces)
            if movie is not None and t.movie_id == movie
        }
        old = self._presort_fit
        models = dict.fromkeys(scores, condition_model_identity(session.model))
        new = {r: v for r, v in scores.items() if r not in keep}
        fit = combined_fit(read, old, new, models)
        if old is not None:  # the open movie keeps its scores and its places
            rank = {r: k for r, k in fit.rank_by_row.items() if r not in keep}
            score = {r: v for r, v in fit.score_by_row.items() if r not in keep}
            rank.update({r: old.rank_by_row[r] for r in keep if r in old.rank_by_row})
            score.update({r: old.score_by_row[r] for r in keep if r in old.score_by_row})
            fit = PresortFit(
                rank_by_row=rank,
                score_by_row=score,
                n_train=old.n_train,
                n_good=old.n_good,
                model_by_row=fit.model_by_row,
            )
        self._presort_fit = fit
        self._file_order_gate.recheck()
        for gate in self._threshold_gates:
            gate.recheck()
        self._apply_list_order(self._file_order() if self._file_order_box.isChecked() else None)
        if self._ranker_panel is not None:
            self._ranker_panel.set_model(self._ranking_text())
        if not new:
            return no_score
        return "The next movies are sorted by it; the movie that is open keeps its order."

    def _load_model_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        """Ranker dock: pick another model file for the selected molecule's condition."""
        from pyqtgraph.Qt import QtWidgets

        cid = self._condition_of_row(self._molecule_list.currentRow())
        session = self._model_sessions.get(cid) if cid is not None else None
        start = "" if self._project_path is None else str(self._project_path.parent)
        if session is not None:
            start = str(session.path)
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, "Load model", start, "Tether model (*.tethermodel);;All files (*)"
        )
        if path:
            self.load_model_file(path)

    def load_model_file(self, path: str | Path) -> bool:
        """Use the model file at ``path`` for the selected molecule's condition (#640).

        Choosing a file is the decision to trust it: its version as it is now is unpickled,
        and is trusted for the rest of this run of the program. The model sorts the next
        movies; the open movie keeps its order. In a writable project the project's
        ``/models`` records the file, so the next open finds it.
        """
        from tether.gui.messages import Level
        from tether.services.ranking import load_chosen_model, remember_model

        cid = self._condition_of_row(self._molecule_list.currentRow())
        reason = self._model_actions(self._model_sessions.get(cid))["load"]
        if cid is None or reason is not None:
            self._status(f"Load model unavailable: {reason}", Level.WARNING)
            return False
        if self._foreign_model(path, cid):
            return False
        writable = self._curation_project is not None
        old = self._model_sessions.get(cid)
        new, problem = load_chosen_model(
            old,
            cid,
            path,
            self._presort_read,
            writable=writable,
            read_only_reason=self._curation_read_only_reason,
            trusted=self._trusted_models,
            waiting=self._unreleased_models,
        )
        if new is None or problem is not None:  # the model in use stays, with its lock (#1897)
            if new is not None:  # the lock of the refused file is still there (#2580)
                self._close_model_session(new)
            self._status(f"Load model refused: {problem}", Level.WARNING)
            self._show_condition_model(self._molecule_list.currentRow())
            return False
        self._model_sessions[cid] = new
        if old is not None:
            self._close_model_session(old)
            new.follow_release()  # that close can have released the lock
        if new.take_pending:
            self._lock_release_timer.start()
        if new.sha256 is not None:
            self._trusted_models.add(new.sha256)
        note = ""
        if writable:
            try:
                remember_model(new, self._curation_project)
            except Exception as exc:  # noqa: BLE001 - the model is in use; only the record failed
                note = f" The project does not record it: {exc}."
        order = self._resort_by_model(cid)
        if self._retrain_movie is not None:
            self._offer_retrain(self._retrain_movie)  # it can say that this file is not loaded
        self._status(f"Ranker: the model of condition {cid} is {new.path}. {order}{note}")
        self._show_condition_model(self._molecule_list.currentRow())
        return True

    # --- seed a condition's model from another condition (#644) -------------

    @property
    def seed_dialog(self) -> Any | None:
        """The open **Seed from another condition…** dialog, or ``None`` (#644)."""
        return self._seed_dialog

    def _close_seed_dialog(self) -> None:
        if self._seed_dialog is not None:
            dialog, self._seed_dialog = self._seed_dialog, None
            dialog.dialog.close()

    def _foreign_model(self, path: str | Path, cid: str) -> bool:
        """Show the drift advisory when **Load model…** chose another condition's model.

        Returns whether the file is of another condition than ``cid``: the load then does not
        go on, and the seed dialog shows instead, as **Seed from another condition…** shows it
        (#644). A file that cannot be read is left to the load, which says why.
        """
        from tether.services import RequestRefused
        from tether.services.ranking_seed import read_seed_source

        try:
            source = read_seed_source(path)
        except RequestRefused:
            return False
        if source.condition_id == cid:
            return False
        self._trusted_models.add(source.sha256)  # chosen with Load model…
        self._open_seed_dialog(source, cid)
        return True

    def _seed_model_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        """Ranker dock: pick the model of another condition to seed the selected condition."""
        from pyqtgraph.Qt import QtWidgets

        start = "" if self._project_path is None else str(self._project_path.parent)
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window,
            "Seed from another condition",
            start,
            "Tether model (*.tethermodel);;All files (*)",
        )
        if path:
            self.seed_from_file(path)

    def seed_from_file(self, path: str | Path) -> Any | None:
        """Show the drift advisory of a seed of the selected condition from ``path`` (#644).

        ``path`` is the model file of another condition that the curator chose: choosing it
        is the decision to trust that version (ADR-0035). The advisory is computed between
        the file's condition and the selected molecule's condition
        ([`seed_advisory`][tether.services.ranking_seed.seed_advisory]) and shown in a
        [`SeedDialog`][tether.gui.seed_dialog.SeedDialog]; its **Seed** calls
        [`apply_seed`][]. A file of the selected condition is loaded as **Load model…** loads
        it. Returns the dialog, or ``None`` with a status message when the seed is not
        available or the file cannot be read.
        """
        from tether.gui.messages import Level
        from tether.services import RequestRefused
        from tether.services.ranking_seed import read_seed_source

        cid = self._condition_of_row(self._molecule_list.currentRow())
        reason = self._model_actions(self._model_sessions.get(cid))["seed"]
        if cid is None or reason is not None:
            self._status(f"Seed unavailable: {reason}", Level.WARNING)
            return None
        try:
            source = read_seed_source(path)
        except RequestRefused as exc:
            self._status(f"Seed refused: {exc}", Level.WARNING)
            return None
        if source.condition_id == cid:
            self.load_model_file(path)
            return None
        self._trusted_models.add(source.sha256)
        return self._open_seed_dialog(source, cid)

    def _open_seed_dialog(self, source: Any, cid: str) -> Any | None:
        from tether.gui.seed_dialog import SeedDialog
        from tether.services.ranking_seed import seed_advisory

        if self._project_path is None:
            return None
        advisory = seed_advisory(source.model, self._project_path, cid)
        self._close_seed_dialog()
        dialog = SeedDialog(source, advisory, parent=self._window)
        self._seed_dialog = dialog

        def accepted() -> None:
            self._seed_dialog = None
            self.apply_seed(dialog)

        def rejected() -> None:
            if self._seed_dialog is dialog:
                self._seed_dialog = None
            self._status(f"Ranker: seed of condition {cid} cancelled; nothing was written")

        dialog.dialog.accepted.connect(accepted)
        dialog.dialog.rejected.connect(rejected)
        dialog.dialog.open()
        verdict = (
            "the drift check flagged it"
            if advisory.report is not None and advisory.report.drifted
            else "the drift check could not run"
            if advisory.report is None
            else "the drift check found no drift"
        )
        if advisory.needs_values:  # the advisory names Compute now, so the dock shows it
            self._show_feature_gap(self._project_path, True)
        self._messages.post(
            f"Ranker: seed of condition {cid} from condition {source.condition_id}: {verdict}",
            details=() if advisory.detail is None else (advisory.detail,),
        )
        return dialog

    def apply_seed(self, dialog: Any) -> bool:
        """Write the seed of ``dialog`` and fit the condition's model on it (#644, PRD §7.5).

        A flagged seed is written only with the dialog's override, and the model records it.
        The seed labels go to ``/labels`` under the session's lock
        ([`write_seed_held`][tether.services.ranking_seed.write_seed_held]); then the
        condition's model is fitted on the ranker's worker, as **Retrain model** fits it, and
        saved with the seed's record. Refused, with a status message: a read-only project,
        idealization running, a flagged seed with no override, nothing to seed, or a model
        whose lock another session holds
        ([`seed_model_lock`][tether.services.ranking_seed.seed_model_lock]). A refused seed
        writes no label. When the feature values are the cause, the dock offers **Compute now**
        (#2403). Returns whether the fit started.
        """
        from tether.gui.messages import Level
        from tether.services import CommandFailed, RequestRefused
        from tether.services.ranking import fit_retrain, read_retrain
        from tether.services.ranking_seed import (
            SeedValuesRefused,
            seed_model_lock,
            write_seed_held,
        )

        verb = "Seed"
        advisory = dialog.advisory
        cid = advisory.target_condition
        session = self._model_sessions.get(cid)
        reason = (
            "the project has no such condition" if session is None else None
        ) or self._model_actions(session)["seed"]
        if reason is not None:
            self._status(f"{verb} unavailable: {reason}", Level.WARNING)
            return False
        writable = self._writable_project(verb)
        if writable is None:
            return False
        project, nonce = writable
        try:
            with seed_model_lock(session):  # before the labels: the fit needs it (#1994)
                self._guard_session_write(project, nonce)
                written = write_seed_held(
                    project,
                    dialog.source,
                    cid,
                    advisory,
                    override=dialog.override,
                    **({} if self._curator_name is None else {"by": self._curator_name}),
                )
        except RequestRefused as exc:
            details = ()
            if isinstance(exc, SeedValuesRefused):
                self._show_feature_gap(project.path, True)
                details = (exc.detail,)
            self._messages.post(f"{verb} refused: {exc}", Level.WARNING, details=details)
            self._show_condition_model(self._molecule_list.currentRow())
            return False
        except CommandFailed as exc:
            self._status(f"{verb} failed: {exc}", Level.WARNING)
            return False
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive; a lost lock refuses
            self._status(f"{verb} failed: {exc}", Level.WARNING)
            return False
        if self._project_path is not None:
            self._read_prior_keys(self._project_path)
        done = (
            f"{written.n_labels} seed labels of condition {cid} written ({written.n_accept} "
            f"accept, {written.n_reject} reject) at weight {written.weight:.4g}"
        )
        read = read_retrain(session, project, video_id=None)
        if read.reason is not None:
            if read.needs_values:
                self._show_feature_gap(project.path, True)
            text = f"{done}, and the model was not fitted: {read.reason}"
            self._seed_unfitted(text, read.detail)
            return False
        started = self._rank_tasks.start(
            fit_retrain,
            read,
            context=("seed", self._presort_token, cid, read.project_nonce),
            label="Fitting the seeded model",
            on_finished=self._on_retrain_finished,
            cancellable=True,
            reports_progress=True,
        )
        if started is None:
            self._seed_unfitted(f"{done}, and the model was not fitted: the ranker is busy")
            return False
        text = f"{done}. Fitting the model of condition {cid} on them."
        if self._ranker_panel is not None:
            self._ranker_panel.set_offer(text)
        self._status(f"Ranker: {text}")
        self._show_condition_model(self._molecule_list.currentRow())
        return True

    def _seed_unfitted(self, text: str, detail: str | None = None) -> None:
        """Say that the seed labels are written and the model is not fitted yet (#644).

        The labels stay as provisional priors, and the project keeps the seed's record: the
        next **Retrain model** that finishes fits on them and records the seed (#1992).
        ``detail`` is the technical cause, for the log.
        """
        from tether.gui.messages import Level

        text += ". Retrain model fits on them when it can, and records the seed."
        if self._ranker_panel is not None:
            self._ranker_panel.set_offer(text)
        details = () if detail is None else (detail,)
        self._messages.post(f"Ranker: {text}", Level.WARNING, details=details)
        self._show_condition_model(self._molecule_list.currentRow())

    def _movie_name(self, movie_id: str) -> str:
        """The name of the project movie ``movie_id``; the id when the project has no such row."""
        names = {movie.movie_id: movie.name for movie in self._project_movies}
        return str(names.get(movie_id, movie_id))

    def _read_molecule_states(self, path: str | Path) -> tuple[MoleculeState, ...]:
        """Read the list state of every molecule; a failed read shows the rows without one."""
        try:
            return molecule_states(path)
        except Exception as exc:  # noqa: BLE001 - the list still opens, without its marks
            from tether.gui.messages import Level

            self._status(f"Molecule states unavailable: {exc}", Level.WARNING)
            return ()

    def _queue_states_refresh(self) -> None:
        """Read every row's state again once a burst of writes ends (#630).

        For the writes whose effect on a row's marks only a fresh read can tell: an
        analysis-window edit can make a fit stale, and a fit or a return leg changes
        many rows. It rides the readiness timer, so it runs between writes, not per key.
        """
        if self._project_path is not None:
            self._states_refresh_due = True
            self._readiness_refresh_timer.start()

    def _refresh_states_if_due(self) -> None:
        if not self._states_refresh_due or self._project_path is None:
            return
        self._states_refresh_due = False
        fresh = self._read_molecule_states(self._project_path)
        if fresh:
            self._molecule_view.replace_states(
                [
                    _own_row(fresh, self._store_row(i), t.molecule_key)
                    for i, t in enumerate(self._traces)
                ]
            )
            self._after_states_changed()
        # A return leg can bring a model, so the shown molecule's path is read again (#2132).
        self._show_stored_path(self._molecule_list.currentRow())

    def _after_states_changed(self) -> None:
        """Count again, move the selection off a row that the filter now hides, show its reason."""
        self._ensure_current_shown()
        self._molecule_view.sync_header(self._molecule_list.currentRow())
        self._show_reject_reason()
        self._show_tags()
        self._sync_similar_rows()
        # The seed weight of the model area follows the human labels (#644).
        self._show_condition_model(self._molecule_list.currentRow())

    def _on_molecule_filter_changed(self) -> None:
        """After a new filter: keep a shown selection, and say how many rows it shows."""
        self._ensure_current_shown()
        shown = sum(1 for row in range(len(self._traces)) if self._molecule_view.shown(row))
        self._molecule_view.sync_header(self._molecule_list.currentRow())
        self._status(f"Filter {self._molecule_view.filter_box.currentText()}: {shown} shown")

    def _ensure_current_shown(self) -> None:
        """Move the selection to the next shown row, else the previous, when it is hidden.

        When the filter shows no row, nothing stays selected, so no key acts on a
        molecule the list does not show.
        """
        row = self._molecule_list.currentRow()
        if row < 0 or self._molecule_view.shown(row):
            return
        target = self._molecule_view.shown_from(row, 1)
        if target is None:
            target = self._molecule_view.shown_from(row, -1)
        if target is None:
            self._molecule_list.setCurrentRow(-1)
            self._current_index = -1
            self._trace_dock.clear()
            return
        self._molecule_list.setCurrentRow(target)

    def select_next_undecided(self) -> int | None:
        """Select the next undecided molecule in list order; return its row (#630).

        A navigation action: the list order never changes (§7.5). After the last row the
        search goes on from the top. The status says when no undecided molecule is left,
        or when the filter hides the ones that are.
        """
        row, wrapped = self._molecule_view.next_undecided(self._molecule_list.currentRow())
        if row is None:
            hidden = sum(
                1
                for i, state in enumerate(self._molecule_view.states)
                if state is not None
                and state.curation == UNDECIDED
                and not self._molecule_view.shown(i)
            )
            if hidden:
                self._status(f"No undecided molecule is shown; the filter hides {hidden}")
            else:
                self._status("No undecided molecule is left")
            return None
        self._molecule_list.setCurrentRow(row)
        if wrapped:
            self._status(f"{self.status_message} (from the top of the list)")
        return row

    # --- the molecule table: its order, Go to molecule, its columns (#1928) -------------

    def _ranker_order_unavailable(self) -> str | None:
        """Why **Ranker order** is off: no column sorts the table, so it shows that order."""
        if self._molecule_view.sort_key is not None:
            return None
        return "Not available: the list already shows its stored order (no column sorts it)."

    def _on_molecule_order_changed(self) -> None:
        """After a column sort or **Ranker order**: say which order Next and Previous follow."""
        self._ranker_order_gate.recheck()
        view = self._molecule_view
        self._status(f"Molecule list {view.order_text()}; Next and Previous follow this order")

    def go_to_molecule(self, text: str) -> int | None:
        """Select the molecule that **Go to molecule** names: a number, a name or an id (#1928).

        An id is the ``molecule_id`` or the ``molecule_key`` of the exported table (#1979).
        Returns its list row. A molecule the filter hides is shown by showing all molecules
        first, as a selection from outside the list is. The status says when none matches.
        """
        from tether.gui.messages import Level

        text = text.strip()
        if not self._traces:
            self._status("Go to molecule: no molecules are listed", Level.WARNING)
            return None
        row = self._molecule_view.find_row(text)
        if row is None:
            try:
                row = self._row_of_id(text)
            except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
                self._status(f"Go to molecule failed: {exc}")
                return None
        if row is None:
            self._status(f"Go to molecule: no molecule has the name or id {text!r}", Level.WARNING)
            return None
        self._select_shown(row)
        self._molecule_list.setFocus()
        return row

    def _row_of_id(self, text: str) -> int | None:
        """The list row of the ``molecule_key`` or ``molecule_id`` ``text``, whatever its case.

        A key can name several rows (§7.10); the first in the order shown is taken. The list
        holds no ``molecule_id``, so a whole one is looked up in the project.
        """
        wanted = text.casefold()
        for row in self._molecule_view.shown_order():
            if (self._traces[row].molecule_key or "").casefold() == wanted:
                return row
        if self._project_path is None or not _MOLECULE_ID.fullmatch(wanted):
            return None
        keys = {trace.molecule_key for trace in self._traces if trace.molecule_key}
        for stored in stored_rows(self._project_path, keys):
            if stored.molecule_id == wanted:
                row = self._list_row(stored.row)
                return None if row < 0 else row
        return None

    def open_molecule(self, molecule_id: str) -> Any:
        """Show the molecule ``molecule_id`` in Curate and correct (#662).

        Return the trace dock that shows it, or ``None``, with nothing changed, when no list
        row is that molecule.
        """
        row = self._row_of_id(molecule_id)
        if row is None:
            return None
        self.set_section(CURATE_SECTION)
        self._select_shown(row)
        return self._trace_dock

    def _remember_molecule_columns(self, shown: tuple[str, ...], widths: dict[str, int]) -> None:
        """Keep the molecule table's shown columns and widths for the next launch."""
        self._remember(
            lambda: preferences.record_molecule_columns(shown, widths, self._preferences_file)
        )

    # --- "find traces like these" (#641) -----------------------------------------------

    @property
    def similar_panel(self) -> Any | None:
        """The [`SimilarPanel`][tether.gui.similar_panel.SimilarPanel], once a search ran."""
        return self._similar_panel

    @property
    def similar_result(self) -> Any:
        """The [`SimilarTraces`][tether.services.ranking.SimilarTraces] shown, or ``None``."""
        return self._similar

    def find_similar(self, scope: str | None = None) -> Any:
        """List the molecules most like the selected one (**Find similar**, key ``F``).

        PRD §7.5 "find traces like these". The ranking is that of
        [`similar_traces`][tether.services.ranking.similar_traces] for the selected
        molecule: the molecules of its movie (``scope`` ``"movie"``, the default) or of its
        condition in this project (``"condition"``), the nearest first. The Similar traces
        dock shows them, each with its distance, its curation state and its category.

        The result is a list of its own. The curation list keeps its order and its rows;
        **Back to the list**, and closing the search, select the molecule the curator left
        again. ``scope`` ``None`` keeps the scope of the search the dock shows. Returns the
        result, or ``None`` with a status message when no project molecule is selected.
        """
        verb = "Find similar"
        path = self._project_path
        row = self._molecule_list.currentRow()
        trace = self._traces[row] if 0 <= row < len(self._traces) else None
        if path is None or trace is None or trace.molecule_key is None:
            self._status(f"{verb} unavailable: select a molecule of an open project first")
            return None
        if scope is None:
            scope = self._similar.scope if self._similar is not None else "movie"
        store_row = self._store_row(row)
        if not self._similar_away:
            # A search from the list keeps this place; one from a result keeps the first.
            self._similar_return = (store_row, self._molecule_view.filter_key)
        # The list names an unnamed trace by its /molecules row (_apply_list_order).
        return self._run_similar(path, store_row, scope, self._row_name(store_row, trace))

    def _run_similar(self, path: Path, store_row: int, scope: str, name: str) -> Any:
        """Rank the molecules like ``store_row``'s in ``scope`` and show them in the dock."""
        from pyqtgraph.Qt import QtCore, QtWidgets

        from tether.gui.messages import Level, Place, RefusalMessage, show_refusal
        from tether.services.ranking import similar_traces

        verb = "Find similar"
        self._status(f"{verb}: ranking the molecules like {name}…")
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            result = similar_traces(path, store_row, scope=scope)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            if self._similar is not None and self._similar_panel is not None:
                # The old result stays, so the scope box names its scope again (#1898).
                self._similar_panel.show_scope(self._similar.scope)
            self._status(f"{verb} failed: {exc}")
            return None
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self._similar = result
        reason = self._show_similar(name)
        if isinstance(reason, RefusalMessage):
            show_refusal(reason, Place.BANNER, self._window, level=Level.INFO, source=verb)
        elif reason is not None:
            self._status(f"{verb}: no result: {reason}")
        else:
            where = "its movie" if scope == "movie" else "its condition"
            self._status(
                f"{verb}: {len(result.results)} molecule(s) like {name} in {where}, "
                "the nearest first"
            )
        return result

    def _ensure_similar_dock(self) -> None:
        """Build the Similar traces dock of Curate and correct, at the right, the first time."""
        if self._similar_panel is not None:
            return
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.similar_panel import SimilarPanel

        self._similar_panel = SimilarPanel(
            open_result=self.open_similar,
            change_scope=lambda scope: self._rerun_similar(scope),
            assign=self.assign_similar_category,
            back=self.back_to_list,
            close=self.close_similar,
            compute=lambda: self.compute_feature_values(),
        )
        self._similar_dock = self._attach_section_dock(
            CURATE_SECTION, "Similar traces", self._similar_panel.widget, DockArea.RIGHT
        )
        # The dock closes with its own Close button, which also gives the list its place
        # back; a title-bar close would skip that.
        features = QtWidgets.QDockWidget.DockWidgetFeature
        self._similar_dock.setFeatures(features.DockWidgetMovable | features.DockWidgetFloatable)
        # Floated, the dock is its own window; the curation keys still act there.
        self._event_filter.add_scope_widget(self._similar_dock)
        self._sync_compute_now()

    def _rerun_similar(self, scope: str) -> None:
        """Search again from the same molecule, in ``scope`` (the dock's scope box).

        The list's selection and the place **Back to the list** gives back do not change.
        """
        result = self._similar
        path = self._project_path
        if result is None or path is None or scope == result.scope:
            return
        name, _state, _category = self._similar_cells(result.row)
        self._run_similar(path, result.row, scope, name)

    def _similar_cells(self, store_row: int) -> tuple[str, str, str]:
        """The name, the state and the category the list shows for ``store_row``."""
        from tether.gui.molecule_list import STATE_TEXT

        list_row = self._list_row(store_row)
        if list_row < 0:
            return f"mol-{store_row}", "not in the list", ""
        state = self._molecule_view.state(list_row)
        name = self._row_name(store_row, self._traces[list_row])
        if state is None:
            return name, "", ""
        return name, STATE_TEXT[state.curation], state.category

    def _show_similar(self, name: str) -> Any:
        """Show ``self._similar`` in the Similar traces dock, and show the dock.

        Returns why there is no result, else ``None``. For a project whose molecules lack
        feature values that is a [`RefusalMessage`][tether.gui.messages.RefusalMessage], and
        the dock offers **Compute now** (#1967, #1924).
        """
        from tether.gui.ranker_panel import values_refusal
        from tether.gui.similar_panel import distance_text, header_text, no_search_text

        result = self._similar
        refusal = None
        if result.reason is not None and self._project_path is not None:
            gap = self._feature_gap_text(self._project_path, result.needs_values)
            if gap is not None:
                read_only = self._curation_read_only_reason is not None
                refusal = values_refusal(
                    no_search_text(name), gap, result.detail, read_only=read_only
                )
        self._ensure_similar_dock()
        assert self._similar_panel is not None and self._similar_dock is not None
        rows = []
        for hit in result.results:
            cell_name, state, category = self._similar_cells(hit.row)
            rows.append((cell_name, distance_text(hit.distance), state, category))
        header = header_text(
            name,
            result.scope,
            count=len(result.results),
            features=result.features,
            constant_features=result.constant_features,
            n_unsearchable=result.n_unsearchable,
            reason=result.reason,
        )
        self._similar_panel.show_result(
            header if refusal is None else refusal.text,
            result.scope,
            rows,
            self._similar_categories(result.row),
            empty=result.reason is not None,
            offer_compute=refusal is not None,
        )
        self._similar_dock.setVisible(True)
        self._similar_dock.raise_()
        return result.reason if refusal is None else refusal

    def _similar_categories(self, store_row: int) -> list[str]:
        """The category list of the condition of ``store_row``'s molecule, or ``[]``."""
        from tether.services.curation import category_names

        path = self._project_path
        list_row = self._list_row(store_row)
        if path is None or list_row < 0:
            return []
        key = self._traces[list_row].molecule_key
        if key is None:
            return []
        try:
            condition_id = stored_molecule(path, key, row=store_row).condition_id
            return list(category_names(path, condition_id)) if condition_id else []
        except Exception:  # noqa: BLE001 - no list read, so no category is offered
            return []

    def _similar_key(self, store_row: int) -> str:
        """The ``molecule_key`` of ``store_row``, from the list (the search reads no key)."""
        list_row = self._list_row(store_row)
        key = self._traces[list_row].molecule_key if list_row >= 0 else None
        if key is None:
            raise KeyError(f"/molecules row {store_row} is not in the list")
        return key

    def open_similar(self, index: int) -> bool:
        """Show the trace of result ``index`` in the list; the curation keys then act on it.

        The list keeps its order. When its filter hides the molecule, it shows all
        molecules first, and **Back to the list** sets the filter back.
        """
        result = self._similar
        if result is None or not 0 <= index < len(result.results):
            return False
        hit = result.results[index]
        list_row = self._list_row(hit.row)
        if list_row < 0:
            self._status(f"Find similar: {hit.molecule_key} is not in the list")
            return False
        self._similar_away = True
        self._select_shown(list_row)
        return True

    def back_to_list(self) -> bool:
        """Select the molecule the curator left for the search again, with its filter (#641).

        Returns whether that place was given back. The result stays in the dock.
        """
        saved = self._similar_return
        self._similar_away = False
        if saved is None:
            return False
        store_row, filter_key = saved
        if filter_key != self._molecule_view.filter_key:
            self._molecule_view.set_filter(filter_key)
        list_row = self._list_row(store_row)
        if list_row < 0:
            return False
        if self._molecule_view.shown(list_row):
            self._molecule_list.setCurrentRow(list_row)
        else:
            self._select_shown(list_row)
        self._status(f"Back to the list: {self.status_message}")
        return True

    def _sync_similar_rows(self) -> None:
        """Show each result's state and category as the list shows them (no file read)."""
        result, panel = self._similar, self._similar_panel
        if result is None or panel is None:
            return
        for i, hit in enumerate(result.results):
            _name, state, category = self._similar_cells(hit.row)
            panel.update_row(i, state, category)

    def _sync_similar_categories(self) -> None:
        """Offer the stored list of the searched molecule's condition in the dock (#1893)."""
        if self._similar is not None and self._similar_panel is not None:
            self._similar_panel.update_categories(self._similar_categories(self._similar.row))

    def close_similar(self) -> None:
        """Close the search: the list gets the place the curator left back (#641)."""
        if self._similar_away:
            self.back_to_list()
        if self._similar_dock is not None:
            self._similar_dock.setVisible(False)
        self._forget_similar()

    def _forget_similar(self) -> None:
        """Forget the search: its rows belong to the list it was made on."""
        self._similar = None
        self._similar_return = None
        self._similar_away = False
        if self._similar_panel is not None:
            self._similar_panel.show_result("", "movie", [], [])

    def assign_similar_category(
        self, name: str, indices: Sequence[int] | None = None, *, confirm: bool = True
    ) -> int:
        """Store category ``name`` for each of the results ``indices`` (#641).

        ``indices`` ``None`` takes the results the dock selects. With ``confirm`` the
        curator is asked first, in a question that states the count. Each molecule gets
        its own write, so its own row in ``/settings/molecule_audit``, and its own step on
        the undo list. Every result is of the reference's condition, so ``name`` comes
        from that condition's list. Bulk accept and bulk reject are not offered here.
        Returns how many molecules were set.

        The first write that fails stops the rest. The status then names its molecule and
        gives the category that is stored for it, which the list and the dock show too. The
        status also names each molecule that was set, or can have been set, but has no undo
        step: its state before or after the write could not be read, or its write failed
        part way (#1898).
        """
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.messages import Level

        verb = "Category assignment"
        result = self._similar
        panel = self._similar_panel
        if result is None or panel is None:
            self._status(f"{verb} unavailable: no search is open")
            return 0
        chosen = panel.selected() if indices is None else sorted(set(indices))
        hits = [result.results[i] for i in chosen if 0 <= i < len(result.results)]
        if not hits:
            self._status(f"{verb} unavailable: select one or more results first")
            return 0
        if name not in self._similar_categories(result.row):
            self._status(f"{verb} unavailable: {name} is not in the condition's list")
            return 0
        path = self._project_path
        assert path is not None  # a search needs an open project
        try:
            keys = {h.molecule_key for h in hits} | {self._similar_key(result.row)}
            by_row = {m.row: m for m in stored_rows(path, keys)}
            own = by_row[result.row].condition_id
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._status(f"{verb} failed: {exc}")
            return 0
        other = [
            h
            for h in hits
            if h.row not in by_row or by_row[h.row].condition_id != own or self._list_row(h.row) < 0
        ]
        if other:
            # The category list is the reference's condition's: refuse it all, write nothing.
            self._status(
                f"{verb} unavailable: {len(other)} of the selected molecules are not in the "
                "list or not of the condition of the searched molecule"
            )
            return 0
        writable = self._writable_project(verb)
        if writable is None:
            return 0
        count = len(hits)
        noun = "molecule" if count == 1 else "molecules"
        if confirm:
            buttons = QtWidgets.QMessageBox.StandardButton
            answer = QtWidgets.QMessageBox.question(
                self._window,
                "Assign category",
                f"Assign category {name} to {count} {noun}?",
                buttons.Yes | buttons.No,
                buttons.No,
            )
            if answer != buttons.Yes:
                self._status(f"{verb} cancelled")
                return 0
        project, nonce = writable
        done = 0
        no_undo: list[str] = []
        failure = ""
        for hit in hits:
            key = hit.molecule_key
            list_row = self._list_row(hit.row)
            target = self._row_name(hit.row, self._traces[list_row])

            def read(key: str = key) -> tuple[tuple[str, str], ...]:
                return _category_state(stored_rows(project.path, (key,)))

            before = _read_or_none(read)
            try:
                self._guard_session_write(project, nonce)
                project.set_category(key, name, **self._labeler_kwargs())
            except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
                self._keep_history_if_unchanged(key, before, read)
                # The write can have stored the category before it failed: show what is stored.
                rows = _read_or_none(lambda key=key: stored_rows(project.path, (key,))) or ()
                for stored in rows:
                    self._molecule_view.update_rows(
                        [self._list_row(stored.row)], category=stored.category
                    )
                # Rows can share a key (the same file extracted twice), and the write can
                # have reached only some of them.
                now = list(dict.fromkeys(m.category for m in rows))
                if not rows:
                    self._queue_states_refresh()
                    is_now = f"The stored category of {target} cannot be read"
                elif len(now) > 1:
                    listed = ", ".join(category or "none" for category in now)
                    is_now = f"Its {len(rows)} stored rows have different categories ({listed})"
                else:
                    is_now = f"Its stored category is {now[0]}" if now[0] else "It has no category"
                if not rows or (name in now and before != _category_state(rows)):
                    no_undo.append(target)
                cause = str(exc).rstrip(".")
                failure = (
                    f"{verb} stopped at {target}, after {done} of {count} {noun}. {is_now}. "
                    f"Cause: {cause}"
                )
                break
            done += 1
            after = _read_or_none(read)
            if before is None or after is None:
                no_undo.append(target)
            self._record_undo(
                CATEGORY, key, list_row, f"category {name} of {target}", before, after=after
            )
            self._molecule_view.update_rows(self._molecule_view.rows_of_key(key), category=name)
        if done or failure:
            self._after_states_changed()
        text = failure or f"Category {name} set for {count} {noun}"
        level = Level.ERROR if failure else None
        if no_undo:
            text += f". Edit > Undo cannot take the category back for {', '.join(no_undo)}"
            level = level or Level.WARNING
        self._status(text, level)
        return done

    def _on_list_row_changed(self, row: int) -> None:
        self._molecule_view.sync_header(row)
        # The frame link still names the previous molecule: drop it before the dock shows
        # the new trace and the jump below switches movies, so a frame the panel tells on
        # the way is not mapped onto the new trace with the old one's length. With no row
        # selected (a filter that shows none, #630) it stays dropped: the dock is empty.
        if self._frame_link is not None:
            self._frame_link.clear_target()
        if 0 <= row < len(self._traces):
            self._at_movie(self._traces[row].movie_id)
        self._show_ranker_row(row)
        if 0 <= row < len(self._traces):
            self._current_index = row
            trace = self._traces[row]
            self._trace_dock.set_trace(trace)
            no_path = self._show_stored_path(row)
            self._show_reject_reason()
            self._show_tags()
            # Navigation (via the ←/→/↑/↓ keys or a click) shows which molecule is
            # active — so the live smoke sees NEXT/PREV firing, not just accept.
            # In a column sort the place is the row's place in the table, and the order is
            # named (#1928).
            name = self._row_name(self._store_row(row), trace)
            place = self._molecule_view.position_text(row, name)
            # A molecule no stored fit holds shows no idealized path: say why (#2132).
            shown = self._trace_dock.idealization_shown
            self._status(f"{place}; {no_path}" if no_path and shown else place)
            # Refresh the overlap view last, so a seam failure surfaces (overwriting
            # the navigation status) rather than being clobbered by it; a successful
            # refresh sets no status, leaving the molecule message in place.
            self._refresh_overlap(trace)
            # An open cheat-sheet names the categories of this molecule's condition (#633).
            if self._cheatsheet.dialog.isVisible():
                self._cheatsheet.refresh()
            # Trace → movie (#357): a list selection shows the molecule's own movie,
            # centred on its donor spot. A selection made by clicking that spot leaves
            # the camera where the user clicked. A failure is reported; success sets no
            # status, so the molecule message stays.
            if not self._selecting_from_movie:
                self._focus_movie(row)
            # Synchronized scrubbing (#366): link the cursor to this molecule's movie. A
            # list selection shows the cursor frame in the movie; a click on a spot keeps
            # the frame the user was looking at, and moves the cursor there.
            self._retarget_frame_link(row, lead="movie" if self._selecting_from_movie else "trace")

    @property
    def overlap_dock(self) -> Any | None:
        """The static overlap-view dock, or ``None`` until first shown."""
        return self._overlap_dock

    def _refresh_overlap(self, trace: TraceView) -> None:
        """Update the overlap view for the selected molecule (§7.3, no-op when unwired).

        Runs the injected ``overlap`` seam ([`make_store_overlap`][] computes the
        per-molecule neighbour report + patch once), building the dock lazily on the
        first selection that resolves. A molecule with no ``molecule_key`` (the
        synthetic/no-project shell) or a seam failure surfaces as a status message
        and leaves the last view in place — never a crash out of a selection change.
        """
        if self._overlap_seam is None or trace.molecule_key is None:
            return
        try:
            info = self._overlap_seam(trace.molecule_key)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Overlap view failed: {exc}")
            return
        if info is not None:
            # The seam names the molecule by its key; the dock shows the list's name (#1934).
            info = dataclasses.replace(
                info, name=self.molecule_name(trace.molecule_key, self._current_index)
            )
        dock = self._overlap_dock
        newly_built = dock is None
        if newly_built:
            from tether.gui.overlap_dock import OverlapDock

            dock = OverlapDock()
        try:
            dock.set_molecule(info)
        except Exception as exc:  # noqa: BLE001 - a malformed payload must not crash
            # A seam that resolves but returns a shape-invalid
            # patch surfaces as a status message, never an uncaught exception out of
            # a selection change. A dock that fails its very first draw is discarded
            # so no blank dock is ever attached; an already-shown dock is kept.
            self._status(f"Overlap view failed: {exc}")
            if newly_built:
                dock.close()
            return
        if newly_built:
            self._overlap_dock = dock
            self._attach_overlap_dock()

    def _attach_overlap_dock(self) -> None:
        """Dock the (lazily-built) overlap view at the right, in Curate and correct."""
        self._overlap_dock_widget = self._attach_section_dock(
            CURATE_SECTION, "Overlap", self._overlap_dock.widget, DockArea.RIGHT
        )

    # --- the embedded napari movie panel (#356, PRD §7.3) -----------------------

    def _wire_movies(
        self, movies: Any, kept: dict[str, tuple[tuple[Any, ...] | None, Any]] | None = None
    ) -> str | None:
        """Fill the movie switcher from ``movies`` and show the openable ones in a movie panel.

        ``movies`` is the project's [`ProjectMovies`][tether.services.movies.ProjectMovies]:
        its rows, in ``/movies`` order, and the aperture radius. An analysis-only project
        passes none, which leaves the switcher empty and disabled and builds no panel. Each
        movie whose file opens is added to one
        [`NapariMoviePanel`][tether.gui.movie_panel.NapariMoviePanel] with a
        [`MovieOverlay`][tether.gui.movie_panel.MovieOverlay] of its own molecules at that
        radius (the stored extraction ``disk_radius``, or the documented default when the
        project stores none). The panel's Qt window becomes a dock of Curate and correct.

        Returns a note for the open's status message when a recorded movie file cannot be
        shown, or the panel cannot be built here, else ``None``. With no panel and every file
        there, the note is the panel's reason alone, without a count. A movie whose ``uri`` is
        empty records no file, so it is listed (disabled) without a note. A movie whose
        spots cannot be placed (no channel geometry recorded) is shown without spots, and
        its switcher entry says so.

        ``kept`` holds readers of a panel that was just taken down, by ``movie_id``
        (``_rewire_movies``): a movie opened from the same place is shown from its kept
        reader instead of being opened again (#1563). The caller closes those not used.
        """
        from pyqtgraph.Qt import QtCore

        if kept is None:  # a project was opened, not its panel built again (#2197)
            self._movie_refusals_said.clear()
        self._project_movies = list(movies.movies)
        self._movie_aperture_radius = float(movies.aperture_radius)
        switcher = self._movie_switcher
        switcher.blockSignals(True)
        try:
            switcher.clear()
            for row, movie in enumerate(self._project_movies):
                why = movie.unavailable or movie.no_spots
                label = f"{movie.name} ({why})" if why else movie.name
                switcher.addItem(label, movie.movie_id)
                tooltip = str(movie.path) if movie.path is not None else movie.unavailable
                switcher.setItemData(row, tooltip, QtCore.Qt.ItemDataRole.ToolTipRole)
                if not movie.available:
                    self._disable_movie_row(row)
        finally:
            switcher.blockSignals(False)
        self._movie_gate.recheck()

        recorded = [m for m in self._project_movies if m.path is not None]
        not_shown = [m for m in recorded if not m.available]
        openable = [row for row, m in enumerate(self._project_movies) if m.available]
        notes: list[str] = []
        if openable:
            reason = _movie_panel_unavailable()
            panel = None
            if reason is None:
                try:
                    panel = _new_movie_panel()
                except Exception as exc:  # noqa: BLE001 - no movie panel is not a failed open
                    reason = str(exc) or type(exc).__name__
            if panel is None:
                note = f"movie panel unavailable: {reason}"
                notes.append(note)
                # A row that cannot show its movie is not offered as if it could.
                for row in openable:
                    switcher.setItemData(row, note, QtCore.Qt.ItemDataRole.ToolTipRole)
                    self._disable_movie_row(row)
                if not_shown:  # a count covers every movie without a panel (#2382)
                    not_shown += [self._project_movies[row] for row in openable]
            else:
                not_shown += self._add_movies(panel, openable, movies.aperture_radius, kept)
                self._attach_movie_panel(panel)
        if not_shown:
            notes.insert(0, f"{len(not_shown)} of {len(recorded)} movie(s) not shown")
        return "; ".join(notes) or None

    def _add_movies(
        self,
        panel: Any,
        rows: list[int],
        radius: float,
        kept: dict[str, tuple[tuple[Any, ...] | None, Any]] | None = None,
    ) -> list[Any]:
        """Open the movie of each switcher row in ``rows`` into ``panel``; return the failures.

        A movie that does not open (a file the reader refuses) or that the panel cannot
        prepare (its first frame cannot be displayed) is disabled in the switcher, its reader
        is closed, and the others are still shown. The label says which of the two it is, and
        the tooltip and one line of the Messages dock give the reason (#2197). A movie tried
        again that fails for the same reason adds no second line. Such a movie is
        remembered as failed, so the next ``refresh_movies`` tries it again (#1563). A
        movie with a reader in ``kept`` opened from the same place, the same file still at
        its path (#1656), takes that reader, which is removed from ``kept``.
        """
        import textwrap

        from pyqtgraph.Qt import QtCore

        from tether.gui.messages import Level
        from tether.gui.movie_panel import MovieOverlay
        from tether.services.movies import open_project_movie

        failed: list[Any] = []
        for row in rows:
            movie = self._project_movies[row]
            reader = None
            # Read before the open: a file replaced between the two leaves the reader with a
            # place that is no longer the path's, so the next rebuild opens it again.
            place = _movie_place(movie)
            try:
                if (
                    place is not None
                    and kept is not None
                    and movie.movie_id in kept
                    and kept[movie.movie_id][0] == place
                ):
                    reader = kept.pop(movie.movie_id)[1]
                else:
                    reader = open_project_movie(movie)
                # A movie whose spots cannot be placed on the frame is shown without any.
                overlay = (
                    None
                    if movie.no_spots
                    else MovieOverlay(
                        donor_xy=movie.donor_xy,
                        acceptor_xy=movie.acceptor_xy,
                        aperture_radius=radius,
                    )
                )
                index = panel.add_movie(reader, overlay=overlay, name=movie.movie_id)
            except Exception as exc:  # noqa: BLE001 - one unshowable movie must not fail the open
                reason = _movie_refusal(movie, reader, exc)
                label = "cannot be opened" if reader is None else "cannot be shown"
                if reader is not None:
                    with suppress(Exception):
                        reader.close()
                failed.append(movie)
                self._movie_open_failed.add(movie.movie_id)
                self._movie_switcher.setItemText(row, f"{movie.name} ({label})")
                # Qt does not wrap a plain tooltip, and a reader's reason can be long.
                tooltip = f"{textwrap.fill(reason, 100)}\n{movie.path}"
                self._movie_switcher.setItemData(row, tooltip, QtCore.Qt.ItemDataRole.ToolTipRole)
                self._disable_movie_row(row)
                line = f"Movie {movie.name} not shown: {reason}"
                said = (self._project_path, movie.movie_id, line)
                if said not in self._movie_refusals_said:
                    self._movie_refusals_said.add(said)
                    self._status(line, Level.WARNING)
                    self._messages.log(
                        f"Movie {movie.name}: {type(exc).__name__}: {exc}", Level.WARNING
                    )
                continue
            self._movie_readers.append(reader)
            self._movie_reader_of[movie.movie_id] = (place, reader)
            self._movie_rows[row] = index
        return failed

    def _attach_movie_panel(self, panel: Any) -> None:
        """Dock ``panel``'s Qt window in Curate and correct and select its active movie.

        napari's own menu bar is hidden: inside the Tether window its actions would carry
        shortcuts (``Ctrl+W``, ``Ctrl+Q``) that collide with the File menu's, and a hidden
        menu bar's actions do not fire. The panel hides napari's layer list, layer controls,
        console and hints itself, and shows its own contrast and fit-to-view bar (#1949). It
        is at the window's detail level, and follows a change of it.
        """
        if not self._movie_rows:
            panel.close()
            return
        self._movie_panel = panel
        self._level_movie_panel(self._detail.level)
        window = panel.qt_window
        window.menuBar().hide()
        self._movie_dock_widget = self._attach_section_dock(
            CURATE_SECTION, "Movie", window, DockArea.RIGHT
        )
        # Floated, the dock is its own window; the curation keys still act there.
        self._event_filter.add_scope_widget(self._movie_dock_widget)
        # Select the row of the movie the panel shows, so the switcher names that movie.
        active = [row for row, index in self._movie_rows.items() if index == panel.active_index]
        first_row = active[0] if active else min(self._movie_rows, key=self._movie_rows.__getitem__)
        self._movie_switcher.blockSignals(True)
        self._movie_switcher.setCurrentIndex(first_row)
        self._movie_switcher.blockSignals(False)

    def _level_movie_panel(self, level: str) -> None:
        """Put the Curate movie viewer, if one is shown, at detail ``level`` (#1949)."""
        set_expert = getattr(self._movie_panel, "set_expert", None)
        if set_expert is not None:
            set_expert(level == "expert")

    def _disable_movie_row(self, row: int) -> None:
        """Make switcher row ``row`` unselectable (its movie cannot be shown)."""
        item = self._movie_switcher.model().item(row)
        if item is not None:
            item.setEnabled(False)

    def _on_movie_switched(self, row: int) -> None:
        """Show the movie of switcher row ``row`` in the movie panel (#356)."""
        panel = self._movie_panel
        index = self._movie_rows.get(row)
        if panel is None or index is None:
            return
        try:
            panel.set_active_movie(index)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Movie switch failed: {exc}")
            return
        self._status(f"Movie {self._project_movies[row].name}")

    # --- a movie that is missing or not on this disk (#638, PRD §5.4) -----------

    def _with_movie_locations(self, project_path: Path, movies: Any) -> Any:
        """Return ``movies`` with each one that cannot be shown moved to where it was found here.

        A movie is looked up by its recorded checksum: in this session's locations, then in
        the preferences file. Reads the project only; a lookup that fails keeps the movie as
        it is, so a bad lookup never fails an open.
        """
        from tether.services.movie_locations import (
            MovieLocation,
            apply_locations,
            expected_movie_sha256,
            guard_placeholders,
            locatable,
        )

        # A .vsi movie whose frame files are not on this disk is not opened (PRD §5.4). It is
        # marked before the lookup, so a verified local copy can take its place, and the
        # result is guarded again, since a remembered copy can be a placeholder too.
        movies = guard_placeholders(movies)
        found: dict[str, Any] = {}
        for movie in movies.movies:
            if not locatable(movie):
                continue
            try:
                sha256 = expected_movie_sha256(project_path, movie.movie_id)
            except Exception:  # noqa: BLE001 - an unreadable checksum finds nothing
                continue
            if not sha256:
                continue
            where = self._movie_locations.get(sha256)
            if where is None and self._preferences_file is not None:
                stored = preferences.movie_location(sha256, self._preferences_file)
                if stored is not None:
                    where = MovieLocation(*stored)
            if where is not None:
                found[movie.movie_id] = where
        return guard_placeholders(apply_locations(movies, found))

    def unavailable_movies(self) -> list[Any]:
        """The open project's movies whose file cannot be read here, in switcher order (#638).

        A movie held back for another reason (a movie pair, #1405) is not listed: locating
        its file would not make it showable.
        """
        from tether.services.movie_locations import locatable

        return [movie for movie in self._project_movies if locatable(movie)]

    def _movie_by_id(self, feature: str, movie_id: str) -> Any | None:
        for movie in self._project_movies:
            if movie.movie_id == movie_id:
                return movie
        self._unavailable(feature, f"the project has no movie {movie_id!r}")
        return None

    def locate_movie(self, movie_id: str, path: str | os.PathLike[str]) -> bool:
        """Show the project movie ``movie_id`` from the file at ``path``, if it is that movie.

        **Locate movie…** (#638). The file's checksum is read on a background worker and
        must be the one the project records
        ([`check_relocated`][tether.services.movie_locations.check_relocated]); another file
        is refused and nothing changes. The location is remembered for this
        computer, and the project file is not written. Returns whether the check started.
        """
        movie = self._movie_by_id("Locate movie", movie_id)
        if movie is None:
            return False
        from tether.gui.movie_locate import locate_one

        assert self._project_path is not None  # a movie implies an open project
        return self._start_movie_job(
            "Locate movie",
            f"Checking {Path(path).name}",
            locate_one,
            self._project_path,
            movie_id,
            Path(path),
        )

    def locate_movie_folder(self, folder: str | os.PathLike[str]) -> bool:
        """Find every movie that cannot be shown under ``folder``, in one step (#638).

        **Locate movie folder…**. Each movie is looked for by its file name and
        accepted only by its checksum; a cloud placeholder is never read. Returns whether
        the search started.
        """
        feature = "Locate movie folder"
        missing = self.unavailable_movies()
        if not missing:
            self._unavailable(feature, "every movie of this project is shown")
            return False
        from tether.gui.movie_locate import locate_folder

        assert self._project_path is not None
        return self._start_movie_job(
            feature,
            f"Looking for movies in {Path(folder).name}",
            locate_folder,
            self._project_path,
            missing,
            Path(folder),
        )

    def download_movie(self, movie_id: str) -> bool:
        """Download the movie ``movie_id``, which is not on this disk, then show it (#638).

        The explicit action of PRD §5.4: nothing else reads a cloud placeholder. The menu
        entry states the file size and asks first. Returns whether the download started.
        """
        feature = "Download and open movie"
        movie = self._movie_by_id(feature, movie_id)
        if movie is None:
            return False
        if movie.unavailable != "file not on this disk" or movie.path is None:
            self._unavailable(feature, f"{movie.name} is not a file waiting to be downloaded")
            return False
        from tether.gui.movie_locate import download

        return self._start_movie_job(feature, f"Downloading {movie.name}", download, movie.path)

    def _start_movie_job(self, feature: str, label: str, fn: Any, *args: Any) -> bool:
        if self._project_path is None:
            self._unavailable(feature, "no project is open")
            return False
        if self._movie_tasks.busy:
            self._unavailable(feature, "another movie is being located")
            return False
        self._status(f"{label}…")
        started = self._movie_tasks.start(
            fn,
            *args,
            context=(feature, self._project_path),
            label=label,
            on_finished=self._finish_movie_job,
            cancellable=True,
            reports_progress=True,
        )
        return started is not None

    def _stop_movie_job(self) -> None:
        """Stop a running locate or download: its reads end and its outcome is not applied."""
        self._movie_tasks.cancel()
        self._movie_tasks.abandon()

    def _finish_movie_job(self, outcome: Any) -> None:
        """Remember what a locate found, then show the movies again (`_show_found_movies`)."""
        from tether.gui.movie_locate import LocateResult
        from tether.gui.tasks import TaskState

        feature, project_path = outcome.context
        if project_path != self._project_path:
            return  # another project is open now
        if outcome.state is TaskState.CANCELLED:
            self._status(f"{feature} cancelled")
            return
        if outcome.state is not TaskState.DONE:
            self._status(f"{feature} refused: {outcome.error}")
            return
        result = outcome.value
        found = result.found if isinstance(result, LocateResult) else {}
        for sha256, where in found.values():
            self._movie_locations[sha256] = where
            self._remember(
                lambda s=sha256, w=where: preferences.record_movie_location(
                    s, w.path, w.file_size, w.mtime, self._preferences_file
                )
            )
        if not self._read_when_free(lambda: self._show_found_movies(outcome)):
            self._status(f"{feature}: the movies are read again when the running task ends")

    def _show_found_movies(self, outcome: Any) -> None:
        """Show the movies after a locate or a download, and say what happened."""
        from tether.gui.movie_locate import LocateResult
        from tether.services.movies import read_project_movies

        feature, project_path = outcome.context
        if project_path != self._project_path:
            return  # another project was opened while the read waited
        result = outcome.value
        try:
            movies = self._with_movie_locations(project_path, read_project_movies(project_path))
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"{feature}: the project's movies cannot be read again: {exc}")
            return
        note = self._rewire_movies(movies)
        if isinstance(result, LocateResult):
            parts = [f"{len(result.found)} movie(s) found"] + list(result.problems)
        else:
            parts = ["downloaded"]
        if note:
            parts.append(note)
        self._status(f"{feature}: " + "; ".join(parts))

    def _rewire_movies(self, movies: Any) -> str | None:
        """Show ``movies`` in the switcher and the panel again, keeping the selected molecule.

        The readers of the movies whose place did not change are kept and shown again, not
        closed and opened again, so a rebuild cannot lose a movie that was showing (#1563);
        the readers no movie took back are closed once the new panel is built.
        """
        row = self._molecule_list.currentRow()
        kept = self._reset_movie_panel(keep_readers=True)
        try:
            note = self._wire_movies(movies, kept)
        finally:
            for _place, reader in kept.values():
                with suppress(Exception):
                    reader.close()
        self._wire_roundtrip()
        if 0 <= row < len(self._traces):
            self._focus_movie(row)
            self._retarget_frame_link(row, lead="trace")
        return note

    def refresh_movies(self) -> bool:
        """Read the open project's movies again when one cannot be shown (#1515).

        A movie whose file moved can be linked again in Prepare's Import dock
        ([`relink_source`][tether.project.sources.relink_source]), which writes the new path
        to the source registry; this shows it from there without opening the project again.
        It runs when Curate is shown. Nothing is read when every movie is shown or a locate
        is running, and the panel is built again only when a movie's place or reason
        changed. The Import dock also calls it after a movie is linked again, so a Curate
        already shown beside the dock shows the movie at once (#1562). A movie whose open
        failed when the panel was last built is opened again here even when nothing moved,
        since its file reads as there (#1563); the movies still shown keep their readers.
        Reads the project only, and a movie file only to open one that failed. Returns
        whether it changed.
        """
        from tether.services.movies import read_project_movies

        project_path = self._project_path
        failed = bool(self._movie_open_failed)
        if project_path is None or self._movie_tasks.busy:
            return False
        if not failed and not self.unavailable_movies():
            return False
        try:
            movies = self._with_movie_locations(project_path, read_project_movies(project_path))
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"The project's movies cannot be read again: {exc}")
            return False

        def state(rows: Any) -> list[tuple[Any, ...]]:
            return [(m.movie_id, m.path, m.unavailable) for m in rows]

        # A movie whose open failed is opened again even when nothing moved (#1563).
        if not failed and state(movies.movies) == state(self._project_movies):
            return False
        note = self._rewire_movies(movies)
        # The movies in the panel now, not those whose file is there: one can fail to open.
        shown = len(self._movie_rows)
        self._status(f"Movies read again: {shown} shown" + (f"; {note}" if note else ""))
        return True

    def _pick_unavailable_movie(self, feature: str, movies: list[Any]) -> Any | None:
        """Ask which of ``movies`` to act on; the one movie when there is only one."""
        from pyqtgraph.Qt import QtWidgets

        if not movies:
            self._unavailable(feature, "every movie of this project is shown")
            return None
        if len(movies) == 1:
            return movies[0]
        # The movie id keeps two movies of one file name and one reason apart.
        labels = [f"{movie.name} ({movie.unavailable}) [{movie.movie_id}]" for movie in movies]
        choice, ok = QtWidgets.QInputDialog.getItem(
            self._window, feature, "Movie:", labels, 0, False
        )
        return movies[labels.index(choice)] if ok and choice in labels else None

    def _confirm_download(self, feature: str, path: Path) -> bool:
        """Ask before a file that is not on this disk is read, stating its size (PRD §5.4)."""
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.movie_locate import format_size
        from tether.services.movie_locations import download_size

        # A .vsi movie's frame files are read (and downloaded) with it, so they count too.
        size = format_size(download_size(path))
        buttons = QtWidgets.QMessageBox.StandardButton
        answer = QtWidgets.QMessageBox.question(
            self._window,
            feature,
            f"{path.name} is not on this disk. Download it ({size}) and open it?",
            buttons.Yes | buttons.No,
            buttons.No,
        )
        return answer == buttons.Yes

    def _locate_movie_dialog(self) -> None:
        """Menu entry: choose a movie that cannot be shown, then the file that is it."""
        from pyqtgraph.Qt import QtWidgets

        from tether.services.movie_locations import is_placeholder
        from tether.services.movies import movie_file_suffixes

        feature = "Locate movie"
        movie = self._pick_unavailable_movie(feature, self.unavailable_movies())
        if movie is None:
            return
        patterns = " ".join(f"*{suffix}" for suffix in movie_file_suffixes())
        start = str(movie.path.parent) if movie.path is not None else ""
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, f"Locate {movie.name}", start, f"Movies ({patterns});;All files (*)"
        )
        if not path:
            self._status(f"{feature} cancelled")
            return
        if is_placeholder(path) and not self._confirm_download(feature, Path(path)):
            self._status(f"{feature} cancelled: nothing was downloaded")
            return
        self.locate_movie(movie.movie_id, path)

    def _locate_movie_folder_dialog(self) -> None:  # pragma: no cover - interactive dialog
        """Menu entry: choose a folder, then find every movie that cannot be shown under it."""
        from pyqtgraph.Qt import QtWidgets

        feature = "Locate movie folder"
        if not self.unavailable_movies():
            self._unavailable(feature, "every movie of this project is shown")
            return
        folder = QtWidgets.QFileDialog.getExistingDirectory(self._window, feature)
        if not folder:
            self._status(f"{feature} cancelled")
            return
        self.locate_movie_folder(folder)

    def _download_movie_dialog(self) -> None:
        """Menu entry: choose a movie that is not on this disk, confirm its size, download it."""
        feature = "Download and open movie"
        waiting = [m for m in self.unavailable_movies() if m.unavailable == "file not on this disk"]
        if not waiting:
            self._unavailable(feature, "no movie of this project is waiting to be downloaded")
            return
        movie = self._pick_unavailable_movie(feature, waiting)
        if movie is None:
            return
        if not self._confirm_download(feature, movie.path):
            self._status(f"{feature} cancelled: nothing was downloaded")
            return
        self.download_movie(movie.movie_id)

    # --- the trace↔movie round-trip (#357, PRD §7.3, §5.2) ----------------------

    @property
    def roundtrip(self) -> Any | None:
        """The [`RoundTripNavigator`][tether.gui.roundtrip.RoundTripNavigator], or ``None``.

        Built over the [`movie_panel`][] and the molecule list whenever both exist, so
        ``None`` exactly when no movie panel is shown (or building it failed; ``Enter``
        then says why). Selecting a molecule in the list, or pressing ``Enter``, shows
        the molecule's own movie centred on its donor spot; clicking a donor or acceptor
        spot in the panel selects that molecule's list row.
        """
        return self._roundtrip

    def _wire_roundtrip(self) -> None:
        """Build the round-trip navigator over the shown movies and the molecule list.

        Each listed molecule whose ``molecule_key`` has a spot in a movie the panel shows
        becomes a [`MoleculeSite`][tether.gui.roundtrip.MoleculeSite]
        ([`sites_for_molecules`][tether.gui.roundtrip.sites_for_molecules]). The panel's
        movies are passed in its registration order, so a molecule's ``movie_id`` maps to
        the panel index to switch to. A click counts only inside the integration aperture
        drawn round a spot (the stored radius), so a click on the background selects
        nothing. A failure leaves no navigator and keeps the reason for ``Enter``.
        """
        self._roundtrip = None
        self._roundtrip_rows = []
        self._roundtrip_site_of_row = {}
        self._roundtrip_error = None
        panel = self._movie_panel
        if panel is None:
            return
        from tether.gui.roundtrip import RoundTripIndex, RoundTripNavigator, sites_for_molecules

        disconnect = getattr(panel, "disconnect_spot_clicks", None)
        if disconnect is not None:
            disconnect()  # a re-listed project must not fire the old navigator too
        self._unwire_frame_link()
        shown = [
            self._project_movies[row]
            for row, _ in sorted(self._movie_rows.items(), key=lambda item: item[1])
        ]
        try:
            sites, rows = sites_for_molecules([t.molecule_key for t in self._traces], shown)
            navigator = RoundTripNavigator(
                RoundTripIndex(sites),
                panel,
                [movie.movie_id for movie in shown],
                on_select=self._on_movie_spot_clicked,
                on_focus=self._on_movie_focused,
                max_click_distance=self._movie_aperture_radius,
            )
            navigator.connect()
        except Exception as exc:  # noqa: BLE001 - no round-trip is not a failed open
            self._roundtrip_error = str(exc) or type(exc).__name__
            self._status(f"Movie round-trip unavailable: {self._roundtrip_error}")
            return
        self._roundtrip = navigator
        self._roundtrip_rows = rows
        self._roundtrip_site_of_row = {row: site for site, row in enumerate(rows)}
        self._wire_frame_link(panel)

    def _focus_movie(self, row: int, *, opened: bool = False) -> bool:
        """Show list row ``row``'s molecule in the movie panel; ``False`` if it has no spot.

        The row that the project opens on (``opened``) shows in the whole movie (#2145), any
        other one with its spot in the middle. With no panel, the movie switcher names the
        molecule's movie instead (#2346).
        """
        if self._movie_panel is None:
            listed = self._movie_switcher.findData(self._traces[row].movie_id)
            if listed >= 0:
                self._movie_switcher.blockSignals(True)
                self._movie_switcher.setCurrentIndex(listed)
                self._movie_switcher.blockSignals(False)
        # By the /molecules row: a molecule key can name two rows (§7.10).
        store_row = self._store_row(row)
        if opened:
            self._opened_on = store_row
        elif self._opened_on != store_row:
            self._opened_on = None
        navigator = self._roundtrip
        site = self._roundtrip_site_of_row.get(row)
        if navigator is None or site is None:
            return False
        panel = self._movie_panel
        try:
            if (
                self._opened_on is not None
                and not opened
                and navigator.movie_ids[panel.active_index] == navigator.index.site(site).movie_id
            ):
                # The list was sorted or the movies were read again: nobody chose a row, so a
                # view that the user has moved stays.
                return True
            navigator.focus_molecule(site)
            if self._opened_on is not None:
                panel.fit_to_view()
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Movie jump failed: {exc}")
            return False
        return True

    def _jump_to_movie(self) -> None:
        """``Enter``: show the selected molecule's movie, centred on its donor spot (#357)."""
        feature = "Jump to movie spot"
        row = self._molecule_list.currentRow()
        if not 0 <= row < len(self._traces):
            self._unavailable(feature, "no molecule is selected")
            return
        label = self._row_name(self._store_row(row), self._traces[row])
        if self._roundtrip is None:
            self._unavailable(feature, self._roundtrip_error or "no movie is shown")
            return
        if row not in self._roundtrip_site_of_row:
            self._unavailable(feature, f"{label} has no spot in a movie shown here")
            return
        self._opened_on = None
        if not self._focus_movie(row):
            return
        if self._movie_dock_widget is not None:
            # A dock the user closed opens again: a jump to a hidden panel shows nothing.
            self._movie_dock_widget.show()
            self._movie_dock_widget.raise_()
        movie_id = self._roundtrip.index.site(self._roundtrip_site_of_row[row]).movie_id
        names = {m.movie_id: m.name for m in self._project_movies}
        self._status(f"Jumped to {label} in movie {names.get(movie_id, movie_id)}")

    def _on_movie_focused(self, _site: int) -> None:
        """After a jump, make the switcher name the movie the panel now shows."""
        panel = self._movie_panel
        if panel is None:
            return
        rows = [row for row, index in self._movie_rows.items() if index == panel.active_index]
        if rows and self._movie_switcher.currentIndex() != rows[0]:
            self._movie_switcher.blockSignals(True)
            self._movie_switcher.setCurrentIndex(rows[0])
            self._movie_switcher.blockSignals(False)

    def _on_movie_spot_clicked(self, site: int) -> None:
        """Movie → trace: select the list row of the molecule whose spot was clicked.

        A spot of a molecule the filter hides shows every molecule first (#630), so the
        selected molecule is always one the list shows and no key acts on a hidden row.
        """
        self._opened_on = None
        self._selecting_from_movie = True
        try:
            self._select_shown(self._roundtrip_rows[site])
        finally:
            self._selecting_from_movie = False

    # --- synchronized scrubbing (#366, PRD §7.3) -------------------------------

    @property
    def frame_link(self) -> Any | None:
        """The [`FrameLink`][tether.gui.roundtrip.FrameLink] of the trace dock and the movie panel.

        Built with the [`roundtrip`][], so ``None`` exactly when that is ``None``. While it
        is on and the panel shows the selected molecule's own movie, dragging the trace
        dock's frame cursor moves the movie to that frame, and moving the movie's time
        slider moves the cursor.
        """
        return self._frame_link

    @property
    def frame_link_enabled(self) -> bool:
        """Whether synchronized scrubbing is on in Curate and correct (on by default)."""
        return self._frame_link_enabled

    def set_frame_link_enabled(self, enabled: bool) -> None:
        """Turn synchronized scrubbing on or off (Curation → Link trace and movie frames).

        The state belongs to Curate and correct and to this window: it is kept across
        projects opened here, and it is not stored as a preference.
        """
        self._frame_link_enabled = bool(enabled)
        action = getattr(self, "_act_link_frames", None)
        if action is not None and action.isChecked() != self._frame_link_enabled:
            action.blockSignals(True)
            action.setChecked(self._frame_link_enabled)
            action.blockSignals(False)
        if self._frame_link is not None:
            self._frame_link.set_enabled(self._frame_link_enabled)
        self._status(
            "Trace and movie frames linked"
            if self._frame_link_enabled
            else "Trace and movie frames not linked"
        )

    def _wire_frame_link(self, panel: Any) -> None:
        """Build the frame link over ``panel`` and the trace dock (a failure is reported)."""
        from tether.gui.roundtrip import FrameLink

        try:
            link = FrameLink(panel, self._trace_dock, enabled=self._frame_link_enabled)
            link.connect()
        except Exception as exc:  # noqa: BLE001 - no frame link is not a failed open
            self._unwire_frame_link()
            self._status(f"Frame link unavailable: {exc}")
            return
        self._frame_link = link

    def _unwire_frame_link(self) -> None:
        """Drop the frame link and the listeners it added to the panel and the dock."""
        self._frame_link = None
        panel = self._movie_panel
        disconnect = getattr(panel, "disconnect_frame_changed", None)
        if disconnect is not None:
            disconnect()
        self._trace_dock.disconnect_frame_cursor()

    def _retarget_frame_link(self, row: int, *, lead: str) -> None:
        """Link the cursor of list row ``row``'s trace to that molecule's own movie."""
        link, navigator = self._frame_link, self._roundtrip
        if link is None:
            return
        site = self._roundtrip_site_of_row.get(row)
        if navigator is None or site is None or not 0 <= row < len(self._traces):
            link.clear_target()
            return
        trace = self._traces[row]
        try:
            movie_index = navigator.movie_ids.index(navigator.index.site(site).movie_id)
            link.set_target(
                movie_index, frame_offset=trace.frame_offset, n_frames=trace.n_frames, lead=lead
            )
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            link.clear_target()
            self._status(f"Frame link failed: {exc}")

    def _select_shown(self, row: int) -> None:
        """Select list row ``row``; when the filter hides it, show all molecules first (#630).

        For a selection made outside the list (a movie spot, a reconcile row), so the
        selected molecule is always one the list shows and no key acts on a hidden row.
        """
        from tether.gui.molecule_list import FILTER_ALL

        revealed = not self._molecule_view.shown(row)
        if revealed:
            self._molecule_view.set_filter(FILTER_ALL)
        self._molecule_list.setCurrentRow(row)
        if revealed:
            self._status(f"{self.status_message}; the filter now shows all molecules")

    def _reset_movie_panel(
        self, *, keep_readers: bool = False
    ) -> dict[str, tuple[tuple[Any, ...] | None, Any]]:
        """Close the movie panel and its readers, remove its dock, and empty the switcher.

        With ``keep_readers`` the shown movies' readers are not closed but returned, by
        ``movie_id`` with the place each was opened from, for ``_rewire_movies`` to show
        again (#1563); the caller then owns them. Otherwise an empty mapping is returned.
        """
        self._unwire_frame_link()
        panel, dock_widget = self._movie_panel, self._movie_dock_widget
        self._movie_panel = None
        self._movie_dock_widget = None
        self._roundtrip = None
        self._roundtrip_rows = []
        self._roundtrip_site_of_row = {}
        self._roundtrip_error = None
        self._movie_aperture_radius = None
        if panel is not None:
            # Before anything moves: a draw after napari's window has left the dock ended the
            # process on macOS (#2196).
            self._movie_takedown_step(panel.stop_drawing)
        if dock_widget is not None:
            self._event_filter.remove_scope_widget(dock_widget)
            self._movie_takedown_step(lambda: self._detach_section_dock(dock_widget))
        if panel is not None:
            # Take napari's window out of the dock first, so the viewer closes its own
            # top-level window, as it does outside Tether.
            self._movie_takedown_step(lambda: panel.qt_window.setParent(None))
            self._movie_takedown_step(panel.close)
        if dock_widget is not None:
            dock_widget.deleteLater()
        kept = dict(self._movie_reader_of) if keep_readers else {}
        held = {id(reader) for _place, reader in kept.values()}
        for reader in self._movie_readers:
            if id(reader) not in held:
                with suppress(Exception):
                    reader.close()
        self._movie_readers.clear()
        self._movie_reader_of.clear()
        self._movie_open_failed.clear()
        self._movie_rows.clear()
        self._project_movies = []
        self._movie_switcher.blockSignals(True)
        self._movie_switcher.clear()
        self._movie_switcher.blockSignals(False)
        self._movie_gate.recheck()
        return kept

    def _movie_takedown_step(self, step: Callable[[], object]) -> None:
        """Run one step of the movie panel's takedown; an error goes to the log, not on (#2196).

        The takedown is part of closing a project, of opening another and of quitting. Each of
        them has more to do after it, such as the release of the session lock.
        """
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - a viewer that fails must not stop the close
            from tether.gui.messages import Level

            self._messages.log(
                f"The movie viewer did not close cleanly: {type(exc).__name__}: {exc}",
                Level.WARNING,
            )

    # --- what this computer remembers between launches (#628, ADR-0122) -------

    @property
    def preferences_file(self) -> Path | None:
        """The per-user preferences file, or ``None`` when this shell remembers nothing."""
        return self._preferences_file

    def _remember(self, write: Callable[[], object]) -> bool:
        """Run one preferences write; a failure is a status message, never an exception.

        Remembering is a convenience: a full disk or a read-only home folder must not stop
        an open, a close or a curation decision.
        """
        if self._preferences_file is None:
            return False
        try:
            write()
        except (OSError, ValueError) as exc:
            from tether.gui.messages import Level

            # An error stays in the status bar until dismissed, so a success message of the
            # same action does not hide it (#628) and nothing needs to carry it along.
            self._messages.post(f"Could not save preferences: {exc}", Level.ERROR)
            return False
        return True

    @property
    def curator_name(self) -> str:
        """The name written into new labels: the preference, else the operating-system user."""
        return self._curator_name if self._curator_name is not None else preferences.login_name()

    def _labeler_kwargs(self) -> dict[str, str]:
        """``labeler=`` for a project write when a curator name is set; else the project's own."""
        return {} if self._curator_name is None else {"labeler": self._curator_name}

    @property
    def stored_curator_name(self) -> str | None:
        """The curator name set for new labels, or ``None`` when the login name is used."""
        return self._curator_name

    # --- the detail level and the Preferences window (#1923) ---------------------------

    @property
    def detail(self) -> Any:
        """The detail level, Simple or Expert, that a page follows (#1923).

        A [`DetailLevel`][tether.gui.preferences.DetailLevel]: read ``detail.level``
        (``"simple"`` or ``"expert"``) or ``detail.expert`` when the page is built, and connect
        ``detail.changed`` to follow a change with no restart. Change it with
        [`set_detail_level`][]; the object itself stores nothing.
        """
        return self._detail

    @property
    def detail_level(self) -> str:
        """The current detail level: ``"simple"`` (the default) or ``"expert"``."""
        return str(self._detail.level)

    def set_detail_level(self, level: str) -> bool:
        """Make ``level`` (``"simple"`` or ``"expert"``) current and keep it for later starts.

        ``detail.changed`` is emitted once when the level changes. If the preferences file
        cannot be written, the level still holds for this session. Return whether it was
        stored. Raises `ValueError` for a value that is not a detail level.
        """
        self._detail.set_level(level)
        return self._remember(lambda: preferences.set_detail_level(level, self._preferences_file))

    @property
    def work_folder(self) -> Path | None:
        """The default work folder of Preferences, or ``None`` for the documents folder (#1945)."""
        if self._preferences_file is None:
            return None
        return preferences.work_folder(self._preferences_file)

    @property
    def documents_folder(self) -> Path:
        """The folder a save dialog starts in when nothing else is set (#1945)."""
        return _documents_folder()

    def set_work_folder(self, folder: str | Path | None) -> bool:
        """Store the default work folder; ``None`` returns to the documents folder (#1945).

        A save dialog with no project open and no folder remembered for its kind of file
        starts there. Return whether it was stored.
        """
        return self._remember(lambda: preferences.set_work_folder(folder, self._preferences_file))

    @property
    def preferences_action(self) -> Any:
        """The **Edit → Preferences…** action (the application menu on macOS)."""
        return self._act_preferences

    def show_preferences(self) -> Any:
        """Open the Preferences window, showing the values in effect now; return it."""
        if self._preferences_dialog is None:
            self._preferences_dialog = preferences.PreferencesDialog(self)
        self._preferences_dialog.open()
        self._preferences_dialog.raise_()
        self._preferences_dialog.activateWindow()
        return self._preferences_dialog

    @property
    def curator_label(self) -> QtWidgets.QLabel:
        """The status-bar label that names the curator new labels are written for."""
        return self._curator_label

    @property
    def curator_name_action(self) -> Any:
        """The **File → Curator name…** action."""
        return self._act_curator_name

    def set_curator_name(self, name: str | None) -> bool:
        """Write new labels as ``name``; ``None`` or blank returns to the operating-system user.

        Labels already written keep the name they were written with. A name
        [`validate_curator_name`][tether.gui.preferences.validate_curator_name] refuses
        changes nothing and is reported on the status bar; the return value says whether
        the name changed.
        """
        value = None if name is None or not name.strip() else name
        try:
            checked = None if value is None else preferences.validate_curator_name(value)
        except ValueError as exc:
            self._status(f"Curator name not changed: {exc}")
            return False
        self._remember(lambda: preferences.set_curator_name(checked, self._preferences_file))
        self._curator_name = checked
        self._sync_curator_label()
        self._status(f"New labels are written as {self.curator_name}")
        return True

    def _sync_curator_label(self) -> None:
        self._curator_label.setText(f"Curator: {self.curator_name}")
        self._curator_label.setToolTip(
            "New labels are written with this name. Change it with File → Curator name…"
        )

    def _curator_name_dialog(self) -> None:  # pragma: no cover - interactive dialog
        from pyqtgraph.Qt import QtWidgets

        text, ok = QtWidgets.QInputDialog.getText(
            self._window,
            "Curator name",
            "Name written into new labels (leave empty for your login name):",
            text=self.curator_name,
        )
        if ok:
            self.set_curator_name(text)

    @property
    def reopen_last_action(self) -> Any:
        """The checkable **File → Reopen last project at start** action (#1159)."""
        return self._act_reopen_last

    def set_reopen_last_project(self, on: bool) -> bool:
        """Turn on or off the reopening of the last project at launch; return if it was saved.

        When the preferences file cannot be written, the action shows the stored answer
        again, so the menu never shows a setting the next launch will not use.
        """
        on = bool(on)
        # The menu click has checked the action already; a call from code checks it here,
        # without the toggled signal calling this method a second time.
        self._check_reopen_last(on)
        saved = self._remember(
            lambda: preferences.set_reopen_last_project(on, self._preferences_file)
        )
        if not saved:
            self._check_reopen_last(
                self._preferences_file is not None
                and preferences.reopen_last_project(self._preferences_file)
            )
        else:
            self._status(
                "The last project opens again at the next start"
                if on
                else "The next start shows the start page"
            )
        return saved

    def _check_reopen_last(self, on: bool) -> None:
        """Check or clear **Reopen last project at start** without its toggled signal."""
        blocked = self._act_reopen_last.blockSignals(True)
        try:
            self._act_reopen_last.setChecked(on)
        finally:
            self._act_reopen_last.blockSignals(blocked)

    def reopen_last_project(self) -> str | None:
        """At launch, open the newest recent project in the section of its next step (#1159).

        It does nothing when this shell remembers nothing, when **File → Reopen last project
        at start** is off, or when **File → Open recent** is empty. The section comes from
        the readiness record of the project ([`refresh_readiness`][]), the next step that
        ``tether status`` prints, and never from the preferences file. A step with no section
        the shell shows keeps the section the open chose.

        When the file is missing, the open fails, or the readiness cannot be read, the start
        page stays (or shows again) and the status bar says why. Return the id of the section
        that shows after a reopen, or ``None`` when nothing was opened.
        """
        if self._preferences_file is None or not preferences.reopen_last_project(
            self._preferences_file
        ):
            return None
        recent = preferences.recent_projects(self._preferences_file)
        if not recent:
            return None
        from tether.gui.messages import Level

        path = recent[0]
        if not path.is_file():
            self._status(f"Last project not reopened: {path} was not found", Level.WARNING)
            return None
        if self.load_project(path) is None:
            # load_project said why on the status bar, and the start page still shows.
            return None
        if self._readiness is None:
            self.close_project()
            self._status(
                f"Last project not reopened: the next step of {path.name} could not be read",
                Level.WARNING,
            )
            return None
        step = guided_step(self._readiness, self._sections)
        if step is not None and step.section is not None:
            self.set_section(step.section)
        return self._section

    @property
    def recent_menu(self) -> QtWidgets.QMenu:
        """The **File → Open recent** submenu."""
        return self._recent_menu

    def recent_projects(self) -> list[Path]:
        """The projects **File → Open recent** lists, newest first (empty if nothing is kept)."""
        if self._preferences_file is None:
            return []
        return preferences.recent_projects(self._preferences_file)

    def _sync_recent_menu(self) -> None:
        """Rebuild **File → Open recent** from the preferences file."""
        self._recent_menu.clear()
        recent = self.recent_projects()
        for path in recent:
            exists = path.is_file()
            label = path.name if exists else f"{path} (missing)"
            action = self._recent_menu.addAction(label.replace("&", "&&"))
            action.setToolTip(str(path))
            action.setStatusTip(str(path))
            action.setData(str(path))
            action.setEnabled(exists)
            action.triggered.connect(lambda _checked=False, p=path: self.load_project(p))
        if not recent:
            empty = self._recent_menu.addAction("No recent projects")
            empty.setEnabled(False)
        self._recent_menu.setEnabled(self._preferences_file is not None)

    def _remember_position(self) -> None:
        """Store the selected molecule as the resume position of the open project."""
        if self._project_path is None:
            return
        row = self._molecule_list.currentRow()
        trace = self._traces[row] if 0 <= row < len(self._traces) else None
        key = None if trace is None else trace.molecule_key
        path = self._project_path
        self._remember(lambda: preferences.record_resume(path, key, self._preferences_file))

    def _resume_position(self) -> None:
        """Select the molecule this project showed when it was last closed here, if any."""
        if self._preferences_file is None or self._project_path is None:
            return
        key = preferences.resume_molecule(self._project_path, self._preferences_file)
        if key is None:
            return
        for row, trace in enumerate(self._traces):
            if trace.molecule_key == key:
                self._molecule_list.setCurrentRow(row)
                return

    def _section_hidden_docks(self) -> list[str]:
        """The docks hidden only by their section, or by the want of a project (by object name)."""
        names = {dock.objectName() for dock, shown in self._dock_restore.items() if shown}
        # A dock not built in this session (Overlap, Movie) keeps the stored
        # answer, since Qt keeps its stored place and visibility for the next launch too.
        built = {dock.objectName() for docks in self._section_docks.values() for dock in docks}
        return sorted(names | (self._stored_section_hidden - built))

    def _save_layout(self) -> None:
        """Store the window geometry and dock positions for the next launch."""
        geometry = bytes(self._window.saveGeometry().data())
        state = bytes(self._window.saveState(_LAYOUT_VERSION).data())
        hidden = self._section_hidden_docks()
        # A dock not built in this session keeps its stored place in Qt's state.
        docks = self._window_dock_names() | self._stored_docks
        self._keep_dock_sizes()
        sides = {area: side.value for side, area in self._side_areas().items()}
        widths = {
            section: {sides[area]: width for area, width in areas.items()}
            for section, areas in self._section_widths.items()
        }
        self._remember(
            lambda: preferences.record_layout(
                geometry,
                state,
                self._preferences_file,
                section_hidden=hidden,
                docks=docks,
                side_widths=widths,
                dock_heights=self._section_heights,
            )
        )

    def _window_dock_names(self) -> set[str]:
        """The object names of the main window's own docks (not those inside the Movie dock)."""
        from pyqtgraph.Qt import QtCore, QtWidgets

        return {
            dock.objectName()
            for dock in self._window.findChildren(
                QtWidgets.QDockWidget, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly
            )
        }

    def _restore_layout(self) -> None:
        """Restore the stored layout, then let the section rules decide what shows.

        A stored layout that cannot be restored cleanly (#1933) leaves the default layout
        in place, and one line of the message log says why.
        """
        if self._preferences_file is None:
            return
        stored = preferences.stored_layout(self._preferences_file)
        if stored is None:
            return
        from pyqtgraph.Qt import QtCore

        problem = self._layout_problem(stored)
        # The state before the geometry (#1933). Given to a hidden window that the geometry
        # has already maximized, Qt keeps a copy of the state to apply once the window has
        # its size; a dock placed in between (Movie, Overlap and Ranker, built as a project
        # opens) is missing from that copy and is then drawn over the menu bar.
        if problem is None and not self._window.restoreState(
            QtCore.QByteArray(stored.state), _LAYOUT_VERSION
        ):
            problem = "Qt could not read its dock positions"
        if problem is None and not self._window.restoreGeometry(QtCore.QByteArray(stored.geometry)):
            problem = "Qt could not read its window size and place"
        if problem is not None:
            from tether.gui.messages import Level

            self._apply_default_layout()
            self._messages.post(
                f"The stored window layout was not used, as {problem}; "
                "the window opens with the default layout",
                Level.WARNING,
            )
            return
        areas = self._side_areas()
        # A layout stored before #2289 names no widths: Curate keeps those that Qt restored.
        widths = {CURATE_SECTION: {}} if stored.side_widths is None else stored.side_widths
        self._section_widths = {
            section: {areas[side]: sides[side] for side in areas if side in sides}
            for section, sides in widths.items()
        }
        self._section_heights = {
            section: dict(docks) for section, docks in stored.dock_heights.items()
        }
        self._stored_sections = set(self._section_widths)
        self._stored_section_hidden = set(stored.section_hidden)
        self._stored_docks = set(stored.docks)
        self._first_choice = None
        self._enforce_sections(shown_by_section=self._stored_section_hidden)

    def _layout_problem(self, stored: preferences.StoredLayout) -> str | None:
        """Why ``stored`` cannot be restored cleanly, or ``None`` (#1933).

        Read before Qt is given the layout, since Qt restores a dock that no longer exists
        as a hidden placeholder and moves a window off every screen back onto one, without
        saying so.
        """
        from pyqtgraph.Qt import QtCore, QtGui

        header = stored.state[:8]
        if len(header) == 8:
            # QMainWindow.saveState starts with the marker 0xff and the version, as qint32.
            marker, version = struct.unpack(">ii", header)
            if marker == 0xFF and version != _LAYOUT_VERSION:
                return "it was stored by another version of Tether"
        missing = sorted(set(stored.docks) - self._window_dock_names() - _LATER_DOCKS)
        if missing:
            return f"it places docks this version does not have ({', '.join(missing)})"
        if len(stored.geometry) >= 24:
            # QWidget.saveGeometry: magic, version (two quint16), then the frame geometry as
            # left, top, right and bottom (qint32).
            magic, _major, _minor, left, top, right, bottom = struct.unpack(
                ">IHHiiii", stored.geometry[:24]
            )
            frame = QtCore.QRect(QtCore.QPoint(left, top), QtCore.QPoint(right, bottom))
            screens = QtGui.QGuiApplication.screens()
            if (
                magic == _GEOMETRY_MAGIC
                and screens
                and not any(screen.availableGeometry().intersects(frame) for screen in screens)
            ):
                return "its window lies off every screen"
        return None

    def _enforce_sections(self, *, shown_by_section: set[str]) -> None:
        """Apply the section rule after Qt restored a state that knows nothing of sections.

        A dock named in ``shown_by_section`` was hidden at save time only because its
        section was not current, or because no project was open (#1931), so it counts as
        shown. The current section's docks then show or stay closed as restored, and every
        other section's docks are hidden, as are the docks held back without a project.
        """
        self._dock_restore.clear()
        for section_id, docks in self._section_docks.items():
            for dock in docks:
                visible = dock.objectName() in shown_by_section or not dock.isHidden()
                if section_id == self._section and not self._held(dock):
                    dock.setVisible(visible)
                    dock.toggleViewAction().setVisible(True)
                else:
                    self._dock_restore[dock] = visible
                    dock.hide()
                    dock.toggleViewAction().setVisible(False)

    def reset_layout(self) -> None:
        """Return the window to its default size and dock positions (**View → Reset layout**).

        The window is the one a first start shows (#1933): neither maximized nor full screen,
        every dock in its default place and as wide as its controls need. The section rule
        still applies, and the stored layout is forgotten so the next launch uses the default
        too.
        """
        self._apply_default_layout()
        self._remember(lambda: preferences.clear_layout(self._preferences_file))
        self._status("Layout reset to the default")

    def _apply_default_layout(self) -> None:
        """Put back the layout a first start shows, with the section rule on top of it."""
        from pyqtgraph.Qt import QtCore

        self._window.restoreState(self._default_state, _LAYOUT_VERSION)
        self._stored_section_hidden = set()
        self._stored_docks = set()
        # The default state does not know a dock built after it was captured (Overlap,
        # Movie), so restoring it leaves such a dock where the user put it.
        for dock, area in self._dock_default_area.items():
            if dock not in self._default_docks:
                dock.setFloating(False)
                self._window.addDockWidget(area, dock)
        state = QtCore.Qt.WindowState
        self._window.setWindowState(
            self._window.windowState() & ~(state.WindowMaximized | state.WindowFullScreen)
        )
        every_dock = {dock.objectName() for docks in self._section_docks.values() for dock in docks}
        self._section_widths = {}
        self._section_heights = {}
        self._fitted_sections = set()
        self._stored_sections = set()
        self._enforce_sections(shown_by_section=every_dock - self._docks_that_start_closed)
        # The size last: the docks hidden above, all of them with no project open (#1931),
        # must not hold the window larger than a first start shows it.
        self._window.layout().activate()
        # For the screen the window is on now, which need not be the one it started on.
        self._give_first_geometry()
        self._fit_section_docks(self._section)

    def _fit_section_docks(self, section_id: str) -> None:
        """Give the docks of ``section_id`` the sizes they had, or the room they need (#1933).

        It runs each time the section shows in a shown window: before that, Qt has no sizes
        for the docks. A section that has shown before, in this session or in the one of the
        stored layout, gets its widths (#2289) and heights (#2145) back. For any other, each
        side dock area takes its widest dock's need, as far as the window has the room: the
        window keeps its size, which `_first_size` chose for these docks (#2144). The docks
        stacked in one area share its height as their controls ask. A dock the user floated
        keeps its size. In Curate the page holds the traces, so it also keeps at least half of
        the window (#1954). A section whose docks wait for a project is fitted once they show
        (#1931).
        """
        from pyqtgraph.Qt import QtCore

        if not self._window.isVisible() or self._holds(section_id):
            return
        self._fitted_sections.add(section_id)
        if section_id != CURATE_SECTION and self._section_widths.get(CURATE_SECTION) == {}:
            # A layout stored before #2289, with Curate not shown yet: the sides still have the
            # widths that Qt restored, and this section is about to change them.
            self._section_widths[CURATE_SECTION] = self._side_widths(section_id)
        if section_id in self._section_widths:
            self._set_side_widths(section_id, self._section_widths[section_id])
            self._set_dock_heights(section_id)
            return
        stacks = self._side_stacks(section_id)
        widths = {
            area: max(self._dock_width_need(dock) for dock in stack)
            for area, stack in stacks.items()
        }
        if section_id == CURATE_SECTION:
            # The page takes the odd pixel, so it never has less than half.
            room = self._window.width() // 2 - self._separator_width() * len(widths)
            widths = self._narrowed(widths, stacks, room)
        self._set_side_widths(section_id, widths)
        for area, stack in stacks.items():
            if len(stack) > 1:
                self._window.resizeDocks(
                    stack, self._stack_heights(stack, widths[area]), QtCore.Qt.Orientation.Vertical
                )
        self._section_widths[section_id] = widths

    @staticmethod
    def _dock_content(dock: Any) -> Any:
        """Return the widget with the controls of ``dock``, inside its scroll area if it has one."""
        from pyqtgraph.Qt import QtWidgets

        widget = dock.widget()
        return widget.widget() if isinstance(widget, QtWidgets.QScrollArea) else widget

    def _stack_heights(self, stack: list[Any], width: int) -> list[int]:
        """Return the height to ask for each dock of ``stack``, an area ``width`` px wide.

        Beside an image, which is drawn at any height, the other docks get the height their
        wrapped text needs at that width, and the images share the rest (#1954). Where that
        leaves a dock less than its least, the docks with height to spare give it (#2144): the
        least is the whole wrapped text, or, for an image and for a dock that scrolls, what Qt
        lets it shrink to. The Browser scrolls too, and asks for its whole text all the same,
        and for one more row of its list: the list gives that up, and nothing scrolls, when the
        counts above it get another line as the ranker is done (#2332).
        """
        from pyqtgraph.Qt import QtWidgets

        images = {self._movie_dock_widget, self._overlap_dock_widget}
        # Qt counts the tabs of a group in its height, and `height` does not.
        tabs = {dock: sum(bar.height() for bar in self._tab_bars(dock)) for dock in stack}
        total = sum(dock.height() + tabs[dock] for dock in stack)
        needs = {}
        least = {}
        for dock in stack:
            least[dock] = tabs[dock] + dock.minimumSizeHint().height()
            if dock in images:
                continue
            content = self._dock_content(dock)
            layout = content.layout()
            # The width a scroll area keeps free for its bar is not the text's.
            bar = dock.widget().minimumSizeHint().width() - content.minimumSizeHint().width()
            text = 0 if layout is None else layout.minimumHeightForWidth(width - bar)
            title = dock.sizeHint().height() - dock.widget().sizeHint().height()
            needs[dock] = tabs[dock] + title + max(text, content.minimumSizeHint().height())
            scrolls = isinstance(dock.widget(), QtWidgets.QScrollArea)
            if dock is self._browser_dock:
                row = self._molecule_list.verticalHeader().defaultSectionSize()
                least[dock] = needs[dock] + row
            elif not scrolls:
                least[dock] = needs[dock]
        n_images = len(stack) - len(needs)
        if n_images:
            rest = max(0, total - sum(needs.values())) // n_images
            asked = {dock: needs.get(dock, rest) for dock in stack}
        else:
            hints = {dock: tabs[dock] + dock.sizeHint().height() for dock in stack}
            asked = {dock: hint * total // sum(hints.values()) for dock, hint in hints.items()}
        short = sum(max(0, least[dock] - asked[dock]) for dock in stack)
        for dock in stack:
            spare = asked[dock] - least[dock]
            given = max(0, min(spare, short))
            short -= given
            asked[dock] = max(asked[dock] - given, least[dock])
        return [asked[dock] for dock in stack]

    def _narrowed(
        self, widths: dict[Any, int], stacks: dict[Any, list[Any]], room: int
    ) -> dict[Any, int]:
        """Return ``widths`` narrowed to fit ``room`` together, as far as the docks allow (#1954).

        An area gives up width down to the least its docks can take. The area of the
        molecule list gives last, so its rows stay whole for as long as they can.
        """
        narrowed = dict(widths)
        for area in sorted(stacks, key=lambda area: self._browser_dock in stacks[area]):
            over = sum(narrowed.values()) - room
            if over <= 0:
                break
            least = max(dock.minimumSizeHint().width() for dock in stacks[area])
            narrowed[area] = max(narrowed[area] - over, min(least, narrowed[area]))
        return narrowed

    @staticmethod
    def _side_areas() -> dict[DockArea, Any]:
        """Qt's dock area of each side of the window."""
        from pyqtgraph.Qt import QtCore

        return {
            side: getattr(QtCore.Qt.DockWidgetArea, side.qt_name)
            for side in (DockArea.LEFT, DockArea.RIGHT)
        }

    def _side_stacks(self, section_id: str) -> dict[Any, list[Any]]:
        """The shown docks of each side area of ``section_id``, one for each tab group.

        The window is laid out first: the docks of a section that just showed still have
        the sizes they had hidden. So is each dock, from its content out: one whose text was
        just written still asks for the size of its old text (#1954).
        """
        for dock in self._section_docks[section_id]:
            content = self._dock_content(dock)
            if content.layout() is not None:
                content.layout().activate()
            dock.widget().updateGeometry()
            dock.layout().activate()
        self._window.layout().activate()
        sides = set(self._side_areas().values())
        stacks: dict[Any, list[Any]] = {}
        for dock in self._section_docks[section_id]:
            area = self._window.dockWidgetArea(dock)
            if dock.isHidden() or dock.isFloating() or area not in sides:
                continue
            stack = stacks.setdefault(area, [])
            if not any(dock in self._window.tabifiedDockWidgets(other) for other in stack):
                stack.append(dock)
        return stacks

    def _side_widths(self, section_id: str) -> dict[Any, int]:
        """The width each side dock area of ``section_id`` shows with now."""
        return {
            area: max(dock.width() for dock in stack)
            for area, stack in self._side_stacks(section_id).items()
        }

    def _keep_dock_sizes(self) -> None:
        """Keep the sizes the current section's docks show with, the user's own too (#1933).

        Read as the section is left, as a dock joins it, as a project closes, before its docks
        go (#1931), and as the layout is stored. A side whose docks are all closed keeps the
        width it had, and a dock alone in its area the height it had beside others (#2145).
        """
        if (
            self._section in self._fitted_sections
            and self._window.isVisible()
            and not self._holds(self._section)
        ):
            self._section_widths[self._section] = {
                **self._section_widths.get(self._section, {}),
                **self._side_widths(self._section),
            }
            self._keep_dock_heights()

    def _keep_dock_heights(self) -> None:
        """Keep the heights of the docks of the current section that share a side area (#2145).

        While a dock is missing, for example Movie in a project without a movie, the others
        have its room too. They keep only what they have beside it, so that it fits again.
        """
        kept = self._section_heights.setdefault(self._section, {})
        stacks = [s for s in self._side_stacks(self._section).values() if len(s) > 1]
        # The front dock of a tab group stands for all of them.
        groups = {
            dock: [d.objectName() for d in (dock, *self._window.tabifiedDockWidgets(dock))]
            for stack in stacks
            for dock in stack
        }
        missing = kept.keys() - {name for names in groups.values() for name in names}
        for stack in stacks:
            heights = [self._stacked_height(dock) for dock in stack]
            before = [kept.get(dock.objectName(), 0) for dock in stack]
            if missing and all(before):
                heights = [round(height * sum(before) / sum(heights)) for height in heights]
            for dock, height in zip(stack, heights, strict=True):
                kept.update(dict.fromkeys(groups[dock], height))

    def _stacked_height(self, dock: Any) -> int:
        """Return the height Qt counts for ``dock`` in its area: its own and its tabs'."""
        return dock.height() + sum(bar.height() for bar in self._tab_bars(dock))

    def _set_dock_heights(self, section_id: str) -> None:
        """Give the docks that share a side area their heights back, as shares of it (#2145).

        An area with a dock that never showed beside others keeps the heights Qt gave it.
        """
        from pyqtgraph.Qt import QtCore

        kept = self._section_heights.get(section_id, {})
        for stack in self._side_stacks(section_id).values():
            if len(stack) < 2 or any(dock.objectName() not in kept for dock in stack):
                continue
            wanted = [kept[dock.objectName()] for dock in stack]
            room = sum(self._stacked_height(dock) for dock in stack)
            self._window.resizeDocks(
                stack,
                [height * room // sum(wanted) for height in wanted],
                QtCore.Qt.Orientation.Vertical,
            )

    def _set_side_widths(self, section_id: str, widths: dict[Any, int]) -> None:
        """Give each side dock area of ``section_id`` its width in ``widths``."""
        from pyqtgraph.Qt import QtCore

        if not self._window.isVisible():
            return
        stacks = self._side_stacks(section_id)
        areas = [area for area in stacks if area in widths]
        if areas:
            self._window.resizeDocks(
                [stacks[area][0] for area in areas],
                [widths[area] for area in areas],
                QtCore.Qt.Orientation.Horizontal,
            )

    @staticmethod
    def _on_wayland() -> bool:
        """Whether the desktop, and not Tether, chooses the screen and the place of a window."""
        return screens.on_wayland()

    def _shown_screen(self) -> Any:
        """Return the screen that shows the window, or ``None``.

        On Wayland, Qt names the first screen that the window touched. A window wider than its
        screen touches the one beside it too, and Qt can name that one (#2290). The desktop
        gives the window the scale of the screen it is on, and a screen reports its own scale
        as the next whole number, so the scale finds the screen where the two differ. A window
        with the very scale that the named screen reports is on it, as where the user set the
        scale of that screen for Qt.
        """
        from pyqtgraph.Qt import QtGui

        named = screens.screen_of(self._window)
        if named is None or not self._on_wayland():
            return named
        given = self._window.devicePixelRatioF()
        scale = math.ceil(given)
        if named.devicePixelRatio() in (given, scale):
            return named
        fitting = [s for s in QtGui.QGuiApplication.screens() if s.devicePixelRatio() == scale]
        return fitting[0] if len(fitting) == 1 else named

    def _available_size(self) -> QtCore.QSize:
        """Return the size of the window's screen, less the taskbar and the like."""
        from pyqtgraph.Qt import QtCore

        screen = self._shown_screen()
        return QtCore.QSize(0, 0) if screen is None else screen.availableGeometry().size()

    def _read_first_need(self) -> QtCore.QSize:
        """Return the size that shows the section bar and the start page whole (#1930)."""
        from pyqtgraph.Qt import QtCore

        bars = (self._window.menuBar(), self._section_bar, self._window.statusBar())
        return QtCore.QSize(
            self._section_bar.sizeHint().width(),
            _QUESTION_ROOM
            + self._start_page.whole_height()
            + sum(bar.sizeHint().height() for bar in bars),
        )

    def _separator_width(self) -> int:
        """Return the width Qt draws between a side dock area and the page."""
        from pyqtgraph.Qt import QtWidgets

        return self._window.style().pixelMetric(
            QtWidgets.QStyle.PixelMetric.PM_DockWidgetSeparatorExtent, None, self._window
        )

    def _read_curate_need(self) -> int:
        """Return the width the window needs in Curate to show its docks whole (#2144).

        The docks are hidden now, and those of the right side are built as a project opens. The
        Ranker is the widest of these, so one that is never shown is measured in their place.
        """
        from tether.gui.ranker_panel import RankerPanel

        ranker = RankerPanel().widget
        left = max(self._dock_width_need(dock) for dock in self._section_docks[CURATE_SECTION])
        beside = left + ranker.sizeHint().width() + 2 * self._separator_width()
        # The traces keep half of the window (#1954).
        return beside + max(self._section_stack.minimumSizeHint().width(), beside)

    def _give_first_geometry(self) -> None:
        """Give the window its first size, and the middle of its screen as its place (#2144).

        With no place given, Windows chooses one after it has the size. On screens of different
        scaling it then scales the size for another screen than the one it was chosen for, and
        the top of the window can lie above the usable area.
        """
        from pyqtgraph.Qt import QtCore

        size = self._first_size()
        self._window.resize(size)
        screen = self._shown_screen()
        self._first_choice = None if self._window.isVisible() else (screen, size)
        if screen is None:
            return
        spare = self._available_size() - size - QtCore.QSize(*screens.FRAME_ROOM)
        # `move` places the frame. A window larger than the screen starts at its top left.
        self._window.move(
            screen.availableGeometry().topLeft()
            + QtCore.QPoint(max(0, spare.width() // 2), max(0, spare.height() // 2))
        )

    def _follow_first_screen(self) -> None:
        """Size the first window again, once, if it shows on another screen (#2290).

        On Wayland the desktop chooses the screen, and Qt learns it only after the window
        shows. A window that no longer has the size it was given, for example because the
        desktop tiled it, keeps the size it has. The desktop chooses the place too, for the
        size at the time: a window too high for the screen has its title bar above the edge,
        and keeps it there when it gets lower. So there the window shows anew.
        """
        if self._first_choice is None or not self._first_screen_timer.isActive():
            return
        screen, size = self._first_choice
        if self._shown_screen() == screen or self._window.size() != size:
            return
        self._keep_first_size()
        self._give_first_geometry()
        if self._on_wayland():
            self._window.hide()
            self._window.show()
        # The docks were fitted to the first size.
        self._section_widths.pop(self._section, None)
        self._fit_again(self._section)

    def _keep_first_size(self) -> None:
        """Keep the size of the window from now on, whichever screen it goes to (#2290)."""
        self._first_screen_timer.stop()
        self._first_choice = None

    def _first_size(self) -> QtCore.QSize:
        """Return the size of the window on its screen when no layout is stored (#1930).

        It is ``_FIRST_SCREEN_SHARE`` of the available screen, at most ``_FIRST_SIZE_CAP``.
        Where that would cut the section bar or the start page, the window is as large as
        they need, as far as the screen allows. The docks of Curate count too: they show later,
        and never widen the window then (#2144).
        """
        from pyqtgraph.Qt import QtCore

        screen = self._available_size()
        share = QtCore.QSize(
            int(screen.width() * _FIRST_SCREEN_SHARE), int(screen.height() * _FIRST_SCREEN_SHARE)
        )
        room = screen - QtCore.QSize(*screens.FRAME_ROOM)
        return (
            share.boundedTo(QtCore.QSize(*_FIRST_SIZE_CAP))
            .expandedTo(self._first_need)
            .expandedTo(QtCore.QSize(self._curate_need, 0))
            .boundedTo(room)
            .expandedTo(self._window.minimumSizeHint())
        )

    def _dock_width_need(self, dock: Any) -> int:
        """The width ``dock`` shows its controls in unclipped, and its tab group's names whole.

        The Browser's need includes a whole row of the molecule list. An image is drawn at any
        width, so what the images of the Movie and Overlap docks ask for is no need: the Movie
        dock needs its bars, and the Overlap dock its text (#1954).
        """
        from pyqtgraph.Qt import QtWidgets

        need = dock.sizeHint().width()
        if dock is self._browser_dock:
            table = self._molecule_list
            row = table.horizontalHeader().length() + 2 * table.frameWidth()
            bar = table.verticalScrollBar().sizeHint().width()
            # What the panel puts around the table: its margins.
            around = self._dock_content(dock).layout().contentsMargins()
            need = max(need, row + bar + around.left() + around.right())
        elif dock is self._movie_dock_widget:
            need = dock.minimumSizeHint().width()
        elif dock is self._overlap_dock_widget:
            need = max(label.sizeHint().width() for label in dock.findChildren(QtWidgets.QLabel))
        return max([need, *(bar.sizeHint().width() for bar in self._tab_bars(dock))])

    def _tab_bars(self, dock: Any) -> list[Any]:
        """Return the shown tab bar of the group ``dock`` is in, or nothing for a dock alone."""
        from pyqtgraph.Qt import QtCore, QtWidgets

        bars = self._window.findChildren(
            QtWidgets.QTabBar, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly
        )
        return [
            bar
            for bar in bars
            if bar.isVisible()
            and dock.windowTitle() in {bar.tabText(i) for i in range(bar.count())}
        ]

    @property
    def reset_layout_action(self) -> Any:
        """The **View → Reset layout** action."""
        return self._act_reset_layout

    # --- project (open a produced / extracted .tether live, §7.8) ------------

    @property
    def file_menu(self) -> QtWidgets.QMenu:
        """The ``&File`` menu (open or close a ``.tether`` project, and quit)."""
        return self._file_menu

    def _set_read_only_reason(self, reason: str | None) -> None:
        """Keep browse-only state visible and disable the exposed source-write controls.

        It is called when a project opens, when it closes and when the session lock is
        lost, so it also empties the undo and redo lists (#632): they belong to one
        open, writable project.
        """
        self._curation_read_only_reason = reason
        self._clear_undo()
        if reason is None:
            self._read_only_banner.clear()
            self._read_only_banner.hide()
            self._set_lock_recovery(None)
        else:
            self._read_only_banner.setText(f"Read-only project: {reason}")
            self._read_only_banner.show()
        self._own_copy_button.setVisible(reason is not None)
        self._sync_project_write_controls()

    def _set_conflict_copy_warning(self, warning: str | None) -> None:
        """Show ``warning`` in the sync-conflict banner, or clear and hide it for ``None``."""
        if warning is None:
            self._conflict_copy_banner.clear()
            self._conflict_copy_banner.hide()
        else:
            self._conflict_copy_banner.setText(f"Warning: {warning}.")
            self._conflict_copy_banner.show()

    def _sync_project_write_controls(self) -> None:
        """Enable source-project writers only for an idle writable GUI session.

        The Deep-LASI import publishes whole projects, possibly over the loaded one, so
        it is frozen while idealization owns HDF5 as well (#346, ADR-0112). It needs no
        writable session: it writes its own files under each one's writer lock.
        """
        running = self._running_task_reason()
        enabled = self._curation_read_only_reason is None and running is None
        self._unreject_button.setEnabled(enabled)
        if running is not None:
            off = f"Not available: {running}."
        else:
            off = f"Not available: the project is read-only: {self._curation_read_only_reason}"
        self._trace_dock.reject_reason.set_editable(enabled, "" if enabled else off)
        self._trace_dock.tags.set_editable(enabled, "" if enabled else off)
        for entry in (self._act_import, self._act_validate_conditions):
            entry.setEnabled(enabled)
            entry.setToolTip("" if enabled else off)  # "" shows the entry's own text (#2143)
            entry.setStatusTip("" if enabled else off)
            # The line in the menu has the words of Run correction pass…, which is off for the
            # same reason, so the Process menu says it once (#2288).
            why = "" if enabled else self._correction_write_unavailable()
            set_menu_reason(entry, f"Not available: {why}." if why else "")
        self._act_merge_labels.setEnabled(enabled and self._curation_project is not None)
        self._act_import_deeplasi.setEnabled(running is None)
        self._act_import_analysis.setEnabled(running is None)
        self._manual_factor_gate.recheck()
        if self._finish_review_gate is not None:
            self._finish_review_gate.recheck()
        if self._apply_version_gate is not None:
            self._apply_version_gate.recheck()
        for gate in (self._calibration_changed_gate, self._calculate_again_gate):
            if gate is not None:
                gate.recheck()
        for page in self._analysis_pages:
            page.sync_controls()
        self._sync_ranker_controls()
        self._sync_compute_now()
        self._sync_extraction_project()

    def _running_task_reason(self) -> str | None:
        """Why an action waits for the task that runs on the shell's service, else ``None``.

        The service runs the project fit, and also the correction pass, an export, the feature
        values and an extraction into the open project. The text names idealization unless the
        task is known to be another one (#2227).
        """
        from tether.gui.idealize_project import ProjectFit

        if self._idealize_future is None:
            return None
        task = self._tasks.active
        if task is None or isinstance(task.context, ProjectFit):
            return "Idealize in progress; wait for it to finish"
        return "a background task is running; wait for it to finish"

    def _idealization_blocks_write(self, feature: str) -> bool:
        """Report and reject a source-project mutation while another writer owns HDF5.

        The writers are idealization (or another task of the shell's service) and a link
        again of the Import dock (#913), which runs on the dock's own worker.
        """
        if self._linking_again:
            self._status(f"{feature} unavailable: {_RELINK_RUNNING}")
            return True
        running = self._running_task_reason()
        if running is None:
            return False
        self._status(f"{feature} unavailable: {running}")
        return True

    def load_project(
        self, path: str | PathLike[str], *, intensity_quantity: str = "corrected"
    ) -> Project | None:
        """Open a produced / extracted ``.tether`` live in this shell (§7.8, FR-LEGACY).

        Re-wires the running shell's store-backed seams onto ``path`` — the whole-project
        fit (``I``), the Analyze section's plots (#374), the standalone-tMAVEN
        hand-off, the per-molecule overlap view, and the **Conditions…** validation
        target — then loads the store's molecules into the browser + trace
        dock ([`set_molecules`][]). This is the general store↔shell hookup (the
        M2-deferred capability, reusable beyond legacy): a wizard-produced project
        ([`import_deeplasi_bundle`][]) or any extracted ``.tether`` opens live without
        relaunching.

        The GUI acquires and retains the project's single-writer sidecar lock before
        enabling any write seam. A foreign/corrupt/uncreatable lock does not prevent
        browsing: the project opens read-only, write seams stay disabled, and the
        status banner records why. Replacing a project releases the prior session
        lock; [`close`][] releases the current one (after any in-flight idealizer
        write settles). Replacing a project also closes the summary of the last
        correction pass, so [`correction_summary`][] is ``None`` until the next pass.

        Every [`TraceView`][tether.gui.trace_dock.TraceView] carries its ``molecule_key`` so
        the idealize / overlap seams resolve the store row. An **analysis-only** import
        (coordinate-less, ``read_analysis_only_marker`` non-``None``) leaves the overlap
        seam unwired — the spot/overlap view is meaningless without coordinates/patches —
        and surfaces the one-time marker banner. All reads happen before any state is
        mutated, so a failed open (missing / incompatible / unreadable ``.tether``)
        leaves the prior project in place and only reports a status message — the shell
        never crashes on an open. Returns the opened [`Project`][tether.project.core.Project]
        (``None`` on failure).

        A successful open also looks for OneDrive/SharePoint sync-conflict siblings of
        the file ([`conflict_copy_warning`][tether.services.notices.conflict_copy_warning],
        PRD §5.4 detect-and-surface) and names any in the non-blocking
        [`conflict_copy_banner`][]; with none, the banner is hidden. The open never
        waits on, refuses over, or changes a conflict copy.

        The movie switcher lists the project's ``/movies`` rows, and the movies whose files
        can be opened are shown in the embedded napari movie panel, a dock of Curate and
        correct, with each movie's donor and acceptor spots at the stored aperture radius
        (#356; [`movie_panel`][]). An analysis-only import leaves the panel unbuilt and the
        switcher empty. Selecting a molecule then shows its own movie centred on its donor
        spot, and clicking a spot selects its molecule ([`roundtrip`][], #357). The curation
        category vocabulary is **not** re-wired here (the per-condition category list is
        edited through the ``&Conditions`` dialog).
        """
        from tether.project.analysis_import import read_analysis_only_marker
        from tether.project.core import Project
        from tether.project.lock import LockedError
        from tether.services.movies import ProjectMovies, read_project_movies
        from tether.services.notices import conflict_copy_warning

        running = self._running_task_reason()
        if running is not None:
            self._status(f"Open project unavailable: {running}")
            return None
        if self._session_project is not None and self._curation_project is None:
            self._status("Open project unavailable: waiting to release the prior session lock")
            return None
        if self._rollback_session_project is not None:
            self._status("Open project unavailable: waiting to release a rolled-back session lock")
            return None
        if self._recovered_lock is not None:
            self._status("Open project unavailable: waiting to release a recovered project lock")
            return None

        # Do every fallible read BEFORE touching shell state, so a bad open is atomic
        # (the prior project stays wired) — mirroring the catch-and-report contract of
        # the hand-off / import menu methods.
        try:
            opened_project = Project.open(path)
            proj_path = opened_project.path
            reusing_session = (
                self._session_project is not None
                and self._curation_project is self._session_project
                and self._claimed_project_key is not None
                and _project_owner_key(proj_path) == self._claimed_project_key
            )
            if reusing_session:
                # Reopening this shell's existing file (including a hard-link alias)
                # must not replace its retained nonce. Rebuild read/seam state against
                # the lifecycle-bearing handle, then refresh that exact epoch below.
                project = self._session_project
                proj_path = project.path
            else:
                project = opened_project
            marker = read_analysis_only_marker(proj_path)
            analysis_only = marker is not None
            # The frame-time records are read once, here with the other fallible reads: the
            # traces' frame times and the damage warning come from this one read (#1644).
            frame_times, damaged_frame_times = _read_movie_frame_times(proj_path)
            traces = traces_from_store(
                project, intensity_quantity=intensity_quantity, frame_times=frame_times
            )
            overlap = None if analysis_only else make_store_overlap(project)
            # The movie panel's data (#356): the /movies rows with their spots, and the
            # stored aperture radius the overlap view uses too. An analysis-only project
            # leaves the panel unwired (PRD §7.8), whatever /movies holds.
            movies = (
                ProjectMovies(movies=(), aperture_radius=0.0)
                if analysis_only
                else read_project_movies(proj_path)
            )
            idealizer_candidate = make_store_idealizer(project)
            # Export is read-only with respect to the source project, so retain this
            # seam even when the canonical store must open browse-only.
            handoff = make_store_handoff(project)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Open project failed: {exc}")
            return None
        movies = self._with_movie_locations(Path(proj_path), movies)

        recovery = None
        refusal = None
        if reusing_session:
            self._refresh_project_lock()
            if self._curation_project is None or self._session_project is None:
                return None
            claimed_key = self._claimed_project_key
            session_project = project
            writable = True
            read_only_reason = None
            idealizer = idealizer_candidate
        else:
            claimed_key = _claim_gui_project(proj_path, self._project_owner_token)
            session_project = None
            if claimed_key is None:
                writable = False
                read_only_reason = "already open writable in another Tether window"
                idealizer = None
            else:
                try:
                    project.acquire_lock()
                except (LockedError, OSError) as exc:
                    _release_gui_project(claimed_key, self._project_owner_token)
                    claimed_key = None
                    writable = False
                    refusal = f"write lock unavailable: {exc}"
                    if isinstance(exc, LockedError):
                        recovery = _read_lock_recovery(proj_path)
                        refusal = _lock_refusal_text(proj_path, recovery or exc)
                    read_only_reason = _lock_reason(refusal, recovery)
                    idealizer = None
                else:
                    session_project = project
                    try:
                        _probe_project_writable(proj_path)
                    except Exception as exc:  # noqa: BLE001 - fall back to browse-only
                        # Deliberately wider than OSError: this runs after the lock is
                        # held and outside the fallible-reads try above, so anything the
                        # HDF5 layer raises (RuntimeError, ValueError) would otherwise
                        # escape load_project -- breaking the "never crash on open"
                        # contract AND leaking both the sidecar nonce and the
                        # process-local claim, with no handle recorded to release them.
                        try:
                            released = project.release_lock()
                        except OSError:
                            # Retain both handle and process-local claim; the release
                            # timer retries this exact nonce after state goes read-only.
                            pass
                        else:
                            if released:
                                session_project = None
                                _release_gui_project(claimed_key, self._project_owner_token)
                                claimed_key = None
                        writable = False
                        read_only_reason = f"project file is not writable: {exc}"
                        idealizer = None
                    else:
                        writable = True
                        read_only_reason = None
                        idealizer = idealizer_candidate

        prior_session_project = self._session_project
        prior_claimed_key = self._claimed_project_key
        if prior_session_project is not None and prior_session_project is not session_project:
            prior_release_error = None
            prior_epoch_lost = False
            try:
                prior_released = prior_session_project.release_lock()
            except OSError as exc:
                prior_release_error = exc
            else:
                if not prior_released:
                    if prior_session_project._held_lock is None:
                        prior_epoch_lost = True
                    else:
                        prior_release_error = OSError(
                            "prior session lock release was indeterminate"
                        )
            if prior_release_error is not None or prior_epoch_lost:
                if session_project is not None:
                    try:
                        new_released = session_project.release_lock()
                    except OSError:
                        new_released = False
                    if not new_released and session_project._held_lock is not None:
                        self._rollback_session_project = session_project
                        self._rollback_claimed_project_key = claimed_key
                        self._lock_release_timer.start()
                    elif claimed_key != prior_claimed_key:
                        _release_gui_project(claimed_key, self._project_owner_token)
                elif claimed_key != prior_claimed_key:
                    _release_gui_project(claimed_key, self._project_owner_token)
                if prior_epoch_lost:
                    self._lock_refresh_timer.stop()
                    self._reject_active_conditions_dialog()
                    self._drop_idealize_choice()
                    self._curation_project = None
                    self._session_project = None
                    self._claimed_project_key = None
                    self._set_read_only_reason("session lock lost while opening another project")
                    self._idealizer = None
                    self._conditions = None
                    _release_gui_project(prior_claimed_key, self._project_owner_token)
                    self._status(
                        "Open project unavailable: prior session lock was lost; "
                        "current project is read-only"
                    )
                else:
                    self._status(
                        "Open project unavailable: prior session release failed: "
                        f"{prior_release_error}"
                    )
                return None

        if project is not self._curation_project:
            self._drop_idealize_choice()
        self._curation_project = project if writable else None
        self._session_project = session_project
        self._claimed_project_key = claimed_key if session_project is not None else None
        self._set_read_only_reason(read_only_reason)
        self._lock_refusal = refusal
        self._set_lock_recovery(recovery)
        self._idealizer = idealizer
        self._handoff = handoff
        self._overlap_seam = overlap
        self._conditions = project if writable else None
        if writable:
            self._lock_release_timer.stop()
            self._lock_refresh_timer.start()
        else:
            self._lock_refresh_timer.stop()
            if session_project is not None:
                self._lock_release_timer.start()
        # Drop any docks built against a prior project so they rebuild fresh against the
        # new store (no stale overlap view leaking across a re-open).
        self._reset_store_docks()
        self._close_generation_page()
        self._close_correction_summary()
        self._close_manual_factor_dialog()
        # A failure the user declined shows again once a project is opened, the same one too.
        self._failure_declined = None
        # The project being replaced keeps the molecule it shows now (#628).
        self._remember_position()
        self._pending_seeds = {}  # read again with the model sessions
        read_again = self._project_path == Path(proj_path)
        self._project_path = Path(proj_path)
        self._analysis_section.set_project(self._project_path)
        self._show_project_in_prepare()
        self._jobs_panel.refresh()  # a Go to result of this project's section is offered (#2063)
        self._traces_layer = None
        self.refresh_readiness()
        # A project made from imported traces starts in Curate and correct (#897).
        entry = entry_section(self._readiness)
        if entry is not None:
            self.set_section(entry)
        self._intensity_quantity = intensity_quantity
        self._corrections_unread = False
        self._act_close_project.setEnabled(True)
        self._act_save_recipe.setEnabled(True)
        self._export_menu.setEnabled(True)
        movie_note = self._wire_movies(movies)
        # set_molecules selects row 0 → _on_list_row_changed refreshes the overlap dock
        # and sets a per-molecule status; overwrite it with the open outcome afterwards.
        # The rows' states are read once here; actions then update their own rows (#630).
        self.set_molecules(traces, self._read_molecule_states(proj_path))
        # Decide the trace panel's corrected E again now that its traces and their layer are
        # this project's: the readiness read above ran with the previous ones (#362).
        self._traces_layer = intensity_quantity
        self._sync_corrected_view()
        # Then the molecule selected when this project was last closed here, and the
        # project goes to the top of File -> Open recent (#628).
        self._resume_position()
        # Nobody has chosen a molecule yet, so the movie shows whole (#2145).
        row = self._molecule_list.currentRow()
        if 0 <= row < len(self._traces):
            self._focus_movie(row, opened=True)
        # The ranker scores the molecules on a worker; the list stays in file order until the
        # scores arrive, then sorts once (#639).
        self._start_presort(Path(proj_path))
        self._remember(lambda: preferences.add_recent_project(proj_path, self._preferences_file))
        if prior_claimed_key != self._claimed_project_key:
            _release_gui_project(prior_claimed_key, self._project_owner_token)

        name = Path(proj_path).name
        modes = [
            mode
            for enabled, mode in (
                (analysis_only, "analysis-only"),
                (not writable, "read-only"),
            )
            if enabled
        ]
        mode_suffix = f" ({', '.join(modes)})" if modes else ""
        detail = marker.banner if analysis_only else f"{len(traces)} molecule(s)"
        if movie_note is not None:
            detail = f"{detail}; {movie_note}"
        if read_only_reason is not None:
            detail = f"{detail}; {read_only_reason}"
        # Detect-and-surface (§5.4): look for OneDrive/SharePoint conflict siblings on
        # every successful open, writable or browse-only. Advisory only — the helper
        # swallows a directory-listing failure, so this can never fail the open.
        self._set_conflict_copy_warning(conflict_copy_warning(proj_path))
        self._set_personal_copy(None)
        self._status(self._with_no_path_note(f"Opened {name}{mode_suffix} — {detail}"))
        if not analysis_only:
            self._report_damaged_frame_times(damaged_frame_times)
        if read_again:
            self._read_again_line = self._messages.history[-1]
        return project

    def _report_damaged_frame_times(self, damaged: Mapping[str, str]) -> None:
        """Warn of each movie whose frame-time record could not be read (#1612).

        Such a movie's traces have no frame time (a frame-index axis); the warning says so
        instead of dropping the damage silently, and names no movie whose record is sound.
        ``damaged`` is the open's one read of the records (#1644), so the warning matches the
        installed traces and nothing is read after the project is installed.
        """
        from tether.gui.messages import Level

        if not damaged:
            return
        named = "; ".join(f"{movie_id} ({reason})" for movie_id, reason in damaged.items())
        self._status(
            f"Frame time not read for {len(damaged)} movie(s), shown on the frame index: {named}",
            Level.WARNING,
        )

    # --- lock recovery from the read-only banner (#626) -----------------------

    def _set_lock_recovery(self, recovery: Any | None) -> None:
        """Show the banner action ``recovery`` allows and arm its timed re-check."""
        from tether.project.lock import RecoveryAction

        self._lock_recovery = recovery
        self._lock_recovery_timer.stop()
        action = None if recovery is None else recovery.action
        self._recover_button.setVisible(action is RecoveryAction.RECOVER)
        self._take_over_button.setVisible(action is RecoveryAction.TAKE_OVER)
        if recovery is None:
            return
        if recovery.available_at is not None:
            from datetime import UTC, datetime

            wait_s = (recovery.available_at - datetime.now(UTC)).total_seconds()
            wait_ms = int(max(0.0, wait_s) * 1000) + 1000
            self._lock_recovery_timer.start(min(wait_ms, _LOCK_RECOVERY_RECHECK_MAX_MS))
        elif recovery.holder_running:
            # A running holder has no due time, but it can stop (or crash) at any
            # moment; judge it again at the cap so Recover appears once it has (#1123).
            # recover_lock() probes the process again before it takes anything.
            self._lock_recovery_timer.start(_LOCK_RECOVERY_RECHECK_MAX_MS)

    def _recheck_lock_recovery(self) -> None:
        """Judge the refused lock again and refresh the banner and its actions."""
        if (
            self._closed
            or self._project_path is None
            or self._lock_recovery is None
            or self._curation_project is not None
        ):
            return
        recovery = _read_lock_recovery(self._project_path)
        if recovery is None:
            reason = "the lock was released; open the project again to write"
        else:
            # Describe the holder from this verdict, not the refusal at open time:
            # the lock can have been refreshed or taken by another writer since.
            refusal = _lock_refusal_text(self._project_path, recovery)
            self._lock_refusal = refusal
            reason = _lock_reason(refusal, recovery)
        before = self._curation_read_only_reason
        self._set_read_only_reason(reason)
        self._set_lock_recovery(recovery)
        if before is not None and reason != before:
            self._renew_ranker_reason(before, reason)

    def _renew_ranker_reason(self, before: str, reason: str) -> None:
        """Give the Ranker dock the new ``reason`` of the locked project (#2416).

        Each model session, and the line that offers a retrain, took the reason when it was
        made. A session with another reason than ``before`` keeps its own.
        """
        for session in self._model_sessions.values():
            if session.unavailable == before:
                session.unavailable = reason
        panel = self._ranker_panel
        # An offer that stands has the new reason already (`_sync_ranker_controls`).
        if panel is not None and panel.standing_offer is None and before in panel.offer_text:
            panel.set_offer(panel.offer_text.replace(before, reason))
        self._show_condition_model(self._molecule_list.currentRow())

    def recover_project_lock(self) -> Project | None:
        """Take a lock left by a stopped session of this user here, and reopen writable.

        The banner's one-click **Recover** (#626). It is available only when
        [`lock_recovery`][] reports
        [`RecoveryAction.RECOVER`][tether.project.lock.RecoveryAction]: the lock names
        this computer and this user, and its process no longer runs. The reopen uses
        the ``intensity_quantity`` of the open that was refused, so the traces under
        curation keep their layer. Returns the reopened writable project, or ``None``
        with a status message.
        """
        from tether.project.lock import RecoveryAction

        return self._take_project_lock(RecoveryAction.RECOVER, confirmation=None)

    def take_over_project_lock(self, confirmation: str | None = None) -> Project | None:
        """Take a stale foreign lock after a typed confirmation, and reopen writable.

        The banner's **Take over…** (#626). It is available only when
        [`lock_recovery`][] reports
        [`RecoveryAction.TAKE_OVER`][tether.project.lock.RecoveryAction]: another
        computer, another user or a corrupt lock, idle past the staleness timeout
        (PRD §11.2). ``confirmation`` is the typed text; ``None`` asks for it in a
        dialog that warns that the holder's unsaved work can be lost. The text must
        equal the project file name. The reopen uses the ``intensity_quantity`` of
        the open that was refused, as [`recover_project_lock`][] does. Returns the
        reopened writable project, or ``None`` with a status message.
        """
        from tether.project.lock import RecoveryAction

        return self._take_project_lock(RecoveryAction.TAKE_OVER, confirmation=confirmation)

    def _take_project_lock(self, action: Any, *, confirmation: str | None) -> Project | None:
        """Shared body of [`recover_project_lock`][] and [`take_over_project_lock`][]."""
        from tether.project import lock
        from tether.project.lock import LockedError, RecoveryAction

        label = "Recover" if action is RecoveryAction.RECOVER else "Take over"
        running = self._running_task_reason()
        if running is not None:
            self._status(f"{label} unavailable: {running}")
            return None
        recovery = self._lock_recovery
        path = self._project_path
        if path is None or recovery is None or recovery.action is not action:
            self._status(f"{label} unavailable: the project lock does not allow it")
            return None
        if action is RecoveryAction.TAKE_OVER:
            if confirmation is None:
                confirmation = self._ask_take_over_confirmation(path, recovery)
                if confirmation is None:
                    self._status("Take over cancelled")
                    return None
            if confirmation.strip() != path.name:
                self._status(f"Take over cancelled: the typed text does not match {path.name}")
                return None
        try:
            taken, ousted = lock.recover_lock(path, recovery)
        except LockedError as exc:
            what = f"{label} refused because the lock changed"
            self._status(_lock_refusal_text(path, exc, what))
            self._recheck_lock_recovery()
            return None
        except OSError as exc:
            self._status(f"{label} failed: {exc}")
            return None
        # Re-run the open path so every write seam binds to the new session, over the
        # same trace layer the refused open showed (#1097).
        opened = self.load_project(path, intensity_quantity=self._intensity_quantity)
        if opened is None or self._curation_project is None:
            # The reopen is not writable; give back the lock just taken. The release
            # is nonce-checked, so a session lock the reopen took and still holds is
            # not touched. A failed release keeps the record for the retry timer.
            self._recovered_lock = (path, taken)
            if not self._release_recovered_lock_once():
                self._lock_release_timer.start()
            self._status(f"{label} failed: {self._curation_read_only_reason or 'reopen failed'}")
            return None
        holder = (
            "an unknown holder (corrupt lock)"
            if ousted is None
            else f"{ousted.user}@{ousted.host} (pid {ousted.pid})"
        )
        warning = "" if action is RecoveryAction.RECOVER else "; their unsaved work is not merged"
        # The durable record goes in under the new lock, through the writable reopen,
        # so a refused, failed or read-only takeover never writes one (#1099, ADR-0121).
        try:
            self._curation_project.record_lock_takeover(action, taken, ousted)
        except Exception as exc:  # noqa: BLE001 - the takeover stands; say the record failed
            logging.getLogger("tether.project.lock").warning(
                "lock %s on %s: the takeover record was not written: %s", action.value, path, exc
            )
            warning += f"; the takeover record was not written ({exc})"
        self._status(f"{label}: took the lock from {holder}; {path.name} is writable{warning}")
        return opened

    def _ask_take_over_confirmation(self, path: Path, recovery: Any) -> str | None:
        """Ask the user to type the project file name; ``None`` when cancelled."""
        from pyqtgraph.Qt import QtWidgets

        holder = (
            "The lock file is corrupt, so its holder is unknown."
            if recovery.owner is None
            else (
                f"{recovery.owner.user}@{recovery.owner.host} holds this lock "
                f"(pid {recovery.owner.pid}, "
                f"last active {_local_minute(recovery.owner.acquired_at())})."
            )
        )
        text, ok = QtWidgets.QInputDialog.getText(
            self._window,
            "Take over the project lock",
            f"{holder}\n\nIf you take over, this window becomes the only writer. Work "
            "that the holder did not save is lost. It is not merged.\n\n"
            f"Type the project file name, {path.name}, to confirm.",
        )
        return str(text) if ok else None

    # --- personal copy and label merge (#637, PRD §7.5, §7.10) -----------------

    @property
    def own_copy_button(self) -> QtWidgets.QPushButton:
        """The read-only banner's **Curate into my own copy…**, shown with every banner."""
        return self._own_copy_button

    @property
    def merge_labels_action(self) -> Any:
        """**File → Merge labels from…**: on only while the session can write the project."""
        return self._act_merge_labels

    @property
    def personal_copy_of(self) -> Path | None:
        """The locked project whose personal copy this session writes, or ``None``."""
        return self._personal_copy_of

    @property
    def personal_copy_label(self) -> QtWidgets.QLabel:
        """The status-bar label that names the project of a personal copy."""
        return self._personal_copy_label

    def _set_personal_copy(self, source: Path | None) -> None:
        """Name ``source`` in the title and the status bar, or clear both for ``None``."""
        from tether.gui.split_curation import personal_copy_text

        self._personal_copy_of = source
        if source is None or self._project_path is None:
            self._personal_copy_of = None
            self._window.setWindowTitle(_APP_NAME)
            self._personal_copy_label.clear()
            self._personal_copy_label.hide()
            return
        name = self._project_path.name
        self._window.setWindowTitle(f"{name} (personal copy of {source.name}) — {_APP_NAME}")
        self._personal_copy_label.setText(f"Personal copy of {source.name}")
        self._personal_copy_label.setToolTip(personal_copy_text(name, str(source)))
        self._personal_copy_label.show()

    def curate_into_own_copy(
        self, destination: str | PathLike[str] | None = None
    ) -> Project | None:
        """Copy the read-only project into a new file of this curator and open it writable.

        The read-only banner's **Curate into my own copy…** (#637, PRD §7.10). It runs
        [`create_personal_copy`][tether.services.merge_curation.create_personal_copy], which
        only reads the locked project, then opens the copy through [`load_project`][], so the
        session takes the copy's own lock and every write seam binds to it. The title and the
        status bar then name the locked project. ``destination`` is the new file; ``None``
        asks for it, with a free name beside the project that carries the curator name.
        Returns the opened copy, or ``None`` with a status message.
        """
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.split_curation import personal_copy_text
        from tether.services.base import CommandFailed, RequestRefused
        from tether.services.merge_curation import create_personal_copy, suggested_copy_path

        source = self._project_path
        if source is None or self._curation_read_only_reason is None:
            self._status("Curate into my own copy: only for a project that opened read-only")
            return None
        if self._idealization_blocks_write("Curate into my own copy"):
            return None
        if destination is None:  # pragma: no cover - interactive file dialog
            suggested = suggested_copy_path(source, self.curator_name)
            chosen, _ = QtWidgets.QFileDialog.getSaveFileName(
                self._window, "Curate into my own copy", str(suggested), _TETHER_FILTER
            )
            if not chosen:
                self._status("Curate into my own copy cancelled")
                return None
            destination = chosen
        try:
            copy = create_personal_copy(source, Path(destination))
        except (RequestRefused, CommandFailed) as exc:
            self._status(f"Curate into my own copy refused: {exc}")
            return None
        opened = self.load_project(copy.path, intensity_quantity=self._intensity_quantity)
        if opened is None:
            return None
        if self._curation_project is None:
            self._status(
                f"Curate into my own copy: {copy.path.name} opened read-only: "
                f"{self._curation_read_only_reason}"
            )
            return opened
        self._set_personal_copy(copy.source)
        self._status(
            f"{personal_copy_text(copy.path.name, copy.source.name)} — {copy.molecules} molecule(s)"
        )
        return opened

    def merge_labels_from(
        self,
        paths: Sequence[str | PathLike[str]] | None = None,
        *,
        confirm: Callable[[Sequence[Any]], bool] | None = None,
    ) -> Any | None:
        """Merge the human labels of split files into this project, after a preview.

        **File → Merge labels from…** (#637, PRD §7.5). ``paths`` are the split files;
        ``None`` asks for them. The preview
        ([`preview`][tether.services.merge_curation.preview]) is shown first, and nothing is
        written unless the person chooses **Merge**; ``confirm`` replaces the dialog and
        gets the previews. A file that is not a split of this project is refused before the
        preview. The merge runs under the session lock
        ([`merge_held`][tether.services.merge_curation.merge_held]) and only while the preview
        is still what the person saw: a file that changed since then stops it before any
        write. The merge is append-only, and a molecule where two curators disagree keeps this
        project's decision. Afterwards the list, the Analyze plot and the readiness show the
        new states, and the status line says what was added and which ranker models need a
        retrain. The undo list is emptied, also when a later file fails after earlier files
        merged: its entries were recorded before the merge changed the labels.
        Returns the [`MergeOutcome`][tether.services.merge_curation.MergeOutcome], or
        ``None`` with a status message.
        """
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.split_curation import MergePreviewDialog, outcome_text
        from tether.services.base import CommandFailed, RequestRefused
        from tether.services.merge_curation import merge_held, preview

        project = self._curation_project
        if project is None or self._project_path is None:
            reason = self._curation_read_only_reason or "open a project you can write"
            self._status(f"Merge labels unavailable: {reason}")
            return None
        if self._idealization_blocks_write("Merge labels"):
            return None
        if paths is None:  # pragma: no cover - interactive file dialog
            chosen, _ = QtWidgets.QFileDialog.getOpenFileNames(
                self._window, "Merge labels from", str(self._project_path.parent), _TETHER_FILTER
            )
            if not chosen:
                self._status("Merge labels cancelled")
                return None
            paths = chosen
        sources = [Path(path) for path in paths]
        try:
            previews = preview(self._project_path, sources)
        except RequestRefused as exc:
            self._status(f"Merge labels refused: {exc}")
            return None
        if confirm is None:  # pragma: no cover - interactive modal dialog
            accepted = MergePreviewDialog(previews, parent=self._window).exec()
        else:
            accepted = confirm(previews)
        if not accepted:
            self._status("Merge labels cancelled: nothing was written")
            return None
        try:
            outcome = merge_held(project, sources, expected=previews)
        except RequestRefused as exc:  # refused before any write: the undo list still holds
            self._status(f"Merge labels failed: {exc}")
            self._states_refresh_due = True
            self._refresh_states_if_due()
            return None
        except CommandFailed as exc:
            # The files before the failed one stay merged, so the undo list is stale too.
            self._clear_undo()
            self._refresh_after_merge()
            self._status(f"Merge labels failed: {exc}")
            return None
        self._clear_undo()
        self._refresh_after_merge()
        self._status(outcome_text(outcome, len(sources)))
        return outcome

    def _refresh_after_merge(self) -> None:
        """Show the merged labels in the list, on Analyze and in the readiness (#1883).

        An adopted reject leaves the analysis population, and a merge can put a finished
        review back. While Analyze shows, its plot is drawn at once and without a summary:
        the queued redraw would put its summary over what the merge says.
        """
        self._states_refresh_due = True
        self._refresh_states_if_due()
        if self._section == ANALYZE_SECTION:
            self._analysis_refresh_timer.stop()
            self._analysis_section.refresh(announce=False)
        else:
            self._queue_analysis_refresh()
        self._queue_readiness_refresh()

    # --- session-lock state (read-only) ---------------------------------------
    #
    # Public, read-only views of the single-writer session state that
    # `load_project`, the lock-refresh timer and the release-retry timer
    # maintain. They expose state for inspection only: none has a setter, and none
    # changes the lock or the session.

    @property
    def curation_project(self) -> Project | None:
        """The writable project this shell curates, or ``None`` when no write is allowed.

        ``None`` before any project opens, while the loaded project is browse-only
        (see [`read_only_reason`][]), after the session lock is lost, and after
        [`close`][]. Only this project receives curation, idealization, conditions
        and return-leg writes.
        """
        return self._curation_project

    @property
    def session_project(self) -> Project | None:
        """The project whose session lock this shell holds or has yet to release.

        Usually the same object as [`curation_project`][]. It stays set after the
        project becomes browse-only or the shell closes while a release of its lock
        is still pending ([`lock_release_pending`][]), and is ``None`` once that
        release succeeds or no lock was taken.
        """
        return self._session_project

    @property
    def holds_project_claim(self) -> bool:
        """``True`` while this shell owns the in-process claim on its session project.

        The claim stops a second Tether window in the same process from opening the
        same file (or a hard-link alias of it) writable. It is dropped together
        with the session lock.
        """
        return self._claimed_project_key is not None

    @property
    def rollback_session_project(self) -> Project | None:
        """A project whose lock a failed project switch left held, or ``None``.

        When [`load_project`][] cannot release the prior session's lock, it gives
        up the switch and keeps the prior project; if it then also cannot release
        the lock just taken on the new project, that project is kept here until the
        release-retry timer frees it.
        """
        return self._rollback_session_project

    @property
    def holds_rollback_claim(self) -> bool:
        """``True`` while the in-process claim of [`rollback_session_project`][] is held."""
        return self._rollback_claimed_project_key is not None

    @property
    def read_only_reason(self) -> str | None:
        """Why the loaded project is browse-only, or ``None`` when writes are not blocked.

        The same text the Browser's read-only banner shows ([`read_only_banner`][]),
        for example a lock held by another session or a lost session lock.
        """
        return self._curation_read_only_reason

    @property
    def lock_refresh_active(self) -> bool:
        """``True`` while the timer that refreshes the writable session lock runs."""
        return bool(self._lock_refresh_timer.isActive())

    @property
    def lock_refresh_interval_ms(self) -> int:
        """The session-lock refresh period in milliseconds (well inside the stale timeout)."""
        return int(self._lock_refresh_timer.interval())

    @property
    def lock_release_pending(self) -> bool:
        """``True`` while a session or rollback lock still waits on the release-retry timer.

        Not only a failure signal: the timer also runs, for example, after
        [`close`][] deferred the release because an idealization still writes to
        the project, as well as after a release attempt failed.
        """
        return bool(self._lock_release_timer.isActive())

    def _refresh_project_lock(self) -> None:
        """Refresh the writable session lock or fail closed to read-only browsing."""
        from tether.project.lock import LockedError

        project = self._curation_project
        if self._closed or project is None:
            self._lock_refresh_timer.stop()
            return
        try:
            project.refresh_lock()
        except (LockedError, OSError) as exc:
            self._lock_refresh_timer.stop()
            lost = f"session lock lost: {exc}"
            if isinstance(exc, LockedError):
                lost = _lock_refusal_text(project.path, exc, "session lock lost")
            self._close_model_sessions(keep=lost)  # the Ranker dock gives the banner's reason
            self._reject_active_conditions_dialog()
            self._drop_idealize_choice()
            self._curation_project = None
            self._set_read_only_reason(lost)
            self._show_condition_model(self._molecule_list.currentRow())
            if self._prepare_waits:
                self._extraction.new_choice.setChecked(True)
            else:
                self._show_project_in_prepare()
            self._idealizer = None
            self._conditions = None
            if self._idealize_future is None:
                self._retry_session_release()
            self._status(f"Project became read-only: {self._curation_read_only_reason}")
            return
        # The model files' locks of this owner-curator session go stale like the project's.
        before = [session.unavailable for session in self._model_sessions.values()]
        for session in self._model_sessions.values():
            session.refresh()
            if session.release_pending:  # the lock was lost, and could not be released either
                self._close_model_session(session)
        if before != [session.unavailable for session in self._model_sessions.values()]:
            self._show_condition_model(self._molecule_list.currentRow())  # a model's lock is lost
            self._sync_ranker_controls()

    def _retry_session_release(self) -> None:
        """Release a disabled session's held nonce, retrying transient I/O failures."""
        models_released = self._retry_model_releases()
        # The early return below keeps the timer for either of the two.
        rollback_released = self._release_rollback_session_once() and models_released
        if self._curation_project is not None or self._idealize_future is not None:
            if rollback_released:
                self._lock_release_timer.stop()
            else:
                self._lock_release_timer.start()
            return
        release_future = self._session_release_future
        if release_future is not None:
            if not release_future.done():
                self._lock_release_timer.start()
                return
            self._session_release_future = None
        if not self._release_session_once() or not rollback_released:
            self._lock_release_timer.start()
            return
        self._lock_release_timer.stop()

    def _release_recovered_lock_once(self) -> bool:
        """Release a lock a failed recovery reopen left held; ``False`` to retry."""
        from tether.project import lock

        with self._session_release_lock:
            recovered = self._recovered_lock
            if recovered is None:
                return True
            path, taken = recovered
            try:
                # Nonce-checked: a no-op once a later open re-took the lock.
                released = lock.release(path, taken)
                if not released:
                    # As Project.release_lock: forget the record only when a
                    # readable sidecar proves the lock is gone or no longer ours.
                    current = lock.read_lock(path)
                    if current is not None and current.nonce == taken.nonce:
                        return False
            except (OSError, lock.CorruptLockError):
                return False
            self._recovered_lock = None
            return True

    def _release_rollback_session_once(self) -> bool:
        """Release a failed project-switch rollback without dropping its lifecycle."""
        if not self._release_recovered_lock_once():
            return False
        with self._session_release_lock:
            project = self._rollback_session_project
            if project is not None:
                try:
                    released = project.release_lock()
                except OSError:
                    return False
                if not released and project._held_lock is not None:
                    return False
                self._rollback_session_project = None
            _release_gui_project(
                self._rollback_claimed_project_key,
                self._project_owner_token,
            )
            self._rollback_claimed_project_key = None
            return True

    def _release_session_once(self) -> bool:
        """Attempt one thread-safe nonce release, retaining lifecycle state on failure."""
        with self._session_release_lock:
            project = self._session_project
            if project is not None:
                try:
                    released = project.release_lock()
                except OSError:
                    return False
                if not released and project._held_lock is not None:
                    return False
                self._session_project = None
            _release_gui_project(self._claimed_project_key, self._project_owner_token)
            self._claimed_project_key = None
            return True

    def _reset_store_docks(self) -> None:
        """Discard the lazily-built overlap / Ranker / movie docks so a re-open rebuilds them."""
        self._analysis_refresh_timer.stop()
        self._readiness_refresh_timer.stop()
        self._held_reads.clear()
        self._stop_movie_job()
        self._keep_dock_sizes()
        self._reset_movie_panel()
        for dock_attr, widget_attr in (
            ("_overlap_dock", "_overlap_dock_widget"),
            ("_ranker_panel", "_ranker_dock"),
            ("_similar_panel", "_similar_dock"),
        ):
            widget = getattr(self, widget_attr)
            if widget is not None:
                self._event_filter.remove_scope_widget(widget)
                self._detach_section_dock(widget)
            dock = getattr(self, dock_attr)
            if dock is not None:
                dock.close()
            setattr(self, dock_attr, None)
            setattr(self, widget_attr, None)
        self._fit_again(CURATE_SECTION)
        self._forget_similar()

    def _open_project_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        """Menu entry: pick a ``.tether`` project, then open it live (§7.8)."""
        from pyqtgraph.Qt import QtWidgets

        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, "Open .tether project", "", _TETHER_FILTER
        )
        if not path:
            self._status("Open project cancelled")
            return
        self.load_project(path)

    def open_dropped(self, paths: list[Path]) -> Project | None:
        """Open one dropped ``.tether`` file through [`load_project`][] (#629).

        Anything else — another file type, or more than one file — is refused with
        one status message and opens nothing.
        """
        if len(paths) != 1:
            self._status("Drop refused: drop one .tether project file at a time")
            return None
        path = paths[0]
        if path.suffix.lower() != ".tether":
            self._status(f"Drop refused: {path.name} is not a .tether project file")
            return None
        return self.load_project(path)

    @property
    def project_path(self) -> Path | None:
        """The path of the open project, or ``None`` when no project is open."""
        return self._project_path

    @property
    def readiness(self) -> Any | None:
        """The readiness record of the open project, or ``None`` (#896).

        It is [`project_status`][tether.services.status.project_status], the function that
        ``tether status`` prints, read when the project opened or at the last
        [`refresh_readiness`][]. ``None`` when no project is open or the read failed.
        """
        return self._readiness

    def refresh_readiness(self) -> Any | None:
        """Read the readiness of the open project again and return it (#896)."""
        from tether.services.status import project_status

        if self._project_path is None:
            self._readiness = None
        else:
            try:
                self._readiness = project_status(self._project_path)
            except Exception:  # noqa: BLE001 - an open never fails on this read
                self._readiness = None
        self._sync_guided()
        self._sync_corrected_view()
        self._reload_generation_page()
        self._follow_confirmation()
        return self._readiness

    def _sync_corrected_view(self) -> None:
        """Allow or refuse corrected E in the trace panel and on Analyze, by the state (#362).

        The reason comes from
        [`corrected_view_refusal`][tether.services.corrections.corrected_view_refusal] of the
        correction state the last readiness read found; with a project open and no readiness
        read, the state is unknown and corrected E stays off. Apparent E is always available.

        Where the state allows it, the trace panel also needs traces that load_project read
        from the background-subtracted layer, and reads their stored α and γ again first
        ([`_refresh_corrections`][]), so it draws the factors the store held at the last
        readiness read; while that read fails, its corrected E stays off. Analyze reads the
        store itself.
        """
        from tether.gui.corrected_review import refusal_words
        from tether.services.corrections import corrected_view_refusal

        if self._project_path is None:
            refusal: str | None = _NO_PROJECT_CORRECTED_TEXT
        elif self._readiness is None:
            refusal = _UNREAD_CORRECTION_STATE_TEXT
        else:
            refusal = refusal_words(corrected_view_refusal(self._readiness.correction_state))
        trace_refusal = refusal
        if refusal is None:
            if self._traces_layer == "raw":
                trace_refusal = _RAW_LAYER_CORRECTED_TEXT
            elif self._traces_layer != "corrected":
                trace_refusal = _UNKNOWN_LAYER_CORRECTED_TEXT
            else:
                self._refresh_corrections()
                if self._corrections_unread:
                    trace_refusal = _UNREAD_FACTORS_CORRECTED_TEXT
        self._trace_dock.set_corrected_refusal(trace_refusal)
        self._analysis_section.set_corrected_refusal(refusal)

    def _refresh_corrections(self) -> None:
        """Give the loaded traces their stored α and γ again (#362).

        It runs after a correction pass and, while corrected E is allowed, at each readiness
        read ([`_sync_corrected_view`][]). Each trace takes the factors of its own
        ``/molecules`` row ([`correction_factors`][tether.services.curation.correction_factors])
        only where that row carries the trace's ``molecule_key``; a trace whose row is not its
        own takes none. The shown trace keeps its overlays and window, and only its corrected E
        changes. A failed read marks the factors unread, which keeps the trace panel's
        corrected E off until a read succeeds. Only traces that load_project read from the
        background-subtracted layer take factors; raw-layer traces, and views handed to
        [`set_molecules`][], take none.
        """
        from dataclasses import replace

        if self._project_path is None or not self._traces or self._traces_layer != "corrected":
            return
        try:
            stored = correction_factors(self._project_path)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            from tether.gui.messages import Level

            if not self._corrections_unread:
                self._status(
                    f"Corrected E: the correction factors could not be read: {exc}",
                    Level.WARNING,
                )
            self._corrections_unread = True
            return
        self._corrections_unread = False
        for i, trace in enumerate(self._traces):
            row = self._store_row(i)
            own_row = row < len(stored) and stored[row][0] == trace.molecule_key
            correction = stored[row][1] if own_row else None
            if correction == trace.correction:
                continue
            self._traces[i] = replace(trace, correction=correction)
            shown = self._trace_dock.trace
            if (
                i == self._current_index
                and shown is not None
                and shown.molecule_key == trace.molecule_key
            ):
                self._trace_dock.set_correction(correction)

    def _reload_generation_page(self) -> None:
        """Read the lists of the open reconciliation page again after a write (#923).

        An accept or reject in the trace view also confirms a carried molecule, so the page
        must not keep showing it as waiting.
        """
        page = self._generation_page
        if page is None or self._project_path is None:
            return
        from tether.services.reconcile import read_reconciliations

        try:
            page.set_reconciliations(read_reconciliations(self._project_path))
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Reconcile trace generations: the lists could not be read: {exc}")

    def close_project(self) -> bool:
        """Close the open project and release its session lock; show the start page.

        Refused (returns ``False`` with a status message) while a background task runs, as
        [`load_project`][] is. The lock release takes the same nonce-safe
        route as a lock-loss fallback: a transient failure keeps the handle and the
        release timer retries it. It also closes the summary of the last correction
        pass, so [`correction_summary`][] is ``None`` afterwards (#1393).
        """
        if self._project_path is None:
            self._status("Close project: no project is open")
            return False
        running = self._running_task_reason()
        if running is not None:
            self._status(f"Close project unavailable: {running}")
            return False
        name = self._project_path.name
        self._remember_position()
        self._reject_active_conditions_dialog()
        self._drop_idealize_choice()
        self._close_generation_page()
        self._lock_refresh_timer.stop()
        self._curation_project = None
        self._set_read_only_reason(None)
        self._set_conflict_copy_warning(None)
        self._set_personal_copy(None)
        self._idealizer = None
        self._handoff = None
        self._overlap_seam = None
        self._conditions = None
        self._reset_store_docks()
        self._close_correction_summary()
        self._close_manual_factor_dialog()
        self._failure_declined = None
        self._project_path = None
        self._pending_seeds = {}
        self._analysis_section.set_project(None)
        self._show_project_in_prepare()
        self._jobs_panel.refresh()  # no section result is offered with no project (#2063)
        self._readiness = None
        self._corrections_unread = False
        self._sync_guided()
        self._sync_corrected_view()
        self._act_close_project.setEnabled(False)
        self._act_save_recipe.setEnabled(False)
        self._export_menu.setEnabled(False)
        self.set_molecules([])
        # The start page is the page of Curate and correct, so show that section.
        self.set_section(CURATE_SECTION)
        self._retry_session_release()
        self._status(f"Closed {name}")
        return True

    def quit(self) -> None:
        """Close the shell — releasing the session lock as a window close does — and quit."""
        self.close()
        _quit_application()

    # --- start page + Help menu (#629) -------------------------------------

    @property
    def start_page(self) -> Any:
        """The [`StartPage`][tether.gui.start_page.StartPage] shown while nothing is loaded."""
        return self._start_page

    @property
    def start_page_visible(self) -> bool:
        """Whether the start page fills the window: Curate and correct shows, nothing loaded."""
        return (
            self._section == CURATE_SECTION
            and self._curate_stack.currentWidget() is self._start_page.widget
        )

    def _sync_start_page(self) -> None:
        """Show the start page while nothing is loaded, with the project docks hidden."""
        empty = self._project_path is None and not self._traces
        if empty:
            # The list File -> Open recent has (#1929); the page reads it again as it shows.
            self._start_page.set_recent_projects(self.recent_projects())
        self._curate_stack.setCurrentWidget(
            self._start_page.widget if empty else self._trace_dock.widget
        )
        self._hold_project_docks(empty)

    def new_project_from_movie(self, paths: Iterable[str | Path] | None = None) -> bool:
        """Start page: show Prepare and add the movies of a new project to its Import list.

        **New project from a movie** (#1929) is the first step for a user who has a movie
        and no project: it shows the Prepare section and asks for the movies, which go to
        the Import list as **Add movies…** puts them there; extraction then writes the
        project. ``paths`` stands in for the file dialog. It writes nothing itself; it
        returns whether the movies started to be read (``False`` when none is chosen).
        """
        from tether.gui.messages import Level

        if PREPARE_SECTION not in self._sections.visible_ids:
            self._status(
                "New project from a movie: the Prepare section is not shown", Level.WARNING
            )
            return False
        self.set_section(PREPARE_SECTION)
        if paths is None:
            paths = self._ask_new_project_movies()
        files = [Path(p) for p in paths]
        if not files:
            self._status("New project from a movie: no movie chosen")
            return False
        # With a project open, the page would add the movie to it (#352).
        self.extraction.new_choice.setChecked(True)
        return bool(self.import_page.add_movies(files))

    def _ask_new_project_movies(self) -> list[str]:  # pragma: no cover - interactive dialog
        """Ask for the movies of a new project, as Prepare's **Add movies…** does."""
        from pyqtgraph.Qt import QtWidgets

        from tether.services.movies import movie_file_suffixes

        suffixes = " ".join(f"*{s}" for s in movie_file_suffixes())
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self._window, "New project from a movie", "", f"Movies ({suffixes});;All files (*)"
        )
        return list(paths)

    @property
    def help_menu(self) -> QtWidgets.QMenu:
        """The ``&Help`` menu (documentation, shortcuts, log folder, About)."""
        return self._help_menu

    def _sync_help_menu(self) -> None:
        from tether.gui import about

        self._act_log_folder.setVisible(about.log_folder() is not None)

    def open_documentation(self) -> bool:
        """Open the installed version's documentation in the web browser."""
        from tether.gui import about

        url = about.docs_url()
        opened = about.open_external(url)
        self._status(f"Opened {url}" if opened else f"Could not open {url}")
        return opened

    def open_tutorial(self) -> bool:
        """Open the tutorial of the installed version's documentation."""
        from tether.gui import about

        url = about.docs_url(page="tutorial/")
        opened = about.open_external(url)
        self._status(f"Opened {url}" if opened else f"Could not open {url}")
        return opened

    def open_sample_data(self, folder: str | Path | None = None) -> bool:
        """**Help → Open sample data**: copy the tutorial movie and open it in Prepare (#665).

        See [`open_sample_data`][tether.gui.sample_data.open_sample_data]; ``folder`` stands in
        for the question to the user.
        """
        return sample_data.open_sample_data(self, folder)

    # --- help of each page, dock and dialog, and the first-use hints (#1938) --------------

    def open_help(self, topic: Any) -> bool:
        """Open the guide of ``topic`` (a [`HelpTopic`][tether.gui.help_links.HelpTopic]).

        This is the one place that opens a help address, and only a help control or F1 calls
        it, so the window makes no request for help before the user asks for it.
        """
        from tether.gui import about

        url = topic.url()
        opened = about.open_external(url)
        self._status(f"Opened {url}" if opened else f"Could not open {url}")
        return opened

    def page_help_topic(self) -> Any | None:
        """The topic F1 opens: the dock that has the keyboard focus, else the section shown."""
        from pyqtgraph.Qt import QtWidgets

        from tether.gui import help_links

        widget = QtWidgets.QApplication.focusWidget() or self._window.focusWidget()
        while widget is not None:
            if isinstance(widget, QtWidgets.QDockWidget):
                topic = help_links.DOCK_TOPICS.get(widget.objectName())
                if topic is not None:
                    return topic
            widget = widget.parentWidget()
        return help_links.SECTION_TOPICS.get(self._section)

    def open_page_help(self) -> bool:
        """**Help → Help for this page** (F1): open the guide of [`page_help_topic`][]."""
        topic = self.page_help_topic()
        return self.open_documentation() if topic is None else self.open_help(topic)

    def section_help_button(self, section_id: str) -> Any | None:
        """The ? of ``section_id`` on the section bar, or ``None`` when it has no guide."""
        action = self._section_help.get(section_id)
        return None if action is None else self._section_bar.widgetForAction(action)

    def _sync_section_help(self) -> None:
        for section_id, action in self._section_help.items():
            action.setVisible(section_id == self._section)

    def _give_dock_help(self, dock_widget: Any) -> None:
        """Give a dock its title bar with a ? when the help table names it (#1938)."""
        from tether.gui import help_links

        topic = help_links.DOCK_TOPICS.get(dock_widget.objectName())
        if topic is not None:
            help_links.dock_title_bar(dock_widget, topic, self.open_help)

    @property
    def hint_card(self) -> Any | None:
        """The first-use hint that shows now, or ``None``."""
        card = self._hint_card
        return card if card is not None and not card.isHidden() else None

    def _show_hint(self, section_id: str) -> None:
        """Show the first-use hint of ``section_id`` if it has never shown here (#1938).

        A hint shows only while the window shows, only when the shell was built with
        ``first_use_hints`` and a preferences file, and once on this computer: it is kept as
        shown when it shows. Another section's hint goes away first.
        """
        from tether.gui import help_links

        if self._hint_card is not None:
            self._hint_card.hide()
            self._hint_card.deleteLater()
            self._hint_card = None
        if (
            not self._first_use_hints
            or self._preferences_file is None
            or not self._window.isVisible()
        ):
            return
        hint = help_links.SECTION_HINTS.get(section_id)
        if hint is None or section_id in preferences.hints_shown(self._preferences_file):
            return
        if not self._remember(
            lambda: preferences.record_hint_shown(section_id, self._preferences_file)
        ):
            return
        title = self._sections.get(section_id).title
        self._hint_card = help_links.hint_card(
            self._section_stack, title, hint, lambda: self._status(f"The {title} hint is hidden")
        )
        self._place_hint()
        self._hint_card.show()

    def _place_hint(self) -> None:
        """Put the hint where it covers no control that the section needs first (#2649).

        On Analyze and with a trace on show it starts at the top of the plots, under the
        controls. Prepare has controls down to its middle, so there the hint is at the foot of
        the part that scrolls, above **Preview** and **Extract…**.
        """
        if self._hint_card is None:
            return
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.help_links import place_hint_card

        below = foot = None
        if self._section == ANALYZE_SECTION:
            below = self._analysis_figure
        elif self._section == CURATE_SECTION:
            below = self._trace_dock.graphics
        elif self._section == PREPARE_SECTION:
            foot = self.extraction.widget.findChild(QtWidgets.QScrollArea).viewport()
        for widget in (below, foot):
            if widget is not None:
                self._help_watcher.watch_page(widget)
        place_hint_card(self._hint_card, self._section_stack, below, foot)

    @property
    def first_use_hints(self) -> bool:
        """Whether this shell shows first-use hints: built with them and keeping preferences."""
        return self._first_use_hints and self._preferences_file is not None

    def show_hints_again(self) -> bool:
        """Forget which first-use hints have shown, so each shows again (#1938).

        The hint of the section that shows now shows at once. ``False`` when the shell keeps
        no preferences or the write fails.
        """
        if not self._remember(lambda: preferences.reset_hints(self._preferences_file)):
            return False
        self._status("The first-use hints will show again")
        self._show_hint(self._section)
        return True

    def open_log_folder(self) -> bool:
        """Open the log folder in the file manager, when it exists."""
        from pyqtgraph.Qt import QtCore

        from tether.gui import about

        folder = about.log_folder()
        if folder is None:
            self._status("No log folder yet")
            return False
        opened = about.open_external(QtCore.QUrl.fromLocalFile(str(folder)).toString())
        self._status("Opened the log folder" if opened else "Could not open the log folder")
        return opened

    def show_about(self) -> Any:
        """Show the About box (version, commit, the three stacks, and **Copy**)."""
        from tether.gui.about import AboutDialog

        # A fresh box each time, so the sidecar line follows a changed environment.
        if self._about is not None:
            self._about.dialog.close()
            self._about.dialog.deleteLater()
        self._about = AboutDialog(parent=self._window)
        self._about.show()
        return self._about

    # --- dialogs -------------------------------------------------------------

    def show_cheatsheet(self) -> CheatSheetOverlay:
        """Show the shipped keyboard cheat-sheet (refreshed from the live keymap)."""
        self._cheatsheet.show()
        return self._cheatsheet

    def show_keymap_editor(self) -> KeymapEditor:
        """Open the keyboard-shortcut editor over the live keymap (#635).

        **Save** puts the edited keymap in effect at once and writes the keymap file.
        """
        from tether.gui.keymap_editor import KeymapEditor

        if self._keymap_editor is not None:
            self._keymap_editor.dialog.close()
            self._keymap_editor.dialog.deleteLater()
        self._keymap_editor = KeymapEditor(
            self._keymap,
            parent=self._window,
            on_save=self.apply_keymap,
            taken=self._menu_chords(),
            unavailable=DEFERRED_ACTIONS,
            file_path=self._keymap_file,
        )
        self._keymap_editor.show()
        return self._keymap_editor

    def apply_keymap(self, keymap: Keymap) -> bool:
        """Put ``keymap``'s bindings in effect now and save them; ``True`` if saved.

        The live keymap object is updated in place, so the event filter and the
        cheat-sheet read the new keys at once. A failed write keeps the new keys for this
        session and says so in the status bar; it never raises.
        """
        self._keymap.bindings = dict(keymap.bindings)
        self._cheatsheet.refresh()
        self._sync_menu_keys()
        self._sync_next_step()  # it names the accept and reject keys (#1935)
        if self._keymap_file is None:
            self._status("Keyboard shortcuts changed for this session (no keymap file to save to)")
            return False
        try:
            self._keymap.save(self._keymap_file)
        except OSError as exc:
            self._status(f"Keyboard shortcuts changed for this session, but not saved: {exc}")
            return False
        self._status(f"Keyboard shortcuts saved to {self._keymap_file}")
        return True

    def _menu_chords(self) -> dict[tuple[int, int], str]:
        """Every single-key shortcut the window's menus own, with the command's name.

        That is each menu command's shortcut and each menu-bar title's mnemonic (Alt+F for
        File on Windows and Linux; macOS has none), since Qt hands both to the menu before
        the curation filter sees the key.
        """
        from pyqtgraph.Qt import QtGui

        from tether.gui.curation import _as_int

        chords: dict[tuple[int, int], str] = {}

        def add(sequence: Any, name: str) -> None:
            if sequence.count() != 1:
                return
            combined = sequence[0]
            chord = (_as_int(combined.key()), _as_int(combined.keyboardModifiers()))
            chords.setdefault(chord, name)

        for action in self._window.findChildren(QtGui.QAction):
            name = action.text().replace("&", "").rstrip("…") or "a menu command"
            for sequence in action.shortcuts():
                add(sequence, name)
        for action in self._window.menuBar().actions():
            title = action.text().replace("&", "")
            add(QtGui.QKeySequence.mnemonic(action.text()), f"{title} menu")
        return chords

    def _picker_categories(self) -> list[str]:
        """The category list the overflow picker offers.

        A writable project supplies the selected molecule's persisted class lookup.
        Without one, use the shell's ``categories`` argument.
        """
        project = self._curation_project
        row = self._molecule_list.currentRow()
        trace = self._traces[row] if 0 <= row < len(self._traces) else None
        if project is None or trace is None or trace.molecule_key is None:
            return list(self._categories)
        try:
            stored = stored_molecule(project.path, trace.molecule_key, row=self._store_row(row))
            classes = project.class_lookup(stored.condition_id).classes
            return [classes[index] for index in sorted(classes)]
        except Exception as exc:  # noqa: BLE001 - show the lookup failure without guessing
            self._status(f"Category lookup failed: {exc}")
            return []

    def show_overflow_picker(self) -> OverflowCategoryPicker:
        """Open the overflow category picker; on accept, dispatch the assignment.

        It lists the selected molecule's condition's categories beyond the ``1``–``9``
        keys, and the chosen class is stored like a number key's (#359).
        """
        picker = OverflowCategoryPicker(self._picker_categories(), parent=self._window)
        chosen = picker.exec()
        if chosen is not None:
            self._controller.dispatch(Command(CurationAction.ASSIGN_CATEGORY, chosen))
        return picker

    # --- hand-off (standalone-tMAVEN round trip, §7.4/§5.3) ------------------

    @property
    def handoff_menu(self) -> QtWidgets.QMenu:
        """The ``&Process`` menu, which holds the hand-off and the return-leg import."""
        return self._handoff_menu

    def hand_off_to_tmaven(
        self, out_path: str | PathLike[str], *, molecule_keys: list[str] | None = None
    ) -> HandoffManifest | None:
        """Export molecules to an SMD the standalone tMAVEN GUI opens (``None`` = all).

        Returns the manifest, or ``None`` (with a status message) when no project is
        loaded or the export fails — the shell must never crash on a hand-off.
        """
        if self._handoff is None:
            self._status("Hand-off: load a project with extracted molecules first")
            return None
        try:
            manifest = self._handoff.hand_off(molecule_keys, out_path)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Hand-off failed: {exc}")
            return None
        self._status(f"Handed off {manifest.n_molecules} molecule(s) to {Path(out_path).name}")
        return manifest

    def import_return_leg(
        self, smd_path: str | PathLike[str], *, model_path: str | PathLike[str] | None = None
    ) -> AppliedReconcile | None:
        """Preview a returning SMD, show the reconcile prompt, apply the accepted subset.

        Returns what was committed, or ``None`` when no project is loaded, the preview
        fails, the user cancels, or the commit fails (each surfaced as a status message,
        never a crash). ``model_path`` (a returning tMAVEN model) enables the dialog's
        idealization-import option; the same path threads through preview and apply.
        The apply is bound to the previewed report, so an SMD or model file saved again
        while the prompt is open fails the commit with a message naming the file, and
        nothing is written (#1775). When the window and class write after an imported
        model is refused or fails, the message names the model that stays in the project;
        the same import again keeps that model and writes the rest (#1776).
        """
        from tether.gui.reconcile import ReconcileDialog

        if self._idealization_blocks_write("Import"):
            return None
        if self._curation_read_only_reason is not None:
            self._status(
                f"Import unavailable: project is read-only: {self._curation_read_only_reason}"
            )
            return None
        if self._handoff is None:
            self._status("Import: load a project with extracted molecules first")
            return None
        store_session = self._session_project is not None
        try:
            report = self._handoff.preview(smd_path, model_path=model_path)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Return-leg preview failed: {exc}")
            return None
        decision = ReconcileDialog(report, parent=self._window).exec()
        if decision is None:
            self._status("Return-leg import cancelled")
            return None
        # A modal event loop keeps the lock-refresh timer alive. Another writer can
        # steal ownership while the curator is deciding, so revalidate immediately
        # after the dialog and before the return leg opens the project for mutation.
        if self._idealization_blocks_write("Import"):
            return None
        if self._curation_read_only_reason is not None:
            self._status(
                f"Import unavailable: project is read-only: {self._curation_read_only_reason}"
            )
            return None
        if store_session:
            if self._curation_project is not None:
                self._refresh_project_lock()
            if self._curation_project is None:
                reason = self._curation_read_only_reason or "session writer ownership was lost"
                self._status(f"Import unavailable: project is read-only: {reason}")
                return None
        try:
            # Bound to the report the prompt showed: an SMD or model saved again while the
            # prompt was open is refused, never applied as other values (#1775).
            applied = self._handoff.apply(
                smd_path, decision, model_path=model_path, previewed=report
            )
        except handoff_service.PartialReturnLeg as exc:
            # The model landed: refresh what reads it, and say what was not written.
            self._queue_readiness_refresh()
            self._queue_states_refresh()
            self._status(f"Return-leg import incomplete: {exc}")
            return None
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Return-leg import failed: {exc}")
            return None
        summary = _applied_summary(applied)
        if store_session and applied.windows_applied:
            assert self._session_project is not None  # store_session
            try:
                keys_by_id = {trace.molecule_id: trace.molecule_key for trace in report.matched}
                keys = (keys_by_id[molecule_id] for molecule_id in applied.windows_applied)
                self._show_stored_windows(self._session_project.path, keys)
            except Exception as exc:  # noqa: BLE001 - the import stands; say what is not shown
                summary = f"{summary}; the trace view could not reread the windows: {exc}"
        self._queue_readiness_refresh()
        self._queue_states_refresh()  # a return leg can change labels, windows and fits
        self._status(summary)
        return applied

    def _hand_off_dialog(self) -> None:
        """Menu entry: pick a destination SMD, then hand off every extracted molecule.

        The native Windows dialog appends the filter's first extension to a bare name;
        the Qt dialog used on Linux returns the name as typed (#568). So the shell does
        it itself: a path without an ``.hdf5`` or ``.smd`` suffix gets ``.hdf5``, and
        the SMD filter can then find the file again on every OS.

        The dialog's own replace prompt checked the name as typed, not the suffixed
        one, so when the suffix changes the path and that file already exists the
        shell asks before replacing it; the export would otherwise overwrite it.
        """
        from pyqtgraph.Qt import QtWidgets

        if self._handoff is None:
            self._status("Hand-off: load a project with extracted molecules first")
            return
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._window, "Hand to tMAVEN (SMD)", self._folders.suggest("handoff"), _SMD_FILTER
        )
        if not out_path:
            self._status("Hand-off cancelled")
            return
        self._folders.remember("handoff", out_path)
        smd_path = _with_smd_suffix(out_path)
        if smd_path != out_path and Path(smd_path).exists():
            buttons = QtWidgets.QMessageBox.StandardButton
            answer = QtWidgets.QMessageBox.question(
                self._window,
                "Hand to tMAVEN (SMD)",
                f"{Path(smd_path).name} already exists. Do you want to replace it?",
                buttons.Yes | buttons.No,
                buttons.No,
            )
            if answer != buttons.Yes:
                self._status("Hand-off cancelled")
                return
        self.hand_off_to_tmaven(smd_path)

    def save_recipe(self, path: str | Path) -> Path | None:
        """Write the open project's actions as the recipe file ``path`` (#899).

        The recipe holds the requests of the project's completed jobs, in order, with
        each path relative to the recipe's folder where that is possible
        ([`tether.services.recipe.recipe_from_project`][]). Returns the path written, or
        ``None`` (with a status message) when there is nothing to save or the write failed.
        """
        from tether.services.recipe import RecipeError, recipe_from_project, write_recipe

        if self._project_path is None:
            self._status("Save as recipe: open a project first")
            return None
        try:
            requests = recipe_from_project(self._project_path)
            written = write_recipe(path, requests)
        except (RecipeError, OSError) as exc:
            self._status(f"Save as recipe: {exc}")
            return None
        self._status(f"Saved the recipe {written.name} ({len(requests)} step(s))")
        return written

    # --- File -> Export (#621): the project exports, on the background-task service ---

    def _build_export_menu(self) -> None:
        from tether.gui.exports import MENU_TEXT
        from tether.services.exports import ExportKind

        self._export_menu = self._file_menu.addMenu("&Export")
        self._export_dialog: Any | None = None
        for kind in ExportKind:
            action = self._export_menu.addAction(MENU_TEXT[kind])
            action.triggered.connect(lambda _checked=False, k=kind: self.show_export_dialog(k))
        self._export_menu.setEnabled(False)

    @property
    def export_menu(self) -> QtWidgets.QMenu:
        """The **File → Export** menu (#621)."""
        return self._export_menu

    @property
    def export_dialog(self) -> Any | None:
        """The open export dialog ([`show_export_dialog`][]), or ``None``."""
        return self._export_dialog

    def show_export_dialog(self, kind: Any) -> Any | None:
        """Open the dialog of the export *kind* ([`tether.services.exports.ExportKind`][]).

        Its **Export** starts [`export_project`][] with the choice; **Cancel** writes
        nothing. ``None``, with a status message, when no project is open.
        """
        from tether.gui.exports import TITLES, ExportDialog

        if self._project_path is None:
            self._status(f"{TITLES[kind]}: open a project first")
            return None
        if self._export_dialog is not None:
            self._export_dialog.dialog.close()
        # The list can show the ranker's order, so its row can differ from the /molecules row.
        row = self._molecule_list.currentRow()
        key = self._traces[row].molecule_key if 0 <= row < len(self._traces) else None
        molecule = None if key is None else (self._store_row(row), key)
        dialog = ExportDialog(kind, self._project_path, molecule=molecule, parent=self._window)
        self._export_dialog = dialog

        # A finished dialog is deleted: a hidden one can stay the active window (offscreen).
        def accepted() -> None:
            self._export_dialog = None
            dialog.dialog.deleteLater()
            self.export_project(dialog.request())

        def rejected() -> None:
            self._export_dialog = None
            dialog.dialog.deleteLater()
            self._status(f"{TITLES[kind]}: cancelled, nothing was written")

        dialog.dialog.accepted.connect(accepted)
        dialog.dialog.rejected.connect(rejected)
        dialog.dialog.open()
        return dialog

    def export_project(self, request: Any) -> bool:
        """Start the export *request* ([`tether.services.exports.ExportRequest`][]).

        It runs [`run_export`][tether.services.exports.run_export] on the background-task service
        with **Cancel**. The export only reads the project, so it takes no lock and the
        project stays open; every project write waits for it, as for the project fit.
        Returns whether it started; a refusal is a status message.
        """
        from tether.gui.exports import TITLES
        from tether.services.exports import run_export

        title = TITLES[request.kind]
        if self._project_path is None:
            self._status(f"{title}: open a project first")
            return False
        if self._tasks.busy:
            self._status(f"{title} unavailable: a background task is running; wait for it")
            return False
        self._status(f"{title}…")
        started = self._tasks.start(
            run_export,
            self._project_path,
            request,
            context=request,
            label=title,
            on_finished=self._finish_export,
            cancellable=True,
        )
        self._sync_project_write_controls()
        return started is not None

    def _finish_export(self, outcome: TaskOutcome) -> None:
        """Report a finished export on the main thread; its result offers **Open folder**."""
        from tether.gui.exports import OPEN_FOLDER, TITLES
        from tether.gui.messages import Level
        from tether.gui.tasks import TaskState
        from tether.services.exports import error_text, export_message

        self._sync_project_write_controls()
        if self._curation_project is None:
            self._retry_session_release()
        title = TITLES[outcome.context.kind]
        if outcome.state is TaskState.CANCELLED:
            self._status(f"{title}: cancelled, nothing was written")
        elif outcome.state is not TaskState.DONE:
            self._status(f"{title} failed: {error_text(outcome.error)}", Level.ERROR)
        else:
            written = outcome.value.path
            self._messages.post(
                export_message(outcome.value),
                Level.INFO,
                action=(OPEN_FOLDER, lambda: self.open_export_folder(written)),
            )

    def open_export_folder(self, written: str | os.PathLike[str]) -> bool:
        """Open the folder of the exported file ``written``: **Open folder** (#1979)."""
        from tether.gui.exports import open_export_folder

        opened, folder = open_export_folder(written)
        self._status(f"Opened {folder}" if opened else f"Could not open {folder}")
        return opened

    def _save_recipe_dialog(self) -> None:
        """Menu entry: choose where the recipe goes, then [`save_recipe`][]."""
        from pyqtgraph.Qt import QtWidgets

        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._window,
            "Save as recipe",
            self._folders.suggest("recipe"),
            "Tether recipe (*.json)",
        )
        if not out_path:
            self._status("Save as recipe cancelled")
            return
        self._folders.remember("recipe", out_path)
        add_suffix = not out_path.lower().endswith(".json")
        recipe_path = Path(out_path + ".json" if add_suffix else out_path)
        if add_suffix and recipe_path.exists():
            buttons = QtWidgets.QMessageBox.StandardButton
            answer = QtWidgets.QMessageBox.question(
                self._window,
                "Save as recipe",
                f"{recipe_path.name} already exists. Do you want to replace it?",
                buttons.Yes | buttons.No,
                buttons.No,
            )
            if answer != buttons.Yes:
                self._status("Save as recipe cancelled")
                return
        self.save_recipe(recipe_path)

    def _import_dialog(self) -> None:  # pragma: no cover - interactive file dialog
        """Menu entry: pick the returning SMD (+ optional model), then reconcile."""
        from pyqtgraph.Qt import QtWidgets

        if self._idealization_blocks_write("Import"):
            return
        if self._curation_read_only_reason is not None:
            self._status(
                f"Import unavailable: project is read-only: {self._curation_read_only_reason}"
            )
            return
        if self._handoff is None:
            self._status("Import: load a project with extracted molecules first")
            return
        smd_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, "Import returning SMD", "", _SMD_FILTER
        )
        if not smd_path:
            self._status("Return-leg import cancelled")
            return
        model_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self._window, "tMAVEN model to import (optional — Cancel to skip)", "", _SMD_FILTER
        )
        self.import_return_leg(smd_path, model_path=model_path or None)

    # --- conditions (M4 annotation: confirm/correct provisional ids, §7.6) ---

    @property
    def conditions_menu(self) -> QtWidgets.QMenu:
        """The ``&Process`` menu, which holds **Conditions…** (validate, correct, merge)."""
        return self._conditions_menu

    def _reject_active_conditions_dialog(self) -> None:
        """Close a modal conditions editor before a lost session can write unlocked."""
        active = self._active_conditions_dialog
        if active is not None:
            with suppress(RuntimeError):
                active.dialog.reject()

    def _guard_conditions_write(self) -> None:
        """Require the retained session nonce immediately before a dialog write."""
        from tether.project.lock import LockedError

        project = self._curation_project
        if project is None:
            raise RuntimeError("condition editor is no longer writable")
        try:
            project._assert_held_lock()
        except (LockedError, OSError):
            # The loss may occur entirely between heartbeat ticks. Route it through
            # the normal fail-closed state transition before refusing this write.
            self._refresh_project_lock()
            raise

    def _validate_conditions_dialog(self) -> None:  # pragma: no cover - interactive dialog
        """Menu entry: open the condition validation / confirm-correct / merge dialog (§7.6)."""
        from tether.gui.conditions import ConditionValidationDialog

        if self._idealization_blocks_write("Conditions validation"):
            return
        if self._conditions is None:
            self._status("Conditions: load a project first")
            return
        dialog = None
        failure: Exception | None = None
        # The dialog opens at the detail level of the window and follows a change of it
        # while it is open (#2039). Simple is the dialog's own default.
        expert_kwargs = {"expert": True} if self._detail.expert else {}

        def _follow_level(_level: str) -> None:
            if dialog is not None:
                dialog.set_expert(self._detail.expert)

        self._detail.changed.connect(_follow_level)
        try:
            dialog = ConditionValidationDialog(
                self._conditions,
                writer_guard=self._guard_conditions_write,
                parent=self._window,
                **self._labeler_kwargs(),
                **expert_kwargs,
            )
            self._active_conditions_dialog = dialog
            dialog.exec()
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            failure = exc
        finally:
            # A closed dialog stays a child of the window: it must not read the project again.
            self._detail.changed.disconnect(_follow_level)
            if self._active_conditions_dialog is dialog:
                self._active_conditions_dialog = None
        self._follow_corrected_conditions()  # also after a failure: a correction can be stored
        if failure is not None:
            self._status(f"Conditions validation failed: {failure}")
            return
        self._sync_tag_completions()  # the dialog may have added condition tags (#634)
        if self._curation_read_only_reason is not None:
            return
        self._status("Conditions validation closed")

    # --- corrections (the correction pass, §7.2, #360) -----------------------

    @property
    def corrections_menu(self) -> QtWidgets.QMenu:
        """The ``&Process`` menu, which holds the corrections entries (#360)."""
        return self._corrections_menu

    @property
    def correction_pass_action(self) -> Any:
        """The **Run correction pass…** action of the Process menu (#360)."""
        return self._act_correction_pass

    @property
    def correction_summary(self) -> Any | None:
        """The [`CorrectionSummaryDialog`][tether.gui.corrections.CorrectionSummaryDialog].

        It is the summary of the last correction pass, or ``None`` before the first one.
        Closing the project or opening another one closes the summary and resets this to
        ``None`` until the next pass (#1393).
        """
        return self._correction_summary

    def _close_correction_summary(self) -> None:
        """Close the summary of the last pass when the project it describes goes (#1393).

        The summary shows no project name or path, so a summary left open after the
        project is closed, or after another one is opened, reads as the new project's.
        """
        summary = self._correction_summary
        self._correction_summary = None
        if summary is not None:
            with suppress(RuntimeError):  # the window already deleted the dialog
                summary.close()

    def _correction_pass_unavailable(self) -> str | None:
        """Why the correction pass cannot start now, or ``None`` when it can.

        It needs an idle, writable session, a correction state of
        [`PASS_STATES`][tether.services.corrections.PASS_STATES] and no manual factor
        ([`pass_refusal`][tether.services.corrections.pass_refusal], read now, with no lock).
        """
        from tether.gui.corrected_review import refusal_words
        from tether.services.corrections import pass_refusal

        reason = self._correction_write_unavailable()
        if reason is not None or self._curation_project is None:
            return reason
        try:
            return refusal_words(pass_refusal(self._curation_project.path))
        except Exception as exc:  # noqa: BLE001 - a state that cannot be read refuses the pass
            return f"the correction state could not be read: {exc}"

    def _correction_write_unavailable(self) -> str | None:
        """Why no correction write can start now: a busy or browse-only session, else ``None``."""
        if self._idealize_future is not None:
            return "a background task is running; wait for it to finish"
        if self._linking_again:
            return _RELINK_RUNNING
        if self._curation_project is None:
            reason = self._curation_read_only_reason or "load a writable project first"
            prefix = "project is read-only: " if self._curation_read_only_reason else ""
            return f"{prefix}{reason}"
        return None

    def _require_correction_pass(self) -> RequirementGate:
        """Gate **Run correction pass…** by an open project and the pass's rule (#1966).

        Outside [`PASS_STATES`][tether.services.corrections.PASS_STATES] its reason is its
        line of [`STATE_REQUIREMENTS`][tether.gui.requirements.STATE_REQUIREMENTS].
        """
        from tether.services.corrections import pass_refusal

        return self.require(
            self._act_correction_pass,
            PROJECT_OPEN,
            rule=lambda: self._correction_event_unavailable(pass_refusal, "correction-pass"),
        )

    def sync_correction_controls(self) -> None:
        """Enable **Run correction pass…** from the correction state, with the reason if not.

        The Process menu calls this each time it opens; its gate also follows each read of
        the readiness.
        """
        self._correction_pass_gate.recheck()

    def run_correction_pass(self, *, apparent_e_only: bool = False) -> bool:
        """Start the correction pass over the open project; return whether it started.

        The pass is [`compute_corrected_fret`][tether.project.correct.compute_corrected_fret]
        over every molecule, through
        [`run_correction_pass`][tether.services.corrections.run_correction_pass]. It runs on
        the background-task service (#343), so idealization and every other project write
        are frozen until it ends. Its writes are bound to the retained session lock: the
        write guard asserts the exact nonce held when the pass started, so a lock stolen
        while it runs refuses the publish. When it ends, the summary shows field by field
        ([`correction_summary`][]). A refusal is a status message and starts nothing.
        """
        from tether.services.corrections import run_correction_pass

        verb = "Correction pass"
        if self._curation_project is not None:
            self._refresh_project_lock()
        reason = self._correction_pass_unavailable()
        project = self._curation_project
        if reason is None and project is not None:
            try:
                nonce = project._assert_held_lock()
            except Exception:  # noqa: BLE001 - fail closed: any doubt about ownership refuses
                self._refresh_project_lock()
                reason = self._curation_read_only_reason or "the session lock is not held"
        if reason is not None or project is None:
            self._status(f"{verb} unavailable: {reason}")
            return False

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        claimed = self._claimed_project_key
        token = self._project_owner_token

        # The publish replaces the file, and the new file has no owner key until the claim
        # moves to it after the pass. The path is held from now until then, so another
        # window in this process cannot claim the new file in between.
        publishing = _hold_publishing_path(project.path, token)

        def task() -> CorrectionPassResult:
            # The window's key moves here too, before the task settles: a window closed
            # while the pass ran abandons the task, and its release after the task then
            # frees the new key. Open and close project are refused while a task runs, so
            # nothing else changes the key meanwhile.
            try:
                return run_correction_pass(
                    project.path, apparent_e_only=apparent_e_only, write_guard=guard
                )
            finally:
                rebound = _rebind_gui_project(claimed, project.path, token)
                if rebound != claimed:
                    self._claimed_project_key = rebound
                _drop_publishing_path(publishing, token)

        self._status("Running the correction pass…")
        started = self._tasks.start(
            task,
            context=project.path,
            label="Correction pass",
            on_finished=self._finish_correction_pass,
        )
        if started is None:
            _drop_publishing_path(publishing, token)
        self._sync_project_write_controls()
        return started is not None

    def _finish_correction_pass(self, outcome: TaskOutcome) -> None:
        """Apply a finished correction pass on the main thread: show it, or say why not."""
        from tether.gui.corrected_review import refusal_words, state_words
        from tether.gui.corrections import BANNER_FAILURE
        from tether.gui.messages import Level
        from tether.gui.tasks import TaskState

        self._sync_project_write_controls()
        if self._curation_project is None:
            self._retry_session_release()
        if outcome.state is not TaskState.DONE:
            # A lost lock is one way to fail: the refresh turns the window read-only then,
            # and does nothing while the lock is still held.
            self._refresh_project_lock()
            why = refusal_words(str(outcome.error))
            self._status(f"Correction pass failed: {why}", Level.ERROR)
            return
        self._queue_readiness_refresh()
        self._queue_states_refresh()  # a changed correction method makes a fit stale (#1423)
        self._refresh_corrections()  # corrected E draws the factors the pass stored (#362)
        self.sync_correction_failure_banner()
        result = outcome.value
        summary = self._show_correction_summary(result)
        s = result.summary
        line = (
            f"Correction pass: {s.n_corrected + s.n_manual} of {s.n_molecules} molecules "
            f"corrected, {s.n_apparent} in apparent E. Corrections: {state_words(result.state)}"
        )
        if summary.banner_kind == BANNER_FAILURE:
            self._status(f"{line}. {summary.banner.text()}", Level.WARNING)
        else:
            self._status(line)

    def _show_correction_summary(self, result: CorrectionPassResult) -> Any:
        """Show the summary of a finished pass in place of the last one, and return it."""
        from tether.gui.corrections import CorrectionSummaryDialog

        self._close_correction_summary()
        summary = CorrectionSummaryDialog(result, parent=self._window)
        self._correction_summary = summary
        summary.show()
        return summary

    def _correction_pass_dialog(self) -> None:  # pragma: no cover - interactive dialog
        """Menu entry: ask whether to keep apparent E by choice, then run the pass."""
        from pyqtgraph.Qt import QtWidgets

        box = QtWidgets.QMessageBox(self._window)
        box.setWindowTitle("Run correction pass")
        box.setText(
            "Stamp each molecule's correction method from its leakage factor α and γ. "
            "A molecule without a valid factor stays in apparent E."
        )
        only = QtWidgets.QCheckBox("Apparent E only (keep every molecule in apparent E)")
        box.setCheckBox(only)
        box.setStandardButtons(
            QtWidgets.QMessageBox.StandardButton.Ok | QtWidgets.QMessageBox.StandardButton.Cancel
        )
        if box.exec() != QtWidgets.QMessageBox.StandardButton.Ok:
            self._status("Correction pass cancelled")
            return
        self.run_correction_pass(apparent_e_only=only.isChecked())

    # --- a total correction failure and its recovery (§7.2, #361) --------------

    @property
    def correction_failure_banner(self) -> QtWidgets.QWidget:
        """The Browser banner of a total correction failure (#361).

        [`sync_correction_failure_banner`][] shows it while the open project records one
        ([`correction_failure`][tether.services.corrections.correction_failure]), with its
        text and its two recovery actions ([`correction_failure_actions`][]). It never
        blocks the window, and it is a widget of its own beside the
        [`read_only_banner`][], so both can show at once.
        """
        return self._failure_banner

    @property
    def correction_failure_text(self) -> QtWidgets.QLabel:
        """The text of [`correction_failure_banner`][]."""
        return self._failure_text

    @property
    def correction_failure_actions(self) -> tuple[QtWidgets.QPushButton, QtWidgets.QPushButton]:
        """The two recovery actions: **Load a donor-only sample…** and **Enter α and γ…**."""
        return (self._donor_only_button, self._manual_factor_button)

    @property
    def keep_apparent_e_button(self) -> QtWidgets.QPushButton:
        """**Keep apparent E**, which declines both actions ([`keep_apparent_e`][])."""
        return self._keep_apparent_button

    @property
    def correction_failure(self) -> Any | None:
        """The [`CorrectionFailure`][tether.services.corrections.CorrectionFailure] last read.

        ``None`` when no project is open, or it records no failure, or it could not be read.
        """
        return self._correction_failure

    @property
    def manual_factor_dialog(self) -> Any | None:
        """The open manual α and γ dialog, or ``None``.

        A [`ManualFactorDialog`][tether.gui.corrections.ManualFactorDialog].
        """
        return self._manual_factor_dialog

    def sync_correction_failure_banner(self) -> None:
        """Show the banner for the failure the open project records, or hide it.

        A read with no lock, so a browse-only window shows it too (its manual entry is off).
        It runs with each read of the readiness, and right after a correction write. A failure
        the user declined stays hidden until the project records another one, or until the
        project is closed or opened again.
        """
        from tether.gui.corrections import failure_banner_text
        from tether.services.corrections import correction_failure

        failure = None
        path = self._project_path
        if path is not None:
            try:
                failure = correction_failure(path)
            except Exception:  # noqa: BLE001 - a store that cannot be read shows no banner
                failure = None
        self._correction_failure = failure
        if failure is None or (path, failure.key) == self._failure_declined:
            self._failure_text.clear()
            self._failure_text.setAccessibleName("")
            self._failure_banner.hide()
        else:
            text = failure_banner_text(failure)
            self._failure_text.setText(text)
            # The accessible name replaces the shown text for a screen reader.
            self._failure_text.setAccessibleName(f"Correction failure: {text}")
            self._failure_banner.show()
        self._manual_factor_gate.recheck()

    def keep_apparent_e(self) -> bool:
        """Decline both recovery actions: hide the banner and write nothing (#361).

        The project stays as it is, in its correction state. A condition that failed keeps
        the method ``apparent-E (corrections unavailable)`` its molecules carry. In
        CALIBRATION_BLOCKED, which shows the banner when no condition failed too, each
        molecule keeps the method it carries, and the status says so. Returns whether a
        shown failure was declined.
        """
        from tether.gui.corrected_review import state_words

        failure, path = self._correction_failure, self._project_path
        if failure is None or path is None:
            return False
        self._failure_declined = (path, failure.key)
        self.sync_correction_failure_banner()
        if failure.conditions:
            self._status(
                "Kept apparent E: no factor was applied, and the project is as it was. "
                "Apparent-E analysis stays possible."
            )
        else:
            self._status(
                "Declined: no factor was applied, and the project is as it was. Corrections: "
                f"{state_words(failure.state)}. Apparent-E analysis stays possible."
            )
        return True

    def load_donor_only_sample(self, paths: Any | None = None) -> bool:
        """Recovery action: add the movies of a donor-only sample to Prepare's Import list.

        Without ``paths`` it asks for the movies, and returns whether their read started. Only
        a movie whose file name carries the donor-only marker (``Cy3_only``, set off by
        underscores or spaces) is added, since Tether reads any other as a FRET or
        acceptor-only movie; the others are named in a warning. When one is added, it opens
        Prepare, where the Import dock's worker reads the movies. Tether does not estimate α
        from the sample itself: the α measured on it comes back through **Enter α and γ…**
        with the sample as its source. It writes nothing to the open project, and it is open
        in a browse-only window too.
        """
        from tether.gui.messages import Level
        from tether.services.corrections import donor_only_dye

        if paths is None:
            paths = self._ask_donor_only_movies()
        files = [Path(p) for p in paths]
        if not files:
            self._status("Load a donor-only sample: no movie chosen")
            return False
        marked = [f for f in files if donor_only_dye(f.name)]
        unmarked = [f.name for f in files if not donor_only_dye(f.name)]
        started = False
        if marked:
            if PREPARE_SECTION in self._sections.visible_ids:
                self.set_section(PREPARE_SECTION)
            started = self.import_page.add_movies(marked)
        if started:
            self._status(
                f"Load a donor-only sample: reading {len(marked)} movie(s) into the Import "
                "list. Once they are listed, extract them into a project of their own with "
                "donor-anchored colocalization, then enter the α measured on them under "
                "Enter α and γ."
            )
        if unmarked:
            self._status(
                f"Load a donor-only sample: not added: {', '.join(unmarked)}. A donor-only "
                "movie needs the donor-only marker Cy3_only in its file name, set off by "
                "underscores or spaces (as in WCBN_Cy3_only_001.tif). Rename a movie only if "
                "it is of a donor-only sample, then load it again.",
                Level.WARNING,
            )
        return started

    def _ask_donor_only_movies(self) -> list[str]:  # pragma: no cover - interactive dialog
        """Ask for the movies of a donor-only sample."""
        from pyqtgraph.Qt import QtWidgets

        from tether.services.movies import movie_file_suffixes

        suffixes = " ".join(f"*{s}" for s in movie_file_suffixes())
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self._window,
            "Load a donor-only sample",
            "",
            f"Movies ({suffixes});;All files (*)",
        )
        return list(paths)

    def _manual_factors_unavailable(self) -> str | None:
        """Why **Enter α and γ…** is off: the session, or nothing to recover from (#361)."""
        reason = self._correction_write_unavailable()
        if reason is not None:
            return reason
        if self._correction_failure is None:
            return "the project records no correction failure"
        if not self._correction_failure.conditions:
            return "no condition failed, so no condition takes the values here"
        return None

    def show_manual_factor_dialog(self) -> Any | None:
        """Open the dialog of the manual α and γ (#361); return it, or ``None`` if off.

        It lists only the conditions that failed, the first one chosen (#1769): a corrected
        condition, or one kept in apparent E by choice, is not offered. **Apply** runs
        [`apply_manual_factors`][]; a refusal shows in the dialog.
        """
        from tether.gui.corrections import ManualFactorDialog, ManualFactors

        reason = self._manual_factors_unavailable()
        failure, project = self._correction_failure, self._curation_project
        if reason is not None or failure is None or project is None:
            self._status(f"Enter α and γ unavailable: {reason}")
            return None
        conditions = failure.conditions

        def submit(values: ManualFactors) -> str | None:
            if values.gamma is None:  # pragma: no cover - the dialog requires a γ
                return "γ: enter a number"
            if self.apply_manual_factors(
                condition_id=values.condition_id,
                alpha=values.alpha,
                gamma=values.gamma,
                source=values.source,
            ):
                return None
            return self.messages.latest.text

        self._close_manual_factor_dialog()
        dialog = ManualFactorDialog(
            conditions, submit, failed=failure.conditions, state=failure.state, parent=self._window
        )
        self._manual_factor_dialog = dialog
        dialog.dialog.finished.connect(lambda _result: self._forget_manual_factor_dialog(dialog))
        dialog.show()
        return dialog

    def _forget_manual_factor_dialog(self, dialog: Any) -> None:
        """Forget the manual α and γ dialog once it closes, unless another one replaced it."""
        if self._manual_factor_dialog is dialog:
            self._manual_factor_dialog = None

    def _close_manual_factor_dialog(self) -> None:
        """Close the manual α and γ dialog with the project its conditions belong to."""
        dialog = self._manual_factor_dialog
        self._manual_factor_dialog = None
        if dialog is not None:
            with suppress(RuntimeError):  # the window already deleted the dialog
                dialog.close()

    def apply_manual_factors(
        self, *, condition_id: str, alpha: float | None, gamma: float, source: str
    ) -> bool:
        """Apply a manual α and γ to one condition, in the background; return whether it started.

        It is [`apply_override`][tether.services.corrections.apply_override]: the pass with
        the override, which stamps the condition's molecules ``manual``, and the event that
        leaves the blocked state, with the values and their ``source``, published together.
        Every value is checked first
        ([`override_refusal`][tether.services.corrections.override_refusal]), so a γ that is
        not above 0 is refused before anything is written. It runs on the background-task
        service bound to the session lock, as [`run_correction_pass`][] does. A refusal is a
        status message and starts nothing.
        """
        from tether.gui.corrected_review import refusal_words
        from tether.services.corrections import apply_override, override_refusal

        verb = "Enter α and γ"
        if self._curation_project is not None:
            self._refresh_project_lock()
        reason = self._manual_factors_unavailable()
        project = self._curation_project
        if reason is None and project is not None:
            try:
                reason = refusal_words(
                    override_refusal(
                        project.path,
                        condition_id=condition_id,
                        alpha=alpha,
                        gamma=gamma,
                        source=source,
                    )
                )
            except Exception as exc:  # noqa: BLE001 - a store that cannot be read refuses
                reason = f"the project could not be read: {exc}"
        if reason is None and project is not None:
            try:
                nonce = project._assert_held_lock()
            except Exception:  # noqa: BLE001 - fail closed: any doubt about ownership refuses
                self._refresh_project_lock()
                reason = self._curation_read_only_reason or "the session lock is not held"
        if reason is not None or project is None:
            self._status(f"{verb} unavailable: {reason}")
            return False

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        claimed = self._claimed_project_key
        token = self._project_owner_token
        # The pass publishes a new file, as the correction pass does: hold the path until
        # the window's claim moves to it.
        publishing = _hold_publishing_path(project.path, token)

        def task() -> CorrectionPassResult:
            try:
                return apply_override(
                    project,
                    condition_id=condition_id,
                    alpha=alpha,
                    gamma=gamma,
                    source=source,
                    write_guard=guard,
                )
            finally:
                rebound = _rebind_gui_project(claimed, project.path, token)
                if rebound != claimed:
                    self._claimed_project_key = rebound
                _drop_publishing_path(publishing, token)

        self._status("Applying the manual α and γ…")
        started = self._tasks.start(
            task,
            context=project.path,
            label="Manual α and γ",
            on_finished=self._finish_manual_factors,
        )
        if started is None:
            _drop_publishing_path(publishing, token)
        self._sync_project_write_controls()
        return started is not None

    def _finish_manual_factors(self, outcome: TaskOutcome) -> None:
        """Apply finished manual factors on the main thread: say what changed, or why not."""
        from tether.gui.corrected_review import refusal_words, state_words
        from tether.gui.corrections import condition_label
        from tether.gui.messages import Level
        from tether.gui.tasks import TaskState

        self._sync_project_write_controls()
        if self._curation_project is None:
            self._retry_session_release()
        if outcome.state is not TaskState.DONE:
            self._refresh_project_lock()
            self.sync_correction_failure_banner()
            why = refusal_words(str(outcome.error))
            self._status(f"Enter α and γ failed: {why}", Level.ERROR)
            return
        self._queue_readiness_refresh()
        self._queue_states_refresh()  # a changed factor makes a fit stale (#1423)
        self.sync_correction_failure_banner()
        result = outcome.value
        # It was a correction pass: its summary replaces the one of the pass that failed.
        self._show_correction_summary(result)
        # A pass in which no molecule took the values publishes nothing and fails above.
        target = result.summary.override_condition_id
        (counts,) = (c for c in result.summary.conditions if c.condition_id == target)
        self._status(
            f"Enter α and γ: {counts.n_manual} of {counts.n_molecules} molecules of "
            f"{condition_label(target)} corrected with the manual values. Corrections: "
            f"{state_words(result.state)}"
        )

    def _build_factor_review(self) -> Any:
        """Curate and correct's Factor review dock (#930): the three correction review pages."""
        from tether.gui.factor_review import FactorReviewDock

        self._factor_review = FactorReviewDock(
            project_path=lambda: self._project_path,
            write_unavailable=self._correction_write_unavailable,
            run_write=self.run_correction_write,
            status=self._status,
            load_donor_only=lambda: self.load_donor_only_sample(),
            enter_override=lambda: self.show_manual_factor_dialog(),
            override_unavailable=self._manual_factors_unavailable,
        )
        # Off with no project open, then by each control's own rule (#898).
        self._factor_review.gate_controls(self.require)
        return self._factor_review.widget

    def show_factor_review(self) -> None:
        """Bring the Factor review dock to the front (Process → Review factors, #930).

        The keyboard goes with it, to the list of its pages (#2272). With nothing loaded the
        dock stays hidden, and the status bar says why (#1931).
        """
        if self._held(self._factor_review_dock):
            self._status("Review factors: open or import a project first")
            return
        self._factor_review_dock.show()
        self._factor_review_dock.raise_()
        self._factor_review_dock.activateWindow()  # a floating dock is a window of its own
        self._factor_review.focus_page_list()

    @property
    def factor_review_dock(self) -> Any:
        """The dock that holds the [`factor_review`][] pages, a tab beside the Browser."""
        return self._factor_review_dock

    @property
    def factor_review(self) -> Any:
        """The [`FactorReviewDock`][tether.gui.factor_review.FactorReviewDock] (#930)."""
        return self._factor_review

    def run_correction_write(
        self,
        label: str,
        work: Callable[[Project, Callable[[], None]], Any],
        done: Callable[[Any], None] | None = None,
        *,
        background: bool = True,
        failed: Callable[[str], None] | None = None,
    ) -> bool:
        """Run one correction write of the Factor review dock; return whether it started.

        ``work(project, guard)`` gets the project handle that holds the session lock and a
        guard that asserts the exact lock nonce held now, as the correction pass's does. In
        the background (the default) it runs on the background-task service and holds the
        path while a publish replaces the file, as [`run_correction_pass`][] does; with
        ``background=False`` it runs now, for a small write in place. ``done(result)`` runs
        after a write that succeeded. A refusal before the write, or a failed write, is a
        status message; the dock and the banner read the project again either way (#930).
        ``failed(text)`` also gets the message of a write that failed. Analyze stores its
        analysis sets and its result snapshots this way too (#935).
        """
        from tether.gui.corrected_review import refusal_words
        from tether.gui.messages import Level
        from tether.gui.tasks import TaskState

        if self._curation_project is not None:
            self._refresh_project_lock()
        reason = self._correction_write_unavailable()
        project = self._curation_project
        if reason is None and project is not None:
            try:
                nonce = project._assert_held_lock()
            except Exception:  # noqa: BLE001 - fail closed: any doubt about ownership refuses
                self._refresh_project_lock()
                reason = self._curation_read_only_reason or "the session lock is not held"
        if reason is not None or project is None:
            self._status(f"{label} unavailable: {reason}")
            return False

        def guard() -> None:
            project._assert_held_lock(expected_nonce=nonce)

        def settle(error: object | None, result: Any = None) -> None:
            if error is not None:
                self._refresh_project_lock()
                self._status(f"{label} failed: {refusal_words(str(error))}", Level.ERROR)
            self._queue_readiness_refresh()
            self._queue_states_refresh()  # a changed factor makes a fit stale (#1423)
            self._refresh_corrections()
            self.sync_correction_failure_banner()
            if self._factor_review is not None:
                self._factor_review.refresh()
            if error is None and done is not None:
                done(result)
            elif error is not None and failed is not None:
                failed(refusal_words(str(error)))

        if not background:
            try:
                result = work(project, guard)
            except Exception as exc:  # noqa: BLE001 - a refused or failed write is a status
                settle(exc)
                return False
            settle(None, result)
            return True

        def finished(outcome: TaskOutcome) -> None:
            if outcome.state is not TaskState.DONE:
                settle(outcome.error)
            else:
                settle(None, outcome.value)

        return self._start_replacing_write(label, project, lambda: work(project, guard), finished)

    def _start_replacing_write(
        self,
        label: str,
        project: Project,
        work: Callable[..., Any],
        on_finished: Callable[[TaskOutcome], None],
        *,
        go_to: str | None = None,
        cancellable: bool = False,
    ) -> bool:
        """Start ``work()``, whose publish replaces the open project's file; return if it started.

        The new file has no owner key until this window's claim moves to it, so the path is
        held from now until then, and no other window of the process can claim it in between.
        ``on_finished`` gets the outcome once the write controls are on again. With
        ``cancellable``, ``work`` takes the ``cancel`` token and the ``progress`` report too.
        """
        claimed = self._claimed_project_key
        token = self._project_owner_token
        publishing = _hold_publishing_path(project.path, token)

        def task(**observers: Any) -> Any:
            try:
                return work(**observers)
            finally:
                rebound = _rebind_gui_project(claimed, project.path, token)
                if rebound != claimed:
                    self._claimed_project_key = rebound
                _drop_publishing_path(publishing, token)

        def finished(outcome: TaskOutcome) -> None:
            self._sync_project_write_controls()
            if self._curation_project is None:
                self._retry_session_release()
            on_finished(outcome)

        self._status(f"{label}…")
        started = self._tasks.start(
            task,
            context=project.path,
            label=label,
            on_finished=finished,
            cancellable=cancellable,
            reports_progress=cancellable,
            go_to=go_to,
        )
        if started is None:
            _drop_publishing_path(publishing, token)
        else:
            # A cancel can take the task out of the queue, and then `task` never runs.
            started.future.add_done_callback(
                lambda done: done.cancelled() and _drop_publishing_path(publishing, token)
            )
        self._sync_project_write_controls()
        return started is not None

    # --- legacy (M7 Deep-LASI re-analysis bundle import, §7.8) ---------------

    @property
    def legacy_menu(self) -> QtWidgets.QMenu:
        """The ``&Import`` menu (FR-LEGACY: Deep-LASI bundle re-analysis import, §7.8)."""
        return self._legacy_menu

    def _new_deeplasi_dialog(self) -> Any:  # pragma: no cover - builds the real dialog
        """Construct the real Deep-LASI wizard dialog parented to the shell window."""
        from tether.gui.deeplasi_wizard_ui import DeepLasiWizardDialog

        return DeepLasiWizardDialog(parent=self._window)

    def import_deeplasi_bundle(
        self, *, dialog_factory: Callable[[], Any] | None = None
    ) -> tuple[Path, ...]:
        """Run the Deep-LASI re-analysis wizard, then report + return the written projects.

        Opens the [`DeepLasiWizardDialog`][tether.gui.deeplasi_wizard_ui.DeepLasiWizardDialog] —
        which
        owns the whole flow (folder intake → per-acquisition plan confirmation →
        reconstruct / analysis-only import) — then reports the written ``.tether``
        project paths in the status bar and returns them (§7.8, FR-LEGACY). The
        ``dialog_factory`` seam defaults to `_new_deeplasi_dialog` (the real
        modal dialog parented to the shell); a test injects a stand-in to drive the
        report path headlessly without a modal event loop. A dialog that raises is
        caught and surfaced as a status message so the shell stays alive; the return
        is the produced paths — empty when the user cancels, writes nothing, or the
        dialog fails.
        """
        if self._idealization_blocks_write("Deep-LASI import"):
            return ()
        factory = dialog_factory or self._new_deeplasi_dialog
        try:
            produced = tuple(factory().exec())
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Deep-LASI import failed: {exc}")
            return ()
        if produced:
            names = ", ".join(Path(p).name for p in produced)
            self._status(f"Deep-LASI import: wrote {len(produced)} project(s) — {names}")
            # Close the round-trip loop: when the wizard wrote exactly one project, open
            # it live for curate/idealize (the §7.8 "browse/curate/idealize round-trip
            # live" clause). With several written, which to open is the curator's call —
            # report them and leave &File → Open project… as the picker. load_project is
            # fail-soft (a status message, never a crash), so the produced paths are
            # always returned regardless of the live-open outcome.
            if len(produced) == 1:
                self.load_project(produced[0])
        else:
            self._status("Deep-LASI import: no projects written")
        return produced

    def _import_deeplasi_dialog(self) -> None:  # pragma: no cover - interactive dialog
        """Menu entry: run the Deep-LASI re-analysis wizard (intake → import), §7.8."""
        self.import_deeplasi_bundle()

    # --- analysis (the Analyze section's plot builder, §7.7, #374) -----------

    @property
    def analysis_section(self) -> Any:
        """The page of the Analyze section (#374).

        An [`AnalysisSection`][tether.gui.analysis_section.AnalysisSection]: the plot
        registry, the layer list and the preview.
        """
        return self._analysis_section

    def _build_analysis_set_editor(self) -> Any:
        """Analyze's Analysis set dock (#935): the members, the groups and the versions of a set."""
        from tether.gui.analysis_set_editor import AnalysisSetEditor

        editor = AnalysisSetEditor(
            project_path=lambda: self._project_path,
            read=self._read_when_free,
            write_unavailable=self._correction_write_unavailable,
            run_write=self.run_correction_write,
            curator=lambda: self.curator_name,
            add_layers=self._analysis_section.add_layers,
            go_to_corrections=self._go_to_corrections_of,
        )
        editor.gate_controls(self.require)
        self._analysis_pages.append(editor)
        self._analysis_section.connect_analysis_set(lambda: self.show_panel("analyze-analysis-set"))
        return editor.widget

    def _go_to_corrections_of(self, path: Path | None) -> None:
        """Go to the corrections of the open project, or open the one at ``path`` first (#935)."""
        if path is None or self.load_project(path) is not None:  # else the status bar says why
            self.go_to_corrections()

    def _queue_analysis_refresh(self) -> None:
        """Draw the Analyze plot again once a burst of curation writes ends.

        The single-shot timer of ``_HISTOGRAM_REFRESH_DEBOUNCE_MS`` coalesces the writes, so
        a run of curation keystrokes draws the plot once, not once per key. A layer list
        with no series has nothing to draw again.
        """
        section = self._analysis_section
        if section.project is not None and section.series:
            self._analysis_refresh_timer.start()

    def _queue_readiness_refresh(self) -> None:
        """Read the guided next step again once a burst of writes ends (#897)."""
        if self._project_path is not None:
            self._readiness_refresh_timer.start()

    def _project_in_use(self) -> bool:
        """Whether a worker thread can have the project file open: a task, or a link again.

        A read that the window starts by itself waits until this is ``False``: HDF5 refuses to
        open a file to write while the same process has it open to read (#2340).
        """
        return self._tasks.busy or self._linking_again

    @property
    def _linking_again(self) -> bool:
        """Whether the Import dock links a source again now, which writes the project (#913)."""
        return self._import_page is not None and self._import_page.writing

    def _read_when_free(self, read: Callable[[], object]) -> bool:
        """Run ``read`` now, or with the queued readiness read while the project is in use.

        For the end of a job that no project write waits for, such as the ranker's fit.
        Return whether it ran now.
        """
        if self._project_in_use():
            self._held_reads.append(read)
            self._readiness_refresh_timer.start()
            return False
        read()
        return True

    def _run_queued_readiness_refresh(self) -> None:
        """Read what the last writes changed, once no background task runs (#897, #2340).

        That is the held reads, the readiness with the guided next step, the row states that
        are due, and the curation that an idle "Idealize project…" dialog shows, as a label
        edit can end a finish in force. One that fails is a message, and the others still run.
        """
        from tether.gui.messages import Level

        if self._project_in_use():
            self._readiness_refresh_timer.start()
            return
        held, self._held_reads = self._held_reads, []
        held += [self.refresh_readiness, self._refresh_states_if_due, self._refresh_idealize_rule]
        for read in held:
            try:
                read()
            except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
                self._status(f"The window could not follow the last change: {exc}", Level.ERROR)

    def _run_queued_analysis_refresh(self) -> None:
        """Apply one coalesced refresh of the Analyze plot; a failure shows in its preview.

        The redraw posts its summary only while Analyze shows, so it never replaces the
        curation result that queued it in the status bar (as the old histogram refresh). It
        reads the project, so it waits while a background task runs (#2340).
        """
        if self._project_in_use():
            self._analysis_refresh_timer.start()
            return
        self._analysis_section.refresh(announce=self._section == ANALYZE_SECTION)

    # --- handlers ------------------------------------------------------------

    def _build_handlers(self) -> CurationHandlers:
        return CurationHandlers(
            accept=lambda: self._curate_current(CurationAction.ACCEPT),
            reject=lambda: self._curate_current(CurationAction.REJECT),
            unreject=lambda: self._curate_current(CurationAction.UNREJECT),
            jump=self._jump_to_movie,
            idealize=self.show_idealize_dialog,
            next=lambda: self._step(+1),
            prev=lambda: self._step(-1),
            next_undecided=self.select_next_undecided,
            find_similar=self.find_similar,
            next_recommended=self.select_next_recommended,
            assign_category=self._assign_category,
            clear_category=self._clear_category,
            window_start=lambda delta: self._nudge_window(0, delta),
            window_end=lambda delta: self._nudge_window(1, delta),
            reset_window=self._reset_window,
            photobleach=self._photobleach,
            grid=self._toggle_grid,
            reset_view=self._trace_dock.reset_view,
            toggle_idealized=self._toggle_idealized,
        )

    def _curate_current(self, action: CurationAction) -> None:
        """Persist accept/reject/un-reject for the selected molecule, then report success."""
        if action not in {
            CurationAction.ACCEPT,
            CurationAction.REJECT,
            CurationAction.UNREJECT,
        }:
            raise ValueError(f"unsupported curation action {action}")

        labels = {
            CurationAction.ACCEPT: ("Accept", "Accepted"),
            CurationAction.REJECT: ("Reject", "Rejected"),
            CurationAction.UNREJECT: ("Un-reject", "Un-rejected"),
        }
        verb, completed = labels[action]
        selection = self._writable_selection(verb)
        if selection is None:
            return
        project, row, trace, nonce = selection

        key = trace.molecule_key
        assert key is not None  # _writable_selection requires a project molecule
        writers = {
            CurationAction.ACCEPT: project.accept,
            CurationAction.REJECT: project.reject,
            CurationAction.UNREJECT: project.unreject,
        }
        before = _read_or_none(lambda: curation_snapshot(project.path, key))
        kwargs: dict[str, object] = dict(self._labeler_kwargs())
        again = (
            action is CurationAction.REJECT
            and before is not None
            and curation_state(before.label) == REJECTED
        )
        if again:
            # A reject of a rejected molecule keeps its reason, so the new reject row does
            # not replace a reason the curator chose with "unspecified" (#1757).
            assert before is not None
            kwargs.update(reason=before.reason, note=before.note, value=before.value)
        try:
            self._guard_session_write(project, nonce)
            result = writers[action](key, **kwargs)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the write failure
            self._keep_history_if_unchanged(
                key, before, lambda: curation_snapshot(project.path, key)
            )
            self._status(f"{verb} failed: {exc}")
            return
        if action is CurationAction.UNREJECT and result is None:
            self._status("Un-reject unavailable: selected molecule is not rejected")
            return

        target = self._logged_name(key, row)
        # The press stays one undo step even when it changed nothing, so an undo after it
        # leaves the molecule as it was before the press rather than taking back the
        # reason chosen before it (#1757).
        self._record_undo(
            CURATION,
            key,
            row,
            f"{verb.lower()} {target}",
            before,
            project=project,
            keep_unchanged=again,
        )
        self._queue_analysis_refresh()
        self._queue_readiness_refresh()
        # The rows of this key show their new state now, with no read of the store (#630);
        # the writer set every row that carries the key.
        state = {
            CurationAction.ACCEPT: ACCEPTED,
            CurationAction.REJECT: REJECTED,
            CurationAction.UNREJECT: UNDECIDED,
        }[action]
        # A new decision of the owner answers a disagreement of a merged curator (#637).
        self._molecule_view.update_rows(
            self._molecule_view.rows_of_key(trace.molecule_key), curation=state, disagree=False
        )
        stays = action is CurationAction.UNREJECT or not self._advance_after_curation
        if stays and self._molecule_view.shown(row):
            self._status(f"{completed} {target}")
        else:
            # Advance on, or the filter now hides the row: show the next shown one.
            self._advance_from(row, f"{completed} {target}")
        self._after_states_changed()

    # --- the reason of a reject (#1496, PRD §7.2) ------------------------------------

    def set_reject_reason(self, reason: str, note: str = "") -> bool:
        """Give the selected molecule's reject the reason ``reason``, with ``note`` (#1496).

        The trace dock's **Set reason**. It runs the ``label reject`` service command under
        the session lock, as ``tether label reject`` runs it, so the two write the same
        rows: a new reject with the reason, appended to the label log and the reject log.
        Refused with a status message, with nothing written: in a read-only project, while
        idealization runs, when the selected molecule is not rejected, for a code a curator
        may not choose (``threshold``) and for ``other`` with no note. The same reason and
        note again writes nothing. The change goes on the undo list. Returns whether a
        reason was written.
        """
        from tether.services import RequestRefused
        from tether.services.curation import LabelRejectRequest, run_held

        verb = "Reject reason"
        selection = self._writable_selection(verb)
        if selection is None:
            return False
        project, row, trace, nonce = selection
        key = trace.molecule_key
        assert key is not None  # _writable_selection requires a project molecule
        target = self._logged_name(key, row)
        before = _read_or_none(lambda: curation_snapshot(project.path, key))
        if before is None:
            self._status(f"{verb} failed: the curation of {target} cannot be read")
            return False
        if curation_state(before.label) != REJECTED:
            self._status(f"{verb} unavailable: {target} is not rejected")
            return False
        request = LabelRejectRequest(
            project=str(project.path),
            molecule=key,
            reason=reason,
            note=note,
            by=self._curator_name,
        )
        try:
            self._guard_session_write(project, nonce)
            result = run_held(request, project)
        except RequestRefused as exc:
            self._status(f"{verb} refused: {exc}")
            return False
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the write failure
            self._keep_history_if_unchanged(
                key, before, lambda: curation_snapshot(project.path, key)
            )
            self._show_reject_reason()
            self._status(f"{verb} failed: {exc}")
            return False
        if not result.written:
            self._status(f"{verb} of {target} is {reason} already; nothing written")
            return False
        self._record_undo(CURATION, key, row, f"reject reason of {target}", before, project=project)
        self._show_reject_reason()
        self._status(f"Reject reason of {target}: {reason}")
        return True

    def _on_reject_reason_chosen(self, reason: str, note: str) -> None:
        """Write the reason chosen in the trace dock, then give the keys back to the list.

        Focus left on **Set reason** would keep ``Space`` and ``Enter`` (#832), so the next
        accept key would press the button instead. The focus moves once the key that set
        the reason is handled: ``Enter`` in the note field is still on its way up the
        widgets, and with the list focused the curation keymap would read it as a jump.
        """
        from pyqtgraph.Qt import QtCore

        self.set_reject_reason(reason, note)
        QtCore.QTimer.singleShot(0, self._molecule_list, self._molecule_list.setFocus)

    def _show_reject_reason(self) -> None:
        """Show the reason of the selected molecule's reject in the trace dock (#1496).

        The project is read only when the list marks the molecule rejected, or has no mark
        for it, so a step through the list reads nothing more (the per-trace budget, #631).
        """
        panel = self._trace_dock.reject_reason
        row = self._molecule_list.currentRow()
        trace = self._traces[row] if 0 <= row < len(self._traces) else None
        path = self._project_path
        if trace is None or trace.molecule_key is None or path is None:
            panel.clear()
            return
        state = self._molecule_view.state(row)
        if state is not None and state.curation != REJECTED:
            panel.show_reason(None)
            return
        key = trace.molecule_key
        snap = _read_or_none(lambda: curation_snapshot(path, key))
        if snap is None:
            panel.clear()
        elif curation_state(snap.label) != REJECTED:
            panel.show_reason(None)
        else:
            panel.show_reason(snap.reason, snap.note, snap.value)

    # --- the opt-in threshold reject and the rejected molecules in analysis (#643, PRD §7.5) --

    @property
    def threshold_reject_button(self) -> QtWidgets.QPushButton:
        """**Threshold-reject…** in the Molecules panel; off until the ranker's scores arrive."""
        return self._threshold_button

    @property
    def threshold_reject_dialog(self) -> Any | None:
        """The open threshold-reject dialog ([`show_threshold_reject`][]), or ``None``."""
        return self._threshold_dialog

    @property
    def exclude_rejected(self) -> bool:
        """Whether rejected molecules are left out of the Analyze plots and the project fit."""
        return self._exclude_rejected

    def set_exclude_rejected(self, exclude: bool) -> None:
        """Leave the rejected molecules out of the Analyze plots and the project fit, or not (#643).

        The two boxes **Leave rejected molecules out of analysis**, in the layer panel of
        Analyze and in the **Idealize project** dialog, call it, and both follow it (#1962). It
        changes the molecules that the Analyze plot and **Idealize project…** read, and nothing
        else: no label, no list row and no filter changes. It is on when the window opens (PRD
        §7.5).
        """
        exclude = bool(exclude)
        if exclude == self._exclude_rejected:
            return
        self._exclude_rejected = exclude
        if self._idealize_dialog is not None:
            self._idealize_dialog.set_exclude_rejected(exclude)
        self._analysis_section.set_include_rejected(not exclude)
        self._status(
            "Rejected molecules are left out of the Analyze plots and the project fit"
            if exclude
            else "Rejected molecules are in the Analyze plots and the project fit"
        )

    def _threshold_reject_unavailable(self) -> str | None:
        """Why **Threshold-reject…** is off: the ranker has no scores for this list."""
        if self._presort_fit is not None and self._presort_fit.score_by_row:
            return None
        return (
            "Not available: the ranker has no scores for this list. A threshold reject "
            "reads the ranker's score of each molecule."
        )

    def _threshold_movie(self, movie_id: str | None) -> str | None:
        """The movie a threshold reject acts on: ``movie_id``, else the selected row's movie."""
        if movie_id is not None:
            return movie_id
        view = self._molecule_view
        current = view.state(self._molecule_list.currentRow())
        if current is not None:
            return current.movie_id
        return next((s.movie_id for s in view.states if s is not None), None)

    def _rows_of_movie(self, movie_id: str) -> list[tuple[int, MoleculeState]]:
        """Each list row of ``movie_id`` with its state, in list order."""
        return [
            (i, state)
            for i, state in enumerate(self._molecule_view.states)
            if state is not None and state.movie_id == movie_id
        ]

    def show_threshold_reject(self, movie_id: str | None = None) -> Any | None:
        """Open **Threshold-reject…** for one movie; return the dialog (#643, PRD §7.5).

        The movie is ``movie_id``, else the selected molecule's. The dialog
        ([`ThresholdRejectDialog`][tether.gui.threshold_reject.ThresholdRejectDialog]) shows
        the histogram of the movie's scores and lists the undecided molecules below the
        threshold. Its **Reject…** calls [`threshold_reject`][], which asks for a
        confirmation first. ``None``, with a status message, when the ranker has no scores,
        the project cannot be written, or no movie has a molecule.
        """
        from tether.gui.threshold_reject import ThresholdRejectDialog

        verb = "Threshold-reject"
        reason = self._threshold_reject_unavailable()
        if reason is not None:
            self._status(f"{verb} unavailable: the ranker has no scores for this list")
            return None
        if self._writable_project(verb) is None:
            return None
        movie = self._threshold_movie(movie_id)
        if movie is None:
            self._status(f"{verb} unavailable: no molecule of the project is listed")
            return None
        rows = self._rows_of_movie(movie)
        names = {state.row: self._traces[i].name or state.molecule_key for i, state in rows}
        if self._threshold_dialog is not None:
            self._threshold_dialog.dialog.close()
        fit = self._presort_fit
        dialog = ThresholdRejectDialog(
            self._movie_name(movie),
            [state for _, state in rows],
            names,
            fit.score_by_row,
            parent=self._window,
        )
        self._threshold_dialog = dialog

        def accepted() -> None:
            self._threshold_dialog = None
            self.threshold_reject(dialog.threshold, movie_id=movie)

        def rejected() -> None:
            self._threshold_dialog = None

        dialog.dialog.accepted.connect(accepted)
        dialog.dialog.rejected.connect(rejected)
        dialog.dialog.open()
        return dialog

    def _confirm_threshold_reject(self, n: int, threshold: float, movie: str) -> bool:
        """Ask before a threshold reject writes; the question states the count (#643)."""
        from pyqtgraph.Qt import QtWidgets

        from tether.gui.threshold_reject import confirm_text

        buttons = QtWidgets.QMessageBox.StandardButton
        answer = QtWidgets.QMessageBox.question(
            self._window,
            "Threshold-reject",
            confirm_text(n, threshold, movie),
            buttons.Yes | buttons.Cancel,
            buttons.Cancel,
        )
        return answer == buttons.Yes

    def threshold_reject(self, threshold: float, movie_id: str | None = None) -> int:
        """Reject the movie's undecided molecules that score below ``threshold`` (#643).

        Never automatic: it acts only after a confirmation that states the count, and the
        count written is the count confirmed. The movie is ``movie_id``, else the selected
        molecule's. Each molecule gets a human reject with the reason ``threshold``, the
        threshold and the identity of the model that scored it, through
        [`threshold_reject_held`][tether.services.ranking_reject.threshold_reject_held]; an
        accepted or rejected molecule never changes. The action is one step on the undo
        list: **Edit → Undo threshold-reject** writes every molecule back, by new rows.
        Refused, with a status message and nothing written: no scores, a read-only project,
        idealization running, no molecule below the threshold, or a cancelled confirmation.
        Returns how many molecules were rejected.
        """
        from tether.services import RequestRefused
        from tether.services.ranking_reject import (
            ThresholdRejectIncomplete,
            model_identity,
            threshold_candidates,
            threshold_reject_held,
        )

        verb = "Threshold-reject"
        fit = self._presort_fit
        if self._threshold_reject_unavailable() is not None:
            self._status(f"{verb} unavailable: the ranker has no scores for this list")
            return 0
        writable = self._writable_project(verb)
        if writable is None:
            return 0
        project, nonce = writable
        movie = self._threshold_movie(movie_id)
        if movie is None:
            self._status(f"{verb} unavailable: no molecule of the project is listed")
            return 0
        name = self._movie_name(movie)
        states = [state for _, state in self._rows_of_movie(movie)]
        candidates = threshold_candidates(states, fit.score_by_row, threshold)
        if not candidates:
            self._status(
                f"{verb}: no undecided molecule of movie {name} scores below "
                f"{threshold:.2f}; nothing written"
            )
            return 0
        if not self._confirm_threshold_reject(len(candidates), threshold, name):
            self._status(f"{verb} cancelled: nothing written")
            return 0
        keys = [c.molecule_key for c in candidates]
        before = {k: _read_or_none(lambda k=k: curation_snapshot(project.path, k)) for k in keys}
        models = {c.molecule_key: model_identity(fit, c.row) for c in candidates}
        failure: Exception | None = None
        logged: tuple[str, ...] = ()
        try:
            self._guard_session_write(project, nonce)
            written: tuple[str, ...] = threshold_reject_held(
                project,
                keys,
                threshold=threshold,
                model=models,
                by=self._curator_name,
            ).rejected
        except RequestRefused as exc:
            self._status(f"{verb} refused: {exc}")
            return 0
        except ThresholdRejectIncomplete as exc:
            written, logged, failure = exc.written, exc.logged, exc
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            written, failure = (), exc
        unchanged: list[str] = []
        unclear: list[str] = []
        if failure is not None:
            # A reject that failed part way can have changed its molecule: one that is not
            # known to be as before loses its entries, as in _keep_history_if_unchanged.
            for key in keys:
                if key in written:
                    continue
                now = _read_or_none(lambda key=key: curation_snapshot(project.path, key))
                if now is not None and now == before[key]:
                    unchanged.append(key)
                else:
                    unclear.append(key)
                    self._forget_undo(key)
        rows = {c.molecule_key: c.row for c in candidates}
        self._record_bulk_undo(
            project,
            list(written),
            before,
            rows,
            f"threshold-reject of {len(written)} molecule{'s' if len(written) != 1 else ''}",
            threshold=threshold,
            models=models,
        )
        view = self._molecule_view
        for key in written:
            view.update_rows(view.rows_of_key(key), curation=REJECTED)
        if failure is not None:
            self._queue_states_refresh()
        if written:
            self._queue_analysis_refresh()
            self._queue_readiness_refresh()
            self._after_states_changed()
        if failure is not None:
            self._post_part_way(
                f"{verb} of movie {name}",
                (
                    ("rejected", logged),
                    (
                        "rejected without a stored reason",
                        [key for key in written if key not in logged],
                    ),
                    ("not rejected", unchanged),
                    ("in a state that is not known", unclear),
                ),
                failure.__cause__ or failure,
                "Edit > Undo takes the rejects back" if self._undo_holds(written) else "",
                rows=rows,
            )
        else:
            self._status(
                f"Threshold-rejected {len(written)} undecided molecule"
                f"{'s' if len(written) != 1 else ''} of movie {name} below {threshold:.2f}. "
                "Edit > Undo takes them back"
            )
        return len(written)

    def _undo_holds(self, keys: Sequence[str]) -> bool:
        """Whether the next undo is the bulk step that changed exactly ``keys`` (#1895)."""
        entry = self._undo.undo_entry
        return bool(keys) and entry is not None and entry.keys == tuple(keys)

    def _post_part_way(
        self,
        action: str,
        groups: Iterable[tuple[str, Sequence[str]]],
        cause: BaseException,
        after: str = "",
        *,
        rows: Mapping[str, int] | None = None,
    ) -> None:
        """Say what a failed action on several molecules did to each of them (#1895).

        Each of ``groups`` is what became of some molecules and their keys; an empty one is
        left out. The status line gives each count with the first names, and the details
        that the Messages panel shows under it name every molecule with its key. ``rows``
        are the ``/molecules`` rows that name the molecules, where the caller knows them.
        """
        from tether.gui.messages import Level

        counts: list[str] = []
        details: list[str] = []
        for what, keys in groups:
            if not keys:
                continue
            names = [
                self.molecule_name(key, self._list_row(rows[key]) if rows and key in rows else None)
                for key in keys
            ]
            details += [f"{n}: {what} (key {key})" for n, key in zip(names, keys, strict=True)]
            shown = ", ".join(names[:_NAMES_SHOWN])
            if len(names) > _NAMES_SHOWN:
                shown += f" and {len(names) - _NAMES_SHOWN} more"
            counts.append(f"{len(names)} {what} ({shown})")
        text = f"{action} failed: {'; '.join(counts)}. Cause: {str(cause).rstrip('.')}"
        self._messages.post(f"{text}. {after}" if after else text, Level.ERROR, details=details)

    def _record_bulk_undo(
        self,
        project: Project,
        keys: Sequence[str],
        before: Mapping[str, Any],
        rows: Mapping[str, int],
        description: str,
        *,
        threshold: float,
        models: Mapping[str, str],
    ) -> None:
        """Put a threshold reject of ``keys`` on the undo list as one step (#643).

        ``before`` is each molecule's state before the action and ``rows`` its
        ``/molecules`` row. When a state cannot be read, the action is stored but cannot be
        undone, and the entries of its molecules leave both lists. A redo gives a molecule
        whose reason was not stored the ``threshold`` of the action and its own model of
        ``models``, never the ``unspecified`` that its state reads (#2305).
        """
        from tether.services.ranking_reject import with_threshold_reason

        if not keys:
            return
        prior = tuple((key, before.get(key)) for key in keys)
        after = _read_or_none(lambda: tuple((k, curation_snapshot(project.path, k)) for k in keys))
        if after is None or any(state is None for _, state in prior):
            for key in keys:
                self._undo.forget(key)
            self._undo.clear_redo()
            self._sync_undo_actions()
            return
        whole = tuple(
            (key, with_threshold_reason(snap, threshold=threshold, model=models[key]))
            for key, snap in after
        )
        entry = UndoEntry(
            CURATION_BULK,
            keys[0],
            rows[keys[0]],
            description,
            prior,
            after,
            keys=tuple(keys),
            redo_to=whole if whole != after else None,
        )
        self._undo.push(entry)
        self._sync_undo_actions()

    # --- free tags (#634, PRD §7.6) -------------------------------------------------

    def add_tag(self, tag: str) -> bool:
        """Add the free tag ``tag`` to the selected molecule (#634).

        The trace dock's tag field. It writes through
        [`add_molecule_tag`][tether.services.curation.add_molecule_tag] under the session
        lock, with an audit row, and changes neither the curation state nor the category
        nor the ranker's labels. Refused with a status message, with nothing written: in a
        read-only project, while idealization runs, with no project molecule selected, and
        for a tag with a comma or a control character or a tag of the pipeline. A tag the
        molecule carries already writes nothing. A written tag is one step of the undo list
        (#1939). Returns whether a tag was written.
        """
        return self._write_tag(tag, add=True)

    def remove_tag(self, tag: str) -> bool:
        """Remove the free tag ``tag`` from the selected molecule (#634).

        A click on the tag in the trace dock. The same rules as [`add_tag`][]; a tag of
        the pipeline is refused. An undo puts the tag back in its earlier place. Returns
        whether a tag was removed.
        """
        return self._write_tag(tag, add=False)

    def _write_tag(self, tag: str, *, add: bool) -> bool:
        from tether.services import RequestRefused
        from tether.services.curation import add_molecule_tag, remove_molecule_tag

        verb = "Tag" if add else "Tag removal"
        selection = self._writable_selection(verb)
        if selection is None:
            return False
        project, row, trace, nonce = selection
        key = trace.molecule_key
        assert key is not None  # _writable_selection requires a project molecule
        target = self._logged_name(key, row)
        name = tag.strip()
        write = add_molecule_tag if add else remove_molecule_tag

        def read() -> tuple[tuple[str, tuple[str, ...]], ...]:
            return _tag_state(stored_rows(project.path, (key,)))

        before = _read_or_none(read)
        try:
            self._guard_session_write(project, nonce)
            written = write(project, key, name, labeler=self._curator_name)
        except RequestRefused as exc:
            self._status(f"{verb} refused: {exc}")
            return False
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._keep_history_if_unchanged(key, before, read)
            self._show_stored_tags(project.path, key)
            self._status(f"{verb} failed: {exc}")  # last, so a moved selection leaves it shown
            return False
        if written:
            step = f"tag “{name}”" if add else f"removal of tag “{name}”"
            after = _read_or_none(read)
            self._record_undo(TAGS, key, row, f"{step} of {target}", before, after=after)
        rows = self._molecule_view.rows_of_key(key)
        for each in rows:
            state = self._molecule_view.state(each)
            if state is None:
                continue
            if add:
                tags = state.tags if name in state.tags else (*state.tags, name)
            else:
                tags = tuple(t for t in state.tags if t != name)
            self._molecule_view.update_rows((each,), tags=tags)
        if not written:
            have = "carries" if add else "does not carry"
            self._status(f"{target} {have} the tag {name!r} already; nothing written")
        elif add:
            self._status(f"Tag {name!r} added to {target}; click it to remove it")
        else:
            self._status(f"Tag {name!r} removed from {target}")
        self._sync_tag_completions()
        self._after_states_changed()
        return written

    def _show_stored_tags(self, path: str | Path, key: str) -> None:
        """Show the tags the project holds on every list row of molecule ``key`` (#1870).

        A tag write that failed can have changed some of the molecule's rows, so the list
        reads them again. When they cannot be read now, the next read of the states shows them.
        """
        stored = _read_or_none(lambda: {m.row: m.tags for m in stored_rows(path, (key,))})
        if stored is None:
            self._queue_states_refresh()
            return
        for row in self._molecule_view.rows_of_key(key):
            tags = stored.get(self._store_row(row))
            if tags is not None:
                self._molecule_view.update_rows((row,), tags=tags)
        self._sync_tag_completions()
        self._after_states_changed()

    def _on_tag_added(self, tag: str) -> None:
        """Write the tag typed in the trace dock; the field keeps the focus for the next one."""
        self.add_tag(tag)

    def _on_tag_removed(self, tag: str) -> None:
        """Remove the tag clicked in the trace dock, then give the keys back to the list."""
        from pyqtgraph.Qt import QtCore

        self.remove_tag(tag)
        QtCore.QTimer.singleShot(0, self._molecule_list, self._molecule_list.setFocus)

    def _show_tags(self) -> None:
        """Show the tags of the selected molecule in the trace dock (#634).

        The tags come from the list state, read when the project opened and kept current
        by each tag write, so a step through the list reads nothing (#631).
        """
        panel = self._trace_dock.tags
        row = self._molecule_list.currentRow()
        trace = self._traces[row] if 0 <= row < len(self._traces) else None
        state = self._molecule_view.state(row)
        if trace is None or trace.molecule_key is None or state is None:
            panel.clear()
            return
        panel.show_tags(state.tags)

    def _sync_tag_completions(self) -> None:
        """Complete the tag field from every tag of the project's molecules and conditions."""
        from tether.services.curation import project_tags

        path = self._project_path
        found: tuple[str, ...] = ()
        if path is not None:
            found = _read_or_none(lambda: project_tags(path)) or ()
        if not found:
            found = tuple(
                sorted({t for s in self._molecule_view.states if s is not None for t in s.tags})
            )
        self._trace_dock.tags.set_completions(found)

    def _advance_from(self, row: int, done: str) -> None:
        """Select the next listed molecule after ``row`` once a decision is stored.

        "Next" is the next row in list order that the list shows, so a hidden
        (filtered-out) row is skipped and the list is never reordered (§7.5). At the
        last shown row the selection stays and the status says the end was reached.
        The navigation status the move produces is kept after ``done``, so an overlap
        failure on the new molecule is still reported.
        """
        nxt = self._molecule_view.shown_from(row, 1)
        if nxt is None:
            self._status(f"{done}; end of the list reached")
            return
        self._molecule_list.setCurrentRow(nxt)
        self._status(f"{done}; {self.status_message}")

    @property
    def advance_after_curation(self) -> bool:
        """Whether a stored accept or reject selects the next listed molecule.

        The ``advance_after_curation`` constructor argument, else the preferences file, on by
        default; [`set_advance_after_curation`][] changes it.
        """
        return self._advance_after_curation

    def set_advance_after_curation(self, on: bool) -> bool:
        """Turn on or off the move to the next molecule after a stored accept or reject.

        It takes effect at once, the cheat-sheet says so, and it is kept for later starts.
        Return whether it was stored.
        """
        self._advance_after_curation = bool(on)
        self._cheatsheet.set_note(self._advance_note())
        return self._remember(
            lambda: preferences.set_advance_after_curation(on, self._preferences_file)
        )

    def _advance_note(self) -> str:
        """The cheat-sheet line that states the advance-after-curation preference."""
        state = "on" if self._advance_after_curation else "off"
        return (
            f"Advance after accept or reject: {state}. When on, Accept and Reject show "
            "the next trace; Un-reject and the category keys keep the same trace."
        )

    def _writable_project(self, verb: str) -> tuple[Project, str] | None:
        """The writable project and lock nonce a project write acts on, or ``None``.

        Refuses writes during background idealization and in a read-only project, with
        a status message. Pass the returned lock nonce to [`_guard_session_write`][]
        immediately before writing.
        """
        if self._idealization_blocks_write(verb):
            return None
        if self._curation_project is not None:
            self._refresh_project_lock()
        project = self._curation_project
        nonce = None
        if project is not None:
            try:
                nonce = project._assert_held_lock()
            except Exception:  # noqa: BLE001 - fail closed: any doubt about ownership refuses
                self._refresh_project_lock()
                project = self._curation_project
        if project is None or nonce is None:
            reason = self._curation_read_only_reason or "load a writable project first"
            prefix = "project is read-only: " if self._curation_read_only_reason else ""
            self._status(f"{verb} unavailable: {prefix}{reason}")
            return None
        return project, nonce

    def _writable_selection(self, verb: str) -> tuple[Project, int, TraceView, str] | None:
        """The writable project, list row, trace and lock nonce a curation write acts on.

        Refuses writes during background idealization, in a read-only project,
        or without a selected project molecule. Pass the returned lock nonce to
        [`_guard_session_write`][] immediately before writing.
        """
        writable = self._writable_project(verb)
        if writable is None:
            return None
        project, nonce = writable
        row = self._molecule_list.currentRow()
        trace = self._traces[row] if 0 <= row < len(self._traces) else None
        if trace is None or trace.molecule_key is None:
            self._status(f"{verb} failed: select a project molecule first")
            return None
        return project, row, trace, nonce

    # --- the reconciliation of a new trace generation (#923) ------------------

    def show_generation_reconcile(self) -> GenerationReconcilePage | None:
        """Show the carried, new and lost molecules of each movie extracted again.

        Curation → Reconcile trace generations…. Returns the page, or ``None`` when no
        project is open or its lists cannot be read (each said on the status bar). The
        page is not modal: a molecule it opens is selected in the trace view.
        """
        from tether.gui.generation_reconcile import GenerationReconcilePage
        from tether.services.reconcile import read_reconciliations

        path = self._project_path
        if path is None:
            self._status("Reconcile trace generations: open a project first")
            return None
        try:
            reconciliations = read_reconciliations(path)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the cause
            self._status(f"Reconcile trace generations failed: {exc}")
            return None
        self._close_generation_page()
        page = GenerationReconcilePage(
            reconciliations,
            confirm=self._confirm_carried,
            open_molecule=self.select_molecule,
            reload=lambda: read_reconciliations(path),
            parent=self._window,
        )
        self._generation_page = page
        page.show()
        return page

    @property
    def generation_page(self) -> GenerationReconcilePage | None:
        """The reconciliation page while it is open, else ``None``."""
        return self._generation_page

    def _close_generation_page(self) -> None:
        """Close the reconciliation page: its lists belong to the project it was opened on."""
        if self._generation_page is not None:
            self._generation_page.dialog.close()
            self._generation_page = None

    def correct_swapped_halves(self) -> bool:
        """Extract the selected molecule's movie again with its halves exchanged (#1953).

        Curation → The halves are swapped…. The question and the run are of
        [`correct_swapped_halves`][tether.gui.extraction.correct_swapped_halves]. Refused, with
        a status message, in a read-only project and while a task runs. Returns whether the
        extraction started.
        """
        from tether.gui.extraction import SWAPPED_HALVES, correct_swapped_halves

        writable = self._writable_project(SWAPPED_HALVES)
        movie_id = None if writable is None else self._threshold_movie(None)
        movie = None if movie_id is None else self._movie_by_id(SWAPPED_HALVES, movie_id)
        if writable is None or movie is None:
            return False
        return correct_swapped_halves(
            writable[0].path,
            movie,
            publish=self.publish_extraction,
            status=self._status,
            parent=self._window,
        )

    def _confirm_carried(self, keys: list[str]) -> ConfirmResult | None:
        """Confirm carried molecules under the session's writer lock; ``None`` if refused."""
        writable = self._writable_project("Confirm")
        if writable is None:
            return None
        project, nonce = writable
        try:
            self._guard_session_write(project, nonce)
            result = project.confirm_carried(keys, **self._labeler_kwargs())
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the write failure
            self._status(f"Confirm failed: {exc}")
            return None
        self._queue_readiness_refresh()
        self._follow_confirmation(sort=True)
        self._read_again_line = self._messages.latest  # the line below is the result
        self._status(f"Confirmed {len(result.confirmed)} carried molecule(s)")
        return result

    def select_molecule(self, molecule_key: str) -> bool:
        """Select the molecule ``molecule_key`` in the trace view; return whether it is there.

        The Curate and correct section is shown first, so the trace view is in sight.
        """
        for row, trace in enumerate(self._traces):
            if trace.molecule_key == molecule_key:
                if CURATE_SECTION in self._sections:
                    self.set_section(CURATE_SECTION)
                self._select_shown(row)
                return True
        return False

    def _guard_session_write(self, project: Project, nonce: str) -> None:
        """Require the lock epoch ``nonce`` [`_writable_selection`][] read, just before a write.

        Another writer can take the lock while the bleach detector runs. The nonce
        guards against that even if the other writer has since released the lock.
        A lost lock turns the shell read-only and raises.
        """
        try:
            project._assert_held_lock(expected_nonce=nonce)
        except Exception:
            self._refresh_project_lock()
            raise

    # --- undo and redo of the curation actions (#632) ------------------------------

    @property
    def undo_stack(self) -> UndoStack:
        """The undo and redo lists of this session's curation actions (#632)."""
        return self._undo

    @property
    def edit_menu(self) -> QtWidgets.QMenu:
        """The ``&Edit`` menu: **Undo** and **Redo** of the curation actions (#632)."""
        return self._edit_menu

    @property
    def undo_action(self) -> Any:
        """The **Edit → Undo** action (``Ctrl+Z``)."""
        return self._act_undo

    @property
    def redo_action(self) -> Any:
        """The **Edit → Redo** action (``Ctrl+Shift+Z``; also ``Ctrl+Y`` on Windows)."""
        return self._act_redo

    def _record_undo(
        self,
        kind: str,
        key: str,
        row: int,
        description: str,
        before: object,
        *,
        after: object = None,
        project: Project | None = None,
        keep_unchanged: bool = False,
    ) -> None:
        """Put a stored curation action on the undo list; an action that changed nothing is not.

        ``keep_unchanged`` puts it on the list even then: a reject key press on a rejected
        molecule is a step of its own (#1757).

        ``before`` (or the state after) is ``None`` when it could not be read: the action
        is then stored but cannot be undone, and the molecule's entries leave both lists.

        For an accept, reject or un-reject (``project`` given) the state after the write
        is read back from the store, so a redo writes what the action stored.
        """
        if kind == CURATION:
            assert project is not None
            try:
                after = curation_snapshot(project.path, key)
            except Exception:  # noqa: BLE001 - the write stands; it only cannot be undone
                after = None
        if before is None or after is None:
            # A stored action that cannot be undone drops the molecule's entries: an undo
            # or a redo of an earlier action written over it would take it back unseen.
            # A redo of another molecule's action must not follow a new action either.
            self._forget_undo(key)
            self._undo.clear_redo()
            self._sync_undo_actions()
            return
        if after == before and not keep_unchanged:
            return
        # The entry keeps the /molecules row: the list order can change in between (#639).
        entry = UndoEntry(kind, key, self._store_row(row), description, before, after)  # type: ignore[arg-type]
        self._undo.push(entry)
        self._sync_undo_actions()

    def _clear_undo(self) -> None:
        """Empty the undo and redo lists: they belong to one open, writable project."""
        self._undo.clear()
        self._sync_undo_actions()

    def _keep_history_if_unchanged(
        self,
        key: str | tuple[str, ...],
        before: object,
        read: Callable[[], object],
        *,
        condition_id: str = "",
    ) -> None:
        """Keep molecule ``key``'s entries after a failed write only if its state is unchanged.

        A writer can fail part way, after it changed the stored state: a reject can store
        its label and then fail on its reject-log row. An undo or a redo written over such
        a state would take it back unseen, so the molecule's entries leave both lists
        unless its state can be read and still equals ``before``. A tuple of keys (a bulk
        entry, #643) drops the entries of each of them, and ``condition_id`` those of the
        condition's category list (#1939).
        """
        if before is not None and _read_or_none(read) == before:
            return
        self._forget_undo(*((key,) if isinstance(key, str) else key), condition_id=condition_id)

    def _forget_undo(self, *keys: str, condition_id: str = "") -> None:
        """Drop the entries of each molecule of ``keys`` from both lists.

        See [`UndoStack.forget`][]. A bulk entry passes every key it holds, so no molecule
        of it keeps an earlier entry that its stored state no longer supports (#643).
        ``condition_id`` drops the entries of that condition's category list too (#1939).
        """
        for key in keys:
            self._undo.forget(key)
        if condition_id:
            self._undo.forget_condition(condition_id)
        self._sync_undo_actions()

    def _sync_undo_actions(self) -> None:
        """Name the action each Edit entry acts on, and enable it only when there is one."""
        undo, redo = self._undo.undo_entry, self._undo.redo_entry

        def name(entry: UndoEntry) -> str:
            # A menu reads a lone "&" as a mnemonic, and a category or a tag can hold one.
            return entry.description.replace("&", "&&")

        self._act_undo.setText(f"&Undo {name(undo)}" if undo else "&Undo")
        self._act_undo.setEnabled(undo is not None)
        self._act_redo.setText(f"&Redo {name(redo)}" if redo else "&Redo")
        self._act_redo.setEnabled(redo is not None)

    def undo(self) -> bool:
        """Take back the last curation action of this session (**Edit → Undo**, ``Ctrl+Z``).

        The molecule gets its stored state from before the action again, by new writes:
        the curation log and the molecule edit log gain rows and lose none (PRD §5.1).
        The list then selects that molecule. A change to a category list (#1939) is taken
        back whole and selects none. Refused, with a status message, while the
        project is read-only, while idealization runs, and when there is nothing to undo.
        Returns whether a state was written back.
        """
        return self._step_history(redo=False)

    def redo(self) -> bool:
        """Do the last undone action again (**Edit → Redo**).

        The keys are ``Ctrl+Shift+Z``, and also ``Ctrl+Y`` on Windows. It writes the state
        the action stored, by new writes, as [`undo`][] does, and is refused in the same
        cases. A new curation action empties the redo list.
        """
        return self._step_history(redo=True)

    def _step_history(self, *, redo: bool) -> bool:
        verb = "Redo" if redo else "Undo"
        writable = self._writable_project(verb)
        if writable is None:
            return False
        entry = self._undo.redo_entry if redo else self._undo.undo_entry
        if entry is None:
            self._status(f"{verb} unavailable: no curation action to {verb.lower()}")
            return False
        project, nonce = writable
        state = entry.after if redo else entry.before
        expected = entry.before if redo else entry.after
        if _read_or_none(lambda: self._read_entry_state(project, entry)) != expected:
            # Something the lists do not hold changed the molecule since (a return-leg
            # import, a bulk reject, a step the store refused): writing this step would
            # take that back unseen, so the molecule's entries leave both lists.
            self._forget_undo(*entry.molecule_keys, condition_id=entry.condition_id)
            self._status(
                f"{verb} unavailable: {entry.description} was changed since by an edit "
                "that cannot be undone, so its steps are no longer on the lists"
            )
            return False
        try:
            self._guard_session_write(project, nonce)
            self._write_undo_state(
                project,
                entry,
                state,
                verb.lower(),
                write_guard=lambda: self._guard_session_write(project, nonce),
            )
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            # The store refused this step, so it stays refused: drop it, so the steps
            # before it can still be taken. A lost lock has emptied both lists already,
            # and a write that failed part way drops the molecule's entries here.
            self._keep_history_if_unchanged(
                entry.molecule_keys,
                entry.before if redo else entry.after,
                lambda: self._read_entry_state(project, entry),
                condition_id=entry.condition_id,
            )
            still_there = self._undo.redo_entry if redo else self._undo.undo_entry
            if still_there is entry:
                self._undo.discard(redo=redo)
            self._sync_undo_actions()
            self._refresh_undo_rows(project, entry)
            if not self._report_part_way_step(project, entry, verb, exc):
                self._status(
                    f"{verb} {entry.description} failed: {exc}; it is no longer on the {verb} list"
                )
            return False
        if redo:
            self._undo.redone()
        else:
            self._undo.undone()
        self._sync_undo_actions()
        self._refresh_undo_rows(project, entry)
        self._select_undo_row(entry)
        self._after_states_changed()
        self._status(f"{verb} {entry.description}")
        return True

    def _report_part_way_step(
        self, project: Project, entry: UndoEntry, verb: str, cause: Exception
    ) -> bool:
        """Name what a failed ``verb`` of a bulk step wrote and what it did not (#1895).

        A category rename is such a step too, for the molecules that had the name (#2305); its
        list is written before them, so the message says when the list is written back. The
        stored state of each molecule is read again, so a molecule whose own write failed
        part way is not counted as untouched. Returns ``False``, with nothing said, for an
        action on one molecule or on the category list alone, and when nothing of the step
        changed.
        """
        rename = entry.kind == CATEGORY_LIST and bool(entry.keys)
        if not rename and entry.kind not in (CURATION_BULK, WINDOW_BULK):
            return False
        old, new = (entry.before, entry.after) if verb == "Redo" else (entry.after, entry.before)
        stored: Any = _read_or_none(lambda: self._read_entry_state(project, entry))
        if stored == old:
            return False
        end = f"The step is no longer on the {verb} list"
        if rename:
            if stored is not None and stored.names == new.names:
                end = f"The category list is written back. {end}"
            old, new, stored = old.rows, new.rows, stored and stored.rows
        origin, target, now = dict(old), dict(new), dict(stored or ())
        written: list[str] = []
        bare: list[str] = []
        kept: list[str] = []
        other: list[str] = []
        for key in entry.keys:
            state = now.get(key)
            if state is not None and state == target.get(key):
                written.append(key)
            elif state is not None and state == origin.get(key):
                kept.append(key)
            elif (
                entry.kind == CURATION_BULK
                and state is not None
                and state.label == target[key].label
            ):
                bare.append(key)  # the label is stored, its reason row is not
            else:
                other.append(key)
        self._after_states_changed()
        self._post_part_way(
            f"{verb} {entry.description}",
            (
                ("written back", written),
                ("written back without a stored reason", bare),
                ("not written back", kept),
                ("in a state that is not known" if stored is None else "in another state", other),
            ),
            cause,
            end,
        )
        return True

    def _read_entry_state(self, project: Project, entry: UndoEntry) -> object:
        """Read the stored state of ``entry``'s molecule, in the form its ``kind`` names."""
        key = entry.molecule_key
        if entry.kind == CURATION:
            return curation_snapshot(project.path, key)
        if entry.kind == CURATION_BULK:
            return tuple((k, curation_snapshot(project.path, k)) for k in entry.keys)
        if entry.kind == WINDOW_BULK:
            return _bulk_window_states(project.path, entry.keys)
        if entry.kind == CATEGORY:
            return _category_state(stored_rows(project.path, (key,)))
        if entry.kind == TAGS:
            return _tag_state(stored_rows(project.path, (key,)))
        if entry.kind == CATEGORY_LIST:
            return _category_list_state(project.path, entry.condition_id, entry.keys)
        return _window_state(stored_rows(project.path, (key,)), entry.row)

    def _write_undo_state(
        self,
        project: Project,
        entry: UndoEntry,
        state: Any,
        reason: str,
        write_guard: Callable[[], None] | None = None,
    ) -> None:
        """Write ``state`` back for ``entry``'s molecule by the action's own setters.

        Each write appends to its log: ``/labels`` (and ``/labels/reject_log``) for an
        accept or reject, ``/settings/molecule_audit`` for a category or a window and
        ``/settings/tag_audit`` for a tag, whose ``reason`` column then reads ``undo`` or
        ``redo``. A category list has no log: it is written whole, and only the molecules a
        rename wrote gain rows. ``write_guard``, when given, runs before each molecule's write
        of a bulk step or a rename, so a lock lost part way stops the writes.
        """
        key = entry.molecule_key
        labeler = self._labeler_kwargs()
        if entry.kind == CURATION_BULK:
            # One step for every molecule of a threshold reject (#643), each by new rows.
            for each, snap in state:
                if write_guard is not None:
                    write_guard()
                project.restore_curation(
                    each,
                    snap.label,
                    pending=snap.pending,
                    reason=snap.reason,
                    note=snap.note,
                    value=snap.value,
                    restore_note=reason,
                    **labeler,
                )
        elif entry.kind == CURATION:
            snap: CurationSnapshot = state
            project.restore_curation(
                key,
                snap.label,
                pending=snap.pending,
                reason=snap.reason,
                note=snap.note,
                value=snap.value,
                restore_note=reason,
                **labeler,
            )
        elif entry.kind == CATEGORY:
            project.restore_categories(key, dict(state), reason=reason, **labeler)
        elif entry.kind == TAGS:
            restore_molecule_tags(
                project, key, dict(state), labeler=self._curator_name, reason=reason
            )
        elif entry.kind == CATEGORY_LIST:
            self._write_category_list_state(project, entry, state, reason, write_guard)
        elif entry.kind == WINDOW_BULK:
            # One step for every window of a photobleach mark (#1959), each by new rows.
            for each, window in state:
                if write_guard is not None:
                    write_guard()
                if window.whole:
                    project.reset_analysis_window(each, reason=reason, **labeler)
                else:
                    project.restore_analysis_windows(
                        each, dict(window.rows), reason=reason, **labeler
                    )
        else:
            window: WindowState = state
            if window.whole:
                project.reset_analysis_window(key, reason=reason, **labeler)
            else:
                project.restore_analysis_windows(key, dict(window.rows), reason=reason, **labeler)

    def _write_category_list_state(
        self,
        project: Project,
        entry: UndoEntry,
        state: CategoryListState,
        reason: str,
        write_guard: Callable[[], None] | None,
    ) -> None:
        """Write a condition's category list back, then the molecules a rename wrote (#1939).

        The list goes first: the library gives a molecule only a name its list holds. A row
        whose earlier name the list does not hold cannot be written back, so the step is
        refused before any write rather than part way.
        """
        other = entry.after if state == entry.before else entry.before
        now = {molecule_id: name for _, rows in other.rows for molecule_id, name in rows}
        changed = [
            (key, {molecule_id: name for molecule_id, name in rows if now.get(molecule_id) != name})
            for key, rows in state.rows
        ]
        for _, rows in changed:
            for name in rows.values():
                if name and name not in state.names:
                    raise ValueError(f"the category “{name}” of a molecule is not in the list")
        project.set_category_list(entry.condition_id, list(state.names))
        for key, rows in changed:
            if not rows:
                continue
            if write_guard is not None:
                write_guard()
            project.restore_categories(key, rows, reason=reason, **self._labeler_kwargs())

    def _refresh_undo_rows(self, project: Project, entry: UndoEntry) -> None:
        """Show the stored state of ``entry``'s molecule on its list rows and trace view."""
        key = entry.molecule_key
        rows = self._molecule_view.rows_of_key(key)
        try:
            if entry.kind == CURATION_BULK:
                view = self._molecule_view
                for each in entry.keys:
                    label = curation_snapshot(project.path, each).label
                    view.update_rows(view.rows_of_key(each), curation=curation_state(label))
                self._queue_analysis_refresh()
                self._queue_readiness_refresh()
            elif entry.kind == CURATION:
                label = curation_snapshot(project.path, key).label
                self._molecule_view.update_rows(
                    rows, curation=curation_state(label), disagree=False
                )
                self._queue_analysis_refresh()
                self._queue_readiness_refresh()
            elif entry.kind in (CATEGORY, CATEGORY_LIST, TAGS):
                # Each list row shows its own stored category and tags; a listed row the
                # store does not hold shows its key's first.
                stored: dict[str, dict[int, StoredMolecule]] = {}
                for m in stored_rows(project.path, entry.molecule_keys):
                    stored.setdefault(m.molecule_key, {})[m.row] = m
                for each, by_row in stored.items():
                    first = next(iter(by_row.values()))
                    for i in self._molecule_view.rows_of_key(each):
                        own = by_row.get(self._store_row(i), first)
                        self._molecule_view.update_rows([i], category=own.category, tags=own.tags)
                if entry.kind == TAGS:
                    self._sync_tag_completions()
                elif entry.kind == CATEGORY_LIST:
                    self._cheatsheet.refresh()  # the number keys follow the list (#633)
                    self._sync_similar_categories()
            else:
                self._queue_analysis_refresh()
                self._queue_readiness_refresh()
                self._queue_states_refresh()
                self._show_stored_windows(project.path, entry.molecule_keys)
        except Exception:  # noqa: BLE001 - the next full read shows it; the write stands
            self._queue_states_refresh()

    def _select_undo_row(self, entry: UndoEntry) -> None:
        """Select the molecule an undo or redo changed, so the curator sees it (#632).

        The row the action was made on when it still carries the molecule, else the
        first row that does. A row the filter hides is shown first.
        """
        rows = [i for i, t in enumerate(self._traces) if t.molecule_key == entry.molecule_key]
        if not rows:
            return
        own = self._list_row(entry.row)
        row = own if own in rows else rows[0]
        if CURATE_SECTION in self._sections and self._section != CURATE_SECTION:
            self.set_section(CURATE_SECTION)
        if row != self._molecule_list.currentRow() or not self._molecule_view.shown(row):
            self._select_shown(row)

    def _assign_category(self, integer_class: int) -> None:
        """Store class ``integer_class`` of the molecule's condition list as its category.

        The condition's persisted [`ClassLookup`][tether.project.conditions.ClassLookup]
        maps class ``N`` to its ``N``-th category. An unmapped class leaves the store and
        the selection unchanged.
        """
        verb = f"Category {integer_class} assignment"
        selection = self._writable_selection(verb)
        if selection is None:
            return
        project, row, trace, nonce = selection
        key = trace.molecule_key
        assert key is not None  # _writable_selection requires a project molecule
        try:
            stored = stored_molecule(project.path, key, row=self._store_row(row))
            classes = project.class_lookup(stored.condition_id).classes
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._status(f"{verb} failed: {exc}")
            return
        name = classes.get(integer_class)
        if name is None:
            count = f"{len(classes)} " + ("category" if len(classes) == 1 else "categories")
            # The warning is held until it is dismissed, so it offers the way out (#1925),
            # bound to the condition and the project that gave it: the selection may move.
            cid, path = stored.condition_id, project.path
            self._messages.post(
                f"{verb} unavailable: its condition has {count}",
                action=("Add categories…", lambda: self._add_categories_for(cid, path)),
            )
            return

        def read() -> tuple[tuple[str, str], ...]:
            return _category_state(stored_rows(project.path, (key,)))

        before = _read_or_none(read)
        try:
            self._guard_session_write(project, nonce)
            project.set_category(key, name, **self._labeler_kwargs())
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._keep_history_if_unchanged(key, before, read)
            self._status(f"{verb} failed: {exc}")
            return
        target = self._logged_name(key, row)
        self._record_undo(
            CATEGORY,
            key,
            row,
            f"category {integer_class} ({name}) of {target}",
            before,
            after=_read_or_none(read),
        )
        self._molecule_view.update_rows(self._molecule_view.rows_of_key(key), category=name)
        self._after_states_changed()
        self._status(f"Category {integer_class} ({name}) set for {target}")

    def _clear_category(self) -> None:
        """Clear the selected molecule's category to *uncategorized* (``0``, §7.3)."""
        verb = "Category clearing"
        selection = self._writable_selection(verb)
        if selection is None:
            return
        project, row, trace, nonce = selection
        key = trace.molecule_key
        assert key is not None  # _writable_selection requires a project molecule

        def read() -> tuple[tuple[str, str], ...]:
            return _category_state(stored_rows(project.path, (key,)))

        before = _read_or_none(read)
        try:
            self._guard_session_write(project, nonce)
            project.clear_category(key, **self._labeler_kwargs())
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._keep_history_if_unchanged(key, before, read)
            self._status(f"{verb} failed: {exc}")
            return
        target = self._logged_name(key, row)
        self._record_undo(
            CATEGORY,
            key,
            row,
            f"category clearing of {target}",
            before,
            after=_read_or_none(read),
        )
        self._molecule_view.update_rows(self._molecule_view.rows_of_key(key), category="")
        self._after_states_changed()
        self._status(f"Category cleared for {target}")

    # --- the category list of the selected molecule's condition (#633) ----------

    def _selected_condition_id(self) -> str | None:
        """The ``condition_id`` of the selected project molecule, or ``None``.

        ``None`` while no project is open, nothing is selected, the molecule has no
        condition, or its row cannot be read.
        """
        path = self._project_path
        row = self._molecule_list.currentRow()
        trace = self._traces[row] if 0 <= row < len(self._traces) else None
        if path is None or trace is None or trace.molecule_key is None:
            return None
        try:
            store_row = self._store_row(row)
            return stored_molecule(path, trace.molecule_key, row=store_row).condition_id or None
        except Exception:  # noqa: BLE001 - an unreadable row names no condition
            return None

    def category_names(self) -> dict[int, str] | None:
        """The category each number key assigns to the selected molecule, by class (#633).

        Class ``k`` is the ``k``-th name of the list of the selected molecule's condition,
        as the number keys and the overflow picker use it. ``None`` while no project
        molecule with a condition is selected, or when the list cannot be read.
        """
        from tether.services.curation import category_classes

        condition_id = self._selected_condition_id()
        if condition_id is None or self._project_path is None:
            return None
        try:
            return category_classes(self._project_path, condition_id)
        except Exception:  # noqa: BLE001 - the keys then show only their numbers
            return None

    def _category_members(self, condition_id: str, name: str) -> tuple[str, ...]:
        """The keys of the molecules of ``condition_id`` whose stored category is ``name``."""
        from tether.services.curation import category_members

        assert self._project_path is not None
        return category_members(self._project_path, condition_id, name)

    def category_usage(self, name: str, *, condition_id: str | None = None) -> int:
        """How many molecules of a condition have category ``name``.

        ``condition_id`` names the condition; ``None`` takes the selected molecule's.
        """
        if condition_id is None:
            condition_id = self._selected_condition_id()
        if condition_id is None:
            return 0
        try:
            return len(self._category_members(condition_id, name))
        except Exception:  # noqa: BLE001 - nothing read, so nothing to count
            return 0

    def _category_target(
        self, verb: str, condition_id: str | None
    ) -> tuple[Project, str, str] | None:
        """The writable project, the condition and the lock nonce of a list change.

        A given ``condition_id`` is used as it is: the editor binds the condition it was
        opened on, so a later change of the selection cannot redirect an edit (#633).
        ``None`` takes the selected molecule's condition. Says why on the status bar and
        returns ``None`` when the project is read-only, or with no ``condition_id`` when
        nothing is selected or the selected molecule has no condition.
        """
        if condition_id is not None:
            writable = self._writable_project(verb)
            if writable is None:
                return None
            project, nonce = writable
            return project, condition_id, nonce
        selection = self._writable_selection(verb)
        if selection is None:
            return None
        project, _row, _trace, nonce = selection
        condition_id = self._selected_condition_id()
        if condition_id is None:
            self._status(f"{verb} unavailable: the selected molecule has no condition")
            return None
        return project, condition_id, nonce

    def _current_category_names(self, condition_id: str | None = None) -> tuple[str, ...]:
        """The list of ``condition_id`` (default: the selected molecule's), or ``()``."""
        if condition_id is None:
            condition_id = self._selected_condition_id()
        if condition_id is None or self._project_path is None:
            return ()
        from tether.services.curation import category_names

        try:
            return category_names(self._project_path, condition_id)
        except Exception:  # noqa: BLE001 - show an empty list rather than guess
            return ()

    def _category_failed(
        self, message: str, condition_id: str | None, *, post: bool = True
    ) -> CategoryEdit:
        """Report ``message`` and return a failed edit that shows the list as stored.

        ``post=False`` when the status bar already says it.
        """
        from tether.gui.category_editor import CategoryEdit

        if post:
            self._status(message)
        self._sync_similar_categories()  # a rename that stopped part way changed the list
        names = self._current_category_names(condition_id)
        return CategoryEdit(ok=False, names=names, message=message)

    @staticmethod
    def _category_refusal(verb: str, exc: Exception, project: Project, condition_id: str) -> str:
        """What to tell the user of ``exc``, which stopped a name from joining a list.

        The library takes no list for a condition that is not named yet, and its text names
        the store; the user reads [`NOT_NAMED`][tether.gui.category_editor.NOT_NAMED] (#2143).
        """
        from tether.gui.category_editor import NOT_NAMED
        from tether.services.curation import condition_key

        if isinstance(exc, KeyError):
            with suppress(Exception):  # unreadable: the library's own text stands
                if condition_key(project.path, condition_id) is None:
                    return NOT_NAMED.line
        return f"{verb} failed: {exc}"

    def _category_done(self, names: Sequence[str], message: str) -> CategoryEdit:
        """Report ``message``, show the new names on the keys, and return the edit."""
        from tether.gui.category_editor import CategoryEdit

        self._status(message)
        self._cheatsheet.refresh()
        self._sync_similar_categories()
        return CategoryEdit(ok=True, names=tuple(names), message=message)

    def _record_category_list_undo(
        self,
        project: Project,
        condition_id: str,
        description: str,
        before: CategoryListState | None,
        keys: tuple[str, ...] = (),
    ) -> None:
        """Put a stored change of a condition's category list on the undo list (#1939).

        ``keys`` are the molecules a rename wrote. When a state cannot be read, the change is
        stored but cannot be undone, and the entries of the list and of ``keys`` leave both
        lists, as [`_record_undo`][] does for a molecule.
        """
        after = _read_or_none(lambda: _category_list_state(project.path, condition_id, keys))
        if before is None or after is None:
            self._undo.clear_redo()
            self._forget_undo(*keys, condition_id=condition_id)
            return
        if after == before:
            return
        self._undo.push(
            UndoEntry(
                CATEGORY_LIST,
                "",
                -1,
                description,
                before,
                after,
                keys=keys,
                condition_id=condition_id,
            )
        )
        self._sync_undo_actions()

    def _write_category_list(
        self,
        project: Project,
        nonce: str,
        condition_id: str,
        write: Callable[[], Any],
        describe: Callable[[tuple[str, ...]], str],
    ) -> tuple[str, ...]:
        """Run one change of a condition's list that writes no molecule; return the new names.

        The list before and after goes on the undo list as ``describe(names)`` (#1939). A
        failed write is raised again for the caller to report.
        """

        def read() -> CategoryListState:
            return _category_list_state(project.path, condition_id)

        before = _read_or_none(read)
        try:
            self._guard_session_write(project, nonce)
            names = tuple(write().categories)
        except Exception:
            self._keep_history_if_unchanged((), before, read, condition_id=condition_id)
            raise
        self._record_category_list_undo(project, condition_id, describe(names), before)
        return names

    def add_category(self, name: str, *, condition_id: str | None = None) -> CategoryEdit:
        """Add ``name`` at the end of the list of a condition.

        ``condition_id`` names the condition; ``None`` takes the selected molecule's, as
        it does for each of the list changes below. It calls
        [`Project.add_category`][tether.project.core.Project.add_category] under the
        session's lock. The new name takes the next number key. Each of the list changes is
        one step of the undo list (#1939).
        """
        verb = "Add category"
        target = self._category_target(verb, condition_id)
        if target is None:
            return self._category_failed(self.status_message, condition_id, post=False)
        project, condition_id, nonce = target
        try:
            names = self._write_category_list(
                project,
                nonce,
                condition_id,
                lambda: project.add_category(condition_id, name),
                lambda names: f"add of category “{names[-1]}”",
            )
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            return self._category_failed(
                self._category_refusal(verb, exc, project, condition_id), condition_id
            )
        return self._category_done(names, f"Category {len(names)} ({names[-1]}) added")

    def rename_category(
        self, old: str, new: str, *, condition_id: str | None = None
    ) -> CategoryEdit:
        """Rename ``old`` to ``new`` and keep the category of every molecule that has it.

        The list keeps the position, so the number key stays the same
        ([`Project.rename_category`][tether.project.core.Project.rename_category]).
        Molecules store their category by name, so each molecule of the condition that
        has ``old`` is then given ``new``
        ([`Project.set_category`][tether.project.core.Project.set_category]), with one
        molecule edit log row each that names the rename. All under the session's lock.
        """
        verb = "Rename category"
        target = self._category_target(verb, condition_id)
        if target is None:
            return self._category_failed(self.status_message, condition_id, post=False)
        project, condition_id, nonce = target
        members: tuple[str, ...] = ()

        def read() -> CategoryListState:
            return _category_list_state(project.path, condition_id, members)

        before = None
        try:
            members = self._category_members(condition_id, old)
            before = _read_or_none(read)
            self._guard_session_write(project, nonce)
            result = project.rename_category(condition_id, old, new)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._keep_history_if_unchanged(members, before, read, condition_id=condition_id)
            return self._category_failed(f"{verb} failed: {exc}", condition_id)
        renamed = result.categories[result.code_of(new.strip())]
        reason = f"category renamed from {old!r} to {renamed!r}"
        moved = 0
        for key in members:
            try:
                self._guard_session_write(project, nonce)
                project.set_category(key, renamed, reason=reason, **self._labeler_kwargs())
            except Exception as exc:  # noqa: BLE001 - say what is left, never hide it
                left = len(members) - moved
                # Renamed part way: no step can take that back whole (#1939).
                self._undo.clear_redo()
                self._forget_undo(*members, condition_id=condition_id)
                self._after_states_changed()
                return self._category_failed(
                    f"{verb}: “{old}” is now “{renamed}” in the list, but {left} of "
                    f"{len(members)} molecules still have “{old}”: {exc}",
                    condition_id,
                )
            self._molecule_view.update_rows(self._molecule_view.rows_of_key(key), category=renamed)
            moved += 1
        self._record_category_list_undo(
            project,
            condition_id,
            f"rename of category “{old}” to “{renamed}”",
            before,
            keys=members,
        )
        self._after_states_changed()
        noun = "molecule keeps" if moved == 1 else "molecules keep"
        return self._category_done(
            result.categories, f"Category “{old}” renamed to “{renamed}”; {moved} {noun} it"
        )

    def remove_category(self, name: str, *, condition_id: str | None = None) -> CategoryEdit:
        """Remove ``name`` from the list of a condition.

        It calls [`Project.remove_category`][tether.project.core.Project.remove_category]
        under the session's lock. The library's rule applies: a molecule that has
        ``name`` keeps it as its stored category, and the categories after it move up
        one number key. The editor asks before it calls this for a used name.
        """
        verb = "Remove category"
        target = self._category_target(verb, condition_id)
        if target is None:
            return self._category_failed(self.status_message, condition_id, post=False)
        project, condition_id, nonce = target
        try:
            used = len(self._category_members(condition_id, name))
            names = self._write_category_list(
                project,
                nonce,
                condition_id,
                lambda: project.remove_category(condition_id, name),
                lambda _names: f"removal of category “{name}”",
            )
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            return self._category_failed(f"{verb} failed: {exc}", condition_id)
        message = f"Category “{name}” removed"
        if used:
            noun = "molecule keeps" if used == 1 else "molecules keep"
            message += f"; {used} {noun} it as a name that is not in the list"
        return self._category_done(names, message)

    def move_category(
        self, name: str, offset: int, *, condition_id: str | None = None
    ) -> CategoryEdit:
        """Move ``name`` ``offset`` places in the list (``-1`` up, ``+1`` down).

        The new order is written with
        [`Project.set_category_list`][tether.project.core.Project.set_category_list]
        under the session's lock. Molecules keep their categories; the number keys follow
        the new order.
        """
        verb = "Move category"
        target = self._category_target(verb, condition_id)
        if target is None:
            return self._category_failed(self.status_message, condition_id, post=False)
        project, condition_id, nonce = target
        from tether.services.curation import category_names

        try:
            names = list(category_names(project.path, condition_id))
            index = names.index(name)
        except ValueError:
            return self._category_failed(
                f"{verb} failed: “{name}” is not in the list", condition_id
            )
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            return self._category_failed(f"{verb} failed: {exc}", condition_id)
        target_index = index + offset
        if not 0 <= target_index < len(names):
            return self._category_failed(
                f"{verb} unavailable: “{name}” is at the end of the list", condition_id
            )
        names.insert(target_index, names.pop(index))
        try:
            stored = self._write_category_list(
                project,
                nonce,
                condition_id,
                lambda: project.set_category_list(condition_id, names),
                lambda _names: f"move of category “{name}”",
            )
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            return self._category_failed(f"{verb} failed: {exc}", condition_id)
        return self._category_done(stored, f"Category “{name}” is now category {target_index + 1}")

    def start_category_list(
        self, names: Sequence[str], action: str, *, condition_id: str | None = None
    ) -> CategoryEdit:
        """Write ``names`` as the whole list of a condition with no category (#1964).

        **Use a starter set** and **Copy from…** of the editor; ``action`` names the one
        that asks, for the message. One
        [`Project.set_category_list`][tether.project.core.Project.set_category_list] write
        under the session's lock, so the names take the keys 1 upward in their order. It
        writes no molecule. Refused, with the reason, when the condition already has a
        category: the list as stored is read under the lock, so an editor opened before
        another change cannot replace a list it did not show.
        """
        target = self._category_target(action, condition_id)
        if target is None:
            return self._category_failed(self.status_message, condition_id, post=False)
        project, condition_id, nonce = target
        from tether.services.curation import category_names

        try:
            current = category_names(project.path, condition_id)
            if current:
                noun = "category" if len(current) == 1 else "categories"
                return self._category_failed(
                    f"{action} unavailable: this condition already has {len(current)} "
                    f"{noun}. A list is started only for a condition with no category.",
                    condition_id,
                )
            stored = self._write_category_list(
                project,
                nonce,
                condition_id,
                lambda: project.set_category_list(condition_id, list(names)),
                lambda _names: "start of the category list",
            )
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            return self._category_failed(
                self._category_refusal(action, exc, project, condition_id), condition_id
            )
        count = len(stored)
        noun = "category" if count == 1 else "categories"
        return self._category_done(stored, f"{action}: {count} {noun} added, keys 1 to {count}")

    def category_sources(self, condition_id: str) -> tuple[CategorySource, ...]:
        """The other conditions of the project that have a category, for **Copy from…**.

        In the order the project registers them, each with its list. ``()`` when the
        project cannot be read (#1964).
        """
        from tether.gui.category_editor import CategorySource
        from tether.services.curation import category_names, condition_tags

        path = self._project_path
        if path is None:
            return ()
        try:
            # The read-only service command that reads every /conditions row, keyed by
            # condition_id in row order; only its keys are used here.
            others = [cid for cid in condition_tags(path) if cid != condition_id]
            lists = [(cid, category_names(path, cid)) for cid in others]
        except Exception:  # noqa: BLE001 - nothing read, so nothing to offer
            return ()
        return tuple(
            CategorySource(condition=self._condition_text(cid), names=tuple(names))
            for cid, names in lists
            if names
        )

    def _add_categories_for(self, condition_id: str, path: Path) -> None:
        """**Add categories…** of a missing-category warning: open that condition's list.

        Refused, with a status message, when the project that gave the warning is no
        longer the open one (#1925).
        """
        if self._project_path is None or Path(self._project_path) != Path(path):
            self._status("Add categories unavailable: the project of that warning is closed")
            return
        self.show_category_editor(condition_id=condition_id)

    def show_category_editor(self, *, condition_id: str | None = None) -> CategoryEditor | None:
        """Open the editor of the list of the selected molecule's condition (#633).

        **Curation → Categories…** and the **Categories…** button of the browser panel.
        Returns the editor after it closes, or ``None`` (with a status message) when no
        project molecule with a condition is selected. A read-only project shows the list,
        and each change then says why it is unavailable. ``condition_id`` opens that
        condition's list instead of the selected molecule's (the **Add categories…** of a
        held warning, #1925).
        """
        from tether.gui.category_editor import CategoryEditor

        condition_id = condition_id or self._selected_condition_id()
        if condition_id is None:
            self._status("Categories: select a molecule of a condition in an open project first")
            return None
        # Every read and write of the editor is bound to the condition it opens on: a
        # rename the filter hides, or a click, can move the selection to a molecule of
        # another condition while the editor is open (#633).
        cid = condition_id
        editor = CategoryEditor(
            self._condition_text(cid),
            self._current_category_names(cid),
            usage=lambda name: self.category_usage(name, condition_id=cid),
            add=lambda name: self.add_category(name, condition_id=cid),
            rename=lambda old, new: self.rename_category(old, new, condition_id=cid),
            remove=lambda name: self.remove_category(name, condition_id=cid),
            move=lambda name, offset: self.move_category(name, offset, condition_id=cid),
            start=lambda names, action: self.start_category_list(names, action, condition_id=cid),
            sources=lambda: self.category_sources(cid),
            parent=self._window,
        )
        self._category_editor = editor
        editor.exec()
        return editor

    def _condition_text(self, condition_id: str) -> str:
        """The condition's identity fields in one line, else its ``condition_id``."""
        from tether.gui.conditions import _key_summary
        from tether.services.curation import condition_key

        assert self._project_path is not None
        try:
            key = condition_key(self._project_path, condition_id)
        except Exception:  # noqa: BLE001 - the id alone still names it
            key = None
        return f"{_key_summary(key)} ({condition_id})" if key is not None else condition_id

    @property
    def category_editor(self) -> CategoryEditor | None:
        """The last category editor opened, or ``None`` before the first."""
        return self._category_editor

    @property
    def categories_button(self) -> QtWidgets.QPushButton:
        """The browser panel's **Categories…** button, which opens the editor."""
        return self._categories_button

    def _nudge_window(self, bound: int, delta: int) -> None:
        """Move the analysis window's start (``bound`` 0) or end (``bound`` 1) by ``delta``."""
        self._move_window_edge(bound, lambda stored: stored.window[bound] + delta)

    def _set_window_edge(self, bound: int, frame: int) -> None:
        """Put the window's start or end at trace frame ``frame``: a drag or the plot menu (#1956).

        ``frame`` is trace-relative, as the dock gives it; the trace starts at the
        molecule's first frame.
        """
        self._move_window_edge(bound, lambda stored: stored.frame_range[0] + frame)

    def _move_window_edge(self, bound: int, target: Callable[[StoredMolecule], int]) -> None:
        """Store the analysis window with its start or end at the frame ``target`` names.

        The window is ``[start, stop)`` in absolute frames. A move past the end of the
        molecule's ``frame_range`` stops there. One that would empty the window or change
        nothing is refused and stores nothing; a stored one redraws the dock's window and
        idealization overlay (§7.3).
        """
        verb = "Analysis-window editing"
        selection = self._writable_selection(verb)
        if selection is None:
            return
        project, row, trace, nonce = selection
        key = trace.molecule_key
        assert key is not None  # _writable_selection requires a project molecule
        try:
            stored = stored_molecule(project.path, key, row=self._store_row(row))
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._status(f"{verb} failed: {exc}")
            return
        start, stop = stored.window
        wanted = [start, stop]
        lo, hi = stored.frame_range
        wanted[bound] = min(max(target(stored), lo), hi)
        name = "start" if bound == 0 else "end"
        if wanted[0] >= wanted[1]:
            reason = "the window must keep at least one frame"
        elif wanted == [start, stop]:
            at_end = wanted[bound] == (lo, hi)[bound]
            reason = f"the window {name} is at the {'trace ' + name if at_end else 'frame chosen'}"
        else:
            reason = None
        if reason is not None:
            self._status(f"Analysis window unchanged at [{start}, {stop}): {reason}")
            return
        self._write_window(
            project,
            nonce,
            row,
            trace,
            lambda: project.set_analysis_window(key, *wanted, **self._labeler_kwargs()),
            verb,
            "Analysis window",
            "analysis window",
        )

    def _reset_window(self) -> None:
        """Restore the analysis window to the molecule's whole ``frame_range`` (``R``)."""
        verb = "Analysis-window reset"
        selection = self._writable_selection(verb)
        if selection is None:
            return
        project, row, trace, nonce = selection
        key = trace.molecule_key
        assert key is not None  # _writable_selection requires a project molecule
        self._write_window(
            project,
            nonce,
            row,
            trace,
            lambda: project.reset_analysis_window(key, **self._labeler_kwargs()),
            verb,
            "Analysis window reset to",
            "analysis window reset",
        )

    def _photobleach(self) -> None:
        """Detect the summed-intensity photobleach and end the analysis window there (``P``).

        Runs the native single-step detector
        ([`detect_photobleach`][tether.fret.photobleach.detect_photobleach]) on the
        molecule's background-subtracted (``corrected``) donor and acceptor over its
        ``frame_range``, as [`compute_photobleach`][tether.project.photobleach.compute_photobleach]
        does, and stores ``[start, first bleach)`` with the window's start kept — tMAVEN's
        ``P`` moves only the end. With no bleach the end is the trace end. A bleach at or
        before the window start is refused. It is a manual window, so a later project
        photobleach pass leaves it alone; the per-channel ``bleach_frames`` the
        corrections read are not changed here.
        """
        verb = "Photobleach detection"
        selection = self._writable_selection(verb)
        if selection is None:
            return
        project, row, trace, nonce = selection
        key = trace.molecule_key
        assert key is not None  # _writable_selection requires a project molecule
        try:
            stored = stored_molecule(project.path, key, row=self._store_row(row))
            bleach = summed_bleach_frame(project.path, stored)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._status(f"{verb} failed: {exc}")
            return
        start = stored.window[0]
        if bleach <= start:
            self._status(
                f"{verb} unavailable: the summed intensity bleaches at frame {bleach}, "
                f"not after the window start {start}"
            )
            return
        found = (
            f"Photobleach at frame {bleach}:"
            if bleach < stored.frame_range[1]
            else "No photobleach step found:"
        )
        self._write_window(
            project,
            nonce,
            row,
            trace,
            lambda: project.set_analysis_window(key, start, bleach, **self._labeler_kwargs()),
            verb,
            f"{found} analysis window",
            "photobleach mark",
        )

    @property
    def mark_photobleach_action(self) -> Any:
        """The **Curation → Mark photobleach for all molecules** action (#1959)."""
        return self._act_mark_photobleach

    def mark_photobleach_all(self, movie_id: str | None = None) -> int:
        """Mark the photobleach of every molecule of a movie, as ``P`` does on one (#1959).

        **Curation → Mark photobleach for all molecules.** The movie is ``movie_id``, else the
        selected molecule's. It runs the registered service command ``mark-photobleach``
        ([`mark_photobleach_held`][tether.services.bleach_windows.mark_photobleach_held]) under
        the session lock: the detection of ``P``, on each molecule whose window is still its
        whole trace, and the window ends at the bleach with its start kept. A window the user
        set is skipped. The action is one step on the undo list. The status line names how
        many windows were set, how many were skipped and in how many no photobleach was
        found. Refused, with a status message and nothing written, in a read-only project,
        while idealization runs and with no project molecule listed. Returns how many windows
        were set.
        """
        from tether.services import RequestRefused
        from tether.services.bleach_windows import (
            MarkPhotobleachIncomplete,
            mark_photobleach_held,
            movie_molecule_keys,
        )

        verb = "Mark photobleach"
        writable = self._writable_project(verb)
        if writable is None:
            return 0
        project, nonce = writable
        movie = self._threshold_movie(movie_id)
        if movie is None:
            self._status(f"{verb} unavailable: no molecule of the project is listed")
            return 0
        name = self._movie_name(movie)
        keys = _read_or_none(lambda: movie_molecule_keys(project.path, movie)) or ()
        before = dict(_read_or_none(lambda: _bulk_window_states(project.path, keys)) or ())
        result = None
        failure: Exception | None = None
        written: tuple[str, ...] = ()
        try:
            self._guard_session_write(project, nonce)
            result = mark_photobleach_held(
                project,
                movie=movie,
                by=self._curator_name,
                write_guard=lambda: self._guard_session_write(project, nonce),
            )
            written = result.marked_keys
        except RequestRefused as exc:
            self._status(f"{verb} refused: {exc}")
            return 0
        except MarkPhotobleachIncomplete as exc:
            written, failure = exc.written, exc
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            failure = exc
        if failure is not None:
            # A write that failed part way can have changed its molecule.
            for key in keys:
                if key not in written:
                    self._keep_history_if_unchanged(
                        key,
                        before.get(key),
                        lambda key=key: _bulk_window_states(project.path, (key,))[0][1],
                    )
        self._record_window_bulk_undo(project, written, before, name)
        if written:
            self._queue_analysis_refresh()
            self._queue_readiness_refresh()
            self._queue_states_refresh()  # a window edit can make a row's fit stale
            try:
                self._show_stored_windows(project.path, written)
            except Exception:  # noqa: BLE001 - the writes stand; the next read shows them
                self._queue_states_refresh()
        if failure is not None:
            self._status(f"{verb} failed after {len(written)} windows: {failure}")
            return len(written)
        assert result is not None
        self._status(
            f"Photobleach marked for movie {name}: {len(result.marked)} windows set, "
            f"{len(result.skipped)} skipped (window already set), {len(result.not_found)} "
            "not found" + (". Edit > Undo takes them back" if written else "; nothing written")
        )
        return len(written)

    def _record_window_bulk_undo(
        self,
        project: Project,
        keys: Sequence[str],
        before: Mapping[str, WindowState],
        movie_name: str,
    ) -> None:
        """Put a photobleach mark of ``keys`` on the undo list as one step (#1959).

        When a state cannot be read, the action is stored but cannot be undone, and the
        entries of its molecules leave both lists.
        """
        if not keys:
            return
        prior = tuple((key, before.get(key)) for key in keys)
        after = _read_or_none(lambda: _bulk_window_states(project.path, keys))
        first = _read_or_none(lambda: stored_rows(project.path, keys[:1])[0].row)
        if after is None or first is None or any(state is None for _, state in prior):
            for key in keys:
                self._undo.forget(key)
            self._undo.clear_redo()
            self._sync_undo_actions()
            return
        n = len(keys)
        description = f"photobleach mark of {n} molecule{'s' if n != 1 else ''} of {movie_name}"
        entry = UndoEntry(WINDOW_BULK, keys[0], first, description, prior, after, keys=tuple(keys))
        self._undo.push(entry)
        self._sync_undo_actions()

    def _write_window(
        self,
        project: Project,
        nonce: str,
        row: int,
        trace: TraceView,
        write: Callable[[], object],
        verb: str,
        done: str,
        undo_text: str,
    ) -> None:
        """Run one analysis-window write, then show the window the project now stores.

        The window is read back from the project rather than assumed from the request,
        so the dock's bounds and overlay always agree with ``/molecules.analysis_window``.
        The windows before and after go on the undo list as ``undo_text`` (#632).
        """
        key = trace.molecule_key
        assert key is not None  # every caller passed _writable_selection
        store_row = self._store_row(row)

        def read() -> WindowState:
            return _window_state(stored_rows(project.path, (key,)), store_row)

        before = _read_or_none(read)
        try:
            self._guard_session_write(project, nonce)
            write()
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive and surface the failure
            self._keep_history_if_unchanged(key, before, read)
            self._status(f"{verb} failed: {exc}")
            return
        self._queue_analysis_refresh()
        self._queue_readiness_refresh()
        self._queue_states_refresh()  # a window edit can make the row's fit stale
        target = self._logged_name(key, row)
        try:
            by_row = self._show_stored_windows(project.path, (key,))
        except Exception as exc:  # noqa: BLE001 - the write stands; say what is not shown
            self._record_undo(WINDOW, key, row, undo_text, None)  # cannot be undone
            self._status(
                f"Analysis window saved for {target}, but the trace view could not reread it: {exc}"
            )
            return
        after = _window_state(tuple(by_row.values()), store_row)
        description = f"{undo_text} of {target}"
        self._record_undo(WINDOW, key, row, description, before, after=after)
        selected = by_row.get(store_row) or next(iter(by_row.values()))
        start, stop = selected.window
        self._status(f"{done} [{start}, {stop}) for {target}")

    def _show_stored_windows(
        self, path: str | Path, keys: Iterable[str]
    ) -> dict[int, StoredMolecule]:
        """Give each listed trace of ``keys`` its stored analysis window; return them by row.

        A window setter writes every row that carries a key, each clamped to its own
        ``frame_range``, so each listed row takes its own stored window back, and a
        listed row the store does not hold takes its key's first. The current trace's
        dock bounds and overlay are redrawn. Raises ``KeyError`` when no row carries
        any of ``keys``.
        """
        from dataclasses import replace

        stored = stored_rows(path, keys)
        if not stored:
            raise KeyError(f"no molecule with any of the molecule_keys in {Path(path).name}")
        by_row = {m.row: m for m in stored}
        first: dict[str, StoredMolecule] = {}
        for m in stored:
            first.setdefault(m.molecule_key, m)
        current = self._molecule_list.currentRow()
        for i, listed in enumerate(self._traces):
            mine = by_row.get(self._store_row(i))
            if mine is None or mine.molecule_key != listed.molecule_key:
                mine = first.get(listed.molecule_key or "")
            if mine is None:
                continue
            window = _relative_window(mine.frame_range[0], listed.n_frames, mine.window)
            self._traces[i] = replace(listed, analysis_window=window)
            # The table's window values follow the new window (#1928).
            self._molecule_view.set_trace(i, self._traces[i])
            if i == current and self._trace_dock.trace is not None:
                self._trace_dock.set_analysis_window(window)
        return by_row

    def _toggle_grid(self) -> None:
        """Show or hide the trace panel's grid (``G``, #364): a view, it writes nothing."""
        shown = self._trace_dock.toggle_grid()
        self._status("Grid shown" if shown else "Grid hidden")

    def _toggle_idealized(self) -> None:
        """Show or hide the idealized path (``S``, #1972) through its Curation menu item."""
        self._act_show_idealized.toggle()

    def _set_idealized_shown(self, shown: bool) -> None:
        """Show or hide the idealized path and its state markers: a view, it writes nothing."""
        self._trace_dock.set_idealization_shown(shown)
        dock = self._trace_dock
        missing = dock.trace is not None and dock.idealized_path is None
        if shown and missing and self._no_path_reason is not None:
            self._status(f"Idealized path on, but not drawn: {self._no_path_reason}")
            return
        self._status("Idealized path shown" if shown else "Idealized path hidden")

    def _show_stored_path(self, row: int) -> str | None:
        """Draw the stored idealized path of list row ``row``, the shown molecule (#2132).

        The path is read from the project file each time, so it is the same after another
        selection, a new fit and a reopen. Returns what the status bar says when the project
        stores a model but no path is drawn, else ``None``. The reason is also kept for the
        **Show idealized path** command, and for the messages of an open and of a fit.
        """
        self._no_path_reason, any_model = self._draw_stored_path(row)
        reason = self._no_path_reason
        self._no_path_note = f"no idealized path: {reason}" if reason and any_model else None
        return self._no_path_note

    def _with_no_path_note(self, text: str) -> str:
        """``text``, and why the selected molecule shows no idealized path if it does not."""
        dock = self._trace_dock
        if self._no_path_note is None or dock.trace is None or not dock.idealization_shown:
            return text
        return f"{text}; the selected molecule has {self._no_path_note}"

    def _draw_stored_path(self, row: int) -> tuple[str | None, bool]:
        """Draw the stored path of list row ``row``; why none is drawn, and if a model exists."""
        from tether.services.idealize import stored_path

        key = self._traces[row].molecule_key if 0 <= row < len(self._traces) else None
        if self._project_path is None or key is None or self._trace_dock.trace is None:
            return None, False
        try:
            stored = stored_path(self._project_path, self._store_row(row), key)
        except Exception as exc:  # noqa: BLE001 - the trace still shows, without its path
            self._trace_dock.clear_idealization()
            return f"the stored path cannot be read: {exc}", True
        if stored.path is not None:
            # A path is stored as wide as the longest trace, on the frames of the movie.
            trace = self._trace_dock.trace
            own = stored.path[trace.frame_offset : trace.frame_offset + trace.n_frames]
            try:
                self._trace_dock.set_idealization(
                    own, stored.model_name, left_out_by=stored.left_out_by
                )
                return None, True
            except ValueError:  # not one level for each frame of the trace
                reason: str | None = (
                    f"the path that model {stored.model_name} stores does not match the "
                    "frames of the trace"
                )
        else:
            reason = stored.reason
        self._trace_dock.clear_idealization()
        return reason, stored.any_model

    def _follow_calibration_band_preference(self) -> None:
        """Show the calibration band as the preferences file says; store each click (#1958).

        With no preferences file the band shows and nothing is stored. A failed write is a
        status message (see `_remember`), and the band still follows the click.
        """
        if self._preferences_file is not None:
            self._trace_dock.set_calibration_band_shown(
                preferences.calibration_band_shown(self._preferences_file)
            )
        self._trace_dock.connect_calibration_band(
            lambda shown: self._remember(
                lambda: preferences.set_calibration_band_shown(shown, self._preferences_file)
            )
        )

    def _follow_trace_parts_preference(self) -> None:
        """Show the trace panel's optional parts as stored; store each click (#1960).

        A stored name this version does not know is ignored. With no preferences file every
        part shows and nothing is stored. A failed write is a status message (see
        `_remember`), and the panel still follows the click.
        """
        from tether.gui.trace_dock import TRACE_PARTS

        if self._preferences_file is not None:
            stored = preferences.hidden_trace_parts(self._preferences_file)
            self._trace_dock.set_hidden_parts(stored & frozenset(TRACE_PARTS))
        self._trace_dock.connect_hidden_parts(
            lambda hidden: self._remember(
                lambda: preferences.set_hidden_trace_parts(hidden, self._preferences_file)
            )
        )

    def _unavailable(self, feature: str, reason: str) -> None:
        """Report a deferred GUI command without claiming it changed project data."""
        self._status(f"{feature} unavailable: {reason}")

    @property
    def is_idealizing(self) -> bool:
        """Whether a background task (the project fit, the correction pass) is running."""
        return self._tasks.busy

    @property
    def _idealize_future(self) -> Any | None:
        # The Future of the in-flight fit, held by the background-task service. Every
        # source-project writer gate reads it: None means idealization owns no HDF5.
        return self._tasks.future

    @property
    def idealize_dialog(self) -> Any | None:
        """The open "Idealize project…" dialog ([`show_idealize_dialog`][]), or ``None``."""
        return self._idealize_dialog

    def _idealize_unavailable(self) -> str | None:
        """Why "Idealize project…" cannot run now, or ``None`` when it can."""
        if self._idealize_future is not None:
            return "a background task is running; wait for it to finish"
        if self._linking_again:
            return _RELINK_RUNNING
        if self._curation_project is not None:
            self._refresh_project_lock()
        if self._idealizer is None or self._curation_project is None:
            return self._curation_read_only_reason or "load a project with extracted molecules"
        return None

    def show_idealize_dialog(self) -> Any | None:
        """Open "Idealize project…" (``I``, **Process** menu, #625); return the dialog.

        The dialog ([`IdealizeProjectDialog`][tether.gui.idealize_project.IdealizeProjectDialog])
        shows non-modal over the window, with the facts of the open project read now and the
        sidecar stored with its **Locate…** (#1971); its **Run** starts [`idealize_project`][]
        with the choice, and the dialog then shows the running fit and its summary. While a
        fit it started runs, this shows that dialog again. ``None``, with a status message,
        when no fit can run: no writable project, or a background task running.
        """
        from tether.gui.idealize_project import (
            IdealizeProjectDialog,
            located_sidecar,
            read_fit_facts,
            read_origins,
        )
        from tether.services.curation_finish import undecided_rules
        from tether.services.ranking_reject import rejected_counts

        if self._idealize_dialog is not None and self._idealize_dialog.running:
            self._idealize_dialog.dialog.show()
            self._idealize_dialog.dialog.raise_()
            return self._idealize_dialog
        reason = self._idealize_unavailable()
        project = self._curation_project
        if reason is not None or project is None:
            self._status(f"Idealize project unavailable: {reason}")
            return None
        try:
            facts = read_fit_facts(project)
            rejected = rejected_counts(project, facts.conditions)
            # The rule of each choice's undecided molecules, which the dialog states (#1927).
            undecided = undecided_rules(project, facts.conditions)
            origins = read_origins(project)
        except Exception as exc:  # noqa: BLE001 - keep the GUI alive, report the read failure
            self._status(f"Idealize project unavailable: {exc}")
            return None
        if self._idealize_dialog is not None:
            self._idealize_dialog.dialog.close()
        dialog = IdealizeProjectDialog(
            facts,
            exclude_rejected=self._exclude_rejected,
            on_exclude_rejected=self.set_exclude_rejected,
            rejected=rejected,
            undecided=undecided,
            origins=origins,
            read_plan=lambda fit: self._plan_conditions(project, fit),
            sidecar_python=located_sidecar(),
            on_run=lambda fit: self._idealize_from_dialog(project, fit),
            on_show_analyze=self._show_idealized_in_analyze,
            parent=self._window,
        )
        self._idealize_dialog = dialog
        self._idealize_for_plot = False

        def closed() -> None:
            # Closed while its fit runs, it is kept: the fit ends in it, and I shows it again.
            if self._idealize_dialog is dialog and not dialog.running:
                self._idealize_dialog = None

        dialog.dialog.finished.connect(closed)
        # Modeless, not open(): open() is window-modal, and the dialog stays while the fit
        # runs, which must leave the window usable (#1971).
        dialog.dialog.setModal(False)
        dialog.dialog.show()
        return dialog

    def _plan_conditions(self, project: Any, fit: Any) -> Any:
        """Read what *fit* by condition would do, for the open dialog (#2223).

        HDF5 refuses a write while the same process reads the file, so nothing is read while a
        task has the project; the dialog then follows it once the task has ended.
        """
        from tether.gui.idealize_project import condition_plan

        if self._project_in_use():
            self._read_when_free(self._refresh_idealize_rule)
            raise RuntimeError("a background task is running; wait for it to finish")
        return condition_plan(project, fit)

    def idealize_for_plot(self) -> Any | None:
        """Do what Analyze's **Idealize now…** does (#1978); return the dialog.

        It opens the dialog of [`show_idealize_dialog`][]. When a fit started from it ends,
        the plot reads the model the fit wrote, says which model it read before, and is drawn
        again. A fit started from a menu leaves the plot's model as it is.
        """
        dialog = self.show_idealize_dialog()
        if dialog is not None:
            self._idealize_for_plot = True
        return dialog

    def _idealize_from_dialog(self, project: Any, fit: Any) -> bool:
        """Run the dialog's *fit* only on the *project* the dialog read (#1971 review).

        The dialog is modeless, so another project can open behind it; its choices then
        describe a project that is not the open one, and the fit is refused.
        """
        if self._curation_project is not project:
            self._drop_idealize_choice()
            self._status(
                "Idealize project unavailable: the open project changed since the dialog "
                "opened; open Idealize project… again"
            )
            return False
        return self.idealize_project(fit)

    def _drop_idealize_choice(self) -> None:
        """Close an "Idealize project…" dialog that has not started its fit.

        Its facts and choices are those of the project it read, so it goes when that
        project closes, loses its lock or gives way to another (#1971 review). A dialog
        whose fit runs stays: the fit holds the project until it ends.
        """
        dialog = self._idealize_dialog
        if dialog is None or dialog.running:
            return
        self._idealize_dialog = None
        with suppress(RuntimeError):
            dialog.dialog.close()

    def _show_idealized_in_analyze(self, model_name: str | None) -> None:
        """Open Analyze with *model_name*, the model the fit wrote, chosen (#1971 review)."""
        self.set_section(ANALYZE_SECTION)
        if model_name is None:
            return
        with suppress(KeyError):
            self._analysis_section.set_model(model_name)

    def idealize_project(self, fit: Any) -> bool:
        """Start the whole-project fit *fit* (#625).

        *fit* is a [`ProjectFit`][tether.gui.idealize_project.ProjectFit].

        It runs on the background-task service (#343) with progress and **Cancel**; the
        project stays open for browsing while every project write waits for it. The fit
        is the ``idealize`` command on the session's own project handle, bound to the
        exact lock held when it starts. A cancel stops it before its model is written,
        so the project is unchanged. With no interpreter of its own, the fit uses the one
        stored with **Locate…** (#1971). The open dialog shows the stage, the count and the
        elapsed time of the fit. Returns whether it started; a refusal is a status message
        and starts nothing.
        """
        from tether.gui.idealize_project import METHOD_LABELS, FitProgress, located_sidecar

        reason = self._idealize_unavailable()
        if reason is not None:
            self._status(f"Idealize project unavailable: {reason}")
            return False
        # The window's choice decides whether the rejected molecules join the fit (#643).
        fit = dataclasses.replace(
            fit, include_rejected=not fit.stale_only and not self._exclude_rejected
        )
        if fit.sidecar_python is None:
            located = located_sidecar()
            if located is not None:
                fit = dataclasses.replace(fit, sidecar_python=str(located))
        label = METHOD_LABELS.get(fit.method, fit.method)
        what = f"Refitting the stale {fit.method} model" if fit.stale_only else "Idealizing project"
        if fit.conditions:
            what = "Idealizing each condition"
        self._status(f"{what} ({label})…")
        tracker = FitProgress(fit)
        idealizer = self._idealizer

        def work(fit: Any, *, cancel: Any = None, progress: Any = None) -> Any:
            return idealizer(fit, cancel=cancel, progress=tracker.forward_to(progress))

        started = self._tasks.start(
            work,
            fit,
            context=fit,
            label=what,
            go_to=CURATE_SECTION,
            on_finished=self._finish_idealize,
            cancellable=True,
            reports_progress=True,
        )
        self._sync_project_write_controls()
        dialog = self._idealize_dialog
        if started is not None and dialog is not None:
            dialog.start_running(tracker, cancel=self._tasks.cancel)
        return started is not None

    def _finish_idealize(self, outcome: TaskOutcome) -> None:
        """Apply a finished project fit on the main thread: report it and draw the step line."""
        from tether.gui.idealize_project import (
            SIDECAR_REMEDY,
            conditions_message,
            outcome_message,
            skipped_molecules,
            stored_model,
        )
        from tether.gui.messages import Level
        from tether.gui.tasks import TaskState
        from tether.services.condition_fits import FAILED, SAVED, ConditionFitsResult
        from tether.services.idealize import SidecarUnavailable

        # The service has already stopped the timer, restored the cursor and stopped the
        # indicator, and holds no task: the write gates below see an idle shell.
        fit = outcome.context
        self._sync_project_write_controls()
        if self._curation_project is None:
            self._retry_session_release()
        dialog = self._idealize_dialog
        if dialog is not None and not dialog.running:
            dialog = None
        elif dialog is not None and not dialog.dialog.isVisible():
            # Closed while the fit ran: the summary waits in it no longer.
            self._idealize_dialog = None
            dialog = None
        if outcome.state is TaskState.CANCELLED:
            self._status("Idealize project cancelled: the project is unchanged")
            if dialog is not None:
                dialog.show_cancelled(self._idealization_names())
            return
        if outcome.state is not TaskState.DONE:
            self._refresh_project_lock()
            detail = f"Idealize project failed: {outcome.error}"
            plain = f"{outcome.error}."
            if isinstance(outcome.error, SidecarUnavailable):
                detail = f"{detail}. {SIDECAR_REMEDY}"
                # The probe's detail can name an environment variable: not in the dialog.
                plain = f"the sidecar did not start. {SIDECAR_REMEDY}"
            self._status(detail, Level.ERROR)
            if dialog is not None:
                dialog.show_failed(plain, self._idealization_names())
            return
        result = outcome.value
        # A run that makes several models can end with some of them saved (#2223).
        several = isinstance(result, ConditionFitsResult)
        if several:
            names = [one.model_name for one in result.in_state(SAVED)]
            if result.unsaved:
                self._refresh_project_lock()
        else:
            stored = stored_model(result)
            names = [] if stored is None else [stored.model_name]
        self._queue_readiness_refresh()
        self._queue_states_refresh()  # the rows now have a fit
        if self._idealize_for_plot and names:
            # The plot asked for this fit, so it reads the model the fit wrote (#1978).
            with suppress(KeyError):
                self._analysis_section.read_new_fit(names[0])
        self._queue_analysis_refresh()  # a model-derived plot may read the new fit
        if several:
            self._status(
                conditions_message(fit, result), Level.ERROR if result.in_state(FAILED) else None
            )
            if dialog is not None:
                dialog.show_conditions(fit, result)
            for name in names:
                self._show_state_counts_of(name)
        else:
            self._status(outcome_message(fit, result))
            if dialog is not None:
                try:
                    keys = [trace.molecule_key for trace in self._traces]
                    skipped = skipped_molecules(self._curation_project, fit, result, keys)
                except Exception:  # noqa: BLE001 - the summary must not hide the result
                    skipped = {}
                dialog.show_finished(fit, result, skipped)
            if stored is not None:
                self._show_state_counts(stored)
        # The shown molecule's path, read from the project as a selection reads it (#2132).
        self._show_stored_path(self._molecule_list.currentRow())
        said = self._with_no_path_note(self.status_message)
        if said != self.status_message:
            self._status(said)

    def _show_state_counts_of(self, model_name: str) -> None:
        """Fill the **States** column from a model that a run of several saved (#2223)."""
        project = self._curation_project
        if project is None:
            return
        try:
            stored = project.read_idealization(model_name)
        except Exception as exc:  # noqa: BLE001 - a failed read must not hide the result
            self._status(f"Idealize project: the state counts cannot be shown: {exc}")
            return
        self._show_state_counts(stored)

    def _show_state_counts(self, stored: Any) -> None:
        """Fill the list's **States** column from the model a fit wrote (#1972).

        Each row whose molecule the model fitted shows the number of distinct states of its
        stored path. A fit replaces the stored model of its name, so the counts of that
        model's earlier fit go with it: a molecule the new fit left out shows the count of
        another model this session wrote that holds it, the latest one, or an empty cell.
        """
        from tether.gui.molecule_list import state_counts

        keys = [trace.molecule_key for trace in self._traces]
        try:
            by_row = state_counts(keys, stored.molecule_keys, stored.state_paths)
        except Exception as exc:  # noqa: BLE001 - a mismatched result must not crash
            self._status(f"Idealize project: the state counts cannot be shown: {exc}")
            return
        project, models = self._fitted_state_counts
        if project != self._project_path:
            models = {}  # the counts of another project's models
        models.pop(stored.model_name, None)  # replaced: the latest fit goes last
        models[stored.model_name] = {keys[row]: n for row, n in by_row.items()}
        self._fitted_state_counts = (self._project_path, models)
        counts: dict[int, int | None] = {}
        for row, key in enumerate(keys):
            counts[row] = None
            for by_key in models.values():  # oldest first, so the latest fit wins
                if key in by_key:
                    counts[row] = by_key[key]
        self._molecule_view.set_state_counts(counts)

    def _idealization_names(self) -> list[str]:
        """The models the open project stores, for a cancelled or failed fit's dialog (#1971)."""
        project = self._curation_project
        if project is None:
            return []
        try:
            return list(project.list_idealizations())
        except Exception:  # noqa: BLE001 - a read failure must not hide the outcome
            return []

    def _step(self, delta: int) -> None:
        if not self._traces:
            self._status("Next trace" if delta > 0 else "Previous trace")
            return
        # The next row the filter shows; at either end the selection stays (#630).
        current = self._molecule_list.currentRow()
        new_row = self._molecule_view.shown_from(current, 1 if delta > 0 else -1)
        if new_row is None:
            if current < 0 or not self._molecule_view.shown(current):
                self._ensure_current_shown()
            return
        self._molecule_list.setCurrentRow(new_row)

    def _status(self, message: str, level: Any = None) -> None:
        self._messages.post(message, level)

    # --- lifecycle -----------------------------------------------------------

    def show(self) -> None:
        self._window.show()
        # Qt has sizes for the docks once the window shows, and the window has its first
        # size once the events of the show are handled; a resize before then is lost
        # (#1933).
        self._fit_timer.start(0)
        if self._first_choice is not None:
            self._first_screen_timer.start()

    def _fit_shown_section(self) -> None:
        """Fit the current section's docks, unless it was fitted already (#1933)."""
        if self._section not in self._fitted_sections:
            self._fit_section_docks(self._section)

    def close(self) -> None:
        """Remove the filter, settle writer ownership, and close the window."""
        self._close(close_window=True)

    def _close(self, *, close_window: bool) -> None:
        """Shared teardown for API/app shutdown and an in-progress window Close event.

        A running idealizer cannot be force-cancelled safely while its sidecar may
        still commit HDF5 data. Its result is abandoned visually, but the session
        lock is retained until that future completes and releases it from its done
        callback. With no active writer, the lock is released immediately.
        """
        from tether.gui import theme

        if self._closed:
            return
        self._closed = True
        # What the next launch restores (#628), saved while every widget still exists.
        self._remember_position()
        self._save_layout()
        self._reject_active_conditions_dialog()
        self._window.removeEventFilter(self._window_close_filter)
        self._window_close_filter = None
        self._help_watcher.remove()
        if self._app is not None:
            with suppress(RuntimeError, TypeError):
                self._app.aboutToQuit.disconnect(self.close)
            self._app = None
        self._event_filter.remove()
        self._lock_refresh_timer.stop()
        self._lock_release_timer.stop()
        self._analysis_refresh_timer.stop()
        self._readiness_refresh_timer.stop()
        self._fit_timer.stop()
        self._keep_first_size()
        self._held_reads.clear()
        future = self._idealize_future
        writable_project = self._curation_project
        session_project = self._session_project
        if writable_project is not None and future is not None and not future.done():
            # Give an abandoned in-flight writer a fresh full staleness window.
            # The write path re-checks ownership before committing, so a later
            # explicit steal still fails closed rather than racing HDF5.
            from tether.project.lock import LockedError

            with suppress(LockedError, OSError):
                writable_project.refresh_lock()
        self._curation_project = None
        self._set_read_only_reason(None)
        self._set_conflict_copy_warning(None)
        # An extraction into the project is cancelled, whichever action started it: it stops
        # after the stage it is in, and the project stays as it was (#354, #2585).
        if self._extraction_write is not None:
            self._extraction_write.cancel()
            self._extraction_write = None
        # A running fit is abandoned (its result is discarded): the service stops its
        # poll timer and restores the wait cursor it set, so it never leaks past close.
        self._tasks.abandon()
        # The ranker's fit opens no file, so it is simply forgotten (#639). A retrain that
        # had not saved is not saved, and the model files' locks are released (#640).
        self._rank_tasks.abandon()
        self._close_model_sessions()
        # The same for a running channel-map command (#353): its outcome is not applied
        # to a closed shell, and its worker stops once the command ends.
        self._channel_map.close()
        # The same for a running preview or extraction of the Prepare page (#350).
        if self._extraction is not None:
            self._extraction.close()
            # The level outlives the page: it no longer reaches a closed one (#2201).
            self._detail.changed.disconnect(self._import_page.set_detail_level)
            self._import_page.close()
        self._busy_indicator.stop()
        theme.unsubscribe(self._apply_menu_icons)
        self._molecule_view.close()
        self._start_page.close()
        # The "Idealize project…" dialog is non-modal: close it with the window.
        if self._idealize_dialog is not None:
            self._idealize_dialog.dialog.close()
            self._idealize_dialog = None
        if self._threshold_dialog is not None:
            self._threshold_dialog.dialog.close()
            self._threshold_dialog = None
        self._close_seed_dialog()
        # The correction summary is its own top-level window: it would outlive the shell.
        if self._correction_summary is not None:
            self._correction_summary.close()
            self._correction_summary = None
        self._close_manual_factor_dialog()
        self._jobs_panel.close()  # the Jobs panel is a window of its own (#1926)
        if session_project is not None and future is not None and not future.done():
            # Keep both lifecycle ownership records until the abandoned writer
            # settles. The repeating timer then attempts release and keeps retrying
            # any transient OSError. The completion callback also makes one safe
            # attempt for QApplication shutdown, but never drops state on failure.
            self._session_release_future = future
            self._lock_release_timer.start()

            def release_after_fit(_done: Any) -> None:
                self._session_release_future = None
                self._release_session_once()

            future.add_done_callback(release_after_fit)
        else:
            # Keep the lifecycle handle and process-local claim until the exact held
            # nonce is released. A transient unlink failure is retried by the timer
            # even though the visible shell has already closed.
            self._retry_session_release()
        self._tasks.shutdown()
        self._stop_movie_job()
        self._movie_tasks.shutdown()
        self._rank_tasks.shutdown()
        self._analysis_section.close()
        if self._overlap_dock is not None:
            self._overlap_dock.close()
        if self._ranker_panel is not None:
            self._ranker_panel.close()
        self._reset_movie_panel()
        self._messages.close()  # after the takedown, which can write a line to the log (#2196)
        self._trace_dock.close()
        if close_window:
            self._window.close()

    def __enter__(self) -> TetherShell:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


def make_store_idealizer(project: Project, *, _runner: Any = None) -> Idealizer:
    """Build the store-backed whole-project fit for a [`TetherShell`][] (#625).

    Returns ``idealizer(fit, cancel=None, progress=None)``, which runs
    [`fit_project`][tether.gui.idealize_project.fit_project] on *project*: the
    ``idealize`` command ([`run_held`][tether.services.idealize.run_held]) on this handle,
    whose session lock it requires and does not release. ``_runner`` is the private
    sidecar test seam of the command.
    """
    from tether.gui.idealize_project import fit_project

    def _idealize(fit: Any, *, cancel: Any = None, progress: Any = None) -> Any:
        return fit_project(project, fit, cancel=cancel, progress=progress, _runner=_runner)

    return _idealize


def make_store_overlap(
    project: Project | str | PathLike[str],
    *,
    aperture_radius: float | None = None,
) -> OverlapSeam:
    """Build the store-backed static-overlap-view seam for a [`TetherShell`][].

    The seam is [`overlap_lookup`][tether.services.curation.overlap_lookup] over the
    project's file: it reads ``/molecules`` (donor coordinates + ``movie_id``) and the
    cached ``/patches`` **once** and computes each molecule's nearest-neighbour distance +
    apertures-overlap flag, confined per movie (§5.2), as a ``molecule_key -> OverlapInfo``
    lookup the shell refreshes on selection. The geometry is static — spot coordinates
    never change with curation — so it is computed once, not per call (unlike the
    Analyze section's plots). ``aperture_radius`` defaults to the experiment's stored
    extraction ``disk_radius``, falling back to
    [`DEFAULT_APERTURE_RADIUS`][tether.analysis.overlap.DEFAULT_APERTURE_RADIUS] when absent, so the
    overlap threshold is never a hardcoded literal. An analysis-only project with no
    ``/patches`` still yields the NN readouts, with a ``None`` patch (§7.4).
    """
    return overlap_lookup(getattr(project, "path", project), aperture_radius=aperture_radius)


def _documents_folder() -> Path:
    """Qt's documents folder, which knows a moved or localized one; else the stdlib guess."""
    from pyqtgraph.Qt import QtCore

    location = QtCore.QStandardPaths.writableLocation(
        QtCore.QStandardPaths.StandardLocation.DocumentsLocation
    )
    if location and preferences.is_usable_folder(Path(location)):
        return Path(location)
    return preferences.documents_folder()


def _with_smd_suffix(path: str) -> str:
    """``path`` with ``.hdf5`` appended unless it already ends in an SMD suffix (#568).

    The comparison ignores case, so ``HANDOFF.HDF5`` is left as typed.
    """
    if Path(path).suffix.lower() in _SMD_SUFFIXES:
        return path
    return path + _SMD_SUFFIXES[0]


def _applied_summary(applied: AppliedReconcile) -> str:
    """A one-line status summary of what an [`TetherShell.import_return_leg`][] committed."""
    parts: list[str] = []
    if applied.idealization_written is not None:
        parts.append(f"imported model /idealization/{applied.idealization_written}")
    if applied.idealization_kept is not None:
        parts.append(f"kept model /idealization/{applied.idealization_kept}, already imported")
    if applied.windows_applied:
        parts.append(f"{len(applied.windows_applied)} window(s)")
    if applied.classes_applied:
        parts.append(f"{len(applied.classes_applied)} class(es)")
    if applied.classes_deferred:
        parts.append(f"{len(applied.classes_deferred)} class(es) deferred to M4")
    if applied.import_unfit_dropped:
        parts.append(f"{len(applied.import_unfit_dropped)} unfit trace(s) dropped")
    if applied.stale_after:
        parts.append(f"{len(applied.stale_after)} idealization(s) re-staled")
    if not parts:
        return "Return-leg import: nothing to apply"
    return "Return-leg import applied — " + ", ".join(parts)


class _StoreHandoff:
    """Store-backed `HandoffSeam` over [`tether.services.handoff`][].

    Binds one project + intensity quantity so all three legs use the same ``/traces``
    layer; see [`make_store_handoff`][]. Each leg is one function of the service, which
    imports the core only when it runs, so constructing the seam stays light.
    """

    def __init__(
        self,
        project: Project | str | PathLike[str],
        *,
        intensity_quantity: str,
        model_name: str | None,
        overwrite: bool,
    ) -> None:
        self._project = project
        self._intensity_quantity = intensity_quantity
        self._model_name = model_name
        self._overwrite = overwrite

    def hand_off(
        self, molecule_keys: list[str] | None, out_path: str | PathLike[str]
    ) -> HandoffManifest:
        return handoff_service.hand_off(
            self._project,
            molecule_keys,
            out_path=out_path,
            intensity_quantity=self._intensity_quantity,
        )

    def preview(
        self, smd_path: str | PathLike[str], *, model_path: str | PathLike[str] | None = None
    ) -> ReconcileReport:
        return handoff_service.preview_return_leg(
            self._project,
            smd_path,
            model_path=model_path,
            intensity_quantity=self._intensity_quantity,
            model_name=self._model_name,
        )

    def apply(
        self,
        smd_path: str | PathLike[str],
        decision: ReconcileDecision,
        *,
        model_path: str | PathLike[str] | None = None,
        previewed: ReconcileReport | None = None,
    ) -> AppliedReconcile:
        # A live GUI store is a Project handle, and the service writes through it with
        # `require_held_lock`: each write is bound to the retained session's exact nonce,
        # so a lock stolen while `_reconcile()` re-resolves the match — and released again
        # before the return leg persists — is still refused. Matches the retained-session
        # contract the whole-project fit of `make_store_idealizer` uses.
        return handoff_service.apply_return_leg(
            self._project,
            smd_path,
            model_path=model_path,
            intensity_quantity=self._intensity_quantity,
            model_name=self._model_name,
            accept_windows=decision.accept_windows,
            accept_classes=decision.accept_classes,
            import_idealization=decision.import_idealization,
            overwrite=self._overwrite,
            previewed=previewed,
        )


def make_store_handoff(
    project: Project | str | PathLike[str],
    *,
    intensity_quantity: str = "corrected",
    model_name: str | None = None,
    overwrite: bool = False,
) -> HandoffSeam:
    """Build the store-backed `HandoffSeam` for a [`TetherShell`][].

    Binds one ``.tether`` project + intensity quantity across all three legs so the
    outbound SMD and the return-leg intensity match use the **same** ``/traces`` layer
    (§5.3). ``model_name`` is the ``/idealization`` entry an accepted idealization
    import writes (``None`` → the ``tmaven-import`` default); ``overwrite`` guards
    clobbering it — the default ``False`` keeps the re-import non-destructive (a repeat
    import into the same name is refused, not silently overwritten, §7.4).
    """
    return _StoreHandoff(
        project,
        intensity_quantity=intensity_quantity,
        model_name=model_name,
        overwrite=overwrite,
    )


#: The question of **Finish curation** when undecided molecules remain (#1927).
UNDECIDED_QUESTION = (
    "{n} molecules of {movie} are undecided. Leave them out of idealization and plots, or keep "
    "them? The answer is recorded with your name and the time, and each plot states it. A later "
    "decision on a molecule of this movie, or Reopen curation, returns the movie to curation."
)


def undecided_question(parent: Any, movie_name: str, n_undecided: int) -> tuple[Any, dict]:
    """The **Finish curation** question box, and the stored rule of each of its buttons.

    The box asks what happens to ``n_undecided`` molecules of ``movie_name``: **Leave them
    out** (``"leave_out"``), **Keep them** (``"keep"``) or **Cancel**, which is the default
    and maps to no rule (#1927).
    """
    from pyqtgraph.Qt import QtWidgets

    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle("Finish curation")
    box.setIcon(QtWidgets.QMessageBox.Icon.Question)
    box.setText(f"Finish the curation of {movie_name}?")
    box.setInformativeText(UNDECIDED_QUESTION.format(n=n_undecided, movie=movie_name))
    role = QtWidgets.QMessageBox.ButtonRole
    leave = box.addButton("Leave them out", role.AcceptRole)
    keep = box.addButton("Keep them", role.AcceptRole)
    cancel = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    return box, {leave: "leave_out", keep: "keep"}


def _movie_frame_times(path: str | PathLike[str]) -> dict[str, float | None]:
    """Map each ``/movies`` ``movie_id`` to its verified frame time (seconds), else ``None``.

    Reads the #911 record
    ([`read_frame_times_each`][tether.services.movie_import.read_frame_times_each]) to fill
    each [`TraceView`][tether.gui.trace_dock.TraceView]'s ``frame_time``, so a frame time
    given and confirmed on the Import dock reaches the seconds axis while the frozen
    ``/movies/table.frame_time`` keeps the file's value (#1517). Only a **verified** frame
    time drives a seconds axis (PRD §7.4, #941): the file's own, or a user's after the
    separate confirm. A given but unconfirmed value, and an unknown one (``0.0``), map to
    ``None`` — a frame-index-only axis — and the Import dock shows the value as not
    verified. A movie whose record cannot be read maps to ``None`` too, and costs no other
    movie its value (#1612). An analysis-only import (movie-less, no ``/movies`` group)
    yields an empty map, so every trace falls back to ``None``.
    """
    return _read_movie_frame_times(path)[0]


def _read_movie_frame_times(
    path: str | PathLike[str],
) -> tuple[dict[str, float | None], dict[str, str]]:
    """``_movie_frame_times`` and, apart, each damaged record's movie and reason (#1612)."""
    import math

    from tether.services import movie_import
    from tether.services.base import ServiceError

    try:
        records, damaged = movie_import.read_frame_times_each(path)
    except ServiceError:
        return {}, {}
    times: dict[str, float | None] = {
        record.movie_id: (
            float(record.seconds)
            if record.verified and math.isfinite(record.seconds) and record.seconds > 0.0
            else None
        )
        for record in records
    }
    times.update(dict.fromkeys(damaged))
    return times, damaged


def traces_from_store(
    project: Project | str | PathLike[str],
    *,
    intensity_quantity: str = "corrected",
    frame_times: Mapping[str, float | None] | None = None,
) -> list[TraceView]:
    """Read a ``.tether`` store's molecules into the shell's ``list[TraceView]``.

    The missing member of the ``make_store_*`` family: turns a produced / extracted
    ``.tether`` into the value objects [`TetherShell.set_molecules`][] consumes, so a
    project can be opened live in the shell ([`TetherShell.load_project`][]). The read is
    [`curation_traces`][tether.services.curation.curation_traces]: it reads
    ``/molecules`` + ``/traces`` positionally (row *i* of each is the same molecule,
    §5.1) and, for every molecule, slices the chosen intensity layer to its **full native
    ``frame_range``** — the whole trace including post-bleach frames, the curation view
    (unlike analysis, which narrows to the ``analysis_window``). ``frame_range`` unset
    ``[0, 0]`` falls back to the full row extent. Each [`TraceView`][] carries its
    decoded ``molecule_key`` (so the idealize / overlap seams resolve the store row) and
    its ``frame_time``: the linked movie's verified frame time from the #911 record
    (``_movie_frame_times``); unknown, not verified or movie-less → ``None``. A caller that
    has already read that record passes its map as ``frame_times``, and it is not read again
    ([`TetherShell.load_project`][] does, so its warning matches the traces, #1644).

    Rejected molecules are **included** (a curator revisits rejects); the Analyze
    section's plots still exclude them by their own default. ``intensity_quantity`` selects
    the ``/traces`` layer via the frozen
    [`INTENSITY_QUANTITY_LAYERS`][tether.project.trace_layers.INTENSITY_QUANTITY_LAYERS] map —
    ``"corrected"`` (the background-subtracted layer present in both round-trip and
    analysis-only stores; no α or γ is applied to it) or ``"raw"``. Each view of the
    ``"corrected"`` layer also carries its molecule's applied α and γ (``correction``) for
    the corrected side of the trace panel (#362); a ``"raw"`` view carries none. Each view also
    carries its row's stored first-bleach frames, relative to the trace, for the panel's
    bleach marks (#364).

    Raises
    ------
    ValueError
        ``intensity_quantity`` is unknown, or the store lacks the requested trace layer
        (e.g. ``"raw"`` on an analysis-only store, which writes only corrected layers).
    """
    from tether.gui.trace_dock import TraceView

    path = getattr(project, "path", project)
    stored = curation_traces(path, intensity_quantity=intensity_quantity)
    if not stored:
        return []
    if frame_times is None:
        frame_times = _movie_frame_times(path)

    views: list[TraceView] = []
    for trace in stored:
        lo = trace.frame_range[0]
        n_frames = int(trace.donor.size)
        views.append(
            TraceView(
                donor=trace.donor,
                acceptor=trace.acceptor,
                frame_time=frame_times.get(trace.movie_id),
                molecule_key=trace.molecule_key,
                movie_id=trace.movie_id,
                analysis_window=_relative_window(lo, n_frames, trace.window),
                frame_offset=lo,
                calibration_window=_relative_window(lo, n_frames, trace.calibration_window),
                correction=trace.correction,
                bleach_frames=(
                    None
                    if trace.bleach_frames is None
                    else (trace.bleach_frames[0] - lo, trace.bleach_frames[1] - lo)
                ),
            )
        )
    return views


def _relative_window(offset: int, n_frames: int, window: tuple[int, int]) -> tuple[int, int] | None:
    """An absolute window as frames into a trace that starts at ``offset``, or ``None``.

    Clipped to the trace's ``n_frames``; ``None`` when nothing of it lies inside.
    """
    start = min(max(window[0] - offset, 0), n_frames)
    stop = min(max(window[1] - offset, 0), n_frames)
    return (start, stop) if start < stop else None


def launch() -> None:  # pragma: no cover - interactive smoke entry point
    """Launch the shell with synthetic traces (computer-use live-smoke entry).

    Not part of the headless test surface; run via ``python -m tether.gui.shell``
    to exercise the focus contract by hand / with the computer-use MCP.
    """
    import numpy as np

    from tether.gui.app import make_application
    from tether.gui.identity import apply_application_identity
    from tether.gui.trace_dock import TraceView

    app = make_application()
    app.setApplicationName(_APP_NAME)
    app.setOrganizationName("MondragonLab")
    apply_application_identity(app)

    rng = np.random.default_rng(0)
    traces = []
    for i in range(6):
        n = 200
        donor = 500 + 200 * np.sin(np.linspace(0, 6, n)) + rng.normal(0, 20, n)
        acceptor = 500 - 200 * np.sin(np.linspace(0, 6, n)) + rng.normal(0, 20, n)
        traces.append(
            TraceView(
                donor=donor,
                acceptor=acceptor,
                frame_time=0.1,
                name=f"mol-{i}",
                molecule_key=f"mol-{i}",
            )
        )

    # A tiny on-disk demo project so Process → Conditions… opens a populated dialog for
    # the live smoke: two acquisitions of one condition (T-box) across two files + a
    # near-miss (Tbox), left unsynced so the rows show as «dangling» until the curator
    # clicks "Use the names from the file names" or names one via "Name this condition…".
    import tempfile
    from pathlib import Path

    import h5py

    from tether.io.filename import parse_filename
    from tether.io.schema import MOLECULES_DTYPE, TABLE, create_project
    from tether.project.core import Project

    demo_dir = Path(tempfile.mkdtemp(prefix="tether-demo-"))
    demo_path = create_project(demo_dir / "demo.tether")
    specs = [
        ("k0", "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_010.tif", "movie-A10"),
        ("k1", "Bla_UCKOPSB_T-box_35pM_tRNA_600nM_011.tif", "movie-A11"),
        ("k2", "Bla_UCKOPSB_Tbox_35pM_tRNA_600nM_010.tif", "movie-NM"),
    ]
    demo_rows = np.zeros(len(specs), dtype=MOLECULES_DTYPE)
    for name in MOLECULES_DTYPE.names:
        if MOLECULES_DTYPE[name].kind == "O":
            demo_rows[name] = ""
    demo_rows["molecule_id"] = [f"mol-{i}" for i in range(len(specs))]
    demo_rows["molecule_key"] = [k for k, _, _ in specs]
    demo_rows["movie_id"] = [m for _, _, m in specs]
    demo_rows["source_filename"] = [s for _, s, _ in specs]
    demo_rows["condition_id"] = [parse_filename(s).condition_id for _, s, _ in specs]
    with h5py.File(demo_path, "r+") as f:
        demo_table = f["molecules"][TABLE]
        demo_table.resize((len(specs),))
        demo_table[:] = demo_rows

    shell = TetherShell(conditions=Project(demo_path))
    shell.set_molecules(traces)
    shell.show()
    app.exec()


if __name__ == "__main__":  # pragma: no cover
    launch()
