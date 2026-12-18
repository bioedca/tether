# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The per-user preferences file the desktop application remembers the session in (#628).

Qt-free tests of [`tether.gui.preferences`][] (ADR-0122): where the file lives, that every key
reads on its own and a bad key reads as its default, that the one writer is atomic and keeps
keys it does not know, and that the update-check consent file of ADR-0095 is never touched.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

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
    clear_layout(prefs)
    assert stored_layout(prefs) is None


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
