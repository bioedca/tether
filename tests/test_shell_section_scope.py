# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The menu bar and the curation keymap are scoped to the current section (#342).

These ``@pytest.mark.gui`` tests run headless on the pytest-qt ``QApplication``. They pin the
acceptance criteria of #342: the menus of the sections are built from the
[`SectionRegistry`][tether.gui.sections.SectionRegistry] and show only while their section is
current; a curation key pressed while Prepare or Analyze is current never reaches the
`CurationController`, and keeps its native meaning there; and the cheat-sheet lists only the
bindings that act in the current section, asserted against the live `Keymap`.
"""

from __future__ import annotations

import importlib.util
import re
import sys

import pytest

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]

#: The window's own menus: they show in every section.
_WINDOW_MENUS_BEFORE = ["File", "Edit"]  # Edit: undo and redo of the curation actions (#632)
_WINDOW_MENUS_AFTER = ["View", "Help"]

#: The sections whose central page has no curation keys.
_KEYLESS_SECTIONS = ("prepare", "analyze")


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


def _plain(text: str) -> str:
    return text.replace("&", "")


def _bar_titles(shell, *, visible_only: bool) -> list[str]:
    actions = shell.window.menuBar().actions()
    return [_plain(a.text()) for a in actions if a.isVisible() or not visible_only]


def _key_event(key, *, press=True, auto_repeat=False):
    from pyqtgraph.Qt import QtCore, QtGui

    etype = QtCore.QEvent.Type.KeyPress if press else QtCore.QEvent.Type.KeyRelease
    no_mod = QtCore.Qt.KeyboardModifier.NoModifier
    return QtGui.QKeyEvent(etype, int(key), no_mod, "", auto_repeat, 1)


def _cheatsheet_cells(overlay):
    from pyqtgraph.Qt import QtWidgets

    table = overlay.dialog.findChild(QtWidgets.QTableWidget)
    return [(table.item(r, 0).text(), table.item(r, 1).text()) for r in range(table.rowCount())]


# --- the menus are built from the registry ---------------------------------


def test_each_section_has_the_menus_its_specs_declare(shell) -> None:
    for spec in shell.sections.visible_sections():
        menus = shell.section_menus(spec.id)
        assert [m.title() for m in menus] == [m.title for m in spec.menus]
        assert [m.objectName() for m in menus] == [f"{spec.id}-{m.id}-menu" for m in spec.menus]
    assert [_plain(m.title()) for m in shell.section_menus("prepare")] == [
        "Import",
        "Calibration",
    ]
    assert [_plain(m.title()) for m in shell.section_menus("curate")] == [
        "Curation",
        "Process",
    ]
    # The Analyze section's plots live on its page (#374); one menu opens the dialog of
    # "Idealize project…" (#1978), and one its docks (#935).
    analyze, panels = shell.section_menus("analyze")
    assert [_plain(m.title()) for m in (analyze, panels)] == ["Idealize", "Panels"]
    assert [entry for _reason, entry in _reasons(panels)] == ["Analysis set"]
    # The gate's "Go to this step" follows it while the requirement is not met (#898).
    # A line above it says why it is off (#2288).
    assert [entry for _reason, entry in _reasons(analyze)] == ["Idealize project…"]
    with pytest.raises(KeyError):
        shell.section_menus("deposit")


def test_the_menu_bar_is_file_the_section_menus_in_registry_order_then_view_and_help(
    shell,
) -> None:
    section_titles = [_plain(m.title) for spec in shell.sections for m in spec.menus]
    assert _bar_titles(shell, visible_only=False) == (
        _WINDOW_MENUS_BEFORE + section_titles + _WINDOW_MENUS_AFTER
    )


def test_a_menu_added_to_the_registry_appears_on_the_menu_bar(qapp, qtbot, monkeypatch) -> None:
    from dataclasses import replace

    from tether.gui.sections import MenuSpec, SectionRegistry
    from tether.gui.shell import TetherShell

    built = TetherShell._build_sections
    populated: list[object] = []

    def with_extra_menu(self):
        def extra(spec):
            if spec.id != "analyze":
                return spec
            menu = MenuSpec(
                id="extra",
                title="E&xtra",
                populate=lambda host, m: populated.append((host, m.addAction("Probe"))),
            )
            return replace(spec, menus=(*spec.menus, menu))

        return SectionRegistry(extra(spec) for spec in built(self))

    monkeypatch.setattr(TetherShell, "_build_sections", with_extra_menu)
    s = TetherShell()
    qtbot.addWidget(s.window)
    try:
        assert [_plain(m.title()) for m in s.section_menus("analyze")] == [
            "Idealize",
            "Panels",
            "Extra",
        ]
        (host, action), *rest = populated
        assert not rest
        assert host is s
        assert [a.text() for a in s.section_menus("analyze")[2].actions()] == [action.text()]
        assert "Extra" not in _bar_titles(s, visible_only=True)
        s.set_section("analyze")
        assert "Extra" in _bar_titles(s, visible_only=True)
    finally:
        s.close()


def test_only_the_current_sections_menus_show(shell) -> None:
    for section_id in ("curate", "prepare", "analyze", "curate"):
        shell.set_section(section_id)
        own = [_plain(m.title()) for m in shell.section_menus(section_id)]
        assert _bar_titles(shell, visible_only=True) == (
            _WINDOW_MENUS_BEFORE + own + _WINDOW_MENUS_AFTER
        )


def test_the_shell_opens_with_the_curate_menus(shell) -> None:
    assert shell.section == "curate"
    assert _bar_titles(shell, visible_only=True) == [
        "File",
        "Edit",
        "Curation",
        "Process",
        "View",
        "Help",
    ]


def test_no_section_menu_action_has_a_shortcut(shell) -> None:
    # A hidden menu's action must not be reachable from the keyboard either, and a bare
    # shortcut would shadow a curation key (§7.3).
    for spec in shell.sections.visible_sections():
        for menu in shell.section_menus(spec.id):
            for action in menu.actions():
                assert action.shortcut().isEmpty(), action.text()


def test_the_help_menu_keeps_the_shortcuts_item_in_every_section(shell) -> None:
    for section_id in shell.sections.visible_ids:
        shell.set_section(section_id)
        help_items = [_plain(a.text()) for a in shell.help_menu.actions() if a.isVisible()]
        assert "Keyboard shortcuts…" in help_items
        assert "Edit keyboard shortcuts…" in help_items


# --- the menus of Curate (#1932) --------------------------------------------

#: The actions of Curate's five menus before #1932 merged them (main at 228490a). Each keeps
#: a place on the menu bar; the two shortcut entries are in Help.
_CURATE_ACTIONS_BEFORE = frozenset(
    {
        # Curation
        "shortcuts",
        "edit-shortcuts",
        "assign-category",
        "edit-categories",
        "reconcile-generation",
        "next-undecided",
        "finish-curation",
        "reopen-curation",
        "threshold-reject",
        "mark-photobleach",
        "find-similar",
        "go-recommended",
        "reset-view",
        "show-idealized",
        "link-frames",
        "locate-movie",
        "locate-movie-folder",
        "download-movie",
        # Hand-off, Conditions, Corrections, Idealize
        "hand-off",
        "import",
        "validate-conditions",
        "correction-pass",
        "factor-review",
        "idealize-project",
    }
)


def _entries(menu) -> list:
    """The commands of ``menu`` and of its submenus; a separator is none."""
    from pyqtgraph.Qt import QtWidgets

    submenus = {m.menuAction(): m for m in menu.findChildren(QtWidgets.QMenu)}
    found = []
    for action in menu.actions():
        if action in submenus:
            found += _entries(submenus[action])
        elif not action.isSeparator():
            found.append(action)
    return found


def _key_texts(shell) -> dict:
    """Each curation command that a menu entry runs, with the key text of that entry."""
    shown = {}
    for entry, command in shell._key_actions:
        text = entry.property("keylessText")
        assert entry.text().startswith(text)
        key = entry.text().removeprefix(text)
        if key and sys.platform == "darwin":
            if text.endswith(")"):  # no bracket after a bracket (#2142)
                assert key.startswith(", key "), entry.text()
                key = key.removeprefix(", key ")
            else:
                assert key.startswith(" (") and key.endswith(")"), entry.text()
                key = key[2:-1]
        elif key:
            assert key.startswith("\t"), entry.text()
            key = key[1:]
        shown[command] = key
    return shown


@pytest.mark.parametrize(
    ("platform", "shown"),
    [("win32", "&Accept\tSpace"), ("linux", "&Accept\tSpace"), ("darwin", "&Accept (Space)")],
)
def test_the_key_text_of_an_entry_is_no_native_menu_key_on_macos(platform, shown) -> None:
    from tether.gui.shell import _menu_key_text

    # Qt makes the text after a tab a key of the native macOS menu, which then takes Home
    # and the arrow keys before the curation event filter.
    assert _menu_key_text("&Accept", "Space", platform) == shown
    assert _menu_key_text("&Accept", "", platform) == "&Accept"


@pytest.mark.parametrize(
    ("platform", "shown"),
    [
        ("win32", "Assign category 1 (bound)\t1"),
        ("linux", "Assign category 1 (bound)\t1"),
        ("darwin", "Assign category 1 (bound), key 1"),
    ],
)
def test_the_key_text_after_a_bracket_opens_no_second_one(platform, shown) -> None:
    from tether.gui.shell import _menu_key_text

    assert _menu_key_text("Assign category 1 (bound)", "1", platform) == shown


def test_no_menu_of_curate_is_tiny_and_every_earlier_action_is_reachable(shell) -> None:
    assert shell.section == "curate"
    for menu in shell.section_menus("curate"):
        assert len([a for a in menu.actions() if a.isVisible() and not a.isSeparator()]) >= 3
    menus = [shell.file_menu, *shell.section_menus("curate"), shell.help_menu]
    names = [a.objectName() for menu in menus for a in _entries(menu)]
    assert set(names) >= _CURATE_ACTIONS_BEFORE
    assert names.count("shortcuts") == names.count("edit-shortcuts") == 1  # in Help only


def test_each_curation_key_has_a_menu_entry_that_shows_it(shell) -> None:
    from tether.gui.curation import Command, CurationAction
    from tether.gui.keymap_editor import chord_label

    reachable = [a for menu in shell.section_menus("curate") for a in _entries(menu)]
    assert all(entry in reachable for entry, _command in shell._key_actions)
    shown = _key_texts(shell)
    # C and V are reserved and do nothing, so they have no entry.
    commands = set(shell.keymap.bindings.values()) - {Command(CurationAction.RESERVED)}
    assert commands <= set(shown)
    for command in commands:
        labels = {chord_label(*chord) for chord in shell.keymap.chords_for(command)}
        assert shown[command] in labels, command
    assert shown[Command(CurationAction.UNREJECT)] == ""  # a command with no key shows none


def test_the_menu_key_follows_a_rebinding_in_the_shortcut_editor(shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import Command, CurationAction

    before = _key_texts(shell)
    shell._act_edit_shortcuts.trigger()
    editor = shell._keymap_editor
    for command, key in (
        (Command(CurationAction.ACCEPT), QtCore.Qt.Key.Key_A),
        (Command(CurationAction.IDEALIZE), QtCore.Qt.Key.Key_F6),
    ):
        editor.select(command)
        qtbot.keyClick(editor.capture_field, key)
        editor.assign_button.click()
    assert _key_texts(shell) == before  # nothing changes before Save
    editor.save()
    assert _key_texts(shell) == {
        **before,
        Command(CurationAction.ACCEPT): "A",
        Command(CurationAction.IDEALIZE): "F6",
    }


def test_no_two_entries_of_the_process_menu_share_a_mnemonic(shell) -> None:
    """Conditions… and Run correction pass… both had C (#2142)."""
    (menu,) = [m for m in shell.section_menus("curate") if m.title() == "&Process"]
    texts = [a.text().split("\t")[0] for a in menu.actions() if a.isVisible() and a.text()]
    letters = [t[t.index("&") + 1].lower() for t in texts if "&" in t]
    assert len(letters) >= 6 and len(set(letters)) == len(letters), texts
    assert "&Run correction pass…" in texts


def _shared_letters(shell) -> tuple[set[str], list[str]]:
    """The menus on the bar now, and each underlined letter that two entries of one menu have.

    It walks the bar, its menus and their submenus. The letters are read from the texts, since
    macOS draws none and ``QKeySequence.mnemonic`` is empty there.
    """
    from pyqtgraph.Qt import QtWidgets

    submenus = {m.menuAction(): m for m in shell.window.findChildren(QtWidgets.QMenu)}
    walked, shared = set(), []

    def walk(name: str, actions) -> None:
        walked.add(name)
        having: dict[str, list[str]] = {}
        for action in actions:
            if not action.isVisible() or action.isSeparator():
                continue
            text = action.text().split("\t")[0]
            letter = re.search("&(.)", text.replace("&&", ""))
            if letter:
                having.setdefault(letter[1].lower(), []).append(text)
            if action in submenus:
                submenus[action].aboutToShow.emit()  # some menus are filled as they open
                walk(f"{name} > {_plain(text)}", submenus[action].actions())
        shared.extend(f"{name}: {texts}" for texts in having.values() if len(texts) > 1)

    walk("bar", shell.window.menuBar().actions())
    return walked, shared


def test_no_two_entries_of_a_menu_share_an_underlined_letter(shell) -> None:
    """Such a letter only moves the highlight, and runs neither entry (#2372)."""
    walked, shared = set(), []
    for spec in shell.sections.visible_sections():
        shell.set_section(spec.id)
        menus, found = _shared_letters(shell)
        walked |= menus
        shared += [f"{spec.id}, {entry}" for entry in found]
    assert shared == []
    # The walk reached the menus of the window and of a section, and a submenu of each.
    assert walked >= {
        "bar > File > Open recent",
        "bar > Curation > Move analysis window",
        "bar > Process",
    }


def test_the_category_entries_name_the_categories_of_the_selected_molecule(
    shell, monkeypatch
) -> None:
    from tether.gui.shell import _menu_key_text

    monkeypatch.setattr(shell, "category_names", lambda: {1: "bound", 2: "A&B"})
    for _ in range(2):  # a menu that opens again shows each key once
        shell._category_menu.aboutToShow.emit()
        assert [entry.text() for entry, _command in shell._category_entries][:3] == [
            _menu_key_text("Assign category 1 (bound)", "1"),
            _menu_key_text("Assign category 2 (A&&B)", "2"),
            _menu_key_text("Assign category 3 (not in the list)", "3"),
        ]


def test_with_no_project_the_category_and_movie_entries_are_off_and_say_why(
    shell, tmp_path
) -> None:
    from _gui_harness import build_project
    from tether.gui.requirements import NO_PROJECT_TEXT

    names = ("assign-category", "locate-movie", "locate-movie-folder", "download-movie")
    (menu, _process) = shell.section_menus("curate")
    entries = [a for a in menu.actions() if a.objectName() in names]
    assert len(entries) == len(names)
    assert menu.toolTipsVisible()

    def off_with_no_project() -> None:
        for entry in entries:
            assert not entry.isEnabled(), entry.text()
            assert entry.toolTip() == entry.statusTip() == NO_PROJECT_TEXT

    off_with_no_project()
    assert shell.load_project(build_project(tmp_path).path) is not None
    for entry in entries:
        assert entry.isEnabled(), entry.text()
        assert "Not available" not in entry.toolTip() + entry.statusTip()
    assert shell.close_project()
    off_with_no_project()


# --- the curation keymap is scoped to Curate and correct -------------------


def test_the_keymap_is_active_only_in_curate_and_correct(shell) -> None:
    from tether.gui.curation import CURATION_SCOPE

    for spec in shell.sections.visible_sections():
        shell.set_section(spec.id)
        assert shell.keymap_active is (spec.keymap_scope == CURATION_SCOPE)
        assert shell.event_filter.active is shell.keymap_active
    assert [s.id for s in shell.sections if s.keymap_scope == CURATION_SCOPE] == ["curate"]


@pytest.mark.parametrize("section_id", _KEYLESS_SECTIONS)
def test_no_bound_chord_reaches_the_controller_outside_curate(shell, section_id) -> None:
    shell.set_section(section_id)
    page = shell.section_page(section_id)
    bindings = shell.keymap.bindings
    assert bindings  # the full default keymap, every chord
    for key, _modifiers in bindings:
        consumed = shell.event_filter.filter_event(page, _key_event(key), focus_widget=page)
        # Not consumed: the key keeps its native meaning in this section.
        assert consumed is False
        released = shell.event_filter.filter_event(
            page, _key_event(key, press=False), focus_widget=page
        )
        assert released is False
    assert shell.controller.history == []


@pytest.mark.parametrize("section_id", _KEYLESS_SECTIONS)
def test_a_real_keystroke_outside_curate_does_not_curate(shell, qtbot, section_id) -> None:
    from pyqtgraph.Qt import QtCore

    k = QtCore.Qt.Key
    shell.set_section(section_id)
    for key in (k.Key_Space, k.Key_Backspace, k.Key_Delete, k.Key_Right, k.Key_I, k.Key_1):
        qtbot.keyClick(shell.section_page(section_id), key)
    assert shell.controller.history == []


def test_the_same_keystroke_curates_after_returning_to_curate(shell, qtbot) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import Command, CurationAction

    shell.set_section("analyze")
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)
    assert shell.controller.history == []
    shell.set_section("curate")
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Space)
    assert shell.controller.history == [Command(CurationAction.ACCEPT)]


def test_a_release_after_a_switch_is_consumed_with_its_press(shell) -> None:
    from pyqtgraph.Qt import QtCore

    space = QtCore.Qt.Key.Key_Space
    surface = shell.molecule_list
    assert shell.event_filter.filter_event(surface, _key_event(space), focus_widget=surface)
    # The curator switches section while the key is held: the release still goes with
    # its press, so no widget of the new section sees half a chord.
    shell.set_section("analyze")
    assert shell.event_filter.filter_event(surface, _key_event(space, press=False)) is True


def test_the_text_entry_exemption_is_unchanged_in_curate(shell) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.category_editor import CategoryEditor

    field = CategoryEditor(
        "c", [], usage=len, add=None, rename=None, remove=None, move=None, parent=shell.window
    ).name_field
    assert shell.section == "curate"
    consumed = shell.event_filter.filter_event(
        field, _key_event(QtCore.Qt.Key.Key_Space), focus_widget=field
    )
    assert consumed is False
    assert shell.controller.history == []


def test_the_event_filter_predicate_gates_dispatch(qapp) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.curation import (
        Command,
        CurationAction,
        CurationController,
        CurationEventFilter,
    )

    active = [False]
    controller = CurationController()
    filt = CurationEventFilter(controller, scope_active=lambda: active[0])
    surface = QtWidgets.QListWidget()
    space = QtCore.Qt.Key.Key_Space
    assert filt.active is False
    assert filt.filter_event(surface, _key_event(space), focus_widget=surface) is False
    assert controller.history == []
    active[0] = True
    assert filt.active is True
    assert filt.filter_event(surface, _key_event(space), focus_widget=surface) is True
    assert controller.history == [Command(CurationAction.ACCEPT)]
    # Without a predicate the keymap is always active, as before #342.
    assert CurationEventFilter(CurationController()).active is True


# --- a menu of disabled curation entries says which step is missing (#2130) --


def _go_items(actions) -> list:
    """The **Go to this step** items among ``actions`` that show."""
    from tether.gui.requirements import GO_TO_STEP_TEXT

    return [a for a in actions if a.isVisible() and a.text().startswith(GO_TO_STEP_TEXT)]


def _groups(menu) -> list[list]:
    """The items of ``menu`` that show, one list for each group between two separators."""
    groups: list[list] = [[]]
    for action in menu.actions():
        if action.isSeparator():
            groups.append([])
        elif action.isVisible():
            groups[-1].append(action)
    return groups


def _curation_submenus(shell) -> dict[str, object]:
    from pyqtgraph.Qt import QtWidgets

    menu = shell.section_menus("curate")[0]
    return {_plain(m.title()): m for m in menu.findChildren(QtWidgets.QMenu)}


def test_each_menu_of_disabled_curation_entries_offers_the_missing_step(shell, tmp_path) -> None:
    """A menu item has no description, so the item is how a screen reader finds the reason."""
    from _gui_harness import build_project
    from tether.gui.requirements import REQUIREMENT_PROPERTY
    from tether.project import Project

    menu = shell.section_menus("curate")[0]
    submenus = _curation_submenus(shell)
    assert list(submenus) == ["Assign category", "Move analysis window"]

    bare = tmp_path / "no-traces.tether"
    Project.create(bare)
    assert shell.load_project(bare) is not None
    for title, submenu in submenus.items():
        submenu.aboutToShow.emit()
        (go,) = _go_items(submenu.actions())
        assert go.text() == "Go to this step: trace generation", title
        # It is the last item, and the only one that a user can choose.
        assert submenu.actions()[-1] is go, title
        assert [a for a in submenu.actions() if a.isEnabled() and not a.isSeparator()] == [go]
        shell.set_section("curate")
        go.trigger()
        assert shell.section == "prepare", title
    for group in _groups(menu):
        needs_traces = [a for a in group if a.property(REQUIREMENT_PROPERTY) == "traces"]
        assert not any(a.isEnabled() for a in needs_traces)
        offered = _go_items(group)
        assert bool(offered) is bool(needs_traces), [a.text() for a in group]
        places = [group.index(a) for a in offered]
        assert all(b - a > 1 for a, b in zip(places, places[1:], strict=False))

    traced = tmp_path / "traces"
    traced.mkdir()
    assert shell.load_project(build_project(traced).path) is not None
    for shown in (menu, *submenus.values()):
        shown.aboutToShow.emit()
        assert _go_items(shown.actions()) == []


# --- a menu says itself why its entries are grey (#2288) ---------------------


def _tip_words(entry) -> str:
    """The words of the tooltip of ``entry``; a long reason takes several lines (#2320)."""
    return entry.toolTip().replace("\n", " ")


def _reasons(menu) -> list[tuple[str, str]]:
    """Each reason that ``menu`` shows, with the text of the entry under it."""
    from tether.gui.requirements import REASON_LINE_PROPERTY

    found, lines = [], []
    for action in menu.actions():
        if action.property(REASON_LINE_PROPERTY):
            assert action.isVisible() and not action.isEnabled()
            lines.append(action.text())
        elif lines:
            found.append((" ".join(lines), _plain(action.text()).split("\t")[0]))
            lines = []
    assert not lines
    return found


def test_a_menu_of_grey_entries_says_why_once_in_the_menu(shell, tmp_path) -> None:
    """The macOS menu bar shows no tooltip, and the status bar no text of a grey entry."""
    from _gui_harness import build_project
    from tether.gui.requirements import NO_PROJECT_TEXT, REQUIREMENT_PROPERTY
    from tether.project import Project

    curation, process = shell.section_menus("curate")
    menus = [curation, process, *_curation_submenus(shell).values()]

    def shown() -> list[list[str]]:
        for menu in menus:
            menu.aboutToShow.emit()
            # Each gated entry that is grey has its reason in the same menu.
            texts = [reason for reason, _entry in _reasons(menu)]
            assert len(texts) == len(set(texts))
            for action in menu.actions():
                if action.property(REQUIREMENT_PROPERTY) and not action.isEnabled():
                    assert _tip_words(action) in texts, action.text()
        return [[reason for reason, _entry in _reasons(menu)] for menu in menus]

    assert shown() == [[NO_PROJECT_TEXT]] * 4
    entries = [_reasons(menu)[0][1].split(" (")[0] for menu in menus]
    assert entries[:2] == ["Accept", "Run correction pass…"]

    bare = tmp_path / "no-traces.tether"
    Project.create(bare)
    assert shell.load_project(bare) is not None
    traces = _tip_words(shell._act_accept)
    assert "“trace generation” is not started" in traces
    correction = _tip_words(shell.correction_pass_action)
    assert shown() == [[traces], [correction, traces], [traces], [traces]]

    traced = tmp_path / "traces"
    traced.mkdir()
    assert shell.load_project(build_project(traced).path) is not None
    (in_curation, in_process, *in_submenus) = shown()
    assert in_submenus == [[], []]
    assert in_process == [correction]
    assert set(in_curation) == {
        _tip_words(entry)
        for entry in (shell._act_threshold_reject, shell._act_go_recommended)
        if not entry.isEnabled()
    }


def test_the_process_menu_says_once_that_a_project_is_read_only(shell, tmp_path) -> None:
    from _gui_harness import build_project
    from tether.project import lock
    from tether.project.lock import LockIdentity

    process = shell.section_menus("curate")[1]
    path = build_project(tmp_path).path
    held = lock.acquire(path, identity=LockIdentity(host="OTHER", user="other", pid=999))
    try:
        assert shell.load_project(path) is not None
        process.aboutToShow.emit()
        for entry in (shell._act_validate_conditions, shell._act_import):
            assert not entry.isEnabled()
        assert not shell.correction_pass_action.isEnabled()
        ((reason, entry),) = _reasons(process)
        assert entry == "Conditions…"
        # A long path can break over two lines.
        said = reason.replace(" ", "")
        assert said.startswith("Notavailable:projectisread-only:")
        assert shell.read_only_reason.replace(" ", "") in said
    finally:
        shell.close_project()
        assert lock.release(path, held)


# --- the cheat-sheet lists the keys that act in the current section ---------


def test_the_cheatsheet_lists_the_live_keymap_in_curate(shell) -> None:
    from tether.gui.shell import DEFERRED_ACTIONS

    overlay = shell.show_cheatsheet()
    assert overlay.live is True
    assert overlay.rows == shell.keymap.cheatsheet(unavailable=DEFERRED_ACTIONS)
    assert _cheatsheet_cells(overlay) == overlay.rows
    assert overlay.rows  # every binding of the curation keymap
    assert overlay.inactive_label.isHidden()


@pytest.mark.parametrize("section_id", _KEYLESS_SECTIONS)
def test_the_cheatsheet_lists_no_key_where_none_acts(shell, section_id) -> None:
    shell.set_section(section_id)
    overlay = shell.show_cheatsheet()
    assert overlay.live is False
    assert overlay.rows == []
    assert _cheatsheet_cells(overlay) == []
    assert not overlay.inactive_label.isHidden()
    assert "Curate and correct" in overlay.inactive_label.text()


def test_an_open_cheatsheet_follows_the_section(shell) -> None:
    from pyqtgraph.Qt import QtCore

    from tether.gui.curation import Command, CurationAction
    from tether.gui.shell import DEFERRED_ACTIONS

    overlay = shell.show_cheatsheet()
    assert overlay.rows
    shell.set_section("analyze")
    assert _cheatsheet_cells(overlay) == []
    # A rebinding made meanwhile shows once the curation keys act again: the rows are
    # read from the live keymap, not from a copy taken when the sheet was built.
    shell.keymap.rebind(Command(CurationAction.ACCEPT), int(QtCore.Qt.Key.Key_A))
    shell.set_section("curate")
    assert _cheatsheet_cells(overlay) == shell.keymap.cheatsheet(unavailable=DEFERRED_ACTIONS)
    assert dict(_cheatsheet_cells(overlay)).get("A") == "Accept trace"


def test_the_help_shortcuts_item_outside_curate_shows_no_key(shell) -> None:
    shell.set_section("prepare")
    shell._act_shortcuts.trigger()
    assert _cheatsheet_cells(shell.cheatsheet) == []
    assert not shell.cheatsheet.inactive_label.isHidden()


@pytest.mark.gui
def test_opening_analyze_replaces_a_queued_redraw_of_its_default_layer(shell, qtbot, tmp_path):
    """A curation burst queues a redraw of the default layer (#1973); opening Analyze draws
    at once, and the queued redraw must not land later over a newer status message."""
    from pyqtgraph.Qt import QtCore

    from _gui_harness import build_project
    from tether.gui.shell import _HISTOGRAM_REFRESH_DEBOUNCE_MS

    assert shell.load_project(build_project(tmp_path).path) is not None
    assert shell.analysis_section.series_labels == ["All molecules"]  # the default layer
    shell.set_section("curate")
    qtbot.keyClick(shell.molecule_list, QtCore.Qt.Key.Key_Backspace)
    assert shell._analysis_refresh_timer.isActive()  # the default layer is drawn again
    shell.set_section("analyze")
    assert not shell._analysis_refresh_timer.isActive()
    assert shell.status_message.startswith("FRET-efficiency histogram — All molecules")
    shell._status("a newer message")
    qtbot.wait(_HISTOGRAM_REFRESH_DEBOUNCE_MS * 2)
    assert shell.status_message == "a newer message"
