# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Curation keymap + controller + the application-level focus contract (PRD §7.3).

The trace dock ([`tether.gui.trace_dock`][]) is a keyboard-driven surface stepped
at ≈1–2 s/trace. Its four **bare** curation keys — ``Space`` (accept),
``Backspace``/``Delete`` (reject), ``Enter`` (jump to the movie spot) — collide
with the default Qt bindings of whatever child widget holds focus (a molecule
list's ``Space`` toggles a checkbox, ``Enter`` edits/activates a row, ``Delete``
removes; the napari canvas has its own map). PRD §7.3 therefore mandates an
**application-level event filter** that delivers the curation keys to the
controller **regardless of which child widget holds focus**, suppressing the
conflicting native bindings on those non-text surfaces — **except** a focused
text-entry widget (notably the editable category field, §7.6) is exempted so the
keys keep their text semantics there.

This module is split so the pure decision logic stays importable and testable
without Qt (mirroring [`tether.gui.trace_dock`][]):

* [`CurationAction`][] / [`Command`][] — the vocabulary of curation actions.
* [`Keymap`][] — the key-chord → [`Command`][] table: the tMAVEN-inherited
  bindings (``←``/``→`` prev/next with ``↑``/``↓`` aliases, ``1``–``9`` categories,
  ``0`` clears to *uncategorized*, ``-``/``=`` window start, ``[``/``]`` window
  end, ``R``/``P``/``G``) plus the Tether-only ``Space``/``Backspace``/``Delete``/
  ``Enter``/``I`` and the reserved ``C``/``V`` no-ops. Rebindable and
  JSON-persistable; renders a cheat-sheet.
* [`CurationController`][] — routes a [`Command`][] to injected handler
  callbacks (the shell wires loaded-project accept/reject/un-reject to real
  ``/labels`` writes) and keeps the integer↔category contract
  (tMAVEN class ``0`` ↔ Tether *uncategorized*, ``≥ 1`` ↔ named categories).
* [`CurationEventFilter`][] — the ``QObject`` installed on the ``QApplication``
  that implements the focus contract. Qt is imported lazily in ``__init__`` so
  importing this module costs no Qt.
"""

from __future__ import annotations

import json
import os
import tempfile
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pyqtgraph.Qt import QtCore, QtWidgets

__all__ = [
    "CATEGORY_SLOTS",
    "CURATION_SCOPE",
    "ROW_KEYS_PROPERTY",
    "UNCATEGORIZED_CLASS",
    "WINDOW_LARGE_STEP",
    "Command",
    "CurationAction",
    "CurationController",
    "CurationEventFilter",
    "CurationHandlers",
    "RESERVED_KEYS",
    "Keymap",
    "KeymapError",
    "action_description",
    "default_keymap_path",
    "is_text_entry",
]

# --- vocabulary --------------------------------------------------------------

#: tMAVEN class 0 is pinned to Tether's *uncategorized* null state (PRD §7.3 /
#: §7.4): ``Space`` alone yields an accepted-but-uncategorized trace, and ``0``
#: clears any named category back to it. Named categories are classes ``>= 1``.
#: The same pin as [`tether.project.conditions.UNCATEGORIZED_CLASS`][], beside the
#: persisted lookup; repeated here (and asserted equal by a test) so importing this
#: Qt-free module stays free of h5py/numpy too.
UNCATEGORIZED_CLASS = 0

#: The keymap scope of the curation keys (#342). A section of the shell that declares it
#: as its [`keymap_scope`][tether.gui.sections.SectionSpec] is where those keys act.
CURATION_SCOPE = "curation"

#: The number of categories addressable by the ``1``–``9`` hotkeys; a category
#: beyond this is chosen in the overflow picker, which dispatches its class (the shell
#: does not persist a category assignment yet). Hotkey ``n`` and the picker both
#: name an integer class ``n``, the ``n``-th category: the rule the persisted
#: [`ClassLookup`][tether.project.conditions.ClassLookup] stores (ADR-0125). The GUI
#: may not import the core directly (ADR-0100), so a test pins the agreement.
CATEGORY_SLOTS = 9

#: How many frames Shift with an analysis-window key moves the edge (#1956).
WINDOW_LARGE_STEP = 10


class CurationAction(StrEnum):
    """A single curation action the keymap can dispatch to the controller.

    A `StrEnum` so an action round-trips through JSON as its value
    (the keymap is user-persistable) and reads cleanly in logs/tests.
    """

    ACCEPT = "accept"  # Tether-only: Space
    REJECT = "reject"  # Tether-only: Backspace / Delete
    UNREJECT = "unreject"  # Tether-only: visible one-click reversal control
    JUMP = "jump"  # Tether-only: Enter — round-trip to the movie spot
    IDEALIZE = "idealize"  # Tether-only: I — opens "Idealize project…" (#625)
    NEXT = "next"  # inherited: Right / Down
    PREV = "prev"  # inherited: Left / Up
    NEXT_UNDECIDED = "next_undecided"  # Tether-only: U — the next undecided molecule (#630)
    FIND_SIMILAR = "find_similar"  # Tether-only: F — the traces like the selected one (#641)
    NEXT_RECOMMENDED = "next_recommended"  # Tether-only: N — the next badged trace (#642)
    ASSIGN_CATEGORY = "assign_category"  # inherited: 1-9 (arg = integer class)
    CLEAR_CATEGORY = "clear_category"  # inherited: 0 -> uncategorized
    WINDOW_START_DEC = "window_start_dec"  # inherited: - (pre_list)
    WINDOW_START_INC = "window_start_inc"  # inherited: =
    WINDOW_END_DEC = "window_end_dec"  # inherited: [ (post_list)
    WINDOW_END_INC = "window_end_inc"  # inherited: ]
    # Tether-only (#1956): Shift with a window key moves the same edge WINDOW_LARGE_STEP frames.
    WINDOW_START_DEC_LARGE = "window_start_dec_large"  # Shift+-
    WINDOW_START_INC_LARGE = "window_start_inc_large"  # Shift+=
    WINDOW_END_DEC_LARGE = "window_end_dec_large"  # Shift+[
    WINDOW_END_INC_LARGE = "window_end_inc_large"  # Shift+]
    RESET_WINDOW = "reset_window"  # inherited: R
    PHOTOBLEACH = "photobleach"  # inherited: P
    GRID = "grid"  # inherited: G
    RESET_VIEW = "reset_view"  # Tether-only: Home — the whole trace in both time plots (#1957)
    TOGGLE_IDEALIZED = "toggle_idealized"  # Tether-only: S — show/hide the idealized path (#1972)
    RESERVED = "reserved"  # C / V — tMAVEN split/collect, inert no-ops in v1


@dataclass(frozen=True)
class Command:
    """A resolved curation command: an [`CurationAction`][] and optional arg.

    ``arg`` carries the integer class for [`CurationAction.ASSIGN_CATEGORY`][]
    (slot key ``n`` → class ``n``; the overflow picker → the chosen class, which
    may exceed [`CATEGORY_SLOTS`][]); it is ``None`` for every other action.

    The contract is enforced at construction (and therefore on JSON load): an
    ``ASSIGN_CATEGORY`` **must** carry an integer class ``>= 1`` — class ``0`` is
    reserved for the *uncategorized* null state ([`CurationAction.CLEAR_CATEGORY`][])
    — and every other action must carry no arg. This keeps an out-of-range or
    ``0`` class from ever reaching a handler as a named-category assignment.
    """

    action: CurationAction
    arg: int | None = None

    def __post_init__(self) -> None:
        if self.action is CurationAction.ASSIGN_CATEGORY:
            # bool is an int subclass; reject it explicitly so True/False can't pose
            # as a class. Class 0 is CLEAR_CATEGORY/uncategorized, never ASSIGN.
            if type(self.arg) is not int or self.arg < 1:
                raise ValueError(
                    "ASSIGN_CATEGORY requires an integer class >= 1 "
                    f"(0 is CLEAR_CATEGORY/uncategorized), got {self.arg!r}"
                )
        elif self.arg is not None:
            raise ValueError(f"{self.action.value} takes no arg, got {self.arg!r}")


def action_description(command: Command, category_names: Mapping[int, str] | None = None) -> str:
    """A human-readable description of ``command`` for the cheat-sheet.

    ``category_names`` maps an integer class to the category name it assigns in the
    selected molecule's condition (#633). With it, a category key names its category,
    for example ``"Assign category 2 (bound)"``, or says that the list has no such entry.
    Without it the key gives only its class number.
    """
    a = command.action
    if a is CurationAction.ASSIGN_CATEGORY:
        text = f"Assign category {command.arg}"
        if category_names is None:
            return text
        name = category_names.get(int(command.arg))
        return f"{text} ({name})" if name else f"{text} (not in the list)"
    return _ACTION_TEXT[a]


_ACTION_TEXT: dict[CurationAction, str] = {
    CurationAction.ACCEPT: "Accept trace",
    CurationAction.REJECT: "Reject trace",
    CurationAction.UNREJECT: "Un-reject trace",
    CurationAction.JUMP: "Jump to movie spot",
    CurationAction.IDEALIZE: "Idealize project…",
    CurationAction.NEXT: "Next trace",
    CurationAction.PREV: "Previous trace",
    CurationAction.NEXT_UNDECIDED: "Next undecided trace",
    CurationAction.FIND_SIMILAR: "Find similar traces",
    CurationAction.NEXT_RECOMMENDED: "Go to recommended trace",
    CurationAction.CLEAR_CATEGORY: "Clear category (uncategorized)",
    CurationAction.WINDOW_START_DEC: "Analysis-window start −1",
    CurationAction.WINDOW_START_INC: "Analysis-window start +1",
    CurationAction.WINDOW_END_DEC: "Analysis-window end −1",
    CurationAction.WINDOW_END_INC: "Analysis-window end +1",
    CurationAction.WINDOW_START_DEC_LARGE: f"Analysis-window start −{WINDOW_LARGE_STEP}",
    CurationAction.WINDOW_START_INC_LARGE: f"Analysis-window start +{WINDOW_LARGE_STEP}",
    CurationAction.WINDOW_END_DEC_LARGE: f"Analysis-window end −{WINDOW_LARGE_STEP}",
    CurationAction.WINDOW_END_INC_LARGE: f"Analysis-window end +{WINDOW_LARGE_STEP}",
    CurationAction.RESET_WINDOW: "Reset analysis window",
    CurationAction.PHOTOBLEACH: "Detect photobleach",
    CurationAction.GRID: "Toggle grid",
    CurationAction.RESET_VIEW: "Reset trace view",
    CurationAction.TOGGLE_IDEALIZED: "Show or hide the idealized path",
    CurationAction.RESERVED: "Reserved (no-op)",
}


# --- handlers + controller (Qt-free) -----------------------------------------


@dataclass
class CurationHandlers:
    """Injected callbacks the controller invokes for each dispatched command.

    Every hook remains optional so the Qt-free controller is independently
    injectable; an unset hook is a silent no-op. [`TetherShell`][tether.gui.shell.TetherShell]
    wires loaded-project accept/reject/un-reject to the real labels writer and
    reports unavailable store commands explicitly. ``assign_category`` receives
    the integer class; ``window_start``/``window_end`` receive the nudge delta in frames:
    ``±1``, or ``±`` [`WINDOW_LARGE_STEP`][] for the keys with Shift.
    """

    accept: Callable[[], Any] | None = None
    reject: Callable[[], Any] | None = None
    jump: Callable[[], Any] | None = None
    idealize: Callable[[], Any] | None = None
    next: Callable[[], Any] | None = None
    prev: Callable[[], Any] | None = None
    assign_category: Callable[[int], Any] | None = None
    clear_category: Callable[[], Any] | None = None
    window_start: Callable[[int], Any] | None = None
    window_end: Callable[[int], Any] | None = None
    reset_window: Callable[[], Any] | None = None
    photobleach: Callable[[], Any] | None = None
    grid: Callable[[], Any] | None = None
    # Appended to preserve positional construction of the pre-existing handler API.
    unreject: Callable[[], Any] | None = None
    next_undecided: Callable[[], Any] | None = None
    find_similar: Callable[[], Any] | None = None
    next_recommended: Callable[[], Any] | None = None
    reset_view: Callable[[], Any] | None = None
    toggle_idealized: Callable[[], Any] | None = None


class CurationController:
    """Routes a [`Command`][] to its [`CurationHandlers`][] callback.

    Keeps a [`history`][] of every dispatched command (and [`last`][]) so the
    focus contract can be asserted at the controller level without pixels. The
    routing is pure Python — no Qt — so it is exercised in the default matrix.
    """

    def __init__(self, handlers: CurationHandlers | None = None) -> None:
        self._handlers = handlers or CurationHandlers()
        self._history: list[Command] = []

    @property
    def handlers(self) -> CurationHandlers:
        """The injected [`CurationHandlers`][] callbacks this controller routes to."""
        return self._handlers

    @property
    def history(self) -> list[Command]:
        """Every command dispatched so far, in order (newest last)."""
        return self._history

    @property
    def last(self) -> Command | None:
        """The most recently dispatched command, or ``None``."""
        return self._history[-1] if self._history else None

    def dispatch(self, command: Command) -> None:
        """Record ``command`` and invoke its handler (if any)."""
        self._history.append(command)
        h = self._handlers
        a = command.action
        if a is CurationAction.ACCEPT:
            _call(h.accept)
        elif a is CurationAction.REJECT:
            _call(h.reject)
        elif a is CurationAction.UNREJECT:
            _call(h.unreject)
        elif a is CurationAction.JUMP:
            _call(h.jump)
        elif a is CurationAction.IDEALIZE:
            _call(h.idealize)
        elif a is CurationAction.NEXT:
            _call(h.next)
        elif a is CurationAction.PREV:
            _call(h.prev)
        elif a is CurationAction.NEXT_UNDECIDED:
            _call(h.next_undecided)
        elif a is CurationAction.FIND_SIMILAR:
            _call(h.find_similar)
        elif a is CurationAction.NEXT_RECOMMENDED:
            _call(h.next_recommended)
        elif a is CurationAction.ASSIGN_CATEGORY:
            _call(h.assign_category, command.arg)
        elif a is CurationAction.CLEAR_CATEGORY:
            _call(h.clear_category)
        elif a is CurationAction.WINDOW_START_DEC:
            _call(h.window_start, -1)
        elif a is CurationAction.WINDOW_START_INC:
            _call(h.window_start, +1)
        elif a is CurationAction.WINDOW_END_DEC:
            _call(h.window_end, -1)
        elif a is CurationAction.WINDOW_END_INC:
            _call(h.window_end, +1)
        elif a is CurationAction.WINDOW_START_DEC_LARGE:
            _call(h.window_start, -WINDOW_LARGE_STEP)
        elif a is CurationAction.WINDOW_START_INC_LARGE:
            _call(h.window_start, +WINDOW_LARGE_STEP)
        elif a is CurationAction.WINDOW_END_DEC_LARGE:
            _call(h.window_end, -WINDOW_LARGE_STEP)
        elif a is CurationAction.WINDOW_END_INC_LARGE:
            _call(h.window_end, +WINDOW_LARGE_STEP)
        elif a is CurationAction.RESET_WINDOW:
            _call(h.reset_window)
        elif a is CurationAction.PHOTOBLEACH:
            _call(h.photobleach)
        elif a is CurationAction.GRID:
            _call(h.grid)
        elif a is CurationAction.RESET_VIEW:
            _call(h.reset_view)
        elif a is CurationAction.TOGGLE_IDEALIZED:
            _call(h.toggle_idealized)
        # RESERVED (C / V): recorded above, intentionally inert (PRD §7.3).


def _call(fn: Callable[..., Any] | None, *args: Any) -> None:
    if fn is not None:
        fn(*args)


# --- keymap ------------------------------------------------------------------

# A key-chord is (key_code, significant_modifiers) as plain ints, so the table is
# Qt-free once built and serializes to JSON directly.
KeyChord = tuple[int, int]

#: The key codes of ``C`` and ``V`` (``Qt.Key_C``, ``Qt.Key_V``; a letter's key code is its
#: upper-case ASCII code, kept literal so the check needs no Qt). PRD §7.3 keeps them reserved
#: no-ops, tMAVEN's split and collect, so no command may be bound to them with any modifier.
RESERVED_KEYS = frozenset({0x43, 0x56})

#: The largest Qt key code (``Qt.Key_unknown``) and the modifier bits a chord may carry
#: (``Shift``, ``Ctrl``, ``Alt``, ``Meta``: the ones the event filter compares), as literals
#: so a saved file is checked without Qt.
_MAX_KEY_CODE = 0x01FFFFFF
_MODIFIER_BITS = 0x02000000 | 0x04000000 | 0x08000000 | 0x10000000


class KeymapError(ValueError):
    """A saved keymap that cannot be used: unreadable, not JSON, or breaking a rule (#635)."""


def _as_int(value: Any) -> int:
    """Coerce a PySide6 enum/flag (or a plain int) to its integer value.

    ``QKeyEvent.key()`` already returns an ``int``; ``Qt.Key`` members are
    int-convertible. But PySide6 6.x ``Qt.KeyboardModifier`` **flags** are *not*
    directly ``int()``-convertible (that raises ``TypeError``) — their integer is
    on ``.value``. Prefer ``.value`` when present so the keymap works uniformly
    for keys, modifiers, and raw ints without depending on enum identity.
    """
    if isinstance(value, int):
        return value
    inner = getattr(value, "value", None)
    return int(inner) if inner is not None else int(value)


@dataclass
class Keymap:
    """The key-chord → [`Command`][] table (rebindable, JSON-persistable).

    Construct empty (``Keymap()`` — Qt-free) or via [`default`][] (needs Qt for
    the ``Qt.Key`` constants). [`command_for`][] resolves an event's
    ``(key, modifiers)``; [`rebind`][] moves an action to a new chord (leaving
    the old chord unbound, i.e. a controller-level no-op); [`cheatsheet`][]
    renders the current bindings for the shipped help overlay.
    """

    bindings: dict[KeyChord, Command] = field(default_factory=dict)

    # --- lookup / mutation ---------------------------------------------------

    def command_for(self, key: int, modifiers: int = 0) -> Command | None:
        """The [`Command`][] bound to ``(key, modifiers)``, or ``None``."""
        return self.bindings.get((_as_int(key), _as_int(modifiers)))

    def chords_for(self, command: Command) -> list[KeyChord]:
        """Every chord currently bound to ``command`` (order unspecified)."""
        return [chord for chord, cmd in self.bindings.items() if cmd == command]

    def bind(self, key: int, command: Command, modifiers: int = 0) -> None:
        """Bind ``(key, modifiers)`` → ``command`` (overwriting any prior chord)."""
        self.bindings[(_as_int(key), _as_int(modifiers))] = command

    def rebind(self, command: Command, key: int, modifiers: int = 0) -> None:
        """Move ``command`` to ``(key, modifiers)``, unbinding its former chord(s).

        The former default chord becomes unbound, so it no longer dispatches the
        action (a controller-level no-op) while the new chord fires it.
        """
        self.bindings = {chord: cmd for chord, cmd in self.bindings.items() if cmd != command}
        self.bind(key, command, modifiers)

    def restore_defaults(self) -> None:
        """Reset every binding to the [`default`][] table."""
        self.bindings = Keymap.default().bindings

    def conflict(self, command: Command, key: int, modifiers: int = 0) -> Command | None:
        """The *other* command already bound to ``(key, modifiers)``, or ``None``.

        A chord bound to ``command`` itself is no conflict, so moving a command to the key
        it already has is allowed. The keymap belongs to one section (the curation scope,
        #342), so one chord can never serve two commands (#635).
        """
        bound = self.bindings.get((_as_int(key), _as_int(modifiers)))
        return bound if bound is not None and bound != command else None

    def restore_default(self, command: Command, defaults: Keymap | None = None) -> Command | None:
        """Give ``command`` its default chord(s) again; return the command in the way, if any.

        When a default chord of ``command`` is now bound to another command, nothing
        changes and that command is returned, so the caller can say which key to move
        first. A command with no default chord is left as it is. ``defaults`` is the
        [`default`][] table unless given.
        """
        table = defaults if defaults is not None else Keymap.default()
        wanted = table.chords_for(command)
        if not wanted:
            return None
        for key, modifiers in wanted:
            blocker = self.conflict(command, key, modifiers)
            if blocker is not None:
                return blocker
        self.bindings = {chord: cmd for chord, cmd in self.bindings.items() if cmd != command}
        for key, modifiers in wanted:
            self.bind(key, command, modifiers)
        return None

    def add_missing(self, defaults: Keymap) -> list[Command]:
        """Bind every command of ``defaults`` that this keymap lacks; return those added.

        A keymap saved by an older version has no row for a command added since (#635),
        so that command gets its default chord(s). A default chord the saved keymap already
        uses for another command is skipped, because one chord never serves two commands.
        """
        present = set(self.bindings.values())
        added: list[Command] = []
        for chord, cmd in defaults.bindings.items():
            if cmd in present or chord in self.bindings:
                continue
            self.bindings[chord] = cmd
            if cmd not in added:
                added.append(cmd)
        return added

    # --- construction --------------------------------------------------------

    @classmethod
    def default(cls) -> Keymap:
        """The default keymap: tMAVEN-inherited bindings + the Tether-only keys.

        Mirrors tMAVEN's ``main_window`` key handler for muscle-memory continuity
        (PRD §7.3): ``←``/``→`` (``↑``/``↓`` alias) prev/next; ``1``–``9`` assign
        the first nine categories and ``0`` clears to *uncategorized*; ``-``/``=``
        nudge the analysis-window start, ``[``/``]`` the end; ``R`` resets the
        window, ``P`` detects photobleach, ``G`` toggles the grid. The Tether-only
        ``Space``/``Backspace``/``Delete``/``Enter``/``I``, ``Home`` (reset the
        trace view, #1957), ``S`` (show or hide the idealized path, #1972) and the
        reserved ``C``/``V`` no-ops complete the map. All defaults are bare (no modifier)
        except the larger window steps (#1956): ``Shift`` with a window key moves the same
        bound [`WINDOW_LARGE_STEP`][] frames.
        """
        from pyqtgraph.Qt import QtCore

        k = QtCore.Qt.Key
        no_mod = 0
        km = cls()

        def bind(key: Any, command: Command) -> None:
            km.bindings[(_as_int(key), no_mod)] = command

        # Tether-only (the four bare curation keys + idealize).
        bind(k.Key_Space, Command(CurationAction.ACCEPT))
        bind(k.Key_Backspace, Command(CurationAction.REJECT))
        bind(k.Key_Delete, Command(CurationAction.REJECT))
        bind(k.Key_Return, Command(CurationAction.JUMP))  # main Enter
        bind(k.Key_Enter, Command(CurationAction.JUMP))  # numpad Enter
        bind(k.Key_I, Command(CurationAction.IDEALIZE))

        # Inherited navigation (arrows + up/down aliases).
        bind(k.Key_Left, Command(CurationAction.PREV))
        bind(k.Key_Up, Command(CurationAction.PREV))
        bind(k.Key_Right, Command(CurationAction.NEXT))
        bind(k.Key_Down, Command(CurationAction.NEXT))
        # The next molecule with no decision, in list order (#630; no tMAVEN key).
        bind(k.Key_U, Command(CurationAction.NEXT_UNDECIDED))
        # The molecules most like the selected one, in a list of their own (#641).
        bind(k.Key_F, Command(CurationAction.FIND_SIMILAR))
        # The next trace with the active-learning "recommended next" badge (#642).
        bind(k.Key_N, Command(CurationAction.NEXT_RECOMMENDED))

        # Inherited categories: 1-9 assign classes 1-9; 0 clears to uncategorized.
        for slot, key in enumerate(
            (k.Key_1, k.Key_2, k.Key_3, k.Key_4, k.Key_5, k.Key_6, k.Key_7, k.Key_8, k.Key_9),
            start=1,
        ):
            bind(key, Command(CurationAction.ASSIGN_CATEGORY, slot))
        bind(k.Key_0, Command(CurationAction.CLEAR_CATEGORY))

        # Inherited analysis-window nudges (distinct start/end bounds).
        bind(k.Key_Minus, Command(CurationAction.WINDOW_START_DEC))
        bind(k.Key_Equal, Command(CurationAction.WINDOW_START_INC))
        bind(k.Key_BracketLeft, Command(CurationAction.WINDOW_END_DEC))
        bind(k.Key_BracketRight, Command(CurationAction.WINDOW_END_INC))

        # Shift with a window key: the larger step (#1956). Qt reports the shifted symbol of
        # the key ("_" for Shift+- on a US keyboard), or the key itself where Shift gives no
        # other symbol, so each command has both chords.
        shift = _as_int(QtCore.Qt.KeyboardModifier.ShiftModifier)
        for plain, shifted, action in (
            (k.Key_Minus, k.Key_Underscore, CurationAction.WINDOW_START_DEC_LARGE),
            (k.Key_Equal, k.Key_Plus, CurationAction.WINDOW_START_INC_LARGE),
            (k.Key_BracketLeft, k.Key_BraceLeft, CurationAction.WINDOW_END_DEC_LARGE),
            (k.Key_BracketRight, k.Key_BraceRight, CurationAction.WINDOW_END_INC_LARGE),
        ):
            km.bindings[(_as_int(plain), shift)] = Command(action)
            km.bindings[(_as_int(shifted), shift)] = Command(action)

        # Inherited single-key actions.
        bind(k.Key_R, Command(CurationAction.RESET_WINDOW))
        bind(k.Key_P, Command(CurationAction.PHOTOBLEACH))
        bind(k.Key_G, Command(CurationAction.GRID))
        # The way back from a zoom or a pan of the trace plots (#1957; no tMAVEN key).
        bind(k.Key_Home, Command(CurationAction.RESET_VIEW))
        # Show or hide the idealized path and its state markers (#1972; no tMAVEN key).
        bind(k.Key_S, Command(CurationAction.TOGGLE_IDEALIZED))

        # Reserved no-ops (tMAVEN split/collect have no Tether analog in v1).
        bind(k.Key_C, Command(CurationAction.RESERVED))
        bind(k.Key_V, Command(CurationAction.RESERVED))

        return km

    # --- persistence ---------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """A JSON-serialisable representation of the current bindings."""
        return {
            "bindings": [
                {"key": key, "modifiers": mods, "action": cmd.action.value, "arg": cmd.arg}
                for (key, mods), cmd in sorted(self.bindings.items())
            ]
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Keymap:
        """Rebuild a keymap from [`to_dict`][] output, refusing anything it would not write.

        Raises [`KeymapError`][] for a value of the wrong shape or type, an unknown action,
        an action with a wrong arg, a chord listed twice, ``C`` or ``V`` bound to anything
        but the reserved no-op, or the reserved no-op on any other key (PRD §7.3). A file
        that breaks a rule is refused whole rather than half used (#635).
        """
        if not isinstance(data, dict) or not isinstance(data.get("bindings"), list):
            raise KeymapError("expected an object with a list of bindings")
        km = cls()
        for index, row in enumerate(data["bindings"], start=1):
            km._load_row(index, row)
        return km

    def _load_row(self, index: int, row: Any) -> None:
        where = f"binding {index}"
        if not isinstance(row, dict):
            raise KeymapError(f"{where} is not an object")
        key, modifiers = row.get("key"), row.get("modifiers", 0)
        # bool is an int subclass; a true/false key code is a broken file, not key 1. A key
        # code past Qt's range or a modifier outside Shift/Ctrl/Alt/Meta is refused too: such
        # a chord could never be pressed, and QKeySequence overflows on a value past 32 bits.
        if (
            type(key) is not int
            or type(modifiers) is not int
            or not 0 < key <= _MAX_KEY_CODE
            or modifiers & ~_MODIFIER_BITS
        ):
            raise KeymapError(f"{where} has no valid key code and modifiers")
        try:
            command = Command(CurationAction(row.get("action")), row.get("arg"))
        except (ValueError, TypeError) as exc:
            raise KeymapError(f"{where}: {exc}") from None
        if (key, modifiers) in self.bindings:
            raise KeymapError(f"{where} binds a key that an earlier binding already uses")
        reserved_key = key in RESERVED_KEYS
        if reserved_key != (command.action is CurationAction.RESERVED):
            raise KeymapError(f"{where}: C and V stay reserved no-ops and nothing else is")
        self.bindings[(key, modifiers)] = command

    def save(self, path: str | Path) -> None:
        """Persist the keymap to ``path`` as JSON (creating parent dirs).

        The file is written next to its final name and then moved over it, so a failed
        write never leaves half a keymap behind.
        """
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.to_dict(), indent=2)
        fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=p.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(tmp, p)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    @classmethod
    def load(cls, path: str | Path, *, defaults: Keymap | None = None) -> Keymap:
        """Load a keymap saved by [`save`][]; raise [`KeymapError`][] if it cannot be used.

        An unreadable file, text that is not JSON and every refusal of [`from_dict`][]
        raise [`KeymapError`][]. With ``defaults``, each command the file lacks gets its
        default chord(s) through [`add_missing`][] (a file saved before that command
        existed).
        """
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise KeymapError(f"the file cannot be read: {exc}") from None
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise KeymapError(
                f"the file is not valid JSON at line {exc.lineno}, column {exc.colno}"
            ) from None
        except (ValueError, RecursionError) as exc:  # a number too long or JSON nested too deeply
            raise KeymapError(f"the file is not valid JSON: {exc}") from None
        km = cls.from_dict(data)
        if defaults is not None:
            km.add_missing(defaults)
        return km

    # --- cheat-sheet ---------------------------------------------------------

    def cheatsheet(
        self,
        *,
        unavailable: frozenset[CurationAction] = frozenset(),
        category_names: Mapping[int, str] | None = None,
    ) -> list[tuple[str, str]]:
        """Ordered ``(key_label, description)`` rows describing the current map.

        The shipped help overlay renders these; a test asserts a rebound key is
        reflected here. Key labels come from
        [`chord_label`][tether.gui.keymap_editor.chord_label] (native text). A row
        whose action is in ``unavailable`` gets ``" (unavailable)"`` appended, so a
        host that has not implemented a command does not advertise it (#345).
        ``category_names`` names the category each number key assigns
        ([`action_description`][], #633). The reserved keys, ``C`` and ``V``, have no
        row, because they do nothing (#2398).
        """
        from tether.gui.keymap_editor import chord_label

        rows: list[tuple[int, int, int, str, str]] = []
        for (key, mods), cmd in self.bindings.items():
            if cmd.action is CurationAction.RESERVED:
                continue
            label = chord_label(key, mods)
            priority = _ACTION_ORDER.get(cmd.action, len(_ACTION_ORDER))
            description = action_description(cmd, category_names)
            if cmd.action in unavailable:
                description += " (unavailable)"
            rows.append((priority, mods, key, label, description))
        rows.sort()
        return [(label, desc) for _, _, _, label, desc in rows]


_ACTION_ORDER: dict[CurationAction, int] = {
    action: i
    for i, action in enumerate(
        (
            CurationAction.ACCEPT,
            CurationAction.REJECT,
            CurationAction.UNREJECT,
            CurationAction.JUMP,
            CurationAction.IDEALIZE,
            CurationAction.PREV,
            CurationAction.NEXT,
            CurationAction.NEXT_UNDECIDED,
            CurationAction.FIND_SIMILAR,
            CurationAction.ASSIGN_CATEGORY,
            CurationAction.CLEAR_CATEGORY,
            CurationAction.WINDOW_START_DEC,
            CurationAction.WINDOW_START_INC,
            CurationAction.WINDOW_END_DEC,
            CurationAction.WINDOW_END_INC,
            CurationAction.WINDOW_START_DEC_LARGE,
            CurationAction.WINDOW_START_INC_LARGE,
            CurationAction.WINDOW_END_DEC_LARGE,
            CurationAction.WINDOW_END_INC_LARGE,
            CurationAction.RESET_WINDOW,
            CurationAction.PHOTOBLEACH,
            CurationAction.GRID,
            CurationAction.RESET_VIEW,
            CurationAction.TOGGLE_IDEALIZED,
            CurationAction.RESERVED,
        )
    )
}


# --- the application-level focus contract (lazy Qt) --------------------------

#: Widget classes whose focus exempts them from the curation keymap: text goes
#: to them verbatim (PRD §7.3 — the editable category field, §7.6, keeps
#: ``Space``/``Backspace``/``Delete`` as text). A widget may also opt in with the
#: dynamic property ``tetherTextEntry = True`` (for custom editors).
_TEXT_ENTRY_PROPERTY = "tetherTextEntry"

#: The dynamic property of a table that keeps the plain Up and Down arrows for its own rows
#: while it has the focus (#2140).
ROW_KEYS_PROPERTY = "tetherRowKeys"


def is_text_entry(widget: Any) -> bool:
    """Whether ``widget`` is a focused text editor exempt from the keymap."""
    if widget is None:
        return False
    try:
        if bool(widget.property(_TEXT_ENTRY_PROPERTY)):
            return True
    except (RuntimeError, AttributeError):
        # A deleted C++ object (RuntimeError) or a non-QObject watched target.
        return False
    from pyqtgraph.Qt import QtWidgets

    return isinstance(
        widget,
        (
            QtWidgets.QLineEdit,
            QtWidgets.QTextEdit,
            QtWidgets.QPlainTextEdit,
            QtWidgets.QAbstractSpinBox,
        ),
    )


_UNSET = object()  # sentinel: "look up the focused widget" vs. an injected one


class CurationEventFilter:
    """The ``QApplication`` event filter implementing the §7.3 focus contract.

    Composes a lazily-created ``QObject`` (so importing this module needs no Qt,
    matching [`tether.gui.trace_dock`][]). On a ``KeyPress`` for a chord in the
    keymap, and only when the event remains inside the registered curation window
    and the **focused** widget is not a text editor, it dispatches the
    [`Command`][] to the controller and **consumes** the event (returning
    ``True``) so the native list/canvas binding never fires; the matching
    ``KeyRelease`` is consumed too. Dialogs and popup menus remain outside that
    scope. After a ``JUMP`` (camera round-trip) focus is returned to the
    registered dock widget, mirroring tMAVEN.

    The keymap can also be scoped to a section of the shell (#342): ``scope_active``
    is asked on each ``KeyPress`` that would dispatch a command, and while it returns
    ``False`` the key is not dispatched and not consumed, so it keeps its native
    meaning. The shell passes a predicate that is ``True`` only while the current
    section declares the curation keymap scope. ``None`` (the default) keeps the keymap
    always active.

    The exemption is keyed on the **focused** widget, not merely the event's
    target: a focused ``QLineEdit`` that *ignores* a key (e.g. ``Enter``, which it
    leaves for a default button) lets Qt propagate the event up to a non-text
    parent, and an app-level filter is re-invoked for each parent. Checking the
    focus widget (which stays the text field throughout propagation) keeps the
    category field fully exempt, so editing text never fires a curation action.

    A focused table with the property [`ROW_KEYS_PROPERTY`][] keeps the plain ``↑`` and ``↓``,
    which choose its row (#2140). ``←`` and ``→`` still change the molecule there.

    A focused push button keeps the keys it owns natively — ``Space``, ``Enter``
    and ``Return`` (#832) — so the start-page buttons and **Un-reject selected**
    activate from the keyboard. ``Space`` is passed through to the button. A
    ``QPushButton`` outside a dialog is not *auto-default*, so Qt itself ignores
    ``Enter``/``Return`` there; the filter therefore clicks the button and consumes
    the key, as a dialog's auto-default button does. Every other curation key
    (``←``/``→``, ``Backspace``, the category digits …) still curates with a button
    focused.

    A focused check box, such as **File order** above the molecule list, keeps ``Space``
    alone, which toggles it (#1884). It has no native use for ``Enter``, so ``Enter`` and
    every other curation key still curate.

    A key that closes an open list belongs to that list (#2273). Qt closes the list of a combo
    box on the ``ShortcutOverride`` of Enter, before the ``KeyPress``. On Wayland that press
    then goes to the window behind, where no popup is open any more. So the filter notes each
    ``ShortcutOverride`` that comes while a popup is open, and the press that follows it runs
    no command.

    Install with [`install`][] (defaults to the running ``QApplication``) and
    tear down with [`remove`][] — important under pytest-qt, whose
    ``QApplication`` is shared across the session.
    """

    def __init__(
        self,
        controller: CurationController,
        keymap: Keymap | None = None,
        *,
        focus_dock: QtWidgets.QWidget | None = None,
        scope_window: QtWidgets.QWidget | None = None,
        scope_widgets: tuple[QtWidgets.QWidget, ...] = (),
        scope_active: Callable[[], bool] | None = None,
    ) -> None:
        from pyqtgraph.Qt import QtCore, QtWidgets

        self._controller = controller
        # The section predicate (#342): while it returns False no chord dispatches.
        self._scope_active = scope_active
        self._keymap = keymap if keymap is not None else Keymap.default()
        self._focus_dock = focus_dock
        self._scope_window = scope_window
        # Explicit shell-owned top-level surfaces that may detach from the main
        # window (notably a floating Browser QDockWidget). Dialogs are not added.
        self._scope_widgets = tuple(scope_widgets)
        self._app: QtCore.QCoreApplication | None = None
        self._qtwidgets = QtWidgets  # cached for the per-event focus lookup
        # Key codes whose KeyPress this filter consumed, so the paired KeyRelease
        # is consumed iff its press was — keeping press/release symmetric even if
        # focus/exemption changes mid-chord (rather than re-deriving on release).
        self._consumed_press_keys: set[int] = set()
        # The key whose last ShortcutOverride came while a popup was open, else None (#2273).
        self._popup_key: int | None = None

        mod = QtCore.Qt.KeyboardModifier
        self._significant_mask = (
            _as_int(mod.ShiftModifier)
            | _as_int(mod.ControlModifier)
            | _as_int(mod.AltModifier)
            | _as_int(mod.MetaModifier)
        )
        self._key_press = QtCore.QEvent.Type.KeyPress
        self._key_release = QtCore.QEvent.Type.KeyRelease
        self._shortcut_override = QtCore.QEvent.Type.ShortcutOverride
        # The keys a focused push button owns natively (#832): Space presses it,
        # Enter/Return activates it.
        key = QtCore.Qt.Key
        self._space_key = _as_int(key.Key_Space)
        self._activate_keys = frozenset({_as_int(key.Key_Return), _as_int(key.Key_Enter)})
        # The keys that choose a row in a table that asks for them (#2140).
        self._row_keys = frozenset({_as_int(key.Key_Up), _as_int(key.Key_Down)})

        # Lazily define the QObject subclass so the module stays Qt-free to import. It holds
        # this object weakly: a class that reaches its own object is never freed (#2095).
        outer = weakref.ref(self)

        class _Filter(QtCore.QObject):
            def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 (Qt override)
                curation = outer()
                return curation is not None and curation.filter_event(watched, event)

        self._qobject = _Filter()

    # --- accessors -----------------------------------------------------------

    @property
    def controller(self) -> CurationController:
        """The [`CurationController`][] a matched chord's command is dispatched to."""
        return self._controller

    @property
    def keymap(self) -> Keymap:
        """The key-chord → [`Command`][] table this filter resolves key events against."""
        return self._keymap

    @property
    def qobject(self) -> QtCore.QObject:
        """The underlying ``QObject`` (what ``installEventFilter`` receives)."""
        return self._qobject

    @property
    def active(self) -> bool:
        """Whether a mapped chord dispatches now: ``scope_active()``, or ``True`` without one."""
        return self._scope_active is None or bool(self._scope_active())

    def set_focus_dock(self, widget: QtWidgets.QWidget | None) -> None:
        """Register the dock to refocus after a ``JUMP`` (camera round-trip)."""
        self._focus_dock = widget

    # --- install / remove ----------------------------------------------------

    def add_scope_widget(self, widget: QtWidgets.QWidget) -> None:
        """Let the curation keys act in ``widget`` when it is a floating top-level window.

        For a shell-owned dock built after this filter, such as the movie dock (#356):
        docked, it is inside the main window already; floated, it is its own window.
        """
        if not any(widget is w for w in self._scope_widgets):
            self._scope_widgets = (*self._scope_widgets, widget)

    def remove_scope_widget(self, widget: QtWidgets.QWidget) -> None:
        """Undo [`add_scope_widget`][tether.gui.curation.CurationEventFilter.add_scope_widget]."""
        self._scope_widgets = tuple(w for w in self._scope_widgets if w is not widget)

    def install(self, app: QtCore.QCoreApplication | None = None) -> None:
        """Install on ``app`` (default: the running ``QApplication``)."""
        from pyqtgraph.Qt import QtWidgets

        target = app if app is not None else QtWidgets.QApplication.instance()
        if target is None:  # pragma: no cover - defensive; a shell always has one
            raise RuntimeError("no QApplication to install the curation event filter on")
        target.installEventFilter(self._qobject)
        self._app = target

    def remove(self) -> None:
        """Remove the filter from the app it was installed on (idempotent)."""
        if self._app is not None:
            self._app.removeEventFilter(self._qobject)
            self._app = None

    # --- the filter ----------------------------------------------------------

    def filter_event(self, watched: Any, event: Any, focus_widget: Any = _UNSET) -> bool:
        """The focus-contract decision: dispatch + consume, or pass through.

        Returns ``True`` to consume (a mapped chord on a non-text surface) or
        ``False`` to let the native widget handle the event. Dispatches to the
        controller only on ``KeyPress``. This is the ``QObject.eventFilter`` body,
        exposed as a plain method so it is testable without event-loop plumbing.

        ``focus_widget`` overrides the focused-widget lookup (default: the live
        ``QApplication.focusWidget()``) — a testing seam for exercising the
        exemption deterministically without a shown, activated window.
        """
        event_type = event.type()
        if event_type == self._shortcut_override:
            # It comes before every real press and may close an open list (#2273).
            popup = self._qtwidgets.QApplication.activePopupWidget()
            self._popup_key = None if popup is None else _as_int(event.key())
            return False
        if event_type == self._key_release:
            # Consume the release iff this filter consumed the matching press, so
            # the native widget never sees a half-chord regardless of any
            # focus/exemption change between the two events.
            key = _as_int(event.key())
            if key in self._consumed_press_keys:
                self._consumed_press_keys.discard(key)
                return True
            return False
        if event_type != self._key_press:
            return False
        # Dialogs and popup menus own every native key while active. The filter is
        # application-wide, so without these guards a bare Space/Backspace/Delete
        # could curate the trace hidden behind them.
        app = self._qtwidgets.QApplication
        if app.activeModalWidget() is not None or app.activePopupWidget() is not None:
            return False
        focus = self._current_focus() if focus_widget is _UNSET else focus_widget
        # The actual event receiver defines scope. QDialog/QMenu.window() is the
        # dialog/menu itself even when parented by the main window, so modeless
        # help and popup surfaces remain natively interactive. A shell-owned dock
        # may itself become the top-level window when floated; only explicitly
        # registered dock surfaces extend the main-window scope.
        if self._scope_window is not None:
            if not isinstance(watched, self._qtwidgets.QWidget):
                return False
            watched_window = watched.window()
            if watched_window != self._scope_window and not any(
                watched_window is widget for widget in self._scope_widgets
            ):
                return False
        # A focused text editor keeps native text semantics (PRD §7.3 exemption).
        # Check both the event's target and the focused widget: on key-event
        # propagation the target climbs to non-text parents while focus stays on
        # the text field, so the focus check is what keeps the category field
        # exempt for keys it ignores (e.g. Enter).
        if is_text_entry(watched) or is_text_entry(focus):
            return False
        modifiers = _as_int(event.modifiers()) & self._significant_mask
        key = _as_int(event.key())
        # A focused check box keeps Space alone (#1884): Space toggles it. As with the
        # text exemption, check the target and the focused widget.
        if key == self._space_key and not modifiers:
            check_box = self._qtwidgets.QCheckBox
            if isinstance(focus, check_box) or isinstance(watched, check_box):
                return False
        # A focused push button keeps Space and Enter/Return (#832), checked the same way.
        button = self._push_button(focus) or self._push_button(watched)
        if button is not None and not modifiers:
            if key == self._space_key:
                return False  # QAbstractButton presses on Space, clicks on release
            if key in self._activate_keys:
                auto_default = isinstance(button, self._qtwidgets.QPushButton) and (
                    button.autoDefault()
                )
                if not auto_default and button.isEnabled():
                    # Qt ignores Enter on a non-auto-default button; click it here.
                    # Record the key first: a click that opens a modal dialog runs
                    # its event loop inside this call, and the release must not
                    # reach that dialog.
                    self._consumed_press_keys.add(key)
                    if not event.isAutoRepeat():
                        button.click()
                    return True
                # An auto-default button clicks itself on Enter; a disabled one
                # takes no action. Neither curates.
                return False
        if key in self._row_keys and not modifiers and self._keeps_row_keys(focus):
            return False  # the table moves its own row
        command = self._keymap.command_for(key, modifiers)
        if command is None:
            return False  # unmapped: let the native widget handle it
        if not self.active:
            # The current section has no curation keys (#342): the key keeps its
            # native meaning there and never reaches the controller.
            return False
        if key == self._popup_key:
            # This press closed an open list, which used it (#2273).
            self._popup_key = None
            self._consumed_press_keys.add(key)
            return True
        # One physical hold must not append repeated accept/reject provenance rows, and Enter
        # held in **Go to molecule**, which moves the focus to the list, must not jump (#2141).
        # Navigation still repeats so a curator can keep moving through the list.
        if event.isAutoRepeat() and command.action in {
            CurationAction.ACCEPT,
            CurationAction.REJECT,
            CurationAction.JUMP,
        }:
            self._consumed_press_keys.add(key)
            return True
        # Dispatch on press and record the key so its release is consumed too —
        # the native binding sees neither.
        self._controller.dispatch(command)
        if command.action is CurationAction.JUMP and self._focus_dock is not None:
            self._focus_dock.setFocus()
        self._consumed_press_keys.add(key)
        return True

    def _keeps_row_keys(self, widget: Any) -> bool:
        """Whether ``widget`` is a table that chooses its row with Up and Down (#2140)."""
        return isinstance(widget, self._qtwidgets.QAbstractItemView) and bool(
            widget.property(ROW_KEYS_PROPERTY)
        )

    def _push_button(self, widget: Any) -> Any:
        """``widget`` if it is a button that keeps its keys, else ``None`` (#832).

        That is a ``QPushButton``, a help control or a button of a tool bar. The section bar's
        buttons take the focus with Tab (#1937), so Space on one opens its section and never
        accepts a molecule.

        A help control is a ``QToolButton`` of [`tether.gui.help_links`][]: a **?**, or the
        Float or Close button of a dock's title bar (#1938). It carries the dynamic property
        ``tetherHelpControl``, and it keeps Space and Enter as a push button does.
        """
        widgets = self._qtwidgets
        if isinstance(widget, widgets.QPushButton):
            return widget
        if isinstance(widget, widgets.QToolButton) and (
            widget.property("tetherHelpControl")
            or isinstance(widget.parentWidget(), widgets.QToolBar)
        ):
            return widget
        return None

    def _current_focus(self) -> Any:
        """The application's focused widget (``None`` when nothing has focus)."""
        return self._qtwidgets.QApplication.focusWidget()


def default_keymap_path() -> Path:
    """The per-user path where the rebindable keymap persists.

    Uses Qt's ``AppConfigLocation`` so it lands in the platform-native config dir
    (``%LOCALAPPDATA%`` on Windows, ``~/.config`` on Linux, ``~/Library`` on
    macOS). The file is written on demand by [`Keymap.save`][].
    """
    from pyqtgraph.Qt import QtCore

    base = QtCore.QStandardPaths.writableLocation(
        QtCore.QStandardPaths.StandardLocation.AppConfigLocation
    )
    return Path(base) / "tether" / "keymap.json"
