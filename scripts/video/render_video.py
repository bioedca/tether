#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the picture of a demo video: the cards, the step titles and the zooms (#1579).

The tool reads the card texts (``video.json``) and the step list (``steps.toml``) of one video, and
the recording and its record for each color scheme. It writes one Hyperframes project for each
scheme and renders it on this machine, with the version that ``hyperframes/package-lock.json``
pins. The picture has no sound: the export adds it. ``starts.json`` gives the start of each step in
the finished video, for the captions, the chapters and the sound.

docs/maintainers/demo-videos.md gives the commands. Only the standard library is used.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROJECT = Path(__file__).resolve().parent / "hyperframes"
TRIAL = Path(__file__).resolve().parent / "trial"
SOURCES = ROOT / "docs" / "videos" / "sources"
#: The browser, the settings and the work files of Hyperframes, and not in the home folder.
CACHE = PROJECT / ".cache"
SCHEMES = ("light", "dark")

FPS = 30
TITLE_SECONDS = 2.0
CLOSING_SECONDS = 5.0
FADE_SECONDS = 0.2
CAMERA_SECONDS = 0.6
#: The shortest times. A zoom needs its two camera moves, and time to read the label between them.
SHORTEST_ZOOM, SHORTEST_TERM = 2.0, 1.0
LARGEST_ZOOM = 2.5

#: The place of the picture. The step title is above it, and the captions are below it.
STAGE_TOP, STAGE_WIDTH, STAGE_HEIGHT = 104, 1824, 856

#: The longest text of each kind that fits in its place, in characters.
LIMITS = {
    "section": 40,
    "title": 60,
    "data_lines": 90,
    "next_video": 70,
    "citation": 240,
    "license": 90,
    "step title": 60,
    "Tether version": 50,
    "control": 36,
    "term": 30,
}
#: The characters that Red Hat Display has. It has no Greek letter and no arrow.
_CODES = [*range(0x20, 0x7F), *range(0xA1, 0xAD), *range(0xAE, 0x100)]
CHARACTERS = frozenset(map(chr, _CODES)) | set("–—‘’“”…−")

#: Hyperframes sends no usage report, looks for no update and installs nothing during a render.
QUIET = {
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    "HYPERFRAMES_NO_AUTO_INSTALL": "1",
    "HYPERFRAMES_NO_OPTIONAL_INSTALL": "1",
}


class VideoError(Exception):
    """The sources or the recordings cannot make a video. The message says why."""


def check_text(kind: str, value: Any) -> str:
    """Return ``value`` if it is a text that fits in its place and that the font can show."""
    if not isinstance(value, str) or not value.strip():
        raise VideoError(f"{kind}: a text is missing")
    if len(value) > LIMITS[kind]:
        raise VideoError(f"{kind}: {len(value)} characters, at most {LIMITS[kind]}: {value!r}")
    if missing := sorted(set(value) - CHARACTERS):
        raise VideoError(f"{kind}: Red Hat Display does not have {' '.join(missing)}: {value!r}")
    return value


def read_card_texts(data: dict[str, Any]) -> dict[str, Any]:
    """Check the texts of the two cards."""
    texts = {
        key: check_text(key, data.get(key)) for key in ("section", "title", "citation", "license")
    }
    lines = data.get("data_lines")
    if not isinstance(lines, list) or not 1 <= len(lines) <= 3:
        raise VideoError("data_lines: give one to three lines, for example 'Synthetic demo data'")
    texts["data_lines"] = [check_text("data_lines", line) for line in lines]
    if "next_video" in data:  # The last video has no next video.
        texts["next_video"] = check_text("next_video", data["next_video"])
    return texts


def _span(
    what: str, item: dict[str, Any], low: float, high: float, least: float
) -> tuple[float, float]:
    """Return the start and the end of ``item`` in seconds from ``low``."""
    start, end = float(item["start"]), float(item["end"])
    if not (math.isfinite(start) and math.isfinite(end) and low <= start < end <= high + 1 / FPS):
        raise VideoError(f"{what}: {start} to {end} s is not a time between {low} and {high} s")
    if end - start < least - 0.5 / FPS:
        raise VideoError(f"{what}: {end - start:.2f} s is too short, at least {least} s")
    return start - low, min(end, high) - low


def read_takes(steps: list[dict[str, Any]], record: dict[str, Any]) -> list[dict[str, Any]]:
    """Join the steps of the list with the times and the positions of one recording.

    The ``length`` of a step is in frames. The times of a zoom and of a term count from the start
    of their step.
    """
    scheme = record["scheme"]
    if not steps or [s["id"] for s in record["steps"]] != [s["id"] for s in steps]:
        raise VideoError(f"{scheme}: the recorded steps are not the steps of the step list")
    takes = []
    for step, seen in zip(steps, record["steps"], strict=True):
        what = f"{scheme}, step {step['id']}"
        _span(what, seen, 0.0, math.inf, SHORTEST_TERM)
        low, high = float(seen["start"]), float(seen["end"])
        take: dict[str, Any] = {
            "id": step["id"],
            "title": check_text("step title", step.get("title")),
            "from": low,
            "length": round((high - low) * FPS),
            "terms": [],
        }
        if ("zoom" in step) != ("zoom" in seen):
            raise VideoError(f"{what}: only one of the list and the record has a zoom")
        if "zoom" in step:
            take["zoom"] = {
                "control": check_text("control", step["zoom"].get("control")),
                "box": seen["zoom"]["box"],
                "span": _span(f"{what}, zoom", seen["zoom"], low, high, SHORTEST_ZOOM),
            }
        if step.get("terms", []) != [term["text"] for term in seen.get("terms", [])]:
            raise VideoError(f"{what}: the terms of the list are not the terms of the record")
        for term in seen.get("terms", []):
            span = _span(f"{what}, term", term, low, high, SHORTEST_TERM)
            take["terms"].append({"text": check_text("term", term["text"]), "span": span})
        # The title and the terms share one line: 20 and 15 pixels for each letter.
        line = 74 + 20 * len(take["title"]) + sum(74 + 15 * len(t["text"]) for t in take["terms"])
        if line > fit(record["size"])[1]:
            raise VideoError(f"{what}: the title and the terms do not fit in one line")
        takes.append(take)
    return takes


def find_starts(takes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the start and the end of each step in the finished video, in seconds."""
    starts, frame = [], round(TITLE_SECONDS * FPS)
    for take in takes:
        end = frame + take["length"]
        starts.append(
            {"id": take["id"], "start": round(frame / FPS, 4), "end": round(end / FPS, 4)}
        )
        frame = end
    return starts


def fit(size: list[int]) -> tuple[float, int, int]:
    """Return the scale and the size that show a recording of ``size`` pixels in its place."""
    width, height = size
    if min(width, height) < 1:
        raise VideoError(f"the size of the recording is {width} x {height} pixels")
    scale = min(STAGE_WIDTH / width, STAGE_HEIGHT / height)
    return scale, round(width * scale), round(height * scale)


def zoom_view(box: list[float], size: list[int]) -> dict[str, Any]:
    """Return the camera, the ring and the place of the label for the control in ``box``.

    ``box`` is x, y, width and height in pixels of the recording. The result is in pixels of the
    picture. The camera never shows a place outside the recording.
    """
    scale, width, height = fit(size)
    x, y, w, h = (float(value) * scale for value in box)
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > width + 1 or y + h > height + 1:
        raise VideoError(f"the box {box} is not inside the recording of {size} pixels")
    zoom = max(1.0, min(LARGEST_ZOOM, 0.6 * width / w, 0.6 * height / h))
    dx = min(0.0, max(width - zoom * width, width / 2 - zoom * (x + w / 2)))
    dy = min(0.0, max(height - zoom * height, height / 2 - zoom * (y + h / 2)))

    gap, edge = 10, 6
    left, top = max(edge, zoom * x + dx - gap), max(edge, zoom * y + dy - gap)
    right = min(width - edge, zoom * (x + w) + dx + gap)
    bottom = min(height - edge, zoom * (y + h) + dy + gap)
    label = 56
    if bottom + 14 + label + edge <= height:
        label_top = bottom + 14
    elif top - 14 - label >= edge:
        label_top = top - 14 - label
    else:  # The control is as high as the picture, so its label is inside the ring.
        label_top = top + 20
    inside = 20 if top < label_top < bottom else 0
    at_left = left + right <= width
    side = ("left", left + inside) if at_left else ("right", width - right + inside)
    return {
        "camera": (round(zoom, 4), round(dx, 2), round(dy, 2)),
        "ring": tuple(round(value, 2) for value in (left, top, right - left, bottom - top)),
        "label": (side[0], round(side[1], 2), round(label_top, 2)),
    }


class _Motion:
    """The CSS animations of one page. Each one is as long as the video, so a time is a place."""

    def __init__(self, seconds: float) -> None:
        self.seconds, self.rules = seconds, []

    def add(self, selector: str, stops: list[tuple[float, str]]) -> None:
        name = f"m{len(self.rules)}"
        frames = "".join(f"{100 * t / self.seconds:.5f}%{{{css}}}" for t, css in stops)
        self.rules.append(
            f"{selector}{{animation:{name} {self.seconds:.4f}s ease-in-out both}}"
            f"@keyframes {name}{{{frames}}}"
        )

    def show(self, selector: str, start: float, end: float) -> None:
        """Show an element from ``start`` to ``end``, with a short fade inside these times."""
        off, on = "opacity:0", "opacity:1"
        stops = [(0.0, off if start else on)]
        if start:
            stops += [(start, off), (start + FADE_SECONDS, on)]
        stops.append((end - FADE_SECONDS, on) if end < self.seconds else (self.seconds, on))
        if end < self.seconds:
            stops += [(end, off), (self.seconds, off)]
        self.add(selector, stops)

    def cut(self, selector: str, start: float, end: float) -> None:
        """Show an element in each frame from ``start`` until ``end``, with no fade.

        The change is in the time between two frames, so no frame is without a picture.
        """
        off, on, frame = "opacity:0", "opacity:1", 1 / FPS
        stops = [(0.0, off), (start - frame, off), (start, on)] if start else [(0.0, on)]
        if end < self.seconds:
            stops += [(end - frame, on), (end, off), (self.seconds, off)]
        else:
            stops.append((self.seconds, on))
        self.add(selector, stops)


def page(texts: dict[str, Any], takes: list[dict[str, Any]], record: dict[str, Any]) -> str:
    """Return the page of one color scheme, for Hyperframes."""
    starts, size = find_starts(takes), record["size"]
    version = check_text("Tether version", record["tether"])
    steps_end = starts[-1]["end"]
    total = round(steps_end + CLOSING_SECONDS, 4)
    motion, text = _Motion(total), html.escape
    _, width, height = fit(size)
    left = (1920 - width) // 2
    motion.rules.append(
        f"#stage{{left:{left}px;width:{width}px;height:{height}px}}"
        f".step{{left:{left}px}}.terms{{right:{left}px}}"
    )
    motion.cut("#title", 0.0, TITLE_SECONDS)
    motion.cut("#stage", TITLE_SECONDS, steps_end)
    motion.cut("#closing", steps_end, total)

    clips, overlays, zooms = [], [], []
    camera = [(0.0, "transform:none")]
    for number, (take, place) in enumerate(zip(takes, starts, strict=True), start=1):
        start, end = place["start"], place["end"]
        clips.append(
            f'<video id="clip{number}" class="clip" src="recording.mp4" muted playsinline '
            f'data-start="{start}" data-duration="{round(end - start, 4)}" '
            f'data-media-start="{take["from"]:.4f}"></video>'
        )
        overlays.append(
            f'<p class="step" id="step{number}"><b>{number}</b>{text(take["title"])}</p>'
        )
        motion.show(f"#step{number}", start, end)
        labels = []
        for index, term in enumerate(take["terms"]):
            name = f"term{number}-{index}"
            labels.append(f'<span id="{name}">{text(term["text"])}</span>')
            motion.show(f"#{name}", *(start + time for time in term["span"]))
        if labels:
            overlays.append(f'<p class="terms">{"".join(labels)}</p>')
        if "zoom" in take:
            view = zoom_view(take["zoom"]["box"], size)
            first, last = (start + time for time in take["zoom"]["span"])
            near = "transform:translate({1}px,{2}px) scale({0})".format(*view["camera"])
            camera += [
                (first, "transform:none"),
                (first + CAMERA_SECONDS, near),
                (last - CAMERA_SECONDS, near),
                (last, "transform:none"),
            ]
            ring = "left:{}px;top:{}px;width:{}px;height:{}px".format(*view["ring"])
            name = "{}:{}px;top:{}px".format(*view["label"])
            zooms.append(
                f'<div class="zoom" id="zoom{number}"><div class="ring" style="{ring}"></div>'
                f'<div class="name" style="{name}">{text(take["zoom"]["control"])}</div></div>'
            )
            motion.show(f"#zoom{number}", first + CAMERA_SECONDS, last - CAMERA_SECONDS)
    motion.add("#camera", [*camera, (total, "transform:none")])

    sizes = (8, 12, 17, 22, 26, 22, 17, 12, 8)
    beam = "".join(f'<i style="width:{dot}px;height:{dot}px"></i>' for dot in sizes)
    lines = "".join(f"<p>{text(line)}</p>" for line in texts["data_lines"])
    following = ""
    if "next_video" in texts:
        following = f'<p class="label">Next video</p><h1>{text(texts["next_video"])}</h1>'
    newline = "\n"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{text(texts["title"])}</title>
<link rel="stylesheet" href="cards.css">
<style>
{newline.join(motion.rules)}
</style></head><body class="{record["scheme"]}">
<div id="root" data-composition-id="root" data-width="1920" data-height="1080" data-fps="{FPS}"
  data-start="0" data-duration="{total}" data-no-timeline>
<div id="stage"><div id="camera">
{newline.join(clips)}
</div>{"".join(zooms)}</div>
{newline.join(overlays)}
<div class="card" id="title"><img class="lockup" src="lockup.svg" alt="Tether"><div class="text">
<p class="label">{text(texts["section"])}</p><h1>{text(texts["title"])}</h1>
<div class="beam">{beam}</div>
<p>Tether {text(version)}</p>{lines}</div></div>
<div class="card" id="closing"><div class="text">{following}
<p class="label">Cite Tether</p><p>{text(texts["citation"])}</p>
<p class="label">License of this video</p><p>{text(texts["license"])}</p></div></div>
</div><script>window.__timelines = window.__timelines || {{}};</script></body></html>
"""


def read_sources(sources: Path, steps: Path, folder: Path) -> tuple[dict[str, Any], ...]:
    """Read the card texts, and the takes and the record of each color scheme."""
    texts = read_card_texts(json.loads(sources.read_text(encoding="utf-8")))
    step_list = tomllib.loads(steps.read_text(encoding="utf-8"))
    records, takes = {}, {}
    for scheme in SCHEMES:
        record = json.loads((folder / f"record-{scheme}.json").read_text(encoding="utf-8"))
        if (step_list.get("version"), record.get("version"), record["scheme"]) != (1, 1, scheme):
            raise VideoError(f"the step list or the {scheme} record does not have version 1")
        records[scheme] = record
        takes[scheme] = read_takes(step_list["step"], record)
    # One captions file and one chapters file serve the two videos.
    if find_starts(takes["light"]) != find_starts(takes["dark"]):
        raise VideoError("a step does not have the same length in the two recordings")
    if records["light"]["tether"] != records["dark"]["tether"]:
        raise VideoError("the two recordings show different versions of Tether")
    return texts, takes, records


def hyperframes() -> Path:
    """Return the installed Hyperframes, if it has the pinned version."""
    pinned = json.loads((PROJECT / "package.json").read_text())["dependencies"]["hyperframes"]
    package = PROJECT / "node_modules" / "hyperframes"
    try:
        found = json.loads((package / "package.json").read_text())["version"]
    except FileNotFoundError:
        found = "not installed"
    if found != pinned:
        raise VideoError(f"Hyperframes is {found}, not {pinned}: run npm ci in {PROJECT.name}/")
    return package / "bin" / "hyperframes.mjs"


def browser() -> str:
    """Return the browser that the setup downloaded, so that a render downloads none."""
    if named := os.environ.get("HYPERFRAMES_BROWSER_PATH"):
        return named
    found = sorted(CACHE.glob("chrome/chrome-headless-shell/*/*/chrome-headless-shell"))
    if len(found) != 1:
        raise VideoError(f"{len(found)} browsers in {PROJECT.name}/.cache, and one is necessary")
    return str(found[0])


def render(markup: str, scheme: str, folder: Path) -> Path:
    """Render one page with the recording in ``folder``, and return the file."""
    program = hyperframes()
    output = folder / f"render-{scheme}.mp4"
    with tempfile.TemporaryDirectory(prefix=".render-", dir=folder) as scratch:
        work = Path(scratch)
        (work / "index.html").write_text(markup, encoding="utf-8")
        assets = ROOT / "docs" / "assets"
        shutil.copy(PROJECT / "cards.css", work)
        shutil.copy(assets / "fonts" / "RedHatDisplay-Medium.ttf", work)
        shutil.copy(assets / "fonts" / "RedHatDisplay-Bold.ttf", work)
        shutil.copy(assets / "brand" / f"lockup-small-{scheme}.svg", work / "lockup.svg")
        os.link(folder / f"recording-{scheme}.mp4", work / "recording.mp4")
        command = ["node", str(program), "render", str(work), "--output", str(output)]
        command += ["--fps", str(FPS), "--crf", "12", "--video-frame-format", "png"]
        command += ["--workers", "2", "--strict", "--no-best-effort", "--quiet"]
        command += ["--frames-cache-dir", "off"]  # Leave no picture of a recording behind.
        place = {"HYPERFRAMES_CACHE_DIR": str(CACHE), "HYPERFRAMES_BROWSER_PATH": browser()}
        # Hyperframes keeps its settings in the home folder, so it gets one of its own.
        place["HOME"] = str(CACHE / "home")
        # A render stops with this process, and not when the shell that started it ends.
        place["HYPERFRAMES_RENDER_OWNER_PID"] = str(os.getpid())
        subprocess.run(command, check=True, env={**os.environ, **QUIET, **place})
    return output


def make_trial(folder: Path) -> None:
    """Make two recordings from the pictures of the window in docs/reference/gui-theme.md."""
    record = json.loads((TRIAL / "record.json").read_text(encoding="utf-8"))
    for scheme in SCHEMES:
        (folder / f"record-{scheme}.json").write_text(json.dumps({**record, "scheme": scheme}))
        picture = ROOT / "docs" / "assets" / "gui" / f"theme-{scheme}.png"
        command = ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-r", str(FPS), "-i", str(picture)]
        command += ["-t", str(record["steps"][-1]["end"]), "-c:v", "libx264", "-crf", "10"]
        command += ["-pix_fmt", "yuv420p", str(folder / f"recording-{scheme}.mp4")]
        subprocess.run(command, check=True)


def main(argv: list[str] | None = None) -> int:
    """Run the tool, and return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("video", help="the short name of the video, or 'trial' for the test video")
    parser.add_argument("recordings", type=Path, help="the folder for the recordings")
    args = parser.parse_args(argv)
    folder = args.recordings.resolve() / args.video
    sources = SOURCES / args.video
    data, steps = sources / "video.json", sources / "steps.toml"
    try:
        if args.video == "trial":
            data, steps = SOURCES / "sample" / "video.json", TRIAL / "steps.toml"
            folder.mkdir(parents=True, exist_ok=True)
            make_trial(folder)
        texts, takes, records = read_sources(data, steps, folder)
        for scheme in SCHEMES:
            print(render(page(texts, takes[scheme], records[scheme]), scheme, folder))
        starts = json.dumps({"steps": find_starts(takes["light"])}, indent=2) + "\n"
        (folder / "starts.json").write_text(starts, encoding="utf-8")
    except (VideoError, OSError, subprocess.CalledProcessError, KeyError, ValueError) as error:
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
