# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The step list, the recording run and the export of the demo videos (#1581)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "video"))

import driver  # noqa: E402
import export  # noqa: E402
import record  # noqa: E402
import step_list  # noqa: E402
from PySide6 import QtCore, QtWidgets  # noqa: E402

STEP = """version = 1
[[step]]
id = "one"
title = "One"
actions = [{ do = "click", control = "Go" }]
expect = [{ control = "Go", state = "checked" }]
"""


def steps_of(tmp_path: Path, text: str) -> step_list.StepList:
    path = tmp_path / "steps.toml"
    path.write_text(text, encoding="utf-8")
    return step_list.load(path)


# --- the step list ---


@pytest.mark.parametrize(
    "path", sorted((ROOT / "docs/videos/sources").glob("*/steps.toml")), ids=str
)
def test_each_step_list_of_the_repository_is_valid(path: Path) -> None:
    assert step_list.load(path).steps


def test_the_sample_has_three_steps() -> None:
    sample = step_list.load(ROOT / "docs/videos/sources/sample/steps.toml")
    assert len(sample.steps) == 3


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("version = 1", "version = 2", "version must be 1"),
        ("version = 1", "version = true", "version must be 1"),
        ('"one"', '"One"', "`id`"),
        ('"One"', f'"{"x" * 61}"', "more than 60"),
        ('"click"', '"drag"', "unknown `do`"),
        ('control = "Go" }', 'control = "Go", value = "x" }', "unknown keys"),
        ('control = "Go" }', 'control = "Go", at = [0, 2] }', "from 0 to 1"),
        ('"checked"', '"green"', "state must be one of"),
        ('title = "One"', 'title = "One"\nseconds = 1', "seconds"),
        ('title = "One"', 'title = "One"\nwindow = "terminal"', "does not name 'terminal'"),
        ("version = 1", 'version = 1\nwindows = ["browser"]', "windows can only name"),
        ("version = 1", 'version = 1\nproject = "a/b.tether"', "must be a file name"),
        ("version = 1", "version = 1\n" + STEP.split("\n", 1)[1], "the same id"),
    ],
)
def test_a_wrong_step_list_is_refused(tmp_path: Path, old: str, new: str, message: str) -> None:
    with pytest.raises(step_list.StepListError, match=message):
        steps_of(tmp_path, STEP.replace(old, new, 1))


def test_the_length_of_a_step_holds_its_sound_in_whole_frames(tmp_path: Path) -> None:
    (step,) = steps_of(tmp_path, STEP).steps
    assert step.length() == 4.0
    assert step.length(sound=3.5) == 4.0
    assert step.length(sound=6.42) == pytest.approx(208 / 30)  # 6.92 s is 207.6 frames


# --- the driver ---


class Window(QtWidgets.QMainWindow):
    """A small window with one control of each kind."""

    def __init__(self) -> None:
        super().__init__()
        page = QtWidgets.QWidget()
        rows = QtWidgets.QFormLayout(page)
        self.go = QtWidgets.QPushButton("&Go", checkable=True)
        self.ask = QtWidgets.QPushButton("Ask…")
        self.ask.clicked.connect(self._question)
        self.field = QtWidgets.QLineEdit()
        self.choice = QtWidgets.QComboBox()
        self.choice.addItems(["first", "second"])
        self.choice.setAccessibleName("Order")
        for name, widget in (("", self.go), ("", self.ask), ("Name:", self.field)):
            rows.addRow(name, widget)
        rows.addRow(self.choice)
        rows.addRow(QtWidgets.QCheckBox("All"))  # as wide as the page; only its text takes a click
        self.setCentralWidget(page)
        self.menuBar().setNativeMenuBar(False)
        menu = self.menuBar().addMenu("&View").addMenu("Mode")
        menu.addAction("Simple\tS").triggered.connect(lambda: self._say("simple mode"))
        self.resize(500, 400)

    def _say(self, text: str) -> None:
        self.statusBar().showMessage(text)

    def _question(self) -> None:
        box = QtWidgets.QMessageBox(self)
        box.setText("Continue?")
        box.addButton("Continue now", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        self._say("continued")


@pytest.fixture
def window(qtbot, qapp):
    interval = qapp.doubleClickInterval()
    qapp.setDoubleClickInterval(0)  # an open list drops a click that comes sooner
    window = Window()
    qtbot.addWidget(window)
    window.show()
    yield window
    qapp.setDoubleClickInterval(interval)


def play(window: Window, steps: tuple, private: tuple[str, ...] = ()) -> driver.Driver:
    """Do the steps with a clock that runs as fast as the event loop."""
    now = [0.0]
    hands = driver.Driver(window, private, clock=lambda: now[0])
    script = hands.run(steps, [step.length() for step in steps], 0.0)
    loop, timer, result = QtCore.QEventLoop(), QtCore.QTimer(), []

    def tick() -> None:
        try:
            now[0] += next(script)
        except (StopIteration, driver.Stop) as end:
            result.append(end)
            timer.stop()
            while (dialog := QtWidgets.QApplication.activeModalWidget()) is not None:
                dialog.close()
            loop.quit()

    timer.timeout.connect(tick)
    timer.start(0)
    loop.exec()
    hands.pointer.close()
    if isinstance(result[0], driver.Stop):
        raise result[0]
    return hands


def one(actions: str, expect: str) -> str:
    """A list of one step, from its actions and its expectations."""
    head = 'version = 1\n[[step]]\nid = "s"\ntitle = "S"\nseconds = 9\n'
    return f"{head}actions = [{actions}]\nexpect = [{expect}]\n"


@pytest.mark.parametrize(
    ("actions", "expect"),
    [
        ('{ do = "click", control = "Go" }', '{ control = "Go", state = "checked" }'),
        ('{ do = "click", control = "All" }', '{ control = "All", state = "checked" }'),
        ('{ do = "menu", control = "View > Mode > Simple" }', '{ text = "simple mode" }'),
        ('{ do = "choose", control = "Order", value = "second" }', '{ text = "second" }'),
        ('{ do = "type", control = "Name:", value = "ab" }', '{ text = "ab" }'),
        (
            '{ do = "click", control = "Ask…" }, { do = "click", control = "Continue now" }',
            '{ text = "continued" }, { control = "Continue now", state = "gone" }',
        ),
    ],
    ids=["click", "check", "menu", "choose", "type", "dialog"],
)
def test_the_driver_does_an_action(window, tmp_path: Path, actions: str, expect: str) -> None:
    hands = play(window, steps_of(tmp_path, one(actions, expect)).steps)
    assert hands.records == [{"id": "s", "start": 0.0, "end": 9.0}]


def test_a_control_of_a_second_window_is_found_one_time(window, tmp_path: Path) -> None:
    dialog = QtWidgets.QDialog(window)  # it does not block the window, as the Idealize dialog
    later = QtWidgets.QPushButton("Later", dialog, checkable=True)
    dialog.move(window.pos())
    dialog.show()
    play(
        window,
        steps_of(
            tmp_path,
            one('{ do = "click", control = "Later" }', '{ control = "Later", state = "checked" }'),
        ).steps,
    )
    assert later.isChecked()


def test_the_rows_of_a_list_are_read(qtbot) -> None:
    view = QtWidgets.QListView()
    qtbot.addWidget(view)
    view.setModel(QtCore.QStringListModel(["mol-0", "mol-1"], view))
    view.show()
    assert [text for _, text in driver._rows(view)] == ["mol-0", "mol-1"]


def test_an_ampersand_is_a_shortcut_mark_only_where_qt_reads_one(window, qapp) -> None:
    window.statusBar().showMessage("Opened R&D.tether")
    qapp.processEvents()
    texts = driver.Driver(window).texts()
    assert "Opened R&D.tether" in texts
    assert "Go" in texts


def test_the_first_step_waits_for_its_start(window, tmp_path: Path) -> None:
    now = [0.0]
    hands = driver.Driver(window, clock=lambda: now[0])
    script = hands.run(steps_of(tmp_path, STEP).steps, [4.0], start=1.0)
    place = hands.pointer.pos()
    assert next(script) == 1.0  # the export cuts this second, so no action can be in it
    assert hands.pointer.pos() == place
    now[0] = 1.0
    assert next(script) < 0.1
    hands.pointer.close()


def test_the_record_gives_the_place_of_a_zoom(window, tmp_path: Path) -> None:
    text = STEP + 'zoom = { control = "Go" }\nterms = ["FRET"]\n'
    (found,) = play(window, steps_of(tmp_path, text).steps).records
    corner = window.go.mapTo(window, QtCore.QPoint())
    assert found["zoom"]["box"] == [corner.x(), corner.y(), window.go.width(), window.go.height()]
    assert found["zoom"]["start"] == 0.0
    assert found["zoom"]["end"] >= driver.ZOOM
    assert found["terms"] == [{"text": "FRET", "start": 0.0, "end": 4.0}]


@pytest.mark.parametrize(
    ("actions", "expect", "message"),
    [
        (
            "",
            '{ control = "Go", state = "checked" }',
            "step 1 of 1, 's': 'Go' is enabled and unchecked",
        ),
        ("", '{ text = "no such text" }', "the text 'no such text' does not show"),
        ('{ do = "click", control = "Gone" }', '{ text = "x" }', "0 controls with the name 'Gone'"),
        (
            '{ do = "menu", control = "View > No" }',
            '{ text = "x" }',
            "0 entries with the name 'No'",
        ),
    ],
)
def test_a_different_result_stops_the_run(
    window, tmp_path: Path, actions: str, expect: str, message: str
) -> None:
    with pytest.raises(driver.Stop, match=message):
        play(window, steps_of(tmp_path, one(actions, expect)).steps)


def test_a_private_name_stops_the_run(window, tmp_path: Path) -> None:
    window.statusBar().showMessage("Saved in /home/somebody/project")
    steps = steps_of(tmp_path, STEP).steps
    with pytest.raises(driver.Stop, match="a private path") as error:
        play(window, steps, private=("somebody",))
    assert "somebody" not in str(error.value)


# --- the recorder and the export ---


def test_the_mark_gives_the_start_of_the_recording() -> None:
    grey, mark = bytes((90, 90, 90)), bytes((250, 4, 251))
    assert record.mark_end(grey * 3 + mark * 60 + grey * 30) == pytest.approx(63 / 30)
    for frames in (grey * 60, mark * 60):
        with pytest.raises(record.RecordError, match="mark"):
            record.mark_end(frames)


def test_the_recorder_gets_only_the_window(tmp_path: Path) -> None:
    area, raw = (0, 25, 1824, 856), tmp_path / "raw.mkv"
    mac = record.recorder_command("avfoundation", area, "Capture screen 0", raw)
    assert "crop=1824:856:0:25,fps=30" in mac
    assert mac[mac.index("-i") + 1] == "Capture screen 0:none"
    linux = record.recorder_command("x11grab", area, ":7", raw)
    assert linux[linux.index("-i") + 1] == ":7+0,25"
    assert linux[linux.index("-video_size") + 1] == "1824x856"


def test_wf_recorder_needs_the_name_of_its_screen(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("DISPLAY", ":0")  # the name of an X11 display, which it cannot use
    command = [str(tmp_path / "steps.toml"), "--scheme", "light", "--recorder", "wf-recorder"]
    with pytest.raises(SystemExit):
        record.main([*command, "--data", str(tmp_path), "--out", str(tmp_path)])
    assert "--source" in capsys.readouterr().err


def test_a_folder_of_an_earlier_run_is_named_and_kept(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "steps.toml").write_text(STEP, encoding="utf-8")
    neutral = tmp_path / "neutral"
    neutral.mkdir()
    monkeypatch.setattr(record, "NEUTRAL", neutral)
    monkeypatch.setattr(record, "about", dict)
    command = [str(tmp_path / "steps.toml"), "--scheme", "light", "--source", "x"]
    assert record.main([*command, "--data", str(tmp_path), "--out", str(tmp_path / "out")]) == 1
    assert f"remove {neutral}" in capsys.readouterr().err
    assert neutral.is_dir()


def test_the_sounds_must_fit_the_step_list(tmp_path: Path) -> None:
    steps, path = steps_of(tmp_path, STEP), tmp_path / "sounds.json"
    assert record.sound_lengths(steps, path) == [4.0]
    path.write_text('{"steps": [{"id": "one", "file": "one.mp3", "seconds": 5.5}]}')
    assert record.sound_lengths(steps, path) == [6.0]
    path.write_text('{"steps": [{"id": "two", "file": "two.mp3", "seconds": 5.5}]}')
    with pytest.raises(record.RecordError, match="the same steps"):
        record.sound_lengths(steps, path)


def test_each_sound_starts_with_its_step(tmp_path: Path) -> None:
    sounds = {"steps": [{"id": "a", "file": "a.mp3", "seconds": 3.0}]}
    starts = {"steps": [{"id": "a", "start": 2.0, "end": 6.0}]}
    assert export.placed_sounds(sounds, starts) == [("a.mp3", 2.0)]
    command = export.export_command(tmp_path / "r.mp4", tmp_path / "f.mp4", [(Path("a.mp3"), 2.0)])
    assert "adelay=2000:all=1" in command[command.index("-filter_complex") + 1]
    with pytest.raises(export.ExportError, match="longer than the step"):
        export.placed_sounds(sounds, {"steps": [{"id": "a", "start": 2.0, "end": 4.0}]})
    with pytest.raises(export.ExportError, match="the same steps"):
        export.placed_sounds(sounds, {"steps": []})


def facts(**changes: object) -> dict:
    video = {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "width": 1920}
    video |= {"height": 1080, "avg_frame_rate": "30/1", "r_frame_rate": "30/1"}
    form = {"duration": "19.0", "size": "1000", "format_name": "mov,mp4,m4a,3gp,3g2,mj2"}
    return {"streams": [video | changes], "format": form}


def test_the_check_of_a_final_file() -> None:
    line, wrong = export.check(facts())
    assert line.startswith("1920 x 1080 pixels, 30 frames per second, 19.00 s, 1000 bytes")
    assert wrong == []


@pytest.mark.parametrize(
    "changes", [{"height": 1072}, {"avg_frame_rate": "30000/1001"}, {"pix_fmt": "yuv444p"}]
)
def test_the_check_refuses_a_wrong_file(changes: dict) -> None:
    assert len(export.check(facts(**changes))[1]) == 1
