# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The per-user preferences file the desktop application remembers the session in (#628).

Qt-free tests of [`tether.gui.preferences`][] (ADR-0122): where the file lives, that every key
reads on its own and a bad key reads as its default, that the one writer is atomic and keeps
keys it does not know, and that the update-check consent file of ADR-0095 is never touched.

The ``gui`` tests at the end are the acceptance criteria of #1923, headless with pytest-qt:
**Edit → Preferences…** shows and changes each setting, a change is stored and survives a
restart, the menu entries show the same values, the detail level emits one signal per change,
and the window is usable by keyboard alone with an accessible name on each control.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from tether.gui import app_settings, preferences
from tether.gui.preferences import (
    PREFERENCES_ENV,
    PREFERENCES_FILENAME,
    RECENT_PROJECTS_LIMIT,
    RESUME_LIMIT,
    add_recent_project,
    clear_layout,
    curator_name,
    effective_curator_name,
    preferences_path,
    project_identity,
    recent_projects,
    record_layout,
    record_resume,
    remove_recent_project,
    resume_molecule,
    set_curator_name,
    stored_layout,
    validate_curator_name,
)

# A write leaves the file and its lock file (#1171), and never a temporary.
_LOCK_FILENAME = PREFERENCES_FILENAME + ".lock"


@pytest.fixture
def prefs(tmp_path: Path) -> Path:
    return tmp_path / "cfg" / PREFERENCES_FILENAME


def test_the_file_sits_beside_settings_json_unless_the_variable_names_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PREFERENCES_ENV, raising=False)
    assert preferences_path() == app_settings.settings_path().with_name(PREFERENCES_FILENAME)
    monkeypatch.setenv(PREFERENCES_ENV, str(tmp_path / "mine.json"))
    assert preferences_path() == tmp_path / "mine.json"
    # A relative value is ignored, as a relative XDG_CONFIG_HOME is.
    monkeypatch.setenv(PREFERENCES_ENV, "relative.json")
    assert preferences_path() == app_settings.settings_path().with_name(PREFERENCES_FILENAME)


def test_a_missing_file_reads_as_defaults_and_reading_creates_nothing(prefs: Path) -> None:
    assert recent_projects(prefs) == []
    assert resume_molecule(prefs.parent / "a.tether", prefs) is None
    assert stored_layout(prefs) is None
    assert curator_name(prefs) is None
    assert not prefs.parent.exists()


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"{not json",
        b"\xff\xfe",
        b"[]",
        b'{"schema": 2, "curator_name": "ana"}',
        b'{"schema": true, "curator_name": "ana"}',
        b'{"curator_name": "ana"}',
        b"[" * 100_000 + b"]" * 100_000,
    ],
    # Short ids: pytest puts the id in PYTEST_CURRENT_TEST, and Windows refuses an
    # environment variable over 32767 characters.
    ids=["empty", "torn", "not-utf8", "list", "schema-2", "schema-true", "no-schema", "nested"],
)
def test_a_foreign_or_damaged_file_reads_as_empty(prefs: Path, content: bytes) -> None:
    prefs.parent.mkdir(parents=True)
    prefs.write_bytes(content)
    assert curator_name(prefs) is None
    assert recent_projects(prefs) == []


def test_each_key_reads_on_its_own(prefs: Path, tmp_path: Path) -> None:
    good = str(tmp_path / "good.tether")
    prefs.parent.mkdir(parents=True)
    prefs.write_text(
        json.dumps(
            {
                "schema": 1,
                "recent_projects": [good, "relative.tether", 7, good],
                "resume": {"k": 3},
                "layout": {"geometry": "not base64!", "state": "AA=="},
                "curator_name": "Ana López",
            }
        ),
        encoding="utf-8",
    )
    assert recent_projects(prefs) == [Path(good)]
    assert resume_molecule("k", prefs) is None
    assert stored_layout(prefs) is None
    assert curator_name(prefs) == "Ana López"


def test_recent_projects_are_newest_first_without_duplicates_and_capped(
    prefs: Path, tmp_path: Path
) -> None:
    paths = [tmp_path / f"p{i}.tether" for i in range(RECENT_PROJECTS_LIMIT + 3)]
    for path in paths:
        add_recent_project(path, prefs)
    add_recent_project(paths[-3], prefs)
    got = recent_projects(prefs)
    assert len(got) == RECENT_PROJECTS_LIMIT
    assert got[0] == paths[-3]
    assert got[1:3] == [paths[-1], paths[-2]]
    assert len(set(got)) == len(got)
    assert remove_recent_project(paths[-1], prefs)[:2] == [paths[-3], paths[-2]]


def test_a_relative_path_is_stored_absolute(
    prefs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert add_recent_project("here.tether", prefs) == [tmp_path / "here.tether"]


def test_the_resume_position_is_kept_per_project_and_forgotten_on_none(
    prefs: Path, tmp_path: Path
) -> None:
    a, b = tmp_path / "a.tether", tmp_path / "b.tether"
    record_resume(a, "mol-a", prefs)
    record_resume(b, "mol-b", prefs)
    assert resume_molecule(a, prefs) == "mol-a"
    assert resume_molecule(b, prefs) == "mol-b"
    record_resume(a, None, prefs)
    assert resume_molecule(a, prefs) is None
    assert resume_molecule(b, prefs) == "mol-b"


def test_only_the_last_resume_positions_are_kept(prefs: Path, tmp_path: Path) -> None:
    for i in range(RESUME_LIMIT + 5):
        record_resume(tmp_path / f"p{i}.tether", f"m{i}", prefs)
    assert resume_molecule(tmp_path / "p0.tether", prefs) is None
    assert resume_molecule(tmp_path / f"p{RESUME_LIMIT + 4}.tether", prefs) == (
        f"m{RESUME_LIMIT + 4}"
    )
    data = json.loads(prefs.read_text(encoding="utf-8"))
    assert len(data["resume"]) == RESUME_LIMIT


def test_reopening_a_project_keeps_its_resume_position_past_the_limit(
    prefs: Path, tmp_path: Path
) -> None:
    # The oldest position is dropped first, and closing a project again makes it the newest,
    # also once the file has been written and read back (no reordering on write).
    first = tmp_path / "first.tether"
    record_resume(first, "kept", prefs)
    for i in range(RESUME_LIMIT - 1):
        record_resume(tmp_path / f"p{i}.tether", f"m{i}", prefs)
    record_resume(first, "kept", prefs)
    record_resume(tmp_path / "newest.tether", "n", prefs)
    assert resume_molecule(first, prefs) == "kept"
    assert resume_molecule(tmp_path / "p0.tether", prefs) is None
    assert resume_molecule(tmp_path / "p1.tether", prefs) == "m1"


def test_two_spellings_of_one_project_share_one_identity(tmp_path: Path) -> None:
    target = tmp_path / "real.tether"
    target.write_bytes(b"")
    assert project_identity(tmp_path / "sub" / ".." / "real.tether") == project_identity(target)
    link = tmp_path / "link.tether"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available here")
    assert project_identity(link) == project_identity(target)


def test_layout_round_trips_and_clears(prefs: Path) -> None:
    record_layout(
        b"\x00geo\xff", b"\x01state", prefs, section_hidden=["b", "a", "a"], docks=["d", "c"]
    )
    layout = stored_layout(prefs)
    assert layout is not None
    assert layout.geometry == b"\x00geo\xff"
    assert layout.state == b"\x01state"
    assert layout.section_hidden == ("a", "b")
    assert layout.docks == ("c", "d")
    assert layout.side_widths is None
    assert layout.dock_heights == {}
    clear_layout(prefs)
    assert stored_layout(prefs) is None


def test_the_dock_sizes_of_a_layout_round_trip_and_a_bad_one_is_left_out(prefs: Path) -> None:
    heights = {"curate": {"curate-movie": 213, "curate-overlap": 212}}
    widths = {"curate": {"left": 300, "right": 640}, "prepare": {"left": 504}}
    record_layout(b"g", b"s", prefs, side_widths=widths, dock_heights=heights)
    layout = stored_layout(prefs)
    assert layout is not None and layout.side_widths == widths
    assert layout.dock_heights == heights

    data = json.loads(prefs.read_text(encoding="utf-8"))
    data["layout"]["side_widths"] = {
        "curate": {"left": 0, "right": 640},
        "prepare": [504],
        "analyze": {"left": 10**11},  # Qt cannot take it
    }
    data["layout"]["dock_heights"] = [213]
    prefs.write_text(json.dumps(data), encoding="utf-8")
    layout = stored_layout(prefs)
    assert layout is not None and layout.side_widths == {"curate": {"right": 640}, "analyze": {}}
    assert layout.dock_heights == {}


def test_the_curator_name_defaults_to_the_login_and_can_be_set_and_unset(prefs: Path) -> None:
    from tether.project.labels import default_labeler

    assert effective_curator_name(prefs) == default_labeler()
    set_curator_name("  Ana López  ", prefs)
    assert curator_name(prefs) == "Ana López"
    assert effective_curator_name(prefs) == "Ana López"
    set_curator_name(None, prefs)
    assert curator_name(prefs) is None
    assert effective_curator_name(prefs) == default_labeler()


@pytest.mark.parametrize(
    "name",
    ["\u0645\u06cc\u200c\u0631\u0632\u0627", "\u0915\u094d\u200d\u0937"],
    ids=["persian-zwnj", "devanagari-zwj"],
)
def test_a_curator_name_with_a_zero_width_joiner_is_accepted_and_stored(
    prefs: Path, name: str
) -> None:
    assert validate_curator_name(name) == name
    set_curator_name(name, prefs)
    assert curator_name(prefs) == name


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "a\x00b",
        "line\nbreak",
        "line\u2028sep",
        "para\u2029sep",
        "x" * 101,
        3,
        "\u200c\u200d",
        " \u200d \u200c ",
        "Ana\u202eetoN",
        "Ana\u2067x\u2069",
        "Ana\u200bL",
        "Ana\ue000",
        "Ana\ud800",
        "Ana\u0378",
    ],
)
def test_a_bad_curator_name_is_refused_and_nothing_is_written(prefs: Path, bad: object) -> None:
    with pytest.raises(ValueError):
        validate_curator_name(bad)
    with pytest.raises(ValueError):
        set_curator_name(bad, prefs)  # type: ignore[arg-type]
    assert not prefs.exists()


def test_the_calibration_band_shows_unless_turned_off(prefs: Path) -> None:
    # #1958: unset is shown, a stored answer is read back, and nothing else is touched.
    assert preferences.calibration_band_shown(prefs) is True
    assert not prefs.exists()  # reading creates nothing
    set_curator_name("Ana", prefs)
    preferences.set_calibration_band_shown(False, prefs)
    assert preferences.calibration_band_shown(prefs) is False
    assert curator_name(prefs) == "Ana"
    preferences.set_calibration_band_shown(True, prefs)
    assert preferences.calibration_band_shown(prefs) is True


@pytest.mark.parametrize("value", ["no", 0, None, [False]])
def test_a_calibration_band_value_that_is_not_a_boolean_reads_as_shown(
    prefs: Path, value: object
) -> None:
    prefs.parent.mkdir(parents=True)
    prefs.write_text(json.dumps({"schema": 1, "calibration_band": value}), encoding="utf-8")
    assert preferences.calibration_band_shown(prefs) is True


def test_the_trace_panel_hides_no_part_unless_told(prefs: Path) -> None:
    # #1960: unset hides nothing, a stored answer is read back, and nothing else is touched.
    assert preferences.hidden_trace_parts(prefs) == frozenset()
    assert not prefs.exists()  # reading creates nothing
    set_curator_name("Ana", prefs)
    preferences.set_hidden_trace_parts(["fret_histogram", "crosscorr", "crosscorr"], prefs)
    assert preferences.hidden_trace_parts(prefs) == frozenset({"crosscorr", "fret_histogram"})
    assert json.loads(prefs.read_text(encoding="utf-8"))["trace_hidden_parts"] == [
        "crosscorr",
        "fret_histogram",
    ]
    assert curator_name(prefs) == "Ana"
    preferences.set_hidden_trace_parts(frozenset(), prefs)
    assert preferences.hidden_trace_parts(prefs) == frozenset()


@pytest.mark.parametrize(
    "value", ["crosscorr", 0, None, {"crosscorr": True}, [1], [""], ["x" * 65]]
)
def test_a_hidden_trace_parts_value_that_is_not_a_list_of_names_hides_nothing(
    prefs: Path, value: object
) -> None:
    prefs.parent.mkdir(parents=True)
    prefs.write_text(json.dumps({"schema": 1, "trace_hidden_parts": value}), encoding="utf-8")
    assert preferences.hidden_trace_parts(prefs) == frozenset()


@pytest.mark.parametrize("bad", [[1], [""], ["x" * 65], ["p"] * 33])
def test_a_bad_hidden_trace_parts_value_is_refused_and_nothing_is_written(
    prefs: Path, bad: list[object]
) -> None:
    with pytest.raises(ValueError, match="trace part names"):
        preferences.set_hidden_trace_parts(bad, prefs)  # type: ignore[arg-type]
    assert not prefs.exists()


def test_a_write_keeps_keys_this_version_does_not_know(prefs: Path) -> None:
    prefs.parent.mkdir(parents=True)
    prefs.write_text(json.dumps({"schema": 1, "from_a_newer_version": [1, 2]}), encoding="utf-8")
    set_curator_name("ana", prefs)
    data = json.loads(prefs.read_text(encoding="utf-8"))
    assert data == {"schema": 1, "from_a_newer_version": [1, 2], "curator_name": "ana"}


@pytest.mark.parametrize(
    "content",
    [b'{"schema": 2, "layout": {"kept": true}}', b'{"schema": "1", "curator_name": "ana"}'],
    ids=["newer", "schema-text"],
)
def test_a_write_never_replaces_a_file_of_another_schema(prefs: Path, content: bytes) -> None:
    prefs.parent.mkdir(parents=True)
    prefs.write_bytes(content)
    with pytest.raises(OSError, match="another format"):
        set_curator_name("ana", prefs)
    assert prefs.read_bytes() == content
    assert sorted(p.name for p in prefs.parent.iterdir()) == [PREFERENCES_FILENAME, _LOCK_FILENAME]


def test_a_write_never_replaces_a_file_too_large_to_read(
    prefs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = json.dumps({"schema": 2, "layout": {"kept": "x" * 64}}).encode("utf-8")
    monkeypatch.setattr(preferences, "_MAX_BYTES", len(content) - 1)
    prefs.parent.mkdir(parents=True)
    prefs.write_bytes(content)
    assert curator_name(prefs) is None
    with pytest.raises(OSError, match="larger than"):
        set_curator_name("ana", prefs)
    assert prefs.read_bytes() == content
    assert sorted(p.name for p in prefs.parent.iterdir()) == [PREFERENCES_FILENAME, _LOCK_FILENAME]


def test_a_write_replaces_a_file_that_is_not_a_json_object(prefs: Path) -> None:
    prefs.parent.mkdir(parents=True)
    prefs.write_bytes(b"{torn")
    set_curator_name("ana", prefs)
    assert json.loads(prefs.read_text(encoding="utf-8")) == {"curator_name": "ana", "schema": 1}


def test_a_failed_write_leaves_the_old_file_and_no_temporary(
    prefs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_curator_name("before", prefs)
    before = prefs.read_bytes()

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(preferences.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        set_curator_name("after", prefs)
    assert prefs.read_bytes() == before
    assert sorted(p.name for p in prefs.parent.iterdir()) == [PREFERENCES_FILENAME, _LOCK_FILENAME]


def test_a_write_the_reader_would_discard_is_refused_and_the_old_file_kept(
    prefs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_curator_name("before", prefs)
    before = prefs.read_bytes()
    # Room for what is there now, not for one more long path.
    monkeypatch.setattr(preferences, "_MAX_BYTES", len(before) + 20)
    with pytest.raises(OSError, match="exceed"):
        add_recent_project(tmp_path / ("x" * 200 + ".tether"), prefs)
    assert prefs.read_bytes() == before
    assert curator_name(prefs) == "before"
    assert sorted(p.name for p in prefs.parent.iterdir()) == [PREFERENCES_FILENAME, _LOCK_FILENAME]


def test_the_consent_file_is_never_written(prefs: Path, tmp_path: Path) -> None:
    settings = prefs.with_name(app_settings.SETTINGS_FILENAME)
    add_recent_project(tmp_path / "a.tether", prefs)
    record_resume(tmp_path / "a.tether", "m", prefs)
    record_layout(b"g", b"s", prefs)
    set_curator_name("ana", prefs)
    assert not settings.exists()


def test_importing_the_module_loads_no_qt_numpy_or_hdf5() -> None:
    code = (
        "import sys\n"
        "import tether.gui.preferences\n"
        "heavy = {'PySide6', 'pyqtgraph', 'numpy', 'h5py'} & set(sys.modules)\n"
        "print(sorted(heavy))\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, env=env
    )
    assert out.stdout.strip() == "[]"


def test_the_login_name_shown_is_the_name_the_project_writes() -> None:
    from tether.project.labels import default_labeler

    assert preferences.login_name() == default_labeler()


# --- two running instances (#1171) ---------------------------------------------------------


def _pause_after_each_read(monkeypatch: pytest.MonkeyPatch, wait_s: float) -> None:
    """Make every ``_update`` wait after its read until a second one has read too, or ``wait_s``.

    Two writers that both get past their read before either writes are the lost update of
    #1171. A writer that cannot read yet because the other holds the lock lets the wait time
    out, which is the serialization the lock exists for.
    """
    barrier = threading.Barrier(2, timeout=wait_s)
    real_load = preferences._load

    def load_then_wait(path: Path) -> dict[str, object] | None:
        data = real_load(path)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()
        return data

    monkeypatch.setattr(preferences, "_load", load_then_wait)


def test_two_concurrent_updates_both_land(
    prefs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_curator_name("before", prefs)
    _pause_after_each_read(monkeypatch, wait_s=1.0)
    project = tmp_path / "a.tether"
    writers = [
        threading.Thread(target=set_curator_name, args=("Ana", prefs)),
        threading.Thread(target=record_resume, args=(project, "m1", prefs)),
    ]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(timeout=30)
    assert not any(writer.is_alive() for writer in writers)
    assert curator_name(prefs) == "Ana"
    assert resume_molecule(project, prefs) == "m1"


_HOLD_THE_LOCK = """
import sys
from pathlib import Path
from tether.gui import preferences
with preferences._locked(Path(sys.argv[1])):
    print("held", flush=True)
    sys.stdin.readline()
"""


def test_a_lock_held_by_another_instance_fails_the_write_and_dies_with_it(
    prefs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_curator_name("before", prefs)
    before = prefs.read_bytes()
    holder = subprocess.Popen(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", _HOLD_THE_LOCK, str(prefs)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "held"
        monkeypatch.setattr(preferences, "_LOCK_TIMEOUT_S", 0.3)
        # A write waits a short time, then fails the way any failed write does.
        with pytest.raises(OSError, match="another Tether window"):
            set_curator_name("after", prefs)
        assert prefs.read_bytes() == before
        # Reading takes no lock: it neither waits nor fails while the lock is held.
        assert curator_name(prefs) == "before"
    finally:
        # A crashed instance: killed while it holds the lock, so it never releases it.
        holder.kill()
        holder.wait(timeout=30)
    # The lock died with the process; the file it leaves behind blocks nothing.
    assert preferences._lock_path(prefs).exists()
    set_curator_name("after", prefs)
    assert curator_name(prefs) == "after"


# --- theme, advance after curation and detail level (#1923), Qt-free ----------------------


def test_the_new_settings_read_as_their_defaults_until_set(prefs: Path) -> None:
    assert preferences.theme_mode(prefs) is None
    assert preferences.advance_after_curation(prefs) is True
    assert preferences.detail_level(prefs) == preferences.DEFAULT_DETAIL_LEVEL == "simple"
    assert not prefs.parent.exists()

    preferences.set_theme_mode("dark", prefs)
    preferences.set_advance_after_curation(False, prefs)
    preferences.set_detail_level("expert", prefs)
    assert preferences.theme_mode(prefs) == "dark"
    assert preferences.advance_after_curation(prefs) is False
    assert preferences.detail_level(prefs) == "expert"
    stored = json.loads(prefs.read_text("utf-8"))
    assert (stored["theme"], stored["advance_after_curation"], stored["detail_level"]) == (
        "dark",
        False,
        "expert",
    )


@pytest.mark.parametrize(
    ("key", "bad"),
    [("theme", "purple"), ("theme", 1), ("advance_after_curation", "no"), ("detail_level", 2)],
)
def test_a_bad_new_value_reads_as_its_default_and_spoils_no_other_key(
    prefs: Path, key: str, bad: object
) -> None:
    set_curator_name("ana", prefs)
    data = json.loads(prefs.read_text("utf-8"))
    data[key] = bad
    prefs.write_text(json.dumps(data), "utf-8")
    assert preferences.theme_mode(prefs) is None
    assert preferences.advance_after_curation(prefs) is True
    assert preferences.detail_level(prefs) == "simple"
    assert curator_name(prefs) == "ana"


@pytest.mark.parametrize(
    ("setter", "bad"),
    [
        (preferences.set_theme_mode, "purple"),
        (preferences.set_detail_level, "Expert"),
        (preferences.set_detail_level, ""),
    ],
)
def test_a_value_outside_the_set_is_refused_and_writes_nothing(
    prefs: Path, setter, bad: str
) -> None:
    with pytest.raises(ValueError):
        setter(bad, prefs)
    assert not prefs.parent.exists()


def test_the_named_values_match_the_gui_modules_they_mirror() -> None:
    from tether.gui import theme, update_notice

    assert preferences.THEME_MODES == theme.MODES
    assert preferences._UPDATE_ACTION_NAME == update_notice.ACTION_OBJECT_NAME
    assert {value for value, _ in preferences._TRACE_LABELS} == set(theme.TRACE_PALETTES)


# --- the Preferences window and the detail level (#1923), headless pytest-qt ---------------

_HAS_QT = all(
    __import__("importlib").util.find_spec(m) is not None for m in ("pyqtgraph", "PySide6")
)
_needs_qt = pytest.mark.skipif(not _HAS_QT, reason="pyqtgraph/PySide6 not installed")


@pytest.fixture
def session_theme():
    """Each window test starts and ends on the default theme and trace colors (module state)."""
    from pyqtgraph.Qt import QtCore

    from tether.gui import theme

    def delete_closed_windows() -> None:
        # A theme change styles every live widget again, also those of a closed window that
        # still waits for its deferred deletion: 5,400 of them, 40 s on macOS (#1936).
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    delete_closed_windows()
    theme.set_mode("system")
    theme.set_trace_palette(theme.DEFAULT_TRACE_PALETTE)
    yield theme
    delete_closed_windows()
    theme.set_mode("system")
    theme.set_trace_palette(theme.DEFAULT_TRACE_PALETTE)


def _open(shell, qtbot):
    from pyqtgraph.Qt import QtWidgets

    shell.preferences_action.trigger()
    dialog = shell.window.findChild(QtWidgets.QDialog, preferences.DIALOG_OBJECT_NAME)
    assert dialog is not None
    qtbot.waitUntil(dialog.isVisible, timeout=2000)
    return dialog


@pytest.mark.gui
@_needs_qt
def test_edit_preferences_opens_one_window_with_every_setting(qtbot, session_theme) -> None:
    from pyqtgraph.Qt import QtGui

    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=None) as shell:
        qtbot.addWidget(shell.window)
        action = shell.preferences_action
        assert action in shell.edit_menu.actions()
        assert action.text() == "&Preferences…"
        assert action.menuRole() == QtGui.QAction.MenuRole.PreferencesRole
        assert not action.shortcut().isEmpty()
        dialog = _open(shell, qtbot)
        assert dialog.windowTitle() == "Preferences"
        assert dialog.theme.currentData() == "system"
        assert dialog.trace_colors.currentData() == "safe"
        assert dialog.detail.currentData() == "simple"
        assert dialog.advance.isChecked()
        assert dialog.curator.text() == ""
        assert preferences.login_name() in dialog.curator.placeholderText()
        # A bare shell remembers nothing, so reopening at start cannot be set, and it has no
        # update notice, so the update check cannot be set either.
        assert not dialog.reopen.isEnabled()
        assert not dialog.update_check.isEnabled()
        # A second open shows the same window again.
        dialog.close()
        assert shell.show_preferences() is dialog


@pytest.mark.gui
@_needs_qt
def test_each_change_is_stored_shown_in_its_menu_and_survives_a_restart(
    qtbot, session_theme, tmp_path: Path
) -> None:
    from tether.gui import app_settings
    from tether.gui.app import create_shell

    prefs_file = preferences.preferences_path()
    _app, shell = create_shell([], splash=False)
    qtbot.addWidget(shell.window)
    try:
        dialog = _open(shell, qtbot)
        dialog.curator.setText("Ana Ruiz")
        dialog.curator.editingFinished.emit()
        dialog.reopen.setChecked(False)
        dialog.theme.setCurrentIndex(dialog.theme.findData("dark"))
        dialog.trace_colors.setCurrentIndex(dialog.trace_colors.findData("classic"))
        dialog.advance.setChecked(False)
        dialog.detail.setCurrentIndex(dialog.detail.findData("expert"))

        # In effect at once, and every menu entry shows the same value.
        assert shell.curator_name == "Ana Ruiz"
        assert shell.curator_label.text() == "Curator: Ana Ruiz"
        assert not shell.reopen_last_action.isChecked()
        assert session_theme.mode() == "dark"
        assert shell.theme_actions["dark"].isChecked()
        assert session_theme.trace_palette() == "classic"
        assert shell.trace_colors_actions["classic"].isChecked()
        assert shell.advance_after_curation is False
        assert "Advance after accept or reject: off" in shell.cheatsheet.note
        assert shell.detail_level == "expert"

        # Stored where each menu stores it.
        assert preferences.curator_name(prefs_file) == "Ana Ruiz"
        assert preferences.reopen_last_project(prefs_file) is False
        assert preferences.theme_mode(prefs_file) == "dark"
        assert preferences.advance_after_curation(prefs_file) is False
        assert preferences.detail_level(prefs_file) == "expert"
        assert app_settings.stored_trace_colors() == "classic"
        dialog.close()
    finally:
        shell.close()

    # A restart: the session state is back to the defaults, the files are not.
    session_theme.set_mode("system")
    session_theme.set_trace_palette(session_theme.DEFAULT_TRACE_PALETTE)
    _app, shell = create_shell([], splash=False)
    qtbot.addWidget(shell.window)
    try:
        assert shell.curator_name == "Ana Ruiz"
        assert not shell.reopen_last_action.isChecked()
        assert session_theme.mode() == "dark"
        assert session_theme.trace_palette() == "classic"
        assert shell.advance_after_curation is False
        assert shell.detail_level == "expert"
        dialog = _open(shell, qtbot)
        assert dialog.curator.text() == "Ana Ruiz"
        assert not dialog.reopen.isChecked()
        assert dialog.theme.currentData() == "dark"
        assert dialog.trace_colors.currentData() == "classic"
        assert not dialog.advance.isChecked()
        assert dialog.detail.currentData() == "expert"
        # Clearing the name returns to the login name.
        dialog.curator.clear()
        dialog.close()  # closing commits a name typed but not left yet
        assert shell.stored_curator_name is None
        assert preferences.curator_name(prefs_file) is None
    finally:
        shell.close()


@pytest.mark.parametrize("mode", preferences.THEME_MODES)
def test_every_theme_is_stored_and_read_back(mode: str, prefs: Path) -> None:
    preferences.set_theme_mode(mode, prefs)
    assert preferences.theme_mode(prefs) == mode


@pytest.mark.gui
@_needs_qt
def test_a_palette_theme_is_stored_and_applied_at_the_next_start(
    qapp, qtbot, session_theme, tmp_path: Path
) -> None:
    # #1936: chosen in Preferences, in effect at once, and again after a restart.
    from pyqtgraph.Qt import QtGui

    from tether.gui.app import create_shell

    def window_colour() -> str:
        return qapp.palette().color(QtGui.QPalette.ColorRole.Window).name()

    expected = session_theme.theme("tokyo-night").color("window")
    _app, shell = create_shell([], splash=False)
    qtbot.addWidget(shell.window)
    try:
        dialog = _open(shell, qtbot)
        dialog.theme.setCurrentIndex(dialog.theme.findText("Tokyo Night"))
        assert window_colour() == expected
        assert shell.theme_actions["tokyo-night"].isChecked()
        assert preferences.theme_mode(preferences.preferences_path()) == "tokyo-night"
        dialog.close()
    finally:
        shell.close()

    session_theme.set_mode("system")
    assert window_colour() != expected
    _app, shell = create_shell([], splash=False)
    qtbot.addWidget(shell.window)
    try:
        assert session_theme.mode() == "tokyo-night"
        assert window_colour() == expected
    finally:
        shell.close()


def _drawn_colors(label) -> set[str]:
    """Each color that the drawn ``label`` holds."""
    image = label.grab().toImage()
    return {
        image.pixelColor(x, y).name() for y in range(image.height()) for x in range(image.width())
    }


@pytest.fixture
def linked_labels(qapp, qtbot, session_theme, tmp_path: Path):
    """The label with a link of five windows, each in its real window in the dark theme (#2391)."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.about import AboutDialog
    from tether.gui.extraction import ExtractionSection
    from tether.gui.idealize_project import FitFacts, IdealizeProjectDialog
    from tether.gui.import_page import ImportPage
    from tether.gui.update_notice import UpdateNotice

    session_theme.install(qapp)
    session_theme.set_mode("dark")
    about = AboutDialog()
    facts = FitFacts(conditions=(), accepted={None: 2}, models={}, sidecar_problem="none found")
    idealize = IdealizeProjectDialog(facts)
    imports = ImportPage(status=lambda _text: None)
    extraction = ExtractionSection(status=lambda _text: None)
    window = QtWidgets.QMainWindow()
    notice = UpdateNotice(
        window,
        help_menu=window.menuBar().addMenu("&Help"),
        settings_file=tmp_path / "settings.json",
        override_file=tmp_path / "disable-update-check",
    )
    for widget in (about.dialog, idealize.dialog, imports.widget, extraction.widget, window):
        qtbot.addWidget(widget)
    imports.guide_link.show()
    check = SimpleNamespace(donor_side_check=SimpleNamespace(verdict="mixed"))
    extraction._show_donor_side("Donor side, inconclusive: a mixed check.", check)
    notice._show_message("report", "The update failed.", link=True)
    yield {
        "about": next(
            label for label in about.dialog.findChildren(QtWidgets.QLabel) if "<a " in label.text()
        ),
        "idealize": idealize.dialog.findChild(QtWidgets.QLabel, "idealize-project-install-guide"),
        "import": imports.guide_link,
        "extraction": extraction.donor_side_label,
        "update": notice._label,
    }
    extraction.close()
    imports.close()


@pytest.mark.gui
@_needs_qt
def test_the_links_of_open_windows_follow_a_change_of_theme(session_theme, linked_labels) -> None:
    # #2391: a label keeps the link color that was in force when its text was first drawn.
    def said() -> dict[str, tuple[object, ...]]:
        return {
            name: (label.text(), label.accessibleName(), label.textFormat())
            for name, label in linked_labels.items()
        }

    def drawn_in(link: str) -> list[str]:
        return [name for name, label in linked_labels.items() if link in _drawn_colors(label)]

    every, first = list(linked_labels), said()
    assert all('href="https://' in text for text, *_rest in first.values())
    link = session_theme.current().state("info")
    assert drawn_in(link) == every
    for mode in ("light", "dark"):
        before, link = link, session_theme.set_mode(mode).state("info")
        assert drawn_in(before) == [], mode
        assert drawn_in(link) == every, mode
        assert said() == first


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("text_format", ["PlainText", "AutoText"])
def test_a_change_of_theme_leaves_a_plain_label_alone(
    qapp, qtbot, session_theme, text_format: str
) -> None:
    # #2391: setting a text again drops its selection, so a kept one shows nothing was set.
    from pyqtgraph.Qt import QtCore, QtWidgets

    session_theme.install(qapp)
    session_theme.set_mode("dark")
    label = QtWidgets.QLabel("map a<b and <a c")
    qtbot.addWidget(label)
    label.setTextFormat(QtCore.Qt.TextFormat[text_format])
    label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSelection(0, 3)
    session_theme.set_mode("light")
    assert label.text() == "map a<b and <a c"
    assert label.selectedText() == "map"


@pytest.mark.gui
@_needs_qt
def test_the_theme_chooser_previews_the_entry_the_list_points_at(
    qtbot, session_theme, tmp_path: Path
) -> None:
    # #1936: the picture follows the open list; the window follows only a choice.
    from tether.gui.shell import TetherShell

    def shown(dialog) -> tuple[str, str]:
        corner = dialog.theme_preview.pixmap().toImage().pixelColor(1, 1).name()
        return corner, dialog.theme_preview.accessibleDescription()

    def sample(name: str, label: str) -> tuple[str, str]:
        colour = session_theme.theme(name).color("window")
        return colour, f"A sample of the {label} theme"

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        shell.set_theme_mode("light")
        dialog = _open(shell, qtbot)
        assert dialog.theme_preview.accessibleName() == "Theme preview"
        assert shown(dialog) == sample("light", "Light")
        dialog.theme.showPopup()
        dialog.theme.highlighted.emit(dialog.theme.findData("gruvbox-dark"))
        assert shown(dialog) == sample("gruvbox-dark", "Gruvbox Dark")
        assert session_theme.mode() == "light"  # not chosen yet
        dialog.theme.hidePopup()  # closed with no choice
        assert shown(dialog) == sample("light", "Light")
        dialog.theme.setCurrentIndex(dialog.theme.findData("rose-pine-dawn"))
        assert shown(dialog) == sample("rose-pine-dawn", "Rosé Pine Dawn")
        assert session_theme.mode() == "rose-pine-dawn"
        # The picture shows the trace colors in use.
        before = dialog.theme_preview.pixmap().toImage()
        dialog.trace_colors.setCurrentIndex(dialog.trace_colors.findData("classic"))
        assert dialog.theme_preview.pixmap().toImage() != before


@pytest.mark.gui
@_needs_qt
def test_escape_on_the_open_theme_list_shows_the_saved_theme_again(
    qtbot, session_theme, tmp_path: Path
) -> None:
    # #2146: Qt hides the list on Esc without a call to hidePopup.
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        saved = dialog.theme_preview.pixmap().toImage()
        entries = dialog.theme.view()
        for _ in range(2):  # the list is one object that opens again
            dialog.theme.showPopup()
            assert entries.currentIndex().row() == dialog.theme.currentIndex()
            qtbot.keyClick(entries, QtCore.Qt.Key.Key_End)
            assert dialog.theme_preview.pixmap().toImage() != saved
            qtbot.keyClick(entries, QtCore.Qt.Key.Key_Escape)
            assert not entries.isVisible()
            assert dialog.isVisible()
            assert dialog.theme_preview.pixmap().toImage() == saved
            assert dialog.theme_preview.accessibleDescription() == "A sample of the System theme"
            assert dialog.theme.currentData() == session_theme.mode() == "system"


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("desktop", ["light", "dark"])
def test_the_preview_names_a_chosen_theme_that_has_the_same_colors(
    qtbot, session_theme, monkeypatch, tmp_path: Path, desktop: str
) -> None:
    # #2409: the list closes before the choice counts, and System to Light is no theme change.
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    # The patch ends before session_theme does, so no dark window is left for the next test.
    with monkeypatch.context() as patch, TetherShell(preferences_file=tmp_path / "p.json") as shell:
        patch.setattr(session_theme, "system_theme_name", lambda: desktop)
        qtbot.addWidget(shell.window)
        shell.set_theme_mode("system")
        dialog = _open(shell, qtbot)
        entries = dialog.theme.view()
        for mode in (desktop, "system"):
            before = dialog.theme_preview.pixmap().toImage()
            row = dialog.theme.findData(mode)
            dialog.theme.showPopup()
            entries.setCurrentIndex(dialog.theme.model().index(row, 0))
            qtbot.keyClick(entries, QtCore.Qt.Key.Key_Return)
            assert not entries.isVisible()
            assert dialog.theme.currentData() == session_theme.mode() == mode
            label = dialog.theme.itemText(row)
            assert dialog.theme_preview.accessibleDescription() == f"A sample of the {label} theme"
            # The colors are the same, so only the title can make the picture another one.
            assert dialog.theme_preview.pixmap().toImage() != before


@pytest.mark.gui
@_needs_qt
def test_the_open_theme_list_leaves_the_preview_in_view(
    qtbot, session_theme, tmp_path: Path
) -> None:
    # #2146: the list opens with the theme in use over the box, so each one puts it elsewhere.
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        preview = dialog.theme_preview
        assert preview.isVisible()
        for index in range(dialog.theme.count()):
            with QtCore.QSignalBlocker(dialog.theme):  # the box alone, not the window
                dialog.theme.setCurrentIndex(index)
            dialog.theme.showPopup()
            entries = dialog.theme.view().window()
            assert entries.isVisible()
            area = QtCore.QRect(preview.mapToGlobal(QtCore.QPoint(0, 0)), preview.size())
            assert not entries.frameGeometry().intersects(area), dialog.theme.itemText(index)
            dialog.theme.hidePopup()


@pytest.mark.gui
@_needs_qt
def test_a_menu_change_shows_in_the_window_the_next_time_it_opens(
    qtbot, session_theme, tmp_path: Path
) -> None:
    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        dialog.close()
        shell.theme_actions["light"].trigger()
        shell.trace_colors_actions["classic"].trigger()
        shell.reopen_last_action.trigger()
        shell.set_curator_name("Bo")
        dialog = _open(shell, qtbot)
        assert dialog.theme.currentData() == "light"
        assert dialog.trace_colors.currentData() == "classic"
        assert dialog.reopen.isChecked() is shell.reopen_last_action.isChecked()
        assert dialog.curator.text() == "Bo"
        assert preferences.theme_mode(tmp_path / "p.json") == "light"


@pytest.mark.gui
@_needs_qt
def test_a_refused_curator_name_says_why_and_changes_nothing(qtbot, session_theme) -> None:
    from tether.gui.shell import TetherShell

    with TetherShell() as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        dialog.curator.setText("ana‮")
        dialog.curator.editingFinished.emit()
        assert not dialog.curator_error.isHidden()
        assert "control characters" in dialog.curator_error.text()
        assert shell.stored_curator_name is None


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("stored", ["Bo", None])
def test_the_reason_for_a_refused_curator_name_goes_when_the_stored_name_is_back(
    qtbot, session_theme, tmp_path: Path, stored: str | None
) -> None:
    # #2267: the name that applies was left out of the check, so the reason stayed beside it.
    from tether.gui.shell import TetherShell

    prefs_file = tmp_path / "p.json"
    with TetherShell(preferences_file=prefs_file) as shell:
        qtbot.addWidget(shell.window)
        shell.set_curator_name(stored)
        dialog = _open(shell, qtbot)
        before, said = prefs_file.read_bytes(), shell.status_message
        dialog.curator.setText("ana\u202e")
        dialog.curator.editingFinished.emit()
        assert not dialog.curator_error.isHidden()
        dialog.curator.setText(stored or "")
        dialog.curator.editingFinished.emit()
        assert dialog.curator_error.isHidden()
        # The stored name is as it was, and it was not stored again.
        assert shell.stored_curator_name == stored
        assert prefs_file.read_bytes() == before
        assert shell.status_message == said


def _leave_the_name_field_with(dialog, name: str) -> None:
    from pyqtgraph.Qt import QtWidgets

    dialog.curator.setText(name)
    dialog.curator.editingFinished.emit()
    QtWidgets.QApplication.processEvents()


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("way", ["stored-name", "reopened", "made-lower-first"])
def test_the_window_grows_for_the_reason_of_a_refused_name_and_shrinks_after_it(
    qtbot, session_theme, tmp_path: Path, way: str
) -> None:
    # #2335: the rows below the reason gave up their height, and the theme preview was cut.
    from tether.gui.screens import screen_of
    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        # Qt opens a window at the height it asks for, up to two thirds of the screen.
        room = screen_of(dialog).availableGeometry().height() * 2 // 3
        assert dialog.height() >= min(room, dialog.heightForWidth(dialog.width()))
        if way == "made-lower-first":
            dialog.resize(dialog.minimumSize())
        opened = dialog.size()
        _leave_the_name_field_with(dialog, "ana\u202e")
        assert dialog.theme_preview.height() == dialog.theme_preview.sizeHint().height()
        assert dialog.height() >= dialog.heightForWidth(dialog.width())
        assert dialog.height() > opened.height()
        # A second refusal does not add to the first one.
        grown = dialog.size()
        _leave_the_name_field_with(dialog, "bo\u202e")
        assert dialog.size() == grown
        if way == "reopened":
            dialog.close()
            dialog = _open(shell, qtbot)
        else:
            _leave_the_name_field_with(dialog, "")
        assert dialog.curator_error.isHidden()
        assert dialog.size() == opened


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("when", ["before", "while-the-reason-shows"])
def test_the_reason_of_a_refused_name_never_makes_the_users_size_smaller(
    qtbot, session_theme, tmp_path: Path, when: str
) -> None:
    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        if when == "before":
            dialog.resize(dialog.width() + 40, dialog.height() + 200)
            chosen = dialog.size()
        _leave_the_name_field_with(dialog, "ana\u202e")
        if when != "before":
            dialog.resize(dialog.width() + 40, dialog.height())  # only wider
            chosen = dialog.size()
        assert dialog.size() == chosen
        _leave_the_name_field_with(dialog, "")
        assert dialog.curator_error.isHidden()
        assert dialog.size() == chosen


@pytest.mark.gui
@_needs_qt
@pytest.mark.parametrize("way", ["escape", "close-button"])
def test_a_refused_curator_name_typed_just_before_closing_leaves_its_reason(
    qtbot, session_theme, tmp_path: Path, way: str
) -> None:
    # #2090: the field and its reason go away with the window, so the main window says why.
    from pyqtgraph.Qt import QtCore

    from tether.gui.shell import TetherShell

    def close(dialog) -> None:
        if way == "escape":
            qtbot.keyClick(dialog.curator, QtCore.Qt.Key.Key_Escape)
        else:
            qtbot.mouseClick(dialog.close_button, QtCore.Qt.MouseButton.LeftButton)
        assert not dialog.isVisible()

    prefs_file = tmp_path / "p.json"
    with TetherShell(preferences_file=prefs_file) as shell:
        qtbot.addWidget(shell.window)
        shell.set_curator_name("Bo")
        dialog = _open(shell, qtbot)
        dialog.curator.setText("ana\u202e")
        close(dialog)
        reason = "Curator name not changed: a curator name must not contain control characters"
        assert shell.status_message == reason
        # A warning, so the window keeps it at hand until the user dismisses it.
        assert [message.text for message in shell.messages.held] == [reason]
        assert shell.stored_curator_name == preferences.curator_name(prefs_file) == "Bo"
        # The next open shows the name that applies, and a valid one is stored on closing.
        dialog = _open(shell, qtbot)
        assert dialog.curator.text() == "Bo"
        assert dialog.curator_error.isHidden()
        dialog.curator.setText("Ana Ruiz")
        close(dialog)
        assert shell.stored_curator_name == preferences.curator_name(prefs_file) == "Ana Ruiz"
        assert shell.status_message == "New labels are written as Ana Ruiz"


@pytest.mark.gui
@_needs_qt
def test_the_detail_level_emits_one_signal_per_change_and_a_page_follows_it(
    qtbot, session_theme, tmp_path: Path
) -> None:
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        # A test page: it reads the level when built and follows each change.
        page = QtWidgets.QLabel(shell.detail.level)
        shell.detail.changed.connect(page.setText)
        seen: list[str] = []
        shell.detail.changed.connect(seen.append)

        assert shell.detail_level == "simple" and not shell.detail.expert
        with qtbot.waitSignal(shell.detail.changed, timeout=1000) as blocker:
            shell.set_detail_level("expert")
        assert blocker.args == ["expert"]
        assert page.text() == "expert" and shell.detail.expert
        shell.set_detail_level("expert")  # no change, no signal
        assert seen == ["expert"]

        dialog = _open(shell, qtbot)
        dialog.detail.setCurrentIndex(dialog.detail.findData("simple"))
        assert seen == ["expert", "simple"]
        assert page.text() == "simple"
        assert preferences.detail_level(tmp_path / "p.json") == "simple"
        with pytest.raises(ValueError):
            shell.set_detail_level("advanced")
        assert seen == ["expert", "simple"]


def _project_with_a_movie(tmp_path: Path) -> Path:
    """A project with one movie, ``mov-1``."""
    import numpy as np
    import tifffile

    from _movie_locate_store import project_with_movies

    movie = tmp_path / "movie_1.tif"
    tifffile.imwrite(movie, np.zeros((4, 16, 16), dtype=np.uint16), photometric="minisblack")
    return project_with_movies(tmp_path, [movie])


@pytest.mark.gui
@_needs_qt
def test_the_import_dock_follows_the_detail_level_until_the_shell_closes(
    qtbot, session_theme, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #2201: the tooltip of a movie in the frame-time table gives its id at Expert only, below
    # its whole name, which it gives at both levels (#2300).
    from tether.gui import shell as shell_mod
    from tether.gui.shell import TetherShell

    monkeypatch.setattr(shell_mod, "_movie_panel_unavailable", lambda: "no viewer needed")
    prefs_file = tmp_path / "p.json"
    preferences.set_detail_level("expert", prefs_file)
    path = _project_with_a_movie(tmp_path)

    with TetherShell(preferences_file=prefs_file) as shell:
        qtbot.addWidget(shell.window)
        assert shell.load_project(path) is not None, shell.status_message
        page = shell.import_page

        def tooltip() -> str:
            return page._time_table.item(0, 0).toolTip()

        assert tooltip() == "movie_1.tif\nMovie id: mov-1"  # Expert before the dock was built
        shell.set_detail_level("simple")
        assert tooltip() == "movie_1.tif"
        shell.set_detail_level("expert")
        assert tooltip() == "movie_1.tif\nMovie id: mov-1"
        detail = shell.detail

    # The detail object outlives the shell, and a change no longer reaches the closed page.
    detail.set_level("simple")
    assert page._expert


@pytest.mark.gui
@_needs_qt
def test_the_window_changes_the_update_check_through_its_help_menu_action(
    qtbot, session_theme, tmp_path: Path
) -> None:
    from tether.gui import app_settings
    from tether.gui.shell import TetherShell
    from tether.gui.update_notice import UpdateNotice

    settings = tmp_path / "settings" / "settings.json"
    override = tmp_path / "machine" / "disable-update-check"
    with TetherShell() as shell:
        qtbot.addWidget(shell.window)
        notice = UpdateNotice(
            shell.window,
            help_menu=shell.help_menu,
            settings_file=settings,
            override_file=override,
            check=lambda: None,
        )
        dialog = _open(shell, qtbot)
        assert dialog.update_check.isEnabled()
        assert not dialog.update_check.isChecked()
        dialog.update_check.setChecked(True)
        assert notice.action.isChecked()
        assert app_settings.update_check_state(settings, override).network_allowed
        thread = notice.check_thread
        if thread is not None:
            thread.join(5)
        dialog.update_check.setChecked(False)
        assert not notice.action.isChecked()
        assert not app_settings.update_check_state(settings, override).network_allowed
        # The Help menu entry changes what the window shows.
        dialog.close()
        notice.action.setChecked(True)
        dialog = _open(shell, qtbot)
        assert dialog.update_check.isChecked()
        thread = notice.check_thread
        if thread is not None:
            thread.join(5)
        qtbot.wait(20)


@pytest.mark.gui
@_needs_qt
def test_the_window_is_usable_by_keyboard_and_names_each_control(
    qtbot, session_theme, tmp_path: Path
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        controls = [
            dialog.curator,
            dialog.theme,
            dialog.trace_colors,
            dialog.detail,
            dialog.work_folder,
            dialog.work_folder_choose,
            dialog.work_folder_reset,
            dialog.reopen,
            dialog.advance,
            dialog.update_check,
            dialog.shortcuts,
            dialog.close_button,
        ]
        # The reset is enabled once a work folder is set, so Tab reaches it too.
        shell.set_work_folder(tmp_path)
        dialog.refresh()
        for widget in controls:
            assert widget.accessibleName(), widget.objectName()
            assert widget.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus, widget.objectName()
        # Tab walks every control in order and comes back to the first.
        chain = [dialog.curator]
        widget = dialog.curator.nextInFocusChain()
        while widget is not dialog.curator and len(chain) < 50:
            if widget in controls:
                chain.append(widget)
            widget = widget.nextInFocusChain()
        assert chain == controls
        # Each labelled field has a mnemonic buddy, so Alt+letter reaches it.
        buddies = {
            label.buddy() for label in dialog.findChildren(QtWidgets.QLabel) if label.buddy()
        }
        assert {
            dialog.curator,
            dialog.theme,
            dialog.trace_colors,
            dialog.detail,
            dialog.work_folder_choose,
        } <= buddies
        # The keyboard changes a setting: the detail level by arrow key.
        dialog.detail.setFocus()
        qtbot.keyClick(dialog.detail, QtCore.Qt.Key.Key_Down)
        assert shell.detail_level == "expert"
        # Escape closes the window.
        qtbot.keyClick(dialog, QtCore.Qt.Key.Key_Escape)
        assert not dialog.isVisible()


@pytest.mark.gui
@_needs_qt
def test_a_failed_reopen_write_shows_the_stored_answer_in_the_window(
    qtbot, session_theme, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tether.gui.shell import TetherShell

    prefs_file = tmp_path / "p.json"
    with TetherShell(preferences_file=prefs_file) as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        assert dialog.reopen.isChecked()

        def refuse(on: bool, preferences_file: Path | None = None) -> Path:
            raise PermissionError("read-only folder")

        monkeypatch.setattr(preferences, "set_reopen_last_project", refuse)
        dialog.reopen.setChecked(False)
        # The next launch still reopens, so the window and the menu both say so.
        assert shell.reopen_last_action.isChecked()
        assert dialog.reopen.isChecked()
        assert preferences.reopen_last_project(prefs_file) is True


@pytest.mark.gui
@_needs_qt
def test_edit_keyboard_shortcuts_opens_an_editor_that_takes_input(
    qtbot, session_theme, tmp_path: Path
) -> None:
    from pyqtgraph.Qt import QtCore, QtWidgets

    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=tmp_path / "p.json") as shell:
        qtbot.addWidget(shell.window)
        shell.window.show()
        dialog = _open(shell, qtbot)
        qtbot.mouseClick(dialog.shortcuts, QtCore.Qt.MouseButton.LeftButton)
        editor = shell._keymap_editor.dialog
        qtbot.waitUntil(editor.isVisible, timeout=2000)
        # Preferences closed first, so no modal window is left to block the editor.
        assert not dialog.isVisible()
        qtbot.waitUntil(lambda: QtWidgets.QApplication.activeModalWidget() is None, timeout=2000)
        editor.close()


def test_the_sidecar_interpreter_is_stored_absolute_and_forgotten_on_none(
    prefs: Path, tmp_path: Path
) -> None:
    """**Locate…** of the Idealize project dialog stores the sidecar's Python (#1971)."""
    assert preferences.sidecar_python(prefs) is None
    interpreter = tmp_path / "envs" / "sidecar" / "bin" / "python"
    preferences.set_curator_name("Ada", prefs)
    preferences.set_sidecar_python(interpreter, prefs)
    assert preferences.sidecar_python(prefs) == interpreter
    assert curator_name(prefs) == "Ada"  # the other keys are kept
    with pytest.raises(ValueError, match="absolute"):
        preferences.set_sidecar_python("python", prefs)
    assert preferences.sidecar_python(prefs) == interpreter  # a refused value writes nothing
    preferences.set_sidecar_python(None, prefs)
    assert preferences.sidecar_python(prefs) is None
    assert "sidecar_python" not in json.loads(prefs.read_text(encoding="utf-8"))


@pytest.mark.parametrize("value", [3, "", "relative/python", ["/a/python"], None])
def test_a_stored_sidecar_that_is_not_an_absolute_path_reads_as_none(
    prefs: Path, value: object
) -> None:
    prefs.parent.mkdir(parents=True)
    prefs.write_text(json.dumps({"schema": 1, "sidecar_python": value}), encoding="utf-8")
    assert preferences.sidecar_python(prefs) is None


# --- where a save dialog starts (#1945) ---------------------------------------------------


def _folders(prefs: Path | None, tmp_path: Path, project: Path | None = None):
    documents = tmp_path / "Documents"
    documents.mkdir(exist_ok=True)
    return preferences.DialogFolders(
        prefs, project=lambda: project, documents=lambda: documents
    ), documents


def test_a_save_dialog_starts_in_the_open_projects_folder(prefs: Path, tmp_path: Path) -> None:
    project = tmp_path / "lab" / "run.tether"
    folders, _ = _folders(prefs, tmp_path, project)
    preferences.record_last_folder("channel_map", tmp_path / "elsewhere" / "map.npz", prefs)
    preferences.set_work_folder(tmp_path, prefs)
    # The project's folder wins over every remembered folder, for every kind of file.
    for kind in preferences.FOLDER_KINDS:
        assert folders.start(kind) == project.parent
    assert folders.suggest("channel_map", "beads.npz") == str(project.parent / "beads.npz")


def test_without_a_project_the_last_folder_of_the_kind_then_the_work_folder(
    prefs: Path, tmp_path: Path
) -> None:
    folders, documents = _folders(prefs, tmp_path)
    assert folders.start("project") == documents  # nothing set: the documents folder
    work = tmp_path / "work"
    work.mkdir()
    preferences.set_work_folder(work, prefs)
    assert preferences.work_folder(prefs) == work
    assert folders.start("project") == work
    results = tmp_path / "results"
    results.mkdir()
    folders.remember("project", results / "first.tether")
    assert preferences.last_folder("project", prefs) == results
    assert folders.start("project") == results
    # Each kind of file has its own last folder.
    assert folders.start("channel_map") == work
    # A remembered folder that is gone is passed over, and so is a work folder that is gone.
    results.rmdir()
    assert folders.start("project") == work
    work.rmdir()
    assert folders.start("project") == documents
    preferences.set_work_folder(None, prefs)
    assert preferences.work_folder(prefs) is None


def test_a_folder_that_cannot_be_examined_is_passed_over(
    prefs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A remembered folder whose check raises is skipped, never a failed dialog (#1945)."""
    folders, documents = _folders(prefs, tmp_path)
    locked, work = tmp_path / "locked", tmp_path / "work"
    locked.mkdir()
    work.mkdir()
    preferences.record_last_folder("project", locked / "x.tether", prefs)
    preferences.set_work_folder(work, prefs)
    real_is_dir = Path.is_dir

    def is_dir(self: Path, *args: object, **kwargs: object) -> bool:
        if self in (locked, work, work / "Documents"):
            raise PermissionError(13, "Permission denied", str(self))
        return real_is_dir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    assert folders.start("project") == documents
    monkeypatch.setattr(Path, "home", staticmethod(lambda: work))
    assert preferences.documents_folder() == work  # ~/Documents unreadable: the home folder


def test_a_folders_object_without_a_file_remembers_nothing(tmp_path: Path) -> None:
    folders, documents = _folders(None, tmp_path)
    folders.remember("project", tmp_path / "x.tether")
    assert folders.start("project") == documents
    assert folders.suggest("recipe") == str(documents)


def test_the_folders_refuse_what_they_cannot_store(prefs: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="kind of file"):
        preferences.record_last_folder("movie", tmp_path / "m.tif", prefs)
    with pytest.raises(ValueError, match="absolute"):
        preferences.record_last_folder("project", "relative/x.tether", prefs)
    with pytest.raises(ValueError, match="absolute"):
        preferences.set_work_folder("relative", prefs)
    assert not prefs.exists()
    # A failed remember is ignored: a start folder never fails a save.
    folders, _ = _folders(prefs, tmp_path)
    folders.remember("movie", tmp_path / "m.tif")
    assert not prefs.exists()


def test_a_bad_stored_folder_reads_as_unset_and_other_keys_still_read(prefs: Path) -> None:
    prefs.parent.mkdir(parents=True)
    prefs.write_text(
        json.dumps(
            {
                "schema": 1,
                "curator_name": "kept",
                "work_folder": "relative/path",
                "last_folders": {"project": 3, "movie": "/abs", "recipe": "also/relative"},
            }
        ),
        encoding="utf-8",
    )
    assert preferences.work_folder(prefs) is None
    assert all(preferences.last_folder(kind, prefs) is None for kind in preferences.FOLDER_KINDS)
    assert curator_name(prefs) == "kept"
    # A write keeps the other keys, and drops only the bad folders.
    preferences.record_last_folder("recipe", prefs.parent / "r.json", prefs)
    stored = json.loads(prefs.read_text(encoding="utf-8"))
    assert stored["last_folders"] == {"recipe": str(prefs.parent)}
    assert stored["curator_name"] == "kept"


@pytest.mark.gui
@_needs_qt
def test_the_window_sets_the_default_work_folder_the_save_dialogs_start_in(
    qtbot, session_theme, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**Default work folder** in Preferences is where Extract… starts with nothing else (#1945)."""
    from pyqtgraph.Qt import QtWidgets

    from tether.gui.shell import TetherShell

    prefs_file = tmp_path / "cfg" / "preferences.json"
    work = tmp_path / "work"
    work.mkdir()
    asked: list[str] = []

    def choose(_parent, _title, start):
        asked.append(start)
        return str(work)

    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", staticmethod(choose))
    with TetherShell(preferences_file=prefs_file) as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        # Unset: the field is empty and names the documents folder; nothing to reset.
        assert dialog.work_folder.text() == ""
        assert str(shell.documents_folder) in dialog.work_folder.placeholderText()
        assert not dialog.work_folder_reset.isEnabled()
        dialog.work_folder_choose.click()
        assert asked == [str(shell.documents_folder)]
        assert dialog.work_folder.text() == str(work)
        assert preferences.work_folder(prefs_file) == work
        assert dialog.work_folder_reset.isEnabled()
        # The save dialogs start there when no project is open and nothing is remembered.
        assert shell._folders.start("project") == work
        dialog.close()
    # It survives a restart, and the window shows it again.
    with TetherShell(preferences_file=prefs_file) as later:
        qtbot.addWidget(later.window)
        dialog = _open(later, qtbot)
        assert dialog.work_folder.text() == str(work)
        dialog.work_folder_reset.click()
        assert preferences.work_folder(prefs_file) is None
        assert dialog.work_folder.text() == ""
        assert not dialog.work_folder_reset.isEnabled()
        dialog.close()


@pytest.mark.gui
@_needs_qt
def test_a_shell_that_remembers_nothing_cannot_set_a_work_folder(qtbot, session_theme) -> None:
    from tether.gui.shell import TetherShell

    with TetherShell(preferences_file=None) as shell:
        qtbot.addWidget(shell.window)
        dialog = _open(shell, qtbot)
        assert not dialog.work_folder_choose.isEnabled()
        assert not dialog.work_folder_reset.isEnabled()
        assert shell.work_folder is None
        dialog.close()
