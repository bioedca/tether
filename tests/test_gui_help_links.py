# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The help of each page, dock and dialog, and the first-use hints (#1938).

Three parts:

* the **docs guard**: each topic of ``tether.gui.help_links`` names a guide that the site builds
  (a page in the ``mkdocs.yml`` nav) and an anchor that the built page has. The anchors are
  read with the model of ``tests/test_docs_links.py``, which that module checks against a real
  Python-Markdown render, so a heading that a guide rewrite (#603, #605, #1854) renames fails
  here;
* the **coverage guard**: every dialog that a module of ``tether.gui`` builds has a title that
  the dialog table matches, every dock the shell builds has a dock topic, and every section the
  shell shows has a section topic;
* the controls in a headless shell: the **?** of each section, dock and dialog, F1, the hint of
  each section, and that nothing is opened before a help control is used.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_docs_links import _anchors

_REPO = Path(__file__).resolve().parents[1]
_GUI = _REPO / "src" / "tether" / "gui"

pytest.importorskip("h5py")

_HAS_QT = all(importlib.util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6"))
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed"),
]


# --- the docs guard ---------------------------------------------------------------------


def _nav_sources() -> set[str]:
    text = (_REPO / "mkdocs.yml").read_text(encoding="utf-8")
    nav = text[text.index("\nnav:") :]
    return {f"docs/{m}" for m in re.findall(r":\s*([\w./-]+\.md)\s*$", nav, re.MULTILINE)}


def _topic_problems(topics) -> list[str]:
    """What is wrong with each topic: a guide not built, or an anchor the guide lacks."""
    built = _nav_sources()
    problems = []
    for topic in topics:
        path = _REPO / topic.guide
        if topic.guide not in built or not path.is_file():
            problems.append(f"{topic.key}: {topic.guide} is not a page of the built site")
        elif topic.anchor not in _anchors(path):
            problems.append(f"{topic.key}: {topic.guide} has no anchor #{topic.anchor}")
    return problems


def test_every_mapped_anchor_exists_in_the_built_guides() -> None:
    from tether.gui import help_links

    assert _topic_problems(help_links.all_topics()) == []


def test_the_guard_fails_on_a_missing_anchor_or_page() -> None:
    from tether.gui.help_links import HelpTopic

    renamed = HelpTopic("dock:x", "the X dock", "docs/how-to/import-movies.md", "1-add-movies")
    missing = HelpTopic("dock:y", "the Y dock", "docs/how-to/no-such-guide.md", "next")
    assert _topic_problems([renamed, missing]) == [
        "dock:x: docs/how-to/import-movies.md has no anchor #1-add-movies",
        "dock:y: docs/how-to/no-such-guide.md is not a page of the built site",
    ]


def test_topic_keys_are_unique_and_urls_follow_the_running_version() -> None:
    from tether.gui import help_links

    keys = [topic.key for topic in help_links.all_topics()]
    assert len(keys) == len(set(keys))
    topic = help_links.DOCK_TOPICS["prepare-import"]
    assert topic.url("1.2.3") == (
        "https://bioedca.github.io/tether/1.2/how-to/import-movies/#1-add-the-movies"
    )
    assert topic.url("0.0.1.dev50").startswith("https://bioedca.github.io/tether/latest/")
    assert topic.accessible_name == "Help for the Import dock"


# --- the coverage guard -----------------------------------------------------------------


def _dialog_titles() -> list[tuple[str, str]]:
    """``(module, title)`` for each window title set on a ``QtWidgets.QDialog`` in tether.gui.

    A title built from text is read with each ``{...}`` as ``x``; ``TABLE[key]`` stands for every
    value of the module's ``TABLE``. A title of any other form fails, so a new form is seen.
    """
    found: list[tuple[str, str]] = []
    for path in sorted(_GUI.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        dialogs: set[str] = set()
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Call)
                and ast.unparse(node.value.func) == "QtWidgets.QDialog"
            ):
                dialogs.update(ast.unparse(target) for target in node.targets)
        # A subclass of QDialog sets its own title on ``self``.
        subclasses = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef)
            and any(ast.unparse(base) == "QtWidgets.QDialog" for base in node.bases)
        ]
        inside = {node for c in subclasses for node in ast.walk(c)}
        calls = [(node, dialogs) for node in ast.walk(tree) if node not in inside] + [
            (node, {"self"}) for c in subclasses for node in ast.walk(c)
        ]
        for node, names in calls:
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "setWindowTitle"
                and ast.unparse(node.func.value) in names
            ):
                continue
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                found.append((path.stem, arg.value))
            elif isinstance(arg, ast.JoinedStr):
                text = "".join(v.value if isinstance(v, ast.Constant) else "x" for v in arg.values)
                found.append((path.stem, text))
            elif isinstance(arg, ast.Subscript) and isinstance(arg.value, ast.Name):
                module = importlib.import_module(f"tether.gui.{path.stem}")
                table = getattr(module, arg.value.id)
                found.extend((path.stem, value) for value in table.values())
            else:
                pytest.fail(f"{path.name}: a dialog title of a form this guard cannot read")
    return found


def test_every_dialog_of_the_gui_has_a_guide() -> None:
    from tether.gui import help_links

    titles = _dialog_titles()
    # Every module that builds a dialog is read, so a new one cannot slip past.
    assert {module for module, _ in titles} >= {
        "about",
        "analysis_section",
        "category_editor",
        "conditions",
        "corrections",
        "deeplasi_wizard_ui",
        "exports",
        "generation_reconcile",
        "idealize_project",
        "jobs_panel",
        "keymap_editor",
        "reconcile",
        "seed_dialog",
        "shell",
        "split_curation",
        "threshold_reject",
    }
    unmatched = [(m, t) for m, t in titles if help_links.dialog_topic(t) is None]
    assert unmatched == []


def test_every_dock_the_shell_attaches_has_a_guide() -> None:
    from tether.gui import help_links

    source = (_GUI / "shell.py").read_text(encoding="utf-8")
    sections = {"CURATE_SECTION": "curate", "PREPARE_SECTION": "prepare"}
    lazy = re.findall(r"_attach_section_dock\(\s*(\w+),\s*\"([^\"]+)\"", source)
    assert len(lazy) >= 4
    for constant, title in lazy:
        name = f"{sections[constant]}-{title.lower().replace(' ', '-')}"
        assert name in help_links.DOCK_TOPICS, name


def test_every_shown_section_has_a_guide_and_a_hint(shell) -> None:
    from tether.gui import help_links

    for section_id in shell.sections.visible_ids:
        assert section_id in help_links.SECTION_TOPICS
        hint = help_links.SECTION_HINTS[section_id]
        assert len(hint.actions) == 3
        assert all(action in hint.text for action in hint.actions)


# --- the controls in the shell ----------------------------------------------------------


@pytest.fixture
def shell(qapp, qtbot):
    from tether.gui.shell import TetherShell

    s = TetherShell()
    qtbot.addWidget(s.window)
    yield s
    s.close()


@pytest.fixture
def opened(monkeypatch):
    """Every URL the shell would open, instead of opening it; and a guard on Qt's opener."""
    from pyqtgraph.Qt import QtGui

    from tether.gui import about

    urls: list[str] = []
    monkeypatch.setattr(about, "open_external", lambda url: urls.append(url) or True)
    monkeypatch.setattr(
        QtGui.QDesktopServices, "openUrl", lambda url: urls.append(f"Qt:{url.toString()}")
    )
    return urls


def test_each_section_shows_its_own_help_control(shell, opened) -> None:
    from tether.gui import help_links

    for section_id in shell.sections.visible_ids:
        shell.set_section(section_id)
        topic = help_links.SECTION_TOPICS[section_id]
        button = shell.section_help_button(section_id)
        assert button is not None
        assert button.accessibleName() == topic.accessible_name
        assert button.text() == "?"
        for other in shell.sections.visible_ids:
            action = shell._section_help[other]
            assert action.isVisible() is (other == section_id)
        opened.clear()
        button.click()
        assert opened == [topic.url()]


def test_each_dock_has_a_help_control_in_its_title_bar(shell, opened) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import help_links

    docks = shell.window.findChildren(QtWidgets.QDockWidget)
    names = {dock.objectName() for dock in docks}
    assert {"prepare-import", "curate-browser", "messages"} <= names
    for dock in docks:
        topic = help_links.DOCK_TOPICS[dock.objectName()]
        bar = dock.titleBarWidget()
        assert bar is not None, dock.objectName()
        assert bar.help.accessibleName() == topic.accessible_name
        assert bar.title.text() == dock.windowTitle()
        opened.clear()
        bar.help.click()
        assert opened == [topic.url()]


def test_the_dock_title_bar_follows_the_features_and_the_title(shell, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    shell.show()
    qtbot.waitExposed(shell.window)
    dock = shell.browser_dock
    bar = dock.titleBarWidget()
    assert bar.close_button.accessibleName() == "Close the Browser dock"
    assert bar.float_button.accessibleName() == "Float the Browser dock"
    feature = QtWidgets.QDockWidget.DockWidgetFeature
    dock.setFeatures(feature.DockWidgetMovable)
    assert bar.close_button.isHidden() and bar.float_button.isHidden()
    dock.setFeatures(feature.DockWidgetMovable | feature.DockWidgetClosable)
    assert not bar.close_button.isHidden()
    dock.setWindowTitle("Molecules")
    assert bar.title.text() == "Molecules"
    assert bar.close_button.accessibleName() == "Close the Molecules dock"
    bar.close_button.click()
    assert dock.isHidden()


def test_the_dock_title_bar_is_no_taller_than_qts_own(shell) -> None:
    """Two docks stacked on the left made the default window taller than a small screen
    (macOS CI, PR 2049): the bar must not add height to a dock."""
    from pyqtgraph.Qt import QtWidgets

    dock = shell.browser_dock
    ours = dock.titleBarWidget().sizeHint().height()
    plain = QtWidgets.QDockWidget("Browser")
    try:
        native = plain.minimumSizeHint().height()
    finally:
        plain.deleteLater()
    assert ours <= max(native, dock.fontMetrics().height() + 2)


def test_the_float_button_floats_and_docks_again(shell, qtbot) -> None:
    shell.show()
    qtbot.waitExposed(shell.window)
    dock = shell.browser_dock
    bar = dock.titleBarWidget()
    bar.float_button.click()
    assert dock.isFloating()
    bar.float_button.click()
    assert not dock.isFloating()


def line_contrast(button, without) -> float:
    """The contrast of the outermost pixels of *button* with its ground, the least of four edges.

    The ground is the pixel two inside each edge in *without*, a picture with no focus. A line
    that marks the focus needs 3 (WCAG 2.2, 1.4.11). No color is pinned.
    """
    from tether.gui import theme

    picture = button.grab().toImage()
    assert picture.size() == without.size()
    right, foot = picture.width() - 1, picture.height() - 1
    x, y = right // 2, foot // 2
    places = (
        ((x, 0), (x, 2)),
        ((x, foot), (x, foot - 2)),
        ((0, y), (2, y)),
        ((right, y), (right - 2, y)),
    )
    return min(
        theme.contrast_ratio(picture.pixelColor(*edge).name(), without.pixelColor(*ground).name())
        for edge, ground in places
    )


def test_the_tool_buttons_show_the_keyboard_focus_in_each_theme(
    section_shell, qtbot, opened
) -> None:
    """The section bar, and **?**, **Float** and **Close** of a dock (#2534)."""
    from pyqtgraph.Qt import QtCore, QtWidgets

    from test_gui_factor_review import _tab_round
    from test_shell_basics import _activate
    from tether.gui import theme

    theme.install()
    shell = section_shell("curate", movie=False)
    _activate(shell, qtbot)
    actions = (*shell._section_actions.values(), shell._act_next_step)
    title_bar = shell.browser_dock.titleBarWidget()
    help_control = shell.section_help_button("curate")
    buttons = [
        *(button for a in actions if (button := shell.section_bar.widgetForAction(a)).isVisible()),
        help_control,
        title_bar.help,
        title_bar.float_button,
        title_bar.close_button,
    ]
    assert len(buttons) >= len(shell._section_actions) + 4
    start = shell.molecule_list
    stops = _tab_round(shell, qtbot, start, "Key_Tab")
    before = {button: stops[stops.index(button) - 1] for button in buttons}

    plain = QtWidgets.QToolButton(title_bar)  # what Qt itself draws for a ? without the focus
    plain.setText("?")
    plain.setAutoRaise(True)
    plain.setFixedSize(title_bar.help.size())
    plain.hide()

    for name in theme.THEME_NAMES:
        # theme.set_mode would restyle each widget that earlier tests left: seconds a call.
        for button in (*buttons, plain):
            button.setPalette(theme._palette(theme.theme(name)))
        start.setFocus()
        sizes = [button.size() for button in buttons]
        pictures = [button.grab().toImage() for button in buttons]
        assert pictures[buttons.index(title_bar.help)] == plain.grab().toImage(), name
        for button, without in zip(buttons, pictures, strict=True):
            # Qt marks a focus only after a key moved it, so the test presses Tab.
            before[button].setFocus()
            qtbot.keyClick(before[button], QtCore.Qt.Key.Key_Tab)
            assert button.hasFocus()
            contrast = line_contrast(button, without)
            assert contrast >= 3, (name, button.accessibleName() or button.text(), contrast)
        start.setFocus()
        assert [button.size() for button in buttons] == sizes
        assert [button.grab().toImage() for button in buttons] == pictures, name

    # A click gives these buttons no focus, so it shows no line.
    qtbot.mouseClick(help_control, QtCore.Qt.MouseButton.LeftButton)
    assert len(opened) == 1 and start.hasFocus()
    assert help_control.grab().toImage() == pictures[buttons.index(help_control)]


def _box_help(dialog):
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.help_links import HELP_PROPERTY

    return [
        b
        for b in dialog.findChildren(QtWidgets.QToolButton)
        if b.property(HELP_PROPERTY) and b.text() == "?"
    ]


def _f1(dialog):
    from pyqtgraph.Qt import QtCore, QtGui

    shortcuts = [
        s
        for s in dialog.findChildren(QtGui.QShortcut)
        if s.key() == QtGui.QKeySequence(QtCore.Qt.Key.Key_F1)
    ]
    assert len(shortcuts) == 1
    assert shortcuts[0].context() == QtCore.Qt.ShortcutContext.WindowShortcut
    return shortcuts[0]


@pytest.mark.parametrize(
    ("open_dialog", "key"),
    [
        (lambda shell: shell.show_cheatsheet().dialog, "dialog:shortcuts"),
        (lambda shell: shell.show_keymap_editor().dialog, "dialog:keymap-editor"),
    ],
    ids=["cheat-sheet", "keymap-editor"],
)
def test_a_shell_dialog_gets_its_help_when_it_shows(shell, qtbot, opened, open_dialog, key):
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import help_links

    dialog = open_dialog(shell)
    qtbot.waitExposed(dialog)
    topic = next(t for t in help_links.all_topics() if t.key == key)
    [button] = _box_help(dialog)
    assert button.accessibleName() == topic.accessible_name
    box = dialog.findChild(QtWidgets.QDialogButtonBox)
    if box is not None:
        assert box.buttonRole(button) == QtWidgets.QDialogButtonBox.ButtonRole.HelpRole
    assert opened == []
    button.click()
    _f1(dialog).activated.emit()
    assert opened == [topic.url(), topic.url()]
    dialog.close()


def test_the_jobs_panel_gets_its_help(shell, qtbot, opened) -> None:
    from tether.gui import help_links

    panel = shell.jobs_panel
    panel.show()
    qtbot.waitExposed(panel)
    [button] = _box_help(panel)
    topic = help_links.dialog_topic("Jobs")
    assert button.accessibleName() == topic.accessible_name
    _f1(panel).activated.emit()
    assert opened == [topic.url()]
    panel.close()


def test_space_and_enter_on_a_focused_help_control_open_help_and_do_not_curate(
    shell, qtbot, opened, tmp_path
) -> None:
    """A focused ? keeps Space and Enter, as a push button does (#832): with a writable
    project open in Curate, Space must not accept the trace (Codex review on PR 2049)."""
    from pyqtgraph.Qt import QtCore

    from test_shell_basics import _store
    from tether.gui import help_links

    project = _store(tmp_path)
    assert shell.load_project(project.path) is not None
    shell.set_section("curate")
    shell.show()
    qtbot.waitExposed(shell.window)
    history = len(shell.controller.history)
    bar = shell.browser_dock.titleBarWidget()
    topic = help_links.DOCK_TOPICS["curate-browser"]
    for key in (QtCore.Qt.Key.Key_Space, QtCore.Qt.Key.Key_Return):
        bar.help.setFocus()
        qtbot.keyClick(bar.help, key)
    assert len(shell.controller.history) == history
    assert opened == [topic.url(), topic.url()]
    section = shell.section_help_button("curate")
    section.setFocus()
    qtbot.keyClick(section, QtCore.Qt.Key.Key_Space)
    assert len(shell.controller.history) == history
    assert opened[-1] == help_links.SECTION_TOPICS["curate"].url()


def test_the_about_box_gets_its_help(shell, qtbot, opened) -> None:
    from tether.gui import help_links

    about = shell.show_about()
    dialog = about.dialog
    qtbot.waitExposed(dialog)
    [button] = _box_help(dialog)
    assert button.accessibleName() == help_links.dialog_topic("About Tether").accessible_name
    dialog.close()


def test_a_dialog_without_a_button_box_and_a_nested_dialog_get_help(shell, qtbot, opened):
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import help_links

    outer = QtWidgets.QDialog(shell.window)
    outer.setWindowTitle("Reconcile trace generations")
    layout = QtWidgets.QVBoxLayout(outer)
    layout.addWidget(QtWidgets.QLabel("rows"))
    outer.show()
    qtbot.waitExposed(outer)
    [button] = _box_help(outer)
    button.click()
    assert opened == [help_links.dialog_topic("Reconcile trace generations").url()]

    inner = QtWidgets.QDialog(outer)
    inner.setWindowTitle("Name this condition")
    QtWidgets.QVBoxLayout(inner).addWidget(
        QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok)
    )
    inner.show()
    qtbot.waitExposed(inner)
    assert len(_box_help(inner)) == 1
    # Shown again, a dialog keeps one help control.
    inner.hide()
    inner.show()
    assert len(_box_help(inner)) == 1
    inner.close()
    outer.close()


def test_a_message_box_and_an_unknown_dialog_get_no_help(shell, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    box = QtWidgets.QMessageBox(shell.window)
    box.setWindowTitle("Categories")
    box.show()
    qtbot.waitExposed(box)
    assert _box_help(box) == []
    box.close()
    other = QtWidgets.QDialog(shell.window)
    other.setWindowTitle("A dialog the table does not name")
    QtWidgets.QVBoxLayout(other)
    other.show()
    qtbot.waitExposed(other)
    assert _box_help(other) == []
    other.close()


def test_the_help_button_is_never_the_default_button(shell, qtbot, opened) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    dialog = QtWidgets.QDialog(shell.window)
    dialog.setWindowTitle("Assign category")
    column = QtWidgets.QVBoxLayout(dialog)
    field = QtWidgets.QLineEdit()
    column.addWidget(field)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok)
    buttons.accepted.connect(dialog.accept)
    column.addWidget(buttons)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert len(_box_help(dialog)) == 1
    field.setFocus()
    qtbot.keyClick(field, QtCore.Qt.Key.Key_Return)
    assert dialog.result() == QtWidgets.QDialog.DialogCode.Accepted
    assert opened == []


def test_f1_opens_the_focused_dock_or_else_the_section(shell, qtbot, opened) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import help_links

    shell.show()
    qtbot.waitExposed(shell.window)
    shell.set_section("prepare")
    page = shell.window.centralWidget().currentWidget()
    page.findChild(QtWidgets.QPushButton).setFocus()
    assert shell.page_help_topic() == help_links.SECTION_TOPICS["prepare"]
    shell.section_docks("prepare")[0].widget().findChild(QtWidgets.QPushButton).setFocus()
    assert shell.page_help_topic() == help_links.DOCK_TOPICS["prepare-import"]
    assert shell.open_page_help() is True
    assert opened == [help_links.DOCK_TOPICS["prepare-import"].url()]


def test_no_request_is_made_until_a_help_control_is_used(shell, qtbot, opened) -> None:
    shell.show()
    qtbot.waitExposed(shell.window)
    for section_id in shell.sections.visible_ids:
        shell.set_section(section_id)
    cheatsheet = shell.show_cheatsheet().dialog
    qtbot.waitExposed(cheatsheet)
    cheatsheet.close()
    assert opened == []
    # The module opens nothing itself and reads no network: the shell's open_help does it.
    source = (_GUI / "help_links.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    } | {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    assert not imported & {"urllib", "http", "socket", "requests", "QtNetwork"}
    assert "QDesktopServices" not in source and "open_external" not in source


# --- the first-use hints ----------------------------------------------------------------


@pytest.fixture
def hinted(qapp, qtbot, tmp_path):
    """Build shells that show the first-use hints, all over one preferences file."""
    from tether.gui.shell import TetherShell

    prefs = tmp_path / "preferences.json"
    shells = []

    def make(**kwargs):
        s = TetherShell(preferences_file=prefs, first_use_hints=True, **kwargs)
        qtbot.addWidget(s.window)
        shells.append(s)
        return s

    make.prefs = prefs
    yield make
    for s in shells:
        s.close()


def _shown(shell, qtbot):
    shell.show()
    qtbot.waitExposed(shell.window)


def test_each_hint_shows_once_on_this_computer(hinted, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import help_links, preferences

    first = hinted()
    assert first.hint_card is None  # Nothing shows before the window does.
    _shown(first, qtbot)
    card = first.hint_card
    assert card is not None
    assert card.accessibleName() == "First-use hint: Curate and correct"
    for action in help_links.SECTION_HINTS["curate"].actions:
        assert any(action in label.text() for label in card.findChildren(QtWidgets.QLabel))
    assert preferences.hints_shown(hinted.prefs) == {"curate"}
    first.set_section("prepare")
    assert first.hint_card.accessibleName() == "First-use hint: Prepare"
    first.set_section("curate")
    assert first.hint_card is None
    first.close()

    again = hinted()
    _shown(again, qtbot)
    assert again.hint_card is None
    again.set_section("prepare")
    assert again.hint_card is None
    again.set_section("analyze")
    assert again.hint_card is not None
    assert preferences.hints_shown(hinted.prefs) == {"analyze", "curate", "prepare"}


def test_the_first_start_hint_names_no_hidden_dock_and_no_dead_key(hinted, qtbot) -> None:
    from pyqtgraph.Qt import QtGui, QtWidgets

    from tether.gui import help_links

    shell = hinted()
    _shown(shell, qtbot)
    assert shell.start_page_visible and shell.hint_card is not None
    text = help_links.SECTION_HINTS["curate"].text
    docks = shell.window.findChildren(QtWidgets.QDockWidget)
    hidden = {dock.windowTitle() for dock in docks if dock.isHidden()}
    assert "Browser" in hidden
    assert not [title for title in hidden if title in text]
    # With no trace the curation keys do nothing. The text is the same on each platform, so
    # compare it with the portable name of each key, not with the one macOS shows.
    portable = QtGui.QKeySequence.SequenceFormat.PortableText
    keys = {QtGui.QKeySequence(k | m).toString(portable) for k, m in shell.keymap.bindings}
    assert {"Space", "Backspace"} <= keys
    assert not keys & set(re.findall(r"[\w+]+", text))
    # Each menu it names shows on the menu bar.
    menus = {a.text().replace("&", "") for a in shell.window.menuBar().actions() if a.isVisible()}
    named = set(re.findall(r"the (\w+) menu", text))
    assert named == {"File", "Curation", "Process"} and named <= menus


def test_dont_show_again_hides_the_hint(hinted, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    shell = hinted()
    _shown(shell, qtbot)
    card = shell.hint_card
    [button] = card.findChildren(QtWidgets.QPushButton)
    assert button.text() == "Don't show again"
    assert button.accessibleName() == "Don't show the Curate and correct hint again"
    button.click()
    assert shell.hint_card is None


def _right(widget, window) -> int:
    """The right edge of ``widget`` in the coordinates of ``window``."""
    return widget.mapTo(window, widget.rect().topRight()).x()


def test_the_hint_sits_over_the_top_right_of_the_page(hinted, qtbot) -> None:
    shell = hinted()
    _shown(shell, qtbot)
    card = shell.hint_card
    central = shell.window.centralWidget()
    right = central.mapTo(shell.window, central.rect().topRight()).x()
    assert _right(card, shell.window) <= right
    assert card.width() <= 380
    shell.window.resize(shell.window.width() + 100, shell.window.height())
    qtbot.waitUntil(
        lambda: (
            _right(card, shell.window) <= central.mapTo(shell.window, central.rect().topRight()).x()
        )
    )


def _whole_text(card) -> bool:
    from pyqtgraph.Qt import QtWidgets

    labels = card.findChildren(QtWidgets.QLabel)
    return len(labels) == 2 and all(
        label.height() >= label.heightForWidth(label.width()) for label in labels
    )


def test_each_hint_shows_its_whole_text(hinted, qtbot) -> None:
    """#2108: at the first show and after the window is resized, inside the page."""
    from tether.gui import help_links

    shell = hinted()
    shell.window.resize(1536, 900)
    _shown(shell, qtbot)
    window, page = shell.window, shell.section_stack

    def on_page(card) -> bool:
        shown = card.rect().translated(card.mapTo(window, card.rect().topLeft()))
        return window.rect().contains(shown) and page.rect().contains(card.geometry())

    sections = ("curate", "prepare", "analyze")  # The window opens in the first one.
    assert set(sections) == set(help_links.SECTION_HINTS)
    for section_id in sections:
        window.resize(1536, 900)
        shell.set_section(section_id)
        card = shell.hint_card
        assert _whole_text(card), section_id
        window.resize(900, 900)
        assert window.width() == max(900, window.minimumSizeHint().width())
        qtbot.waitUntil(lambda card=card: on_page(card), timeout=2000)
        assert _whole_text(card), section_id


def _on_page(widget, page):
    """The place of ``widget`` in the coordinates of ``page``."""
    return widget.rect().translated(widget.mapTo(page, widget.rect().topLeft()))


@pytest.mark.parametrize("project_first", [True, False])
def test_the_analyze_hint_leaves_the_notices_free(hinted, qtbot, tmp_path, project_first) -> None:
    """#2211: the card covers no notice above the figure, whichever shows first."""
    from pyqtgraph.Qt import QtWidgets

    from test_shell_basics import _store

    project = _store(tmp_path)
    shell = hinted()
    _shown(shell, qtbot)
    if project_first:
        assert shell.load_project(project.path) is not None
    shell.set_section("analyze")
    if not project_first:
        assert shell.load_project(project.path) is not None
    section, page, card = shell.analysis_section, shell.section_stack, shell.hint_card
    text = section.widget.findChild(QtWidgets.QLabel, "analysis-apparent-e-text")
    # Another notice of the page, which is under the warning: the card leaves it free too.
    other = section.widget.findChild(QtWidgets.QLabel, "analysis-stale-warning")

    def covered() -> list[str]:
        """Each notice that the card covers, or that does not show."""
        shown = {"text": text, "button": section.go_to_corrections_button}
        if not other.isHidden():
            shown["other"] = other
        return [
            name
            for name, widget in shown.items()
            if not widget.isVisible() or _on_page(widget, page).intersects(card.geometry())
        ]

    for width, height in ((1280, 800), (1536, 900), (1920, 1080), (900, 800)):
        shell.window.resize(width, height)
        assert shell.window.width() == max(width, shell.window.minimumSizeHint().width())
        qtbot.waitUntil(lambda: not covered(), timeout=2000)
        assert page.rect().contains(card.geometry()), width
        before = card.y()
        other.setText("A notice of this page")
        other.show()
        qtbot.waitUntil(lambda before=before: card.y() > before, timeout=2000)
        assert covered() == [], width
        assert page.rect().contains(card.geometry()), width
        other.hide()
        qtbot.waitUntil(lambda before=before: card.y() == before, timeout=2000)


def _under(card, page, widgets) -> list[str]:
    """Each of ``widgets`` that ``card`` covers, in whole or in part."""
    return [
        widget.accessibleName() or getattr(widget, "text", widget.objectName)()
        for widget in widgets
        if _on_page(widget, page).intersects(card.geometry())
    ]


@pytest.mark.parametrize("section_id", ["prepare", "curate", "analyze"])
def test_a_hint_leaves_the_first_controls_free(hinted, qtbot, tmp_path, section_id) -> None:
    """#2649: on a small screen too, and when a project opens under the card."""
    from pyqtgraph.Qt import QtWidgets

    from test_shell_basics import _store

    project = _store(tmp_path)
    shell = hinted()
    _shown(shell, qtbot)
    shell.set_section(section_id)
    page, card = shell.section_stack, shell.hint_card

    def controls() -> list:
        """What the first steps need: on Prepare the movie, the views and the two actions."""
        buttons = page.currentWidget().findChildren(QtWidgets.QAbstractButton)
        if section_id != "prepare":
            fields = page.currentWidget().findChildren(QtWidgets.QComboBox)
            return [widget for widget in (*buttons, *fields) if widget.isVisible()]
        names = {"Choose…", *shell.extraction.view_names, "&Preview", "&Extract…"}
        first = [b for b in buttons if b.text() in names and b.isVisible()]
        assert {b.text() for b in first} == names
        fields = page.currentWidget().findChildren(QtWidgets.QLineEdit)
        return [*first, *(f for f in fields if f.accessibleName() == "Movie file")]

    def check() -> None:
        for width, height in ((1000, 700), (1366, 768), (1440, 900)):
            shell.window.resize(width, height)
            qtbot.waitUntil(lambda: _under(card, page, controls()) == [], timeout=2000)
            assert page.rect().contains(card.geometry()), width

    check()
    if section_id == "prepare":
        # A long message makes the bar of the two actions taller, and the card goes up with it.
        before = card.y()
        shell.extraction.action_bar.setMinimumHeight(150)
        qtbot.waitUntil(lambda: card.y() < before, timeout=2000)
        assert _under(card, page, controls()) == []
    else:
        assert shell.load_project(project.path) is not None
        assert shell.hint_card is card and len(controls()) > 4
        check()


@pytest.mark.parametrize("section_id", ["analyze", "curate", "prepare"])
def test_a_hint_follows_the_width_of_its_page(qtbot, section_id) -> None:
    """A narrow page wraps the text to more lines, and a wide one gives the height back."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import help_links

    window = QtWidgets.QWidget()
    qtbot.addWidget(window)
    page = QtWidgets.QWidget(window)
    hint = help_links.SECTION_HINTS[section_id]
    card = help_links.hint_card(page, section_id, hint, lambda: None)
    heights = []
    for width in (800, 240, 800):
        window.resize(width, 600)
        page.resize(width, 600)
        help_links.place_hint_card(card, page)
        card.show()
        window.show()
        assert _whole_text(card), width
        assert page.rect().contains(card.geometry()), width
        heights.append(card.height())
    assert heights[0] == heights[2] < heights[1]


def _edge_colors(card, page) -> dict[str, tuple[str, str, str]]:
    """The drawn colors at each edge of ``card``: just outside it, on it and just inside it.

    The color of a line of pixels is its most common one: a plot can have a line there.
    """
    from pyqtgraph.Qt import QtGui

    image = QtGui.QImage(page.size(), QtGui.QImage.Format.Format_RGB32)
    page.render(image)
    place = card.geometry()

    def line(edge: str, out: int) -> str:
        """The line of pixels ``out`` pixels from ``edge``, away from the card."""
        if edge in ("left", "right"):
            x = place.left() - out if edge == "left" else place.right() + out
            points = [(x, y) for y in range(place.top() + 2, place.bottom() - 1)]
        else:
            y = place.top() - out if edge == "top" else place.bottom() + out
            points = [(x, y) for x in range(place.left() + 2, place.right() - 1)]
        colors = [image.pixelColor(*point).name() for point in points]
        return max(set(colors), key=colors.count)

    return {
        edge: (line(edge, 1), line(edge, 0), line(edge, -1))
        for edge in ("left", "right", "top", "bottom")
    }


def _card_problems(card, page, active) -> list[str]:
    """Each edge of ``card`` that the theme ``active`` hides, or where the page shows through."""
    from test_gui_theme import LINE_FLOOR
    from tether.gui.theme import contrast_ratio

    problems = []
    for edge, (outside, on, inside) in _edge_colors(card, page).items():
        if contrast_ratio(on, outside) < LINE_FLOOR:
            problems.append(f"{active.name}: {edge} edge {on} on {outside}")
        if inside != active.color("window"):
            problems.append(f"{active.name}: {inside} inside the {edge} edge")
    return problems


def test_the_edge_of_a_hint_shows_in_every_theme(
    hinted, qapp, qtbot, tmp_path, monkeypatch
) -> None:
    """#2360: the card has the color of the page, so its edge alone sets it apart.

    The theme changes while the card is open, so the edge and the background follow it too.
    """
    from pyqtgraph.Qt import QtWidgets

    from test_shell_basics import _store
    from tether.gui import theme

    project = _store(tmp_path)
    theme.install(qapp)
    shell = hinted()
    _shown(shell, qtbot)
    assert shell.load_project(project.path) is not None  # The plots are under the card.
    card, page = shell.hint_card, shell.section_stack
    widgets, sheet = [page, *page.findChildren(QtWidgets.QWidget)], card.styleSheet()

    def restyle(_sheet: str) -> None:
        for widget in widgets:  # Not the card alone: a control can lie at its edge.
            widget.setPalette(qapp.palette(widget))
        card.setStyleSheet("")  # Qt ignores a sheet that is equal to the one in force.
        card.setStyleSheet(sheet)

    # A new style sheet of the application restyles each widget that earlier tests left: seconds
    # a call (#2474). So the theme gets the palettes of the application, and this page alone.
    page_only = SimpleNamespace(
        setPalette=qapp.setPalette, setStyleSheet=restyle, allWidgets=lambda: widgets
    )
    before, problems = theme.mode(), []
    with monkeypatch.context() as patch:
        patch.setitem(theme._state, "app", page_only)
        try:
            for name in theme.THEME_NAMES:
                problems += _card_problems(card, page, theme.set_mode(name))
        finally:
            theme.set_mode(before)
    assert problems == []


def test_show_hints_again_brings_every_hint_back(hinted, qtbot) -> None:
    from tether.gui import preferences

    shell = hinted()
    _shown(shell, qtbot)
    shell.set_section("prepare")
    shell.set_section("curate")
    assert shell.hint_card is None
    assert shell.show_hints_again() is True
    assert shell.hint_card is not None
    assert preferences.hints_shown(hinted.prefs) == {"curate"}


def test_the_preferences_window_brings_the_hints_back(hinted, qtbot) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui import help_links, preferences

    shell = hinted()
    _shown(shell, qtbot)
    shell.set_section("prepare")
    shell.set_section("curate")
    assert shell.hint_card is None
    window = shell.show_preferences()
    button = window.findChild(QtWidgets.QPushButton, "preferences-show-hints")
    assert button is window.hints
    assert button.accessibleName() == "Show first-use hints again"
    assert button.isEnabled() and not button.autoDefault()
    button.click()
    assert not window.isVisible()  # The hint shows on the main window, behind this one.
    assert shell.hint_card is not None
    assert preferences.hints_shown(hinted.prefs) == {"curate"}
    # The control has its own guide, like every dialog.
    assert any(
        b.property(help_links.HELP_PROPERTY) == "dialog:preferences"
        for b in window.findChildren(QtWidgets.QToolButton)
    )


def test_the_preferences_control_is_off_without_hints(qapp, qtbot, tmp_path) -> None:
    from tether.gui.shell import TetherShell

    shell = TetherShell(preferences_file=tmp_path / "preferences.json")
    qtbot.addWidget(shell.window)
    try:
        assert shell.first_use_hints is False
        assert not shell.show_preferences().hints.isEnabled()
    finally:
        shell.close()


def test_a_shell_without_hints_shows_none_and_writes_none(qapp, qtbot, tmp_path) -> None:
    from tether.gui.shell import TetherShell

    prefs = tmp_path / "preferences.json"
    shell = TetherShell(preferences_file=prefs)
    qtbot.addWidget(shell.window)
    try:
        _shown(shell, qtbot)
        shell.set_section("prepare")
        assert shell.hint_card is None
        assert not prefs.exists() or "hints_shown" not in json.loads(prefs.read_text("utf-8"))
    finally:
        shell.close()
    bare = TetherShell(first_use_hints=True)
    qtbot.addWidget(bare.window)
    try:
        _shown(bare, qtbot)
        assert bare.hint_card is None
        assert bare.show_hints_again() is False
    finally:
        bare.close()


def test_the_hints_preference_reads_a_bad_value_as_empty(tmp_path) -> None:
    from tether.gui import preferences

    prefs = tmp_path / "preferences.json"
    assert preferences.hints_shown(prefs) == frozenset()
    prefs.write_text(json.dumps({"schema": 1, "hints_shown": "curate"}), encoding="utf-8")
    assert preferences.hints_shown(prefs) == frozenset()
    prefs.write_text(json.dumps({"schema": 1, "hints_shown": ["curate", 3]}), encoding="utf-8")
    assert preferences.hints_shown(prefs) == {"curate"}
    preferences.record_hint_shown("prepare", prefs)
    preferences.record_hint_shown("prepare", prefs)
    assert json.loads(prefs.read_text("utf-8"))["hints_shown"] == ["curate", "prepare"]
    preferences.reset_hints(prefs)
    assert "hints_shown" not in json.loads(prefs.read_text("utf-8"))
    assert preferences.hints_shown(prefs) == frozenset()
