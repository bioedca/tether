# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
r"""Export a final file of a demo video, and check one (#1581).

    python scripts/video/export.py export RENDER FINAL.mp4 \
        [--sounds sounds.json --starts starts.json]
    python scripts/video/export.py check FINAL.mp4

``docs/maintainers/demo-videos.md`` gives the reason for the formats.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

SIZE, FPS = (1920, 1080), 30


class ExportError(RuntimeError):
    """The final file cannot be made, or it is not as it must be."""


def placed_sounds(sounds: dict[str, Any], starts: dict[str, Any]) -> list[tuple[str, float]]:
    """The sound file of each step and its start in the video, in seconds."""
    times = {step["id"]: step for step in starts["steps"]}
    if list(times) != [step["id"] for step in sounds["steps"]]:
        raise ExportError("the sounds and the starts do not have the same steps")
    placed = []
    for sound in sounds["steps"]:
        start, end = times[sound["id"]]["start"], times[sound["id"]]["end"]
        if start + sound["seconds"] > end + 0.05:
            raise ExportError(f"the sound of step {sound['id']!r} is longer than the step")
        placed.append((sound["file"], start))
    return placed


def export_command(render: Path, final: Path, sounds: list[tuple[Path, float]]) -> list[str]:
    """The FFmpeg command for a final file."""
    width, height = SIZE
    picture = (
        f"[0:v]fps={FPS},scale={width}:{height}:force_original_aspect_ratio=decrease"
        ":flags=lanczos:out_color_matrix=bt709:out_range=tv"
        f",pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[picture]"
    )
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(render)]
    for path, _ in sounds:
        command += ["-i", str(path)]
    filters, output = [picture], ["-map", "[picture]"]
    if sounds:
        for number, (_, start) in enumerate(sounds, 1):
            filters.append(
                f"[{number}:a]aresample=48000,adelay={round(start * 1000)}:all=1[s{number}]"
            )
        inputs = "".join(f"[s{number}]" for number in range(1, len(sounds) + 1))
        filters.append(f"{inputs}amix=inputs={len(sounds)}:normalize=0[sound]")
        output += ["-map", "[sound]", "-c:a", "aac", "-b:a", "128k"]
    command += ["-filter_complex", ";".join(filters), *output]
    command += ["-c:v", "libx264", "-preset", "slow", "-crf", "18", "-profile:v", "high"]
    command += ["-g", str(2 * FPS), "-colorspace", "bt709", "-color_primaries", "bt709"]
    return [*command, "-color_trc", "bt709", "-movflags", "+faststart", str(final)]


def probe(path: Path) -> dict[str, Any]:
    """What FFprobe says about a file."""
    command = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
    return json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)


def check(facts: dict[str, Any]) -> tuple[str, list[str]]:
    """A line about a final file, and each thing that is wrong with it."""
    video = [s for s in facts["streams"] if s["codec_type"] == "video"]
    sound = [s["codec_name"] for s in facts["streams"] if s["codec_type"] == "audio"]
    if len(video) != 1:
        raise ExportError(f"the file has {len(video)} pictures and not 1")
    found = video[0]
    size, rate = (found["width"], found["height"]), Fraction(found["avg_frame_rate"])
    codec = f"{found['codec_name']} {found['pix_fmt']}"
    duration, length = float(facts["format"]["duration"]), int(facts["format"]["size"])
    wrong = []
    if size != SIZE:
        wrong.append(f"the size must be {SIZE[0]} x {SIZE[1]}")
    if rate != FPS or Fraction(found["r_frame_rate"]) != FPS:
        wrong.append(f"the frame rate must be {FPS}")
    if codec != "h264 yuv420p":
        wrong.append("the picture must be h264 yuv420p")
    if sound not in ([], ["aac"]):
        wrong.append("the sound must be one aac stream")
    if duration <= 0 or "mp4" not in facts["format"]["format_name"]:
        wrong.append("the file must be an MP4 file with a duration")
    line = f"{size[0]} x {size[1]} pixels, {float(rate):g} frames per second, {duration:.2f} s, "
    return f"{line}{length} bytes, {codec}, sound: {', '.join(sound) or 'none'}", wrong


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export")
    export.add_argument("render", type=Path)
    export.add_argument("final", type=Path)
    export.add_argument("--sounds", type=Path, help="sounds.json of the narration tool")
    export.add_argument("--starts", type=Path, help="starts.json of the render")
    commands.add_parser("check").add_argument("final", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            if (args.sounds is None) != (args.starts is None):
                raise ExportError("give --sounds and --starts together")
            placed: list[tuple[Path, float]] = []
            if args.sounds:
                files = (args.sounds, args.starts)
                data = [json.loads(path.read_text(encoding="utf-8")) for path in files]
                placed = [(args.sounds.parent / name, at) for name, at in placed_sounds(*data)]
            subprocess.run(export_command(args.render, args.final, placed), check=True)
        line, wrong = check(probe(args.final))
    except (ExportError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"export: {error}", file=sys.stderr)
        return 1
    print(line)
    print(f"SHA-256 {hashlib.sha256(args.final.read_bytes()).hexdigest()}")
    for problem in wrong:
        print(f"export: {problem}", file=sys.stderr)
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
