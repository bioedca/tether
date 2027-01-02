# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Record the window of Tether while the steps of a step list are done (#1581).

    python scripts/video/record.py docs/videos/sources/<video>/steps.toml \
        --scheme light --data <folder with the project> --out <folder for the recordings>

One run makes one color scheme. It writes three files into ``<out>/<video>/``: the raw recording,
``recording-<scheme>.mp4`` and ``record-<scheme>.json``. ``docs/maintainers/demo-videos.md``
describes them. The run stops with exit code 1 when a result differs from the step list.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from step_list import FPS, StepList, StepListError, load

REPOSITORY = Path(__file__).resolve().parents[2]
#: The size of the picture. The render shows it with no change of scale.
SIZE = (1824, 856)
#: The folder that the window shows in a path. The run makes it and removes it.
NEUTRAL = Path("/tmp/tether-demo")
#: The color that marks the start of the recording, and the time that it shows.
MARK, MARK_SECONDS = (255, 0, 255), 3.0
COLORS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]


class RecordError(RuntimeError):
    """The recording is not usable."""


def recorder_command(kind: str, area: tuple[int, int, int, int], source: str, raw: Path) -> list:
    """The command that records ``area`` (x, y, width, height, in pixels of the screen)."""
    x, y, width, height = area
    if kind == "wf-recorder":  # the output of the private session shows the window only
        codec = ["-c", "libx264rgb", "-p", "crf=8", "-p", "preset=ultrafast"]
        return ["wf-recorder", "-y", "-D", "-r", str(FPS), *codec, "-o", source, "-f", str(raw)]
    command = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y", "-f", kind]
    command += ["-framerate", str(FPS)]
    picture = f"fps={FPS}"
    if kind == "avfoundation":
        command += ["-pixel_format", "bgr0", "-capture_cursor", "0", "-i", f"{source}:none"]
        picture = f"crop={width}:{height}:{x}:{y},{picture}"
    else:
        command += ["-draw_mouse", "0", "-video_size", f"{width}x{height}"]
        command += ["-i", f"{source}+{x},{y}"]
    return [
        *command,
        "-vf",
        picture,
        "-c:v",
        "libx264rgb",
        "-preset",
        "ultrafast",
        "-crf",
        "8",
        str(raw),
    ]


def mark_end(frames: bytes) -> float:
    """The time at which the mark ends, from one RGB pixel for each frame."""
    marked = [
        n
        for n in range(len(frames) // 3)
        if all(abs(a - b) < 60 for a, b in zip(frames[3 * n : 3 * n + 3], MARK, strict=True))
    ]
    if not marked or 3 * (marked[-1] + 1) >= len(frames):
        raise RecordError("the recording does not show the mark at its start")
    return (marked[-1] + 1) / FPS


def cut(raw: Path, clip: Path, lead: float, length: float) -> None:
    """Cut the steps out of the raw recording."""
    look = ["ffmpeg", "-v", "error", "-i", str(raw), "-t", "30", "-vf", f"fps={FPS},scale=1:1"]
    look += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    start = mark_end(subprocess.run(look, capture_output=True, check=True).stdout) + lead
    picture = f"fps={FPS},scale={SIZE[0]}:{SIZE[1]}:flags=lanczos:out_color_matrix=bt709"
    command = ["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.4f}", "-i", str(raw)]
    command += ["-t", f"{length:.4f}", "-vf", f"{picture}:out_range=tv,format=yuv420p", "-an"]
    command += ["-c:v", "libx264", "-crf", "12", "-g", str(FPS), *COLORS, str(clip)]
    subprocess.run(command, check=True)


def _git(*words: str) -> str:
    command = ["git", "-C", str(REPOSITORY), *words]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


def about() -> dict[str, str]:
    """The version, the commit and the operating system that the recording shows."""
    if _git("status", "--porcelain", "--untracked-files=no"):
        raise RecordError("the working copy has changes, so no commit names what is recorded")
    if sys.platform == "darwin":
        system = f"macOS {platform.mac_ver()[0]}"
    else:
        system = platform.freedesktop_os_release()["PRETTY_NAME"]
    version = _git("describe", "--tags", "--match", "v*")
    return {"tether": version, "commit": _git("rev-parse", "HEAD"), "system": system}


def sound_lengths(steps: StepList, path: Path) -> list[float]:
    """The length of each step: its own time, or its sound if that is longer."""
    sounds = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        sounds = {item["id"]: float(item["seconds"]) for item in data["steps"]}
        if sounds.keys() != {step.id for step in steps.steps}:
            raise RecordError("sounds.json and the step list do not have the same steps")
    return [step.length(sounds.get(step.id, 0.0)) for step in steps.steps]


def prepare(scheme: str) -> tuple[str, ...]:
    """Give this process its own settings, and return the private names of the machine.

    The settings of the user stay as they are: the process gets a home folder of its own.
    """
    private = (str(Path.home()), getpass.getuser(), socket.gethostname().split(".")[0])
    home = NEUTRAL / ".home"
    home.mkdir()
    os.environ.update({"HOME": str(home), "CFFIXED_USER_HOME": str(home)})
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "TETHER_PREFERENCES_FILE"):
        os.environ.pop(name, None)
    os.chdir(NEUTRAL)  # a file dialog starts here
    from tether.gui import app_settings, preferences

    app_settings.record_update_consent(False)
    app_settings.record_trace_colors("safe")
    preferences.set_theme_mode(scheme)
    preferences.set_curator_name("Demo")
    preferences.set_reopen_last_project(False)
    for section in ("prepare", "curate", "analyze", "deposit"):
        preferences.record_hint_shown(section)
    return private


def warm_up(create_shell: Any) -> None:
    """Open a copy of a demo project one time, before the recording.

    The first project of a process loads the movie viewer, and a new home folder has no font
    cache. That takes many seconds, which must not be in the picture. The copy keeps the project
    as it was, and its own settings keep it out of the recent projects.
    """
    project = next(iter(sorted(NEUTRAL.glob("*.tether"))), None)
    if project is None:
        return
    folder = NEUTRAL / ".home" / "warm-up"
    folder.mkdir()
    for path in [p for p in NEUTRAL.iterdir() if p.is_file()]:
        shutil.copy2(path, folder)
    os.environ["TETHER_PREFERENCES_FILE"] = str(folder / "preferences.json")
    app, shell = create_shell([str(folder / project.name)], splash=False)
    shell.show()
    app.processEvents()
    shell.close()
    del os.environ["TETHER_PREFERENCES_FILE"]


def film(
    args: argparse.Namespace, steps: StepList, lengths: list[float], raw: Path, log: Any
) -> tuple[list[dict[str, Any]], float]:
    """Start Tether and the recorder, do the steps, and return their records and the lead."""
    private = prepare(args.scheme)
    import driver
    from PySide6 import QtCore, QtGui, QtOpenGLWidgets, QtWidgets

    # The menus and the file dialogs of the system are outside the window, or show the machine.
    attribute = QtCore.Qt.ApplicationAttribute
    QtCore.QCoreApplication.setAttribute(attribute.AA_DontUseNativeMenuBar)
    QtCore.QCoreApplication.setAttribute(attribute.AA_DontUseNativeDialogs)
    from tether.gui.app import create_shell

    warm_up(create_shell)
    app, shell = create_shell([str(NEUTRAL / steps.project)] if steps.project else [], splash=False)
    window = shell.window
    # Qt makes the window again when the first OpenGL widget comes into it, and for a moment the
    # desktop shows. With this one, the window has OpenGL from the start.
    QtOpenGLWidgets.QOpenGLWidget(window).setFixedSize(1, 1)
    hands = driver.Driver(window, private)
    recorder: list[subprocess.Popen] = []
    lead = 1.0

    def play() -> Any:
        shell.show()
        screen = window.screen()
        window.move(screen.availableGeometry().topLeft())
        window.resize(*SIZE)
        window.raise_()
        window.activateWindow()
        yield 3.0  # the movie panel needs some time to draw
        if (window.width(), window.height()) != SIZE:
            raise RecordError(f"the window has {window.width()} x {window.height()} pixels")
        for _ in range(40):  # macOS can keep the window behind until a person clicks it
            if app.applicationState() == QtCore.Qt.ApplicationState.ApplicationActive:
                break
            window.activateWindow()
            yield 0.5
        else:
            raise RecordError("the window of Tether is not at the front")
        mark = QtWidgets.QWidget(window)
        mark.setAutoFillBackground(True)
        mark.setPalette(QtGui.QPalette(QtGui.QColor(*MARK)))
        mark.setGeometry(window.rect())
        mark.show()
        mark.raise_()
        hands.pointer.move(window.mapToGlobal(window.rect().center()))
        hands.pointer.show()
        yield 0.5
        corner = window.mapToGlobal(QtCore.QPoint()) - screen.geometry().topLeft()
        ratio = screen.devicePixelRatio()
        area = tuple(round(n * ratio) for n in (corner.x(), corner.y(), *SIZE))
        command = recorder_command(args.recorder, area, args.source, raw)
        recorder.append(subprocess.Popen(command, stdin=subprocess.PIPE, stderr=log, stdout=log))
        yield MARK_SECONDS
        mark.hide()
        start = time.monotonic() + lead
        hands.check_private()
        yield from hands.run(steps.steps, lengths, start)
        for record in hands.records:
            for part in (record, record.get("zoom", {}), *record.get("terms", [])):
                part.update({k: round(part[k] - start, 3) for k in ("start", "end") if k in part})
        yield 1.0

    script, due, failure = play(), 0.0, []

    def tick() -> None:
        nonlocal due
        if time.monotonic() < due or script.gi_running or failure:
            return
        try:
            if recorder and recorder[0].poll() is not None:
                raise RecordError("the recorder ended before the steps")
            front = app.applicationState() == QtCore.Qt.ApplicationState.ApplicationActive
            if recorder and not front:
                raise RecordError("a different program came to the front")
            due = time.monotonic() + next(script)
        except StopIteration:
            failure.append(None)
        except Exception as error:  # noqa: BLE001 - it ends the event loop, then it is raised
            failure.append(error)
        if failure:
            timer.stop()
            app.exit()

    timer = QtCore.QTimer()
    timer.setInterval(5)
    timer.timeout.connect(tick)
    timer.start()
    try:
        app.exec()
    finally:
        for process in recorder:
            stop_recorder(process)
        hands.pointer.close()
        shell.close()
    if failure[0] is not None:
        raise failure[0]
    return hands.records, lead


def stop_recorder(process: subprocess.Popen) -> None:
    """End the recorder in the way that lets it finish its file."""
    if process.poll() is None:
        if process.args[0] == "ffmpeg":
            process.communicate(b"q", timeout=30)
        else:
            process.send_signal(signal.SIGINT)
            process.wait(timeout=30)


def main(argv: list[str] | None = None) -> int:
    default = {"darwin": "avfoundation"}.get(sys.platform, "x11grab")
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("steps", type=Path)
    parser.add_argument("--scheme", choices=("light", "dark"), required=True)
    parser.add_argument("--data", type=Path, required=True, help="folder with the demo data")
    parser.add_argument("--out", type=Path, required=True, help="folder for the recordings")
    kinds = ("avfoundation", "x11grab", "wf-recorder")
    parser.add_argument("--recorder", choices=kinds, default=default)
    parser.add_argument("--source", help="name of the screen, as the recorder writes it")
    args = parser.parse_args(argv)
    screens = {"avfoundation": "Capture screen 0", "x11grab": os.environ.get("DISPLAY")}
    args.source = args.source or screens.get(args.recorder)
    if not args.source:
        parser.error(f"{args.recorder} needs the name of the screen, with --source")
    video = args.steps.resolve().parent.name
    folder = args.out.resolve() / video
    target = folder / f"record-{args.scheme}.json"
    made = False
    try:
        steps = load(args.steps)
        if any(step.window != "tether" for step in steps.steps):
            raise RecordError("this tool records only the window of Tether")
        lengths = sound_lengths(steps, folder / "sounds.json")
        facts = about()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            NEUTRAL.mkdir()  # it must not exist, so the run removes only its own files
        except FileExistsError:
            raise RecordError(
                f"a run uses the demo folder, or a run that was killed left it. "
                f"If no run is active, remove {NEUTRAL}"
            ) from None
        made = True
        shutil.copytree(args.data, NEUTRAL, dirs_exist_ok=True)
        raw = folder / f"raw-{args.scheme}.mkv"
        for old in (raw, folder / f"recording-{args.scheme}.mp4", target):
            old.unlink(missing_ok=True)  # a run that stops leaves no result of an older run
        with open(folder / f"recorder-{args.scheme}.log", "wb") as log:
            records, lead = film(args, steps, lengths, raw, log)
        cut(raw, folder / f"recording-{args.scheme}.mp4", lead, sum(lengths))
    except (StepListError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"record: {error}", file=sys.stderr)
        return 1
    finally:
        if made:
            shutil.rmtree(NEUTRAL, ignore_errors=True)
    out = {"version": 1, "video": video, "scheme": args.scheme, "size": list(SIZE), **facts}
    target.write_text(json.dumps({**out, "steps": records}, indent=2) + "\n", encoding="utf-8")
    print(f"record: {len(records)} steps, {sum(lengths):.1f} s, {args.scheme}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
